"""M5: evaluación offline de extractores y robustez con un gold humano congelado."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import statistics
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

FIELDS = ("book_id", "title", "category", "description", "price", "currency",
          "rating", "available_stock", "number_of_reviews", "image_url")
METHODS = ("classical", "llm")
ERROR_FIELDS = ("method", "variant", "doc_id", "field", "expected", "obtained",
                "classification", "evidence_status", "evidence", "reason")
METRIC_FIELDS = ("method", "variant", "field", "documents", "evaluated", "correct",
                 "gold_present", "correct_present", "omissions", "wrong", "invented",
                 "accuracy", "accuracy_present", "completeness_present", "predicted_nonnull",
                 "evidence_verified", "unsupported", "evidence_unknown", "unsupported_rate",
                 "unsupported_rate_verified", "execution_errors", "missing_rows",
                 "latency_count", "latency_mean_ms", "latency_median_ms", "cost_count", "cost_mean_api")
VARIANT_FIELDS = ("doc_id", "original_html_path", "variant_html_path", "original_sha256",
                  "variant_sha256", "transformations", "seed")


def read_csv(path, required):
    """Leer sin convertir UPC o doc_id a números; detectar esquemas defectuosos."""
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        names = reader.fieldnames or []
        missing = set(required) - set(names)
        if missing or len(names) != len(set(names)):
            raise ValueError(f"{path}: columnas faltantes o repetidas: {sorted(missing)}")
        rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"{path}: fila CSV con cantidad incorrecta de columnas")
    return rows


def index_rows(rows, name):
    items = {}
    for row in rows:
        doc_id = row.get("doc_id", "")
        if not isinstance(doc_id, str) or not doc_id.strip() or doc_id != doc_id.strip() or doc_id in items:
            raise ValueError(f"{name}: doc_id vacío, mal formado o duplicado: {doc_id!r}")
        items[doc_id] = row
    return items


def read_index(path, fields=()):
    return index_rows(read_csv(path, ("doc_id", *fields)), str(path))


def write_csv(path, fields, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def ratio(n, d):
    return n / d if d else None


def normalize(field, value, source_url=None):
    """Devuelve (valor normalizado, formato válido); nunca equipara inválido con nulo."""
    if value is None:
        return None, True
    text = " ".join(str(value).split())
    if not text:
        return None, True
    if field == "price":
        value = text.removeprefix("£").strip()
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
            return text, False
        try:
            parsed = Decimal(value)
            return parsed, parsed.is_finite() and parsed >= 0
        except InvalidOperation:
            return text, False
    if field in ("rating", "available_stock", "number_of_reviews"):
        if not re.fullmatch(r"[0-9]+", text):
            return text, False
        value = int(text)
        return value, (1 <= value <= 5) if field == "rating" else value >= 0
    if field == "currency":
        return text.upper(), text.upper() == "GBP"
    if field == "category":
        return text.casefold(), True
    if field == "image_url":
        try:
            parts = urlsplit(urljoin(source_url or "", text))
            if (parts.scheme not in ("http", "https") or not parts.hostname
                    or parts.username or parts.password or any(c.isspace() for c in text)):
                return text, False
            host = parts.hostname.lower()
            if ":" in host:
                host = f"[{host}]"
            if parts.port is not None and (parts.scheme, parts.port) not in (("https", 443), ("http", 80)):
                host += f":{parts.port}"
            return urlunsplit((parts.scheme.lower(), host, parts.path or "/", parts.query, "")), True
        except ValueError:
            return text, False
    # UPC, título y descripción conservan mayúsculas, ceros y contenido literal.
    return text, True


def prepare_gold(sample, gold, manifest=None, size=50):
    if size < 1 or len(sample) != size or set(sample) != set(gold):
        raise ValueError(f"Se requieren exactamente {size} doc_id de muestra y el mismo conjunto en gold")
    if manifest is not None and not set(sample) <= set(manifest):
        raise ValueError("La muestra contiene doc_id que no aparecen en el manifiesto")
    for doc_id in sample:
        source = (manifest or {}).get(doc_id, {}).get("source_url")
        for field in FIELDS:
            if field not in gold[doc_id] or not normalize(field, gold[doc_id][field], source)[1]:
                raise ValueError(f"Gold inválido: {doc_id}, {field}; corregir manualmente antes de evaluar")


def read_evidence(path):
    """Formato adaptador: JSONL doc_id + fields {campo: {supported: bool|null, evidence: texto}}.

    supported exige comprobación de correspondencia; un fragmento por sí solo
    no autoriza inferir True. Sin dictamen se reporta desconocido.
    """
    if path is None:
        return {}
    rows = []
    with Path(path).open(encoding="utf-8-sig") as f:
        for line in f:
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict) or not isinstance(row.get("fields"), dict):
                    raise ValueError("Evidencia inválida: se requiere doc_id y objeto fields")
                for key, detail in row["fields"].items():
                    if key not in FIELDS or not isinstance(detail, dict):
                        raise ValueError(f"Evidencia inválida para {key}")
                    supported = detail.get("supported")
                    if supported is not None and type(supported) is not bool:
                        raise ValueError("supported debe ser booleano o nulo")
                    if detail.get("evidence") is not None and not isinstance(detail["evidence"], str):
                        raise ValueError("evidence debe ser texto o nulo")
                    if supported is True and not str(detail.get("evidence") or "").strip():
                        raise ValueError("supported=true requiere evidencia textual")
                rows.append(row)
    return index_rows(rows, str(path))


def evidence_for(evidence, doc_id, field, predicted):
    if predicted is None:
        return "not_applicable", ""
    item = evidence.get(doc_id, {}).get("fields", {}).get(field, {})
    flag = item.get("supported")
    return ("supported" if flag is True else "unsupported" if flag is False else "unknown",
            item.get("evidence") or "")


def classify(expected, predicted, valid):
    if expected is None:
        return "correct_null" if predicted is None else "invented"
    if predicted is None:
        return "omission"
    return "correct_present" if valid and expected == predicted else "wrong"


def finite_nonnegative(text):
    if text is None or not str(text).strip():
        return None
    try:
        value = Decimal(str(text).strip())
        if value.is_finite() and value >= 0:
            result = float(value)
            if result != float("inf"):
                return result
    except (InvalidOperation, OverflowError, ValueError):
        pass
    raise ValueError(f"Valor de latencia/costo inválido: {text!r}")


def summarize(method, variant, field, counts, documents, extras=None):
    n, present, nonnull = counts["evaluated"], counts["gold_present"], counts["predicted_nonnull"]
    known, unsupported = counts["supported"] + counts["unsupported"], counts["unsupported"]
    correct = counts["correct_present"] + counts["correct_null"]
    result = dict(method=method, variant=variant, field=field, documents=documents,
                  evaluated=n, correct=correct, gold_present=present, correct_present=counts["correct_present"],
                  omissions=counts["omission"], wrong=counts["wrong"], invented=counts["invented"],
                  accuracy=ratio(correct, n), accuracy_present=ratio(counts["correct_present"], present),
                  completeness_present=ratio(present-counts["omission"], present), predicted_nonnull=nonnull,
                  evidence_verified=known, unsupported=unsupported, evidence_unknown=counts["unknown"],
                  unsupported_rate=ratio(unsupported, nonnull) if known == nonnull else None,
                  unsupported_rate_verified=ratio(unsupported, known))
    if extras:
        result.update(extras)
    return result


def evaluate(method, sample, gold, predictions, *, manifest=None, evidence=None, execution=None,
             variant="original"):
    """Evaluar exactamente los doc_id fijos; incluye omisiones incluso si falta una fila."""
    evidence, execution = evidence or {}, execution or {}
    totals = {field: Counter() for field in FIELDS}
    errors, latencies, costs = [], [], []
    missing = execution_failures = 0
    ok_status = {"", "ok", "success", "partial", "valid", "completed"}
    failed_status = {"error", "failed", "failure", "timeout", "invalid", "validation_failed", "invalid_json"}
    for doc_id in sorted(sample):
        missing_row = doc_id not in predictions
        prediction = predictions.get(doc_id, {})
        info = execution.get(doc_id, {})
        status = str(info.get("status") or "").strip().lower()
        failure = missing_row or status in failed_status
        if missing_row:
            missing += 1
        if failure:
            execution_failures += 1
        if failure or status not in ok_status:
            errors.append(dict(method=method, variant=variant, doc_id=doc_id, field="*",
                               expected="", obtained=status, classification="execution_error" if failure else "unknown_status",
                               evidence_status="not_applicable", evidence="",
                               reason="Fila de extracción ausente" if missing_row else "Estado de ejecución registrado"))
        for name, bucket in (("elapsed_ms", latencies), ("cost_api", costs)):
            value = finite_nonnegative(info.get(name))
            if value is not None:
                bucket.append(value)
        source = (manifest or {}).get(doc_id, {}).get("source_url")
        for field in FIELDS:
            original, predicted_raw = gold[doc_id].get(field), prediction.get(field)
            expected, gold_valid = normalize(field, original, source)
            predicted, valid = normalize(field, predicted_raw, source)
            if not gold_valid:
                raise ValueError(f"Gold inválido: {doc_id}, {field}")
            classification = classify(expected, predicted, valid)
            support, snippet = evidence_for(evidence, doc_id, field, predicted)
            counter = totals[field]
            counter["evaluated"] += 1
            counter["gold_present"] += expected is not None
            counter["predicted_nonnull"] += predicted is not None
            counter[classification] += 1
            counter[support] += 1
            if classification not in ("correct_present", "correct_null") or support == "unsupported":
                errors.append(dict(method=method, variant=variant, doc_id=doc_id, field=field,
                                   expected=original, obtained=predicted_raw, classification=classification,
                                   evidence_status=support, evidence=snippet,
                                   reason="Formato inválido" if not valid else "Sin respaldo verificado" if support == "unsupported" else "Diferencia respecto al gold"))
    combined = Counter()
    metrics = []
    for field in FIELDS:
        combined.update(totals[field])
        metrics.append(summarize(method, variant, field, totals[field], len(sample)))
    stats = dict(execution_errors=execution_failures, missing_rows=missing, latency_count=len(latencies),
                 latency_mean_ms=statistics.mean(latencies) if latencies else None,
                 latency_median_ms=statistics.median(latencies) if latencies else None,
                 cost_count=len(costs), cost_mean_api=statistics.mean(costs) if costs else None)
    metrics.append(summarize(method, variant, "ALL", combined, len(sample), stats))
    return metrics, errors


def write_plot(output, metrics, label):
    # Importación diferida: los cálculos y pruebas de unidad no necesitan GUI.
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = [r for r in metrics if r["field"] == "ALL"]
    names = [r["method"] + " / " + r["variant"] for r in rows]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), constrained_layout=True)
    positions = list(range(len(rows)))
    for ax, key, title in ((axes[0], "accuracy", "Exactitud global"), (axes[1], "latency_median_ms", "Latencia mediana (ms)")):
        for pos, row in zip(positions, rows):
            value = row.get(key)
            if value is None:
                ax.text(pos, 0.02, "Sin datos", ha="center", va="bottom", rotation=90, transform=ax.get_xaxis_transform())
            else:
                ax.bar(pos, value, color="#2563a6" if row["method"] == "classical" else "#0e8a72")
        ax.set_xticks(positions, names, rotation=20, ha="right")
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylim(0, 1)
    fig.suptitle(label)
    fig.savefig(output, dpi=150)
    plt.close(fig)


def evaluate_files(args):
    sample = read_index(args.sample)
    gold = read_index(args.gold, FIELDS)
    manifest = read_index(args.manifest, ("source_url",)) if args.manifest else None
    prepare_gold(sample, gold, manifest, args.sample_size)
    metrics, errors = [], []
    for method in METHODS:
        predictions = read_index(getattr(args, method), FIELDS)
        evidence = read_evidence(getattr(args, method + "_evidence"))
        execution_path = getattr(args, method + "_execution")
        execution = read_index(execution_path, ("elapsed_ms", "status", "cost_api")) if execution_path else {}
        m, e = evaluate(method, sample, gold, predictions, manifest=manifest, evidence=evidence, execution=execution)
        metrics.extend(m)
        errors.extend(e)
    output = Path(args.output)
    write_csv(output / "extraction_metrics.csv", METRIC_FIELDS, metrics)
    write_csv(output / "extraction_errors.csv", ERROR_FIELDS, errors)
    write_plot(output / "extraction_metrics.png", metrics, args.label)
    return [r for r in metrics if r["field"] == "ALL"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_relative(root, relative):
    root = Path(root).resolve()
    path = Path(relative)
    if path.is_absolute() or not (root / path).resolve().is_relative_to(root):
        raise ValueError(f"Ruta fuera del proyecto: {relative}")
    return (root / path).resolve()


def select_variant_ids(sample, count=10, seed=42):
    ordered = sorted(sample)
    if len(set(ordered)) != len(ordered) or not 1 <= count <= len(ordered):
        raise ValueError("Número de variantes fuera del tamaño de la muestra")
    return sorted(random.Random(seed).sample(ordered, count))


def semantic_signature(soup):
    """Comprobaciones conservadoras: textos, celdas emparejadas, URLs y tokens de rating."""
    texts = Counter(" ".join(str(s).split()) for s in soup.stripped_strings if str(s).strip())
    table = Counter(tuple(" ".join(c.get_text().split()) for c in row.find_all(["th", "td"], recursive=False))
                    for row in soup.find_all("tr"))
    urls = Counter((node.name, attr, node[attr]) for node in soup.find_all(True) for attr in ("src", "href") if node.has_attr(attr))
    ratings = Counter(c for node in soup.find_all(class_=True) for c in node.get("class", [])
                      if c in ("One", "Two", "Three", "Four", "Five"))
    return texts, table, urls, ratings


def make_variant(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html.decode("utf-8-sig"), "html.parser")
    before = semantic_signature(soup)
    changes = []
    for node in soup.find_all(class_=True):
        classes = node.get("class", [])
        replaced = ["m5-variant-" + c if c in {"product_main", "price_color", "star-rating", "availability", "carousel", "breadcrumb"} else c for c in classes]
        if replaced != classes:
            node["class"] = replaced
            if "rename_classes" not in changes:
                changes.append("rename_classes")
    for name in ("product_description", "product_gallery"):
        node = soup.find(id=name)
        if node:
            node["id"] = "m5-variant-" + name
            if name == "product_description":
                sibling = node.find_next_sibling()
                if sibling and sibling.name == "p":
                    sibling.wrap(soup.new_tag("div", attrs={"class": "m5-variant-wrapper"}))
                    changes.append("wrap_description")
            changes.append("rename_id:" + name)
    for parent in soup.find_all(["table", "tbody"]):
        rows = parent.find_all("tr", recursive=False)
        if len(rows) > 1:
            for row in reversed(rows):
                parent.append(row.extract())
            if "reverse_table_rows" not in changes:
                changes.append("reverse_table_rows")
    modified = str(soup).encode("utf-8")
    if semantic_signature(BeautifulSoup(modified.decode("utf-8"), "html.parser")) != before:
        raise ValueError("Variante cambia textos, datos tabulares, URLs o rating: revisar manualmente")
    if not changes:
        raise ValueError("No se encontró ninguna transformación de estructura aplicable")
    return modified, changes


def prepare_variants(sample, crawl_log, root, output, count=10, seed=42, manifest=None):
    """Copiar variantes locales, nunca escribir sobre los HTML originales."""
    root = Path(root).resolve()
    output = safe_relative(root, output)
    ids = select_variant_ids(sample, count, seed)
    if manifest is not None and not set(ids) <= set(manifest):
        raise ValueError("El manifiesto de M1 no contiene todos los doc_id seleccionados")
    successful = {}
    for entry in crawl_log:
        status = entry.get("status", "").lower().strip()
        http = entry.get("http_status", "").strip()
        if status in {"ok", "success", "downloaded", "valid", "cached", "reused", "skipped"} and (http == "200" or (http == "" and status in {"cached", "reused", "skipped"} and entry.get("sha256"))) and entry.get("html_path"):
            successful[entry["doc_id"]] = entry
    prepared = []
    for doc_id in ids:
        if doc_id not in successful:
            raise ValueError(f"Falta una adquisición válida para {doc_id}")
        entry = successful[doc_id]
        if manifest is not None and entry.get("source_url") and entry["source_url"] != manifest[doc_id]["source_url"]:
            raise ValueError(f"source_url de M2 no coincide con M1 para {doc_id}")
        original = safe_relative(root, entry["html_path"])
        raw = original.read_bytes()
        sha = digest(raw)
        if not entry.get("sha256") or sha != entry["sha256"].lower() or str(len(raw)) != str(entry.get("bytes")):
            raise ValueError(f"Integridad no comprobada para {doc_id}")
        modified, transformations = make_variant(raw)
        # Nombre seguro incluso si doc_id no es un hash (p. ej., fixture de prueba).
        target = output / "html" / (digest(doc_id.encode("utf-8")) + ".html")
        if target.resolve() == original or (target.exists() and target.read_bytes() != modified):
            raise ValueError(f"No se sobrescribirá {target}")
        prepared.append((entry, original, target, raw, modified, transformations))
    rows, logs = [], []
    for entry, original, target, raw, modified, transformations in prepared:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(modified)
        path = target.relative_to(root).as_posix()
        rows.append(dict(doc_id=entry["doc_id"], original_html_path=original.relative_to(root).as_posix(),
                         variant_html_path=path, original_sha256=digest(raw), variant_sha256=digest(modified),
                         transformations=";".join(transformations), seed=seed))
        logs.append(dict(entry, html_path=path, bytes=str(len(modified)), sha256=digest(modified), variant_origin="local_html_transformation"))
    write_csv(output / "robustness_manifest.csv", VARIANT_FIELDS, rows)
    write_csv(output / "variant_crawl_log.csv", tuple(logs[0]), logs)
    write_csv(output / "robustness_sample.csv", ("doc_id",), ({"doc_id": x} for x in ids))
    if manifest is not None:
        write_csv(output / "variant_urls.csv", tuple(manifest[ids[0]]), (manifest[x] for x in ids))
    return rows


def robustness_files(args):
    sample = read_index(args.sample)
    gold = read_index(args.gold, FIELDS)
    manifest = read_index(args.manifest, ("source_url",)) if args.manifest else None
    prepare_gold(sample, gold, manifest, args.sample_size)
    pairs = read_index(args.pairs, VARIANT_FIELDS[1:])
    if len(pairs) != args.count or not set(pairs) <= set(sample):
        raise ValueError("El manifiesto de robustez no coincide con el subconjunto fijo")
    seeds = {int(row["seed"]) for row in pairs.values()}
    if len(seeds) != 1 or set(pairs) != set(select_variant_ids(sample, args.count, seeds.pop())):
        raise ValueError("El subconjunto no coincide con la selección reproducible")
    for row in pairs.values():
        original = safe_relative(args.root, row["original_html_path"])
        variant = safe_relative(args.root, row["variant_html_path"])
        if original == variant or digest(original.read_bytes()) != row["original_sha256"] or digest(variant.read_bytes()) != row["variant_sha256"]:
            raise ValueError(f"Cambió el HTML de robustez para {row['doc_id']}")
    metrics, errors, deltas = [], [], []
    for method in METHODS:
        variants = {}
        for variant in ("original", "modified"):
            prefix = method + "_" + variant
            predictions = read_index(getattr(args, prefix), FIELDS)
            evidence = read_evidence(getattr(args, prefix + "_evidence"))
            execution_path = getattr(args, prefix + "_execution")
            execution = read_index(execution_path, ("elapsed_ms", "status", "cost_api")) if execution_path else {}
            m, e = evaluate(method, pairs, gold, predictions, manifest=manifest, evidence=evidence, execution=execution, variant=variant)
            variants[variant] = {r["field"]: r for r in m}
            metrics.extend(m)
            errors.extend(e)
        for field in (*FIELDS, "ALL"):
            a, b = variants["original"][field], variants["modified"][field]
            deltas.append(dict(method=method, field=field, documents=len(pairs), evaluated=a["evaluated"],
                               accuracy_original=a["accuracy"], accuracy_modified=b["accuracy"],
                               delta_accuracy=b["accuracy"] - a["accuracy"]))
    output = Path(args.output)
    write_csv(output / "robustness_metrics.csv", tuple(deltas[0]), deltas)
    write_csv(output / "robustness_detail.csv", METRIC_FIELDS, metrics)
    write_csv(output / "robustness_errors.csv", ERROR_FIELDS, errors)
    write_plot(output / "robustness_metrics.png", metrics, args.label)
    return [x for x in deltas if x["field"] == "ALL"]


def shared_inputs(parser):
    parser.add_argument("--sample", default="data/gold_standard/sample_50.csv")
    parser.add_argument("--gold", default="data/gold_standard/gold_extraction.csv")
    parser.add_argument("--manifest", default=None, help="urls.csv del M1 (para resolver URLs relativas)")
    parser.add_argument("--sample-size", type=int, default=50, help="50 fichas reales; otros tamaños solo para pruebas")


def method_input(parser, dest, default=None):
    option = dest.replace("_", "-")
    parser.add_argument("--" + option, required=default is None, default=default)
    parser.add_argument("--" + option + "-evidence")
    parser.add_argument("--" + option + "-execution")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    evaluation = commands.add_parser("evaluate", help="comparar ambos extractores con el mismo gold")
    shared_inputs(evaluation)
    method_input(evaluation, "classical", "data/processed/books_classical.csv")
    method_input(evaluation, "llm", "data/processed/books_llm.csv")
    evaluation.add_argument("--output", default="data/processed/m5")
    evaluation.add_argument("--label", default="Evaluación de extracción M5")
    variants = commands.add_parser("prepare-robustness", help="crear copias estructurales de 10 HTML")
    variants.add_argument("--sample", default="data/gold_standard/sample_50.csv")
    variants.add_argument("--sample-size", type=int, default=50, help="50 fichas reales; otros tamaños solo para pruebas")
    variants.add_argument("--crawl-log", default="data/processed/crawl_log.csv")
    variants.add_argument("--manifest", help="urls.csv de M1 para generar el manifiesto de los 10 doc_id")
    variants.add_argument("--root", default=".")
    variants.add_argument("--output", default="data/robustness")
    variants.add_argument("--count", type=int, default=10)
    variants.add_argument("--seed", type=int, default=42)
    robust = commands.add_parser("robustness", help="comparar resultados congelados antes/después")
    shared_inputs(robust)
    robust.add_argument("--pairs", default="data/robustness/robustness_manifest.csv")
    robust.add_argument("--count", type=int, default=10)
    robust.add_argument("--root", default=".")
    for method in METHODS:
        for variant in ("original", "modified"):
            method_input(robust, method + "_" + variant)
    robust.add_argument("--output", default="data/processed/m5")
    robust.add_argument("--label", default="Robustez M5")
    args = parser.parse_args(argv)
    try:
        if args.command == "evaluate":
            result = evaluate_files(args)
        elif args.command == "robustness":
            result = robustness_files(args)
        else:
            sample = read_index(args.sample)
            if len(sample) != args.sample_size:
                raise ValueError(f"Se requieren {args.sample_size} fichas en la muestra fija")
            manifest = read_index(args.manifest, ("source_url",)) if args.manifest else None
            result = prepare_variants(sample, read_csv(args.crawl_log, ("doc_id", "status", "http_status", "html_path", "sha256", "bytes")), args.root, args.output, args.count, args.seed, manifest)
    except (ValueError, OSError, TypeError) as exc:
        parser.exit(1, f"M5: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
