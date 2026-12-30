"""Pruebas locales de M1: no hay solicitudes a Internet."""
import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from src.crawler import crawl, normalize_url, doc_id, PoliteFetcher, START


def page(links, next_url=None):
    cards = "".join(f'<article class="product_pod"><h3><a href="{x}">Book</a></h3></article>' for x in links)
    nxt = f'<li class="next"><a href="{next_url}">next</a></li>' if next_url else ""
    return (cards + nxt).encode()


def response(status=200, content=b"", content_type="text/plain"):
    result = requests.Response()
    result.status_code = status
    result.headers["Content-Type"] = content_type
    result._content = content
    result.encoding = "utf-8"
    return result


class CrawlerTest(unittest.TestCase):
    def test_pagination_duplicates_and_scope(self):
        two = START + "catalogue/page-2.html"
        pages = {START: page(["catalogue/a_1/index.html", "https://evil.test/catalogue/x/index.html"],
                             "catalogue/page-2.html"),
                 two: page(["a_1/index.html#fragment", "b_2/index.html"])}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            report = crawl(START, path/"html", path/"urls.csv", pages.__getitem__)
            with (path/"urls.csv").open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(report["pages"], 2)
            self.assertEqual(report["duplicates"], 1)
            self.assertTrue(report["reached_end"])
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["doc_id"], doc_id(START+"catalogue/a_1/index.html"))
            self.assertEqual(len(list((path/"html").glob("*.html"))), 2)
            self.assertEqual((path/"html"/f"{doc_id(START)}.html").read_bytes(), pages[START])

    def test_cycle_and_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            report = crawl(START, p/"raw", p/"urls.csv",
                           lambda _: page(["catalogue/a/index.html"], "/"))
            self.assertEqual(report["pages"], 1)
            self.assertFalse(report["reached_end"])
            self.assertIn("Ciclo", report["errors"][0]["error"])
            def failed(_):
                raise OSError("HTTP simulado")
            report = crawl(START, p/"raw", p/"urls.csv", failed)
            self.assertEqual(report["pages"], 0)
            self.assertTrue(report["errors"])

    def test_normalization(self):
        self.assertEqual(normalize_url(START, "catalogue/a/index.html?x=1#z"),
                         START+"catalogue/a/index.html?x=1")
        self.assertIsNone(normalize_url(START, "javascript:alert(1)"))

    def test_initial_scope_is_checked_before_network(self):
        with patch("src.crawler.requests.Session") as session:
            for url in ("https://other.test/", "http://books.toscrape.com/",
                        START+"catalogue/a/index.html"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    PoliteFetcher(url)
            session.assert_not_called()

    def test_robots_disallow_blocks_request(self):
        with patch("src.crawler.requests.Session") as session:
            get = session.return_value.get
            get.return_value = response(content=b"User-agent: *\nDisallow: /catalogue/\n")
            fetcher = PoliteFetcher()
            with self.assertRaises(PermissionError):
                fetcher(START+"catalogue/page-2.html")
            get.assert_called_once_with(START+"robots.txt", timeout=20.0, allow_redirects=False)

    def test_robots_minimum_pause_and_original_bytes(self):
        with patch("src.crawler.requests.Session") as session, patch("src.crawler.time.sleep") as sleep:
            get = session.return_value.get
            html = page(["catalogue/a/index.html"])
            get.side_effect = [response(content=b"User-agent: *\nCrawl-delay: 3\n"),
                               response(content=html, content_type="text/html")]
            fetcher = PoliteFetcher(delay=0.1, timeout=7)
            self.assertEqual(fetcher.delay, 3)
            self.assertEqual(fetcher(START), html)
            self.assertEqual(get.call_count, 2)
            get.assert_called_with(START, timeout=7, allow_redirects=False)
            self.assertGreater(sleep.call_args.args[0], 0)

    def test_unverified_robots_stops_initialization(self):
        with patch("src.crawler.requests.Session") as session:
            session.return_value.get.return_value = response(content=b"<html></html>", content_type="text/html")
            with self.assertRaises(RuntimeError):
                PoliteFetcher()
            session.return_value.get.assert_called_once()

    def test_http_errors_and_non_html(self):
        with patch("src.crawler.requests.Session") as session, patch("src.crawler.time.sleep"):
            get = session.return_value.get
            get.side_effect = [response(404), response(404), response(content=b"not html")]
            fetcher = PoliteFetcher()
            self.assertGreaterEqual(fetcher.delay, 1)
            with self.assertRaises(requests.HTTPError):
                fetcher(START)
            with self.assertRaises(ValueError):
                fetcher(START)

    def test_http_limit_stops_crawl_and_records_failure(self):
        with patch("src.crawler.requests.Session") as session, patch("src.crawler.time.sleep"):
            get = session.return_value.get
            get.side_effect = [response(404), response(429)]
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp)
                report = crawl(START, path/"html", path/"urls.csv", PoliteFetcher())
                self.assertEqual(report["pages"], 0)
                self.assertFalse(report["reached_end"])
                self.assertIn("HTTP 429", report["errors"][0]["error"])
                self.assertEqual(get.call_count, 2)
