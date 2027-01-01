"""M5: casos calculados a mano e integración offline. Ningún dato es gold real."""
import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

from src.validation import (FIELDS, classify, digest, evaluate, index_rows, main, make_variant,
                            normalize, prepare_gold, prepare_variants, read_evidence, read_index,
                            select_variant_ids, semantic_signature, write_csv)


FIXTURE = Path(__file__).parent / "fixtures" / "m5_book.html"
URL = "https://books.toscrape.com/catalogue/example_1/index.html"


def row(doc_id, **fields):
    return dict(doc_id=doc_id, **{k: fields.get(k, "") for k in FIELDS})


def fixture_data():
    sample = {"a": {"doc_id": "a"}, "b": {"doc_id": "b"}}
    gold = {
        "a": row("a", book_id="0001", title="Blue", category="Science", price="£2.00", currency="GBP",
                 rating="4", available_stock="0", number_of_reviews="0", image_url="https://books.toscrape.com/media/a.jpg"),
        "b": row("b", title="Second", description="Literal", price="3.00"),
    }
    pred = {"a": row("a", book_id="1", title="Blue", category=" science ", description="Invented", price="2.0",
                     currency="gbp", rating="6", number_of_reviews="0", image_url="../../media/a.jpg"),
            "outside": row("outside", title="not in sample")}
    manifest = {x: {"doc_id": x, "source_url": URL} for x in sample}
    return sample, gold, pred, manifest


