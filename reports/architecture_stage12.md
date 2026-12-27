# Unified OJS & Multi-Publisher Architecture (Stage 12)

**Branch:** `integration/ojs-and-publisher`

```text
FastAPI (app/main.py)
 ├── GET  /health
 ├── POST /api/v1/crawl/ojs        ──► subprocess: python -m app.worker --job-id ... (default --engine ojs)
 ├── POST /api/v1/crawl/publisher  ──► subprocess: python -m app.worker --engine publisher --job-id ...
 └── GET  /api/v1/jobs/{job_id}    ──► Firestore crawl_jobs status & diagnostics
                                         (includes support_status, source_strategy, adapter_used)

Independent Windows Worker (app/worker.py, WindowsProactorEventLoopPolicy)
 ├── engine == "ojs"       ──► OJSCrawler (app/ojs.py)
 │                              ├── html_metadata_extractor.py
 │                              ├── metadata_extractor.py + ocr_extractor.py
 │                              ├── author_email_extractor.py + author_merger.py
 │                              ├── crawl_intelligence.py + adapter_profiles.py
 │                              └── quality_monitor.py
 └── engine == "publisher" ──► PublisherCrawler (app/publisher_crawler.py)
                                ├── publisher_adapters.py (8 platform adapters + generic fallback)
                                ├── publisher_discovery.py (canonicalization, PDF/XML, sitemaps, SPA)
                                ├── publisher_metadata.py (HTML + JATS XML + embedded JSON)
                                ├── publisher_parser.py (reuses PDF/OCR/email modules)
                                ├── publisher_public_sources.py (OAI-PMH, PLOS API, Europe PMC, Crossref)
                                └── publisher_profiles.py (locked atomic candidate store)

Shared Persistence & Export
 ├── Firebase Firestore (app/firebase_store.py) — crawl_jobs, journals, articles, pdf_documents, authors, article_authors, evidence
 ├── Local PDF storage (data/pdfs/{sha256}.pdf)
 ├── Per-job worker logs (logs/job_{job_id}.log)
 └── 11-column Excel CSV exporter (export_clean_csv.py) — unchanged schema
```

## Key Guarantees
- **Non-blocking API:** Both OJS and publisher crawls return immediately (`200 QUEUED` + `worker_pid`) and execute inside independent Windows subprocesses (`CREATE_NO_WINDOW`).
- **Isolation & Concurrency:** Each job gets its own UUID `job_id`, isolated `logs/job_{job_id}.log`, and dedicated subprocess; `adapter_profiles.json` and `publisher_profiles.json` use exclusive `msvcrt.locking` + atomic `os.replace`.
- **Failure Handling:** Subprocess launch failures mark jobs `FAILED` with `failure_category="SUBPROCESS_LAUNCH_ERROR"` (HTTP 500); worker exceptions mark `FAILED` with `TIMEOUT` or `WORKER_EXCEPTION`.
- **Zero Bypass Policy:** Cloudflare, CAPTCHA, `/bc.php`, and WAF blocks are cleanly classified and routed only to permitted official public APIs/OAI-PMH feeds when `enable_public_api_fallback=True`.
