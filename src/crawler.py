"""M1: descubre el catálogo por sus enlaces HTML, sin construir IDs consecutivos."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

START = "https://books.toscrape.com/"
FIELDS = ("doc_id", "source_url", "catalogue_url", "discovered_at")
AGENT = "BooksRI-EducationalCrawler/1.0"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def normalize_url(base, href):
    """Conserva query y elimina fragmento; no cambia el significado del path."""
    try:
        parts = urlsplit(urljoin(base, href.strip()))
        if parts.scheme not in ("https", "http") or parts.username or parts.password:
            return None
        host = parts.hostname
        if not host:
            return None
        port = parts.port
        netloc = host.lower()
        if port is not None and (parts.scheme, port) not in (("https", 443), ("http", 80)):
            netloc += f":{port}"
        return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))
    except (ValueError, AttributeError):
        return None


def in_scope(url, start, kind):
    if not url:
        return False
    u, s = urlsplit(url), urlsplit(start)
    if (u.scheme, u.netloc) != (s.scheme, s.netloc):
        return False
    if kind == "catalogue":
        return u.path in ("/", "/index.html", "/catalogue/index.html") or bool(
            re.fullmatch(r"/(?:catalogue/)?page-\d+\.html", u.path)
        )
    return bool(re.fullmatch(r"/catalogue/[^/]+/index\.html", u.path)) and not u.path.startswith(
        "/catalogue/category/"
    )


def validate_start(start):
    """Valida el sitio y el alcance antes de crear una sesión o consultar robots."""
    start = normalize_url(start, start)
    if not start or not in_scope(start, START, "catalogue"):
        raise ValueError("La URL inicial debe pertenecer al catálogo HTTPS de Books to Scrape")
    return start


def doc_id(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


class PoliteFetcher:
    """Una solicitud a la vez; no sigue redirecciones ni evade restricciones."""
    def __init__(self, start=START, delay=1.0, timeout=20.0):
        self.start = validate_start(start)
        if timeout <= 0:
            raise ValueError("El timeout debe ser mayor que cero")
        self.delay, self.timeout = max(1.0, delay), timeout
        self.session = requests.Session()
        self.session.headers["User-Agent"] = AGENT
        self.last = None
        self.robots = RobotFileParser()
        robots_url = urljoin(self.start, "/robots.txt")
        response = self.request(robots_url)
        if response.status_code in (404, 410):
            self.robots.parse([])
        else:
            response.raise_for_status()
            if response.status_code != 200:
                raise RuntimeError("robots.txt no verificable")
            if "text/html" in response.headers.get("Content-Type", "").lower():
                raise RuntimeError("robots.txt no verificable: se recibió HTML")
            self.robots.parse(response.text.splitlines())
        rate = self.robots.request_rate(AGENT)
        self.delay = max(self.delay, self.robots.crawl_delay(AGENT) or 0,
                         rate.seconds / rate.requests if rate and rate.requests else 0)

    def request(self, url):
        if self.last is not None:
            time.sleep(max(0, self.delay - (time.monotonic() - self.last)))
        try:
            return self.session.get(url, timeout=self.timeout, allow_redirects=False)
        finally:
            self.last = time.monotonic()

    def __call__(self, url):
        if not in_scope(url, self.start, "catalogue"):
            raise PermissionError("URL de catálogo fuera del alcance")
        if not self.robots.can_fetch(AGENT, url):
            raise PermissionError("robots.txt no permite esta URL")
        response = self.request(url)
        if response.status_code in (403, 429, 503):
            raise PermissionError(f"Adquisición detenida: HTTP {response.status_code}")
        response.raise_for_status()
        if response.status_code != 200 or "text/html" not in response.headers.get("Content-Type", "").lower():
            raise ValueError(f"Respuesta no HTML válida: {response.status_code}")
        return response.content


def crawl(start, out_dir, manifest, fetch):
    """fetch(url)->bytes permite probar sin Internet; guarda el HTML original."""
    start = validate_start(start)
    out_dir, manifest = Path(out_dir), Path(manifest)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    pending, visited, known = deque([start]), set(), set()
    rows, errors = [], []
    pages = duplicates = 0
    reached_end = False
    while pending:
        url = pending.popleft()
        if url in visited:
            continue
        visited.add(url)
        try:
            html = fetch(url)
            if not isinstance(html, bytes):
                raise TypeError("El HTML debe conservar los bytes originales")
            (out_dir / f"{doc_id(url)}.html").write_bytes(html)
            pages += 1
            soup = BeautifulSoup(html, "html.parser")
            links = soup.select("article.product_pod h3 a[href]")
            if not links:
                errors.append({"url": url, "error": "No se encontraron fichas; revisar selector"})
            for link in links:
                target = normalize_url(url, link["href"])
                if not in_scope(target, start, "book"):
                    continue
                if target in known:
                    duplicates += 1
                    continue
                known.add(target)
                rows.append(dict(doc_id=doc_id(target), source_url=target,
                                 catalogue_url=url, discovered_at=utc_now()))
            next_links = soup.select("li.next a[href]")
            if not next_links:
                reached_end = True
            for link in next_links:
                target = normalize_url(url, link["href"])
                if in_scope(target, start, "catalogue"):
                    if target not in visited and target not in pending:
                        pending.append(target)
                    else:
                        errors.append({"url": url, "error": f"Ciclo de paginación: {target}"})
                else:
                    errors.append({"url": url, "error": "Paginación fuera de alcance"})
        except PermissionError as exc:
            errors.append({"url": url, "error": str(exc)})
            break
        except (requests.RequestException, OSError, ValueError, TypeError) as exc:
            errors.append({"url": url, "error": str(exc)})
    with manifest.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    report = dict(pages=pages, unique_urls=len(rows), duplicates=duplicates,
                  reached_end=reached_end, expected=1000, difference=len(rows)-1000,
                  errors=errors)
    manifest.with_name("crawler_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default=START)
    parser.add_argument("--catalogue", default="data/raw/catalogue")
    parser.add_argument("--manifest", default="data/processed/urls.csv")
    parser.add_argument("--delay", type=float, default=1)
    parser.add_argument("--timeout", type=float, default=20)
    args = parser.parse_args()
    report = crawl(args.start, args.catalogue, args.manifest,
                   PoliteFetcher(args.start, args.delay, args.timeout))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if report["errors"] or not report["reached_end"] or report["difference"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