class ValidationTest(unittest.TestCase):
    def test_manual_example_counts_without_dropping_failed_document(self):
        sample, gold, pred, manifest = fixture_data()
        execution = {"a": {"status": "ok", "elapsed_ms": "100", "cost_api": "0.01"},
                     "b": {"status": "timeout", "elapsed_ms": "200", "cost_api": "0.02"}}
        evidence = {"a": {"fields": {"title": {"supported": False, "evidence": "Other"},
                                     "price": {"supported": True, "evidence": "£2.00"}}}}
        metrics, errors = evaluate("llm", sample, gold, pred, manifest=manifest, evidence=evidence, execution=execution)
        result = metrics[-1]
        self.assertEqual(result["evaluated"], 20)
        self.assertEqual(result["correct"], 13)  # 6 presentes + 7 nulo/nulo
        self.assertEqual(result["gold_present"], 12)
        self.assertEqual(result["correct_present"], 6)
        self.assertEqual((result["omissions"], result["wrong"], result["invented"]), (4, 2, 1))
        self.assertAlmostEqual(result["accuracy"], 13/20)
        self.assertAlmostEqual(result["accuracy_present"], 6/12)
        self.assertAlmostEqual(result["completeness_present"], 8/12)
        self.assertEqual(result["predicted_nonnull"], 9)
        self.assertEqual(result["evidence_verified"], 2)
        self.assertEqual(result["unsupported"], 1)
        self.assertEqual(result["evidence_unknown"], 7)
        self.assertIsNone(result["unsupported_rate"])
        self.assertAlmostEqual(result["unsupported_rate_verified"], 1/2)
        self.assertEqual(result["missing_rows"], 1)
        self.assertEqual(result["execution_errors"], 1)
        self.assertEqual(result["latency_count"], 2)
        self.assertEqual(result["latency_mean_ms"], 150)
        self.assertEqual(result["latency_median_ms"], 150)
        self.assertAlmostEqual(result["cost_mean_api"], 0.015)
        self.assertEqual(len(metrics), 11)
        self.assertEqual(len(errors), 9)  # 7 diferencias, 1 correcto sin respaldo, 1 fallo de documento
        self.assertIn("unsupported", {e["evidence_status"] for e in errors})

    def test_null_null_and_no_latency_is_not_zero(self):
        metrics, _ = evaluate("classical", {"a": {}}, {"a": row("a")}, {"a": row("a")})
        result = metrics[-1]
        self.assertEqual(result["accuracy"], 1)
        self.assertIsNone(result["accuracy_present"])
        self.assertIsNone(result["completeness_present"])
        self.assertEqual(result["latency_count"], 0)
        self.assertIsNone(result["latency_median_ms"])
        self.assertIsNone(result["cost_mean_api"])
        self.assertIsNone(result["unsupported_rate"])

    def test_completeness_is_different_from_accuracy(self):
        gold = {"a": row("a", title="Original", available_stock="0")}
        pred = {"a": row("a", title="Wrong", available_stock="0")}
        metrics, _ = evaluate("classical", gold, gold, pred)
        self.assertEqual(metrics[-1]["accuracy_present"], 0.5)
        self.assertEqual(metrics[-1]["completeness_present"], 1)

    def test_normalization_literal_values_and_types(self):
        self.assertEqual(normalize("book_id", "000abc"), ("000abc", True))
        self.assertEqual(normalize("title", "  A\t café  "), ("A café", True))
        self.assertNotEqual(normalize("description", "Una frase"), normalize("description", "Resumen"))
        self.assertEqual(normalize("currency", "gbp"), ("GBP", True))
        self.assertEqual(normalize("price", "£ 12.50"), normalize("price", "12.5"))
        self.assertEqual(normalize("available_stock", "0"), (0, True))
        self.assertEqual(normalize("image_url", "../../media/a.jpg", URL), ("https://books.toscrape.com/media/a.jpg", True))
        self.assertEqual(normalize("image_url", "https://BOOKS.TOSCRAPE.COM:443/a?q=1#top"), ("https://books.toscrape.com/a?q=1", True))
        self.assertEqual(normalize("rating", "6"), (6, False))
        self.assertFalse(normalize("price", "-1")[1])
        self.assertFalse(normalize("number_of_reviews", "1.5")[1])
        self.assertFalse(normalize("image_url", "javascript:abc", URL)[1])
        self.assertEqual(classify(None, 6, False), "invented")

    def test_fixed_sample_no_duplicates_or_missing_gold(self):
        sample, gold, _, manifest = fixture_data()
        prepare_gold(sample, gold, manifest, 2)
        with self.assertRaisesRegex(ValueError, "doc_id"):
            index_rows([{"doc_id": "a"}, {"doc_id": "a"}], "duplicado")
        with self.assertRaisesRegex(ValueError, "exactamente"):
            prepare_gold(sample, {"a": gold["a"]}, manifest, 2)
        with self.assertRaisesRegex(ValueError, "Gold inválido"):
            bad = dict(gold, a=row("a", rating="7"))
            prepare_gold(sample, bad, manifest, 2)
        with self.assertRaises(ValueError):
            prepare_gold(sample, gold, manifest, 50)

    def test_malformed_csv_and_evidence_have_clear_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/"bad.csv").write_text("doc_id,title\na\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_index(p/"bad.csv", ("title",))
            (p/"e.jsonl").write_text('{"doc_id":"a","fields":{"title":{"supported":"yes"}}}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "booleano"):
                read_evidence(p/"e.jsonl")
            (p/"e.jsonl").write_text('{"doc_id":"a","fields":{"title":{"supported":true}}}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "evidencia textual"):
                read_evidence(p/"e.jsonl")
            (p/"e.jsonl").write_text('{"doc_id":"a","fields":{"title":{"supported":null,"evidence":"A"}}}\n', encoding="utf-8")
            self.assertIsNone(read_evidence(p/"e.jsonl")["a"]["fields"]["title"]["supported"])

    def test_all_verified_evidence_rate_and_invalid_cost(self):
        sample = {"a": {}}
        gold = {"a": row("a", title="Original", price="12.50")}
        evidence = {"a": {"fields": {"title": {"supported": True, "evidence": "Original"}, "price": {"supported": False}}}}
        result, _ = evaluate("llm", sample, gold, gold, evidence=evidence)
        self.assertEqual(result[-1]["unsupported_rate"], 0.5)
        self.assertEqual(result[-1]["accuracy"], 1)
        with self.assertRaisesRegex(ValueError, "latencia/costo"):
            evaluate("llm", sample, gold, gold, execution={"a": {"elapsed_ms": "-1"}})

    def test_variant_reproducible_and_semantically_preserves_rating(self):
        raw = FIXTURE.read_bytes()
        altered, changes = make_variant(raw)
        self.assertEqual((altered, changes), make_variant(raw))
        self.assertNotEqual(raw, altered)
        self.assertIn("rename_classes", changes)
        self.assertIn("reverse_table_rows", changes)
        a, b = [BeautifulSoup(x.decode("utf-8-sig"), "html.parser") for x in (raw, altered)]
        self.assertEqual(semantic_signature(a), semantic_signature(b))
        self.assertIsNotNone(b.select_one(".m5-variant-star-rating.Four"))
        self.assertEqual(a.select_one("img")["src"], b.select_one("img")["src"])

    def test_selection_order_independent_and_distinct(self):
        population = [f"book-{n:02}" for n in range(50)]
        chosen = select_variant_ids(population)
        self.assertEqual(chosen, select_variant_ids(reversed(population), seed=42))
        self.assertEqual(len(set(chosen)), 10)
        self.assertNotEqual(chosen, select_variant_ids(population, seed=43))
        with self.assertRaises(ValueError):
            select_variant_ids(population, 51)

    def test_prepare_variants_checks_hashes_and_never_overwrites_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            raw = FIXTURE.read_bytes()
            (p/"book.html").write_bytes(raw)
            log = dict(doc_id="a", status="ok", http_status="200", html_path="book.html", bytes=str(len(raw)), sha256=digest(raw))
            first = prepare_variants({"a": {}}, [log], p, "variants", 1, 42)
            self.assertEqual(first, prepare_variants({"a": {}}, [log], p, "variants", 1, 42))
            self.assertEqual((p/"book.html").read_bytes(), raw)
            self.assertEqual(digest((p/first[0]["variant_html_path"]).read_bytes()), first[0]["variant_sha256"])
            variant_log = read_index(p/"variants/variant_crawl_log.csv")
            self.assertEqual(variant_log["a"]["variant_origin"], "local_html_transformation")
            with self.assertRaisesRegex(ValueError, "Integridad"):
                prepare_variants({"a": {}}, [dict(log, sha256="0"*64)], p, "invalid", 1)
            with self.assertRaisesRegex(ValueError, "Ruta fuera"):
                prepare_variants({"a": {}}, [dict(log, html_path="../book.html")], p, "invalid", 1)

    def test_end_to_end_cli_reports_and_paired_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            sample, gold, pred, manifest = fixture_data()
            raw = FIXTURE.read_bytes()
            (p/"book.html").write_bytes(raw)
            log = [dict(doc_id=x, status="ok", http_status="200", html_path="book.html", bytes=str(len(raw)), sha256=digest(raw)) for x in sample]
            def save(name, values, columns):
                path = p/name
                write_csv(path, columns, values)
                return str(path)
            sample_path = save("sample.csv", sample.values(), ("doc_id",))
            gold_path = save("gold.csv", gold.values(), ("doc_id", *FIELDS))
            manifest_path = save("manifest.csv", manifest.values(), ("doc_id", "source_url"))
            classical = save("classical.csv", gold.values(), ("doc_id", *FIELDS))
            llm = save("llm.csv", pred.values(), ("doc_id", *FIELDS))
            modified = save("modified.csv", [row(x) for x in sample], ("doc_id", *FIELDS))
            log_path = save("log.csv", log, tuple(log[0]))
            shared = ["--sample", sample_path, "--gold", gold_path, "--manifest", manifest_path, "--sample-size", "2", "--output", str(p/"out"), "--label", "Datos sintéticos"]
            with contextlib.redirect_stdout(io.StringIO()):
                main(["evaluate", *shared, "--classical", classical, "--llm", llm])
                main(["prepare-robustness", "--sample", sample_path, "--crawl-log", log_path,
                      "--manifest", manifest_path, "--root", str(p), "--output", "variants", "--count", "2", "--sample-size", "2"])
                main(["robustness", *shared, "--pairs", str(p/"variants/robustness_manifest.csv"),
                      "--root", str(p), "--count", "2", "--classical-original", classical, "--classical-modified", modified,
                      "--llm-original", llm, "--llm-modified", llm])
            self.assertTrue((p/"out/extraction_metrics.png").read_bytes().startswith(b"\x89PNG"))
            self.assertTrue((p/"out/robustness_metrics.png").read_bytes().startswith(b"\x89PNG"))
            self.assertEqual(set(read_index(p/"variants/variant_urls.csv")), set(sample))
            with (p/"out/extraction_metrics.csv").open(encoding="utf-8", newline="") as f:
                reports = {r["method"]: r for r in csv.DictReader(f) if r["field"] == "ALL"}
            self.assertEqual(float(reports["classical"]["accuracy"]), 1)
            self.assertEqual(float(reports["llm"]["accuracy"]), 0.65)
            with (p/"out/robustness_metrics.csv").open(encoding="utf-8", newline="") as f:
                delta = {r["method"]: float(r["delta_accuracy"]) for r in csv.DictReader(f) if r["field"] == "ALL"}
            self.assertAlmostEqual(delta["classical"], -0.6)
            self.assertAlmostEqual(delta["llm"], 0)
            self.assertTrue((p/"out/extraction_errors.csv").is_file())
            self.assertTrue((p/"out/robustness_errors.csv").is_file())


if __name__ == "__main__":
    unittest.main()
