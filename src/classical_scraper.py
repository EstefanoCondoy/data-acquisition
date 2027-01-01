"""M3: extracción clásica de fichas locales, sin solicitudes HTTP."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import re
import time
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup

GOLD_FIELDS = ("book_id", "title", "category", "description", "price", "currency",
               "rating", "available_stock", "number_of_reviews", "image_url")
FIELDS = ("doc_id", *GOLD_FIELDS, "source_url", "scraped_at")
RATINGS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}
SUCCESS_STATUS = {"ok", "success", "downloaded", "cached", "valid", "skipped", "reused"}
REUSED_STATUS = {"cached", "reused", "skipped"}


def clean(value):
    return " ".join(value.split()) if value and value.strip() else None


def node_text(node):
    # No insertar espacios artificiales delante de signos junto a etiquetas inline.
    return clean(node.get_text()) if node else None


def number(value):
    return int(value) if value and re.fullmatch(r"[0-9]+", value) else None


def description_after(heading):
    if not heading:
        return None
    sibling = heading.find_next_sibling()
    paragraphs = []
    while sibling and sibling.name == "p":
        if node_text(sibling):
            paragraphs.append(node_text(sibling))
        sibling = sibling.find_next_sibling()
    return clean(" ".join(paragraphs))


def absolute_image(source_url, value):
    try:
        if not value or not value.strip():
            return None
        absolute = urljoin(source_url, value.strip())
        parts = urlsplit(absolute)
        if parts.scheme in ("http", "https") and parts.hostname and not parts.username and not parts.password:
            return absolute
    except ValueError:
        pass
    return None


def extract(html, doc_id, source_url):
    """Devuelve fila y diagnósticos; el HTML nunca se interpreta como instrucciones."""
    # El sitio usa UTF-8. BeautifulSoup preserva Unicode a partir del texto.
    soup = BeautifulSoup(html.decode("utf-8-sig") if isinstance(html, bytes)
                         else html, "html.parser")
    for line_break in soup.find_all("br"):
        line_break.replace_with(" ")
    row = {field: None for field in FIELDS}
    row.update(doc_id=doc_id, source_url=source_url,
               scraped_at=datetime.now(timezone.utc).isoformat())
    table = {}
    # Selección por encabezado, no por posición. Priorizar la tabla con UPC
    # y, si falta, la que contenga más encabezados del contrato.
    tables = []
    for candidate in soup.select("table"):
        values = {}
        for tr in candidate.select("tr"):
            key, val = tr.find("th"), tr.find("td")
            if key and val and node_text(key):
                values[node_text(key)] = node_text(val)
        tables.append(values)
    if tables:
        expected_keys = {"UPC", "Price (incl. tax)", "Availability", "Number of reviews"}
        table = max(tables, key=lambda t: ("UPC" in t, len(expected_keys & t.keys())))
    row["book_id"] = table.get("UPC")
    row["title"] = node_text(soup.select_one(".product_main h1") or soup.select_one("article.product_page h1"))
    crumbs = soup.select("ul.breadcrumb li")
    if len(crumbs) >= 4:
        row["category"] = node_text(crumbs[-2])
    desc_heading = soup.select_one("#product_description")
    if desc_heading:
        row["description"] = description_after(desc_heading)
    else:
        for heading in soup.find_all(["h2", "h3"]):
            if node_text(heading) == "Product Description":
                row["description"] = description_after(heading) or description_after(heading.parent)
                break
    price = table.get("Price (incl. tax)") or node_text(soup.select_one(".product_main .price_color"))
    if price:
        match = re.fullmatch(r"£\s*([0-9]+(?:\.[0-9]{1,2})?)", price)
        if price.startswith("£"):
            row["currency"] = "GBP"
        if match:
            row["price"] = format(Decimal(match[1]), ".2f")
    # La clase One...Five codifica la valoración, no el número de reseñas.
    rating = soup.select_one(".product_main .star-rating") or soup.select_one("article.product_page .star-rating")
    if rating:
        vals = [RATINGS[c] for c in rating.get("class", []) if c in RATINGS]
        if len(vals) == 1:
            row["rating"] = vals[0]
    stock = table.get("Availability") or node_text(soup.select_one(".product_main .availability"))
    if stock:
        match = re.search(r"\(([0-9]+)\s+available\)", stock, re.I)
        if match:
            row["available_stock"] = int(match[1])
        elif re.fullmatch(r"out of stock", stock, re.I):
            row["available_stock"] = 0
    row["number_of_reviews"] = number(table.get("Number of reviews"))
    img = soup.select_one("#product_gallery img[src]") or soup.select_one(".carousel img[src]")
    if img:
        row["image_url"] = absolute_image(source_url, img["src"])
    diagnostics = [{"doc_id": doc_id, "field": f, "error": "Ausente o formato no reconocido"}
                   for f in GOLD_FIELDS if row[f] is None]
    return row, diagnostics


def read_csv(path, required=()):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        absent = set(required) - set(reader.fieldnames or [])
        if absent:
            raise ValueError(f"{path}: faltan columnas: {', '.join(sorted(absent))}")
        return list(reader)


def write_csv(path, fields, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fields)
        writer.writeheader()
        writer.writerows(rows)


def valid_acquisition(entry):
    status = (entry.get("status") or "").strip().lower()
    http_status = (entry.get("http_status") or "").strip()
    # Una reutilización sin código HTTP solo es aceptable si puede verificarse
    # la integridad de la copia local. No aceptar cualquier fila «skipped».
    return bool(entry.get("html_path")) and status in SUCCESS_STATUS and (
        http_status == "200" or (http_status == "" and status in REUSED_STATUS
                                  and bool((entry.get("sha256") or "").strip())))


def read_local_html(entry, root):
    base = Path(root).resolve()
    relative = Path(entry["html_path"])
    if relative.is_absolute():
        raise ValueError("html_path debe ser relativo a la raíz del proyecto")
    path = (base / relative).resolve()
    if not path.is_relative_to(base):
        raise ValueError("html_path fuera de la raíz del proyecto")
    html = path.read_bytes()
    if not html.strip():
        raise ValueError("HTML vacío")
    size = (entry.get("bytes") or "").strip()
    if size and (number(size) is None or int(size) != len(html)):
        raise ValueError("Cantidad de bytes no coincide con crawl_log.csv")
    digest = (entry.get("sha256") or "").strip().lower()
    if digest and hashlib.sha256(html).hexdigest() != digest:
        raise ValueError("SHA-256 del HTML no coincide con crawl_log.csv")
    if not re.search(rb"<[a-zA-Z][a-zA-Z0-9-]*(?:\s|>)", html):
        raise ValueError("Contenido local sin etiquetas HTML")
    return html


def run(manifest, crawl_log, output, root="."):
    """Extrae una fila por adquisición válida registrada; conserva fallos parciales."""
    manifest_rows = read_csv(manifest, ("doc_id", "source_url"))
    ids = [r["doc_id"] for r in manifest_rows]
    if not all(ids) or len(set(ids)) != len(ids):
        raise ValueError("doc_id vacío o duplicado en manifiesto")
    if any(not r.get("source_url") for r in manifest_rows):
        raise ValueError("source_url vacío en manifiesto")
    logs = read_csv(crawl_log, ("doc_id", "status", "http_status", "html_path"))
    by_id = {}
    for entry in logs:
        if valid_acquisition(entry):
            by_id[entry["doc_id"]] = entry
    rows, errors, execution = [], [], []
    for record in manifest_rows:
        identifier = record["doc_id"]
        entry = by_id.get(identifier)
        if not entry:
            errors.append({"doc_id": identifier, "field": "*", "error": "Sin adquisición válida en crawl_log.csv"})
            continue
        begin = time.perf_counter()
        status = "ok"
        try:
            if entry.get("source_url") and entry["source_url"] != record["source_url"]:
                raise ValueError("source_url no coincide con el manifiesto")
            html = read_local_html(entry, root)
            row, notes = extract(html, identifier, record["source_url"])
            if notes:
                status = "partial"
        except (OSError, ValueError, TypeError) as exc:
            row = {f: None for f in FIELDS}
            row.update(doc_id=identifier, source_url=record["source_url"],
                       scraped_at=datetime.now(timezone.utc).isoformat())
            status = "error"
            notes = [{"doc_id": identifier, "field": "*", "error": str(exc)}]
        rows.append(row)
        errors.extend(notes)
        execution.append(dict(doc_id=identifier, elapsed_ms=(time.perf_counter()-begin)*1000,
                              status=status, cost_api=None))
    counts = Counter(r["book_id"] for r in rows if r["book_id"] is not None)
    dup = {key: count for key, count in counts.items() if count > 1}
    output = Path(output)
    write_csv(output, FIELDS, rows)
    write_csv(output.with_name("classical_errors.csv"), ("doc_id","field","error"), errors)
    write_csv(output.with_name("classical_execution.csv"), ("doc_id","elapsed_ms","status","cost_api"), execution)
    states = Counter(item["status"] for item in execution)
    report = dict(rows=len(rows), manifest=len(manifest_rows), missing_acquisition=len(manifest_rows)-len(rows),
                  complete_rows=states["ok"], partial_rows=states["partial"], failed_rows=states["error"],
                  field_errors=sum(item["field"] != "*" for item in errors),
                  document_errors=sum(item["field"] == "*" for item in errors), duplicate_upc=dup,
                  unlisted_log_ids=len({entry["doc_id"] for entry in logs} - set(ids)))
    output.with_name("classical_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", default="data/processed/urls.csv")
    p.add_argument("--crawl-log", default="data/processed/crawl_log.csv")
    p.add_argument("--output", default="data/processed/books_classical.csv")
    p.add_argument("--root", default=".")
    args = p.parse_args()
    print(run(args.manifest, args.crawl_log, args.output, args.root))


if __name__ == "__main__":
    main()
