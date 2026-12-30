# Diccionario de datos propuesto

- urls.csv: doc_id (SHA-256 de URL normalizada), source_url, catalogue_url,
  discovered_at (UTC ISO 8601).
- crawl_log.csv: doc_id, source_url, final_url, status, http_status, fetched_at,
  elapsed_ms, bytes, html_path (relativo a la raíz), sha256, error.
- books_classical.csv y books_llm.csv: doc_id, book_id (UPC como texto), title,
  category, description, price (decimal), currency (GBP), rating (1–5),
  available_stock y number_of_reviews (enteros >=0), image_url, source_url, scraped_at.
  CSV UTF-8; vacío significa nulo, 0 es valor conocido.
- sample_50.csv: doc_id; gold_extraction.csv: doc_id y los diez campos de evaluación.
- llm_evidence.jsonl y books_enriched.jsonl: doc_id y validación/evidencia según M4.
- corpus_A.csv/B.csv/C.csv y corpus_A50.csv/B50.csv/C50.csv: doc_id,text.
- queries.csv: query_id,query (inglés),intent. qrels_50.csv: query_id,doc_id,relevance (0–2).
- rankings.csv: query_id,doc_id,rank,score,corpus,model.
- M5: extraction_metrics.csv, extraction_errors.csv, robustness_metrics.csv;
  diagnósticos por doc_id, campo, valor esperado/obtenido, categoría y evidencia.
- execution CSV opcional por extractor: doc_id, elapsed_ms, status, cost_api
  (vacío si desconocido/no aplica); tiempo incluye preparación, validación y reintentos.
