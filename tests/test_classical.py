import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from src.classical_scraper import FIELDS, extract, run, write_csv
from src.crawler import START, crawl

HTML = (Path(__file__).parent/"fixtures"/"book.html").read_text(encoding="utf-8-sig")
URL = "https://books.toscrape.com/catalogue/example_1/index.html"


class ClassicalTest(unittest.TestCase):
    def test_fields_and_unicode(self):
        row, errors = extract(HTML, "a", URL)
        expected = dict(book_id="000abc", title="A very long title: Ciencia & café",
                        category="Science", description="Texto íntegro con espacios.",
                        price="12.50", currency="GBP", rating=4, available_stock=7,
                        number_of_reviews=0, image_url="https://books.toscrape.com/media/book.jpg")
        for key, value in expected.items():
            self.assertEqual(row[key], value, key)
        self.assertFalse(errors)

    def test_missing_and_changed_structure(self):
        row, errors = extract(HTML.replace("star-rating Four", "renamed Four")
                              .replace("In stock (7 available)", "In stock")
                              .replace("<p>Texto <em>íntegro</em> con espacios.</p>", ""),
                              "a", URL)
        self.assertIsNone(row["description"])
        self.assertIsNone(row["rating"])
        self.assertIsNone(row["available_stock"])
        self.assertEqual(row["number_of_reviews"], 0)
        self.assertGreaterEqual(len(errors), 3)

    def test_batch_partial_and_duplicate_upc(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p/"book.html").write_text(HTML, encoding="utf-8")
            manifest = [dict(doc_id=x, source_url=URL) for x in ("a","b","c","d")]
            logs = [dict(doc_id=x, status="ok", http_status="200", html_path=path)
                    for x, path in (("a","book.html"),("b","book.html"),("c","missing.html"))]
            write_csv(p/"urls.csv", ["doc_id","source_url"], manifest)
            write_csv(p/"log.csv", ["doc_id","status","http_status","html_path"], logs)
            report = run(p/"urls.csv", p/"log.csv", p/"out.csv", p)
            self.assertEqual(report["duplicate_upc"], {"000abc": 2})
            self.assertEqual(report["rows"], 3)
            self.assertEqual(report["missing_acquisition"], 1)
            self.assertEqual(report["failed_rows"], 1)
            self.assertEqual(report["complete_rows"], 2)
            with (p/"out.csv").open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[2]["book_id"], "")

    def test_price_currency_and_zero_are_not_guesses(self):
        for price, expected, currency in [("£0.00", "0.00", "GBP"), ("£ 9.1", "9.10", "GBP"),
                                           ("£-1.00", None, "GBP"), ("$12.50", None, None),
                                           ("12.50", None, None)]:
            with self.subTest(price=price):
                row, _ = extract(HTML.replace("£12.50", price), "a", URL)
                self.assertEqual(row["price"], expected)
                self.assertEqual(row["currency"], currency)
        row, _ = extract(HTML.replace("In stock (7 available)", "Out of stock"), "a", URL)
        self.assertEqual(row["available_stock"], 0)
        self.assertEqual(row["number_of_reviews"], 0)

    def test_long_title_and_literal_description(self):
        title = "An unusually long book title — " + "Ciencia y literatura: " * 20 + "fin"
        html = HTML.replace("A very long title: Ciencia &amp; café", title)
        html = html.replace("Texto <em>íntegro</em> con espacios.", "Una <em>frase</em>. Otra<br>línea.</p><p>Segundo párrafo.")
        row, errors = extract(html.encode("utf-8"), "a", URL)
        self.assertEqual(row["title"], title)
        self.assertEqual(row["description"], "Una frase. Otra línea. Segundo párrafo.")
        self.assertFalse(errors)

    def test_table_by_header_and_description_fallback(self):
        html = HTML.replace('<div id="product_description">', '<div class="renamed">')
        html = html.replace("<table>", '<table><tr><th>Other field</th><td>Noise</td></tr></table><table>')
        html = html.replace("<tr><th>UPC</th><td>000abc</td></tr>", "")
        html = html.replace("</table></body>", "<tr><th>UPC</th><td>000abc</td></tr></table></body>")
        row, errors = extract(html, "a", URL)
        self.assertEqual(row["book_id"], "000abc")
        self.assertEqual(row["description"], "Texto íntegro con espacios.")
        self.assertEqual(row["price"], "12.50")
        self.assertFalse(errors)

    def test_missing_description_is_not_other_section_text(self):
        html = HTML.replace("<p>Texto <em>íntegro</em> con espacios.</p>", "<h2>Otro apartado</h2><p>No es descripción.</p>")
        row, notes = extract(html, "a", URL)
        self.assertIsNone(row["description"])
        self.assertIn("description", {n["field"] for n in notes})

    def test_invalid_rating_stock_reviews_and_image(self):
        html = HTML.replace("star-rating Four", "star-rating Four Five")
        html = html.replace("In stock (7 available)", "In stock (-7 available)")
        html = html.replace("<td>0</td>", "<td>-1</td>")
        html = html.replace("../../media/book.jpg", "javascript:alert(1)")
        row, errors = extract(html, "a", URL)
        for key in ("rating", "available_stock", "number_of_reviews", "image_url"):
            self.assertIsNone(row[key])
            self.assertIn(key, {n["field"] for n in errors})

    def test_absolute_image_or_empty_value(self):
        for src, expected in [("/media/cover.png", "https://books.toscrape.com/media/cover.png"),
                              ("https://books.toscrape.com/media/cover.png", "https://books.toscrape.com/media/cover.png"),
                              ("", None), ("data:image/png;base64,AA", None)]:
            with self.subTest(src=src):
                row, _ = extract(HTML.replace("../../media/book.jpg", src), "a", URL)
                self.assertEqual(row["image_url"], expected)

    def test_batch_validates_log_and_keeps_only_valid_acquisitions(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            content = HTML.encode("utf-8")
            (p/"book.html").write_bytes(content)
            sha = hashlib.sha256(content).hexdigest()
            ids = ("valid", "partial", "tampered", "missing", "skipped", "cached", "rejected", "other_url", "path_escape", "plain")
            (p/"partial.html").write_text(HTML.replace("star-rating Four", "renamed Four"), encoding="utf-8")
            (p/"plain.html").write_text("No es HTML", encoding="utf-8")
            manifest = [dict(doc_id=x, source_url=URL) for x in ids]
            def log(identifier, path="book.html", status="ok", http="200", **kwargs):
                return dict(doc_id=identifier, source_url=kwargs.get("source_url", URL), status=status,
                            http_status=http, html_path=path, sha256=kwargs.get("sha256", ""), bytes=kwargs.get("bytes", ""))
            logs = [log("valid", sha256=sha, bytes=str(len(content))), log("partial", "partial.html"),
                    log("tampered", sha256="0"*64), log("skipped", status="skipped", http=""),
                    log("cached", status="cached", http="", sha256=sha), log("rejected", http="404"),
                    log("other_url", source_url=URL+"?different"), log("path_escape", "../outside.html"),
                    log("plain", "plain.html"), log("not_in_manifest")]
            write_csv(p/"urls.csv", ("doc_id", "source_url"), manifest)
            write_csv(p/"crawl_log.csv", tuple(logs[0]), logs)
            report = run(p/"urls.csv", p/"crawl_log.csv", p/"result.csv", p)
            self.assertEqual(report["rows"], 7)
            self.assertEqual(report["complete_rows"], 2)
            self.assertEqual(report["partial_rows"], 1)
            self.assertEqual(report["failed_rows"], 4)
            self.assertEqual(report["missing_acquisition"], 3)
            self.assertEqual(report["unlisted_log_ids"], 1)
            self.assertEqual(report["field_errors"], 1)
            self.assertEqual(report["document_errors"], 7)
            with (p/"result.csv").open(encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                self.assertEqual(tuple(reader.fieldnames), FIELDS)
                rows = {row["doc_id"]: row for row in reader}
            self.assertEqual(rows["valid"]["book_id"], "000abc")
            self.assertEqual(rows["partial"]["rating"], "")
            self.assertEqual(rows["tampered"]["title"], "")
            self.assertNotIn("rejected", rows)
            self.assertEqual(json.loads((p/"classical_report.json").read_text(encoding="utf-8")), report)
            with (p/"classical_execution.csv").open(encoding="utf-8", newline="") as f:
                execution = list(csv.DictReader(f))
            self.assertEqual(len(execution), 7)
            self.assertTrue(all(float(x["elapsed_ms"]) >= 0 and x["cost_api"] == "" for x in execution))

    def test_manifest_rejects_duplicate_or_missing_columns(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            write_csv(p/"urls.csv", ("doc_id", "source_url"), [dict(doc_id="a", source_url=URL)]*2)
            with self.assertRaisesRegex(ValueError, "duplicado"):
                run(p/"urls.csv", p/"log.csv", p/"out.csv", p)
            write_csv(p/"urls.csv", ("doc_id",), [dict(doc_id="a")])
            with self.assertRaisesRegex(ValueError, "faltan columnas"):
                run(p/"urls.csv", p/"log.csv", p/"out.csv", p)

    def test_m1_manifest_to_m3_using_simulated_m2_log(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            catalog = b'<article class="product_pod"><h3><a href="catalogue/example_1/index.html">Book</a></h3></article>'
            report = crawl(START, p/"catalogue", p/"urls.csv", lambda _: catalog)
            self.assertEqual(report["unique_urls"], 1)
            with (p/"urls.csv").open(encoding="utf-8", newline="") as f:
                row = next(csv.DictReader(f))
            content = HTML.encode("utf-8")
            (p/"book.html").write_bytes(content)
            log = dict(doc_id=row["doc_id"], source_url=row["source_url"], final_url=row["source_url"],
                       status="ok", http_status="200", fetched_at=row["discovered_at"], elapsed_ms="0",
                       bytes=len(content), html_path="book.html", sha256=hashlib.sha256(content).hexdigest(), error="")
            write_csv(p/"crawl_log.csv", tuple(log), [log])
            result = run(p/"urls.csv", p/"crawl_log.csv", p/"books_classical.csv", p)
            self.assertEqual(result["complete_rows"], 1)
            self.assertEqual(result["field_errors"], 0)
            with (p/"books_classical.csv").open(encoding="utf-8", newline="") as f:
                book = next(csv.DictReader(f))
            self.assertEqual(book["doc_id"], row["doc_id"])
            self.assertEqual(book["source_url"], row["source_url"])
            self.assertEqual(book["book_id"], "000abc")
