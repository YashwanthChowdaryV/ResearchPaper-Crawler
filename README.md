# ResearchReach — Unified 5-Pattern Academic Research Paper Crawler

Automated Windows-compatible academic research paper crawler and metadata extraction system supporting **5 independent crawler patterns** through a shared FastAPI backend, independent Windows worker subprocesses, Firebase Firestore persistence, local PDF storage, and a deterministic 11-column Excel CSV exporter.

---

## 1. Architecture Overview

```text
FastAPI (app/main.py)
 ├── GET  /health
 ├── POST /api/v1/crawl/ojs             ──► worker --engine ojs                (OJSCrawler)
 ├── POST /api/v1/crawl/publisher       ──► worker --engine publisher          (PublisherCrawler)
 ├── POST /api/v1/crawl/custom-archive  ──► worker --engine custom_archive     (CustomArchiveCrawler)
 ├── POST /api/v1/crawl/repository      ──► worker --engine medical_repository (MedicalRepositoryCrawler)
 ├── POST /api/v1/crawl/api-index       ──► worker --engine api_index          (ApiIndexCrawler)
 └── GET  /api/v1/jobs/{job_id}         ──► Firestore crawl_jobs status & diagnostics

Independent Windows Worker (app/worker.py, WindowsProactorEventLoopPolicy)
 ├── engine == "ojs"       ──► OJSCrawler (app/ojs.py)
 │                              ├── html_metadata_extractor.py  (Highwire, DC, bepress, ePrints, PRISM, JSON-LD, OJS 2.x/3.x DOM)
 │                              ├── metadata_extractor.py       (layout-first PDF title, title-anchored multilingual authors)
 │                              ├── ocr_extractor.py            (lazy RapidOCR fallback for scanned PDFs only)
 │                              ├── author_email_extractor.py   (RFC email validation, editorial filtering, evidence matching)
 │                              ├── author_merger.py            (title validation, Unicode keys, dedup, sequential order, confidence)
 │                              ├── crawl_intelligence.py       (cross-source verification, incremental skip, duplicate detection)
 │                              ├── adapter_profiles.py         (locked atomic candidate-only site profiles)
 │                              └── quality_monitor.py          (per-journal/platform diagnostics CSV + candidate fixtures)
 └── engine == "publisher" ──► PublisherCrawler (app/publisher_crawler.py)
                                ├── publisher_adapters.py       (8 platform adapters + generic fallback)
                                ├── publisher_discovery.py      (canonicalization, pagination, PDF/XML, sitemaps, SPA)
                                ├── publisher_metadata.py       (HTML + JATS XML + embedded JSON)
                                ├── publisher_parser.py         (reuses PDF/OCR/email modules)
                                ├── publisher_public_sources.py (OAI-PMH, PLOS API, Europe PMC, Crossref)
                                └── publisher_profiles.py       (locked atomic candidate-only profile store)

Shared Persistence & Export
 ├── Firebase Firestore (app/firebase_store.py): crawl_jobs, journals, articles, pdf_documents, authors, article_authors, evidence
 ├── Local PDF Storage: data/pdfs/{sha256}.pdf
 ├── Per-job worker logs: logs/job_{job_id}.log
 └── Single-CSV Exporter (export_clean_csv.py): exact 11-column UTF-8 BOM Excel CSV
```

---

## 2. Supported Engines & Verified Coverage

### OJS Engine (`engine="ojs"`)
- Supports **OJS 2.x**, **OJS 3.x**, catalog routes, plural `/issue/archives`, alphanumeric issue slugs (`/issue/view/29_1`), `/issue/current` fallback, multilingual pagination, PDF.js unwrapping, and Latin/Arabic/Thai/Cyrillic scripts.
- Validated across **81 OJS journal URLs** (`77` completed, `341+` valid titles).

### Multi-Publisher Engine (`engine="publisher"`)
Verified across the **17** initial target publisher websites (no Cloudflare, CAPTCHA, `/bc.php`, or WAF bypassing):

| Support Status | Count | Platforms / Strategy |
|---|---:|---|
| **`FULL_EXTRACTION`** | **8 / 17** | Pensoft/ARPHA (`JATS_XML`), Frontiers (`JATS_XML`), Scholastica (Angular SPA + `JATS_XML`), Termedia (`HTML_CITATION` + PDF email recovery), SciPub (`JSON_LD`/`HTML_CITATION` + PDF email recovery), IJMR (`JSON_LD`/`HTML_CITATION`), SciLTP (Nuxt 3 SPA + `HTML_CITATION`), PLOS (official `PLOS_API_JATS_XML` fallback) |
| **`PARTIAL_EXTRACTION`** | **1 / 17** | Via Medica (`OJS_2X` open `OAI_PMH_DC` feed; direct article HTML/PDF gated by `/bc.php`) |
| **`METADATA_ONLY`** | **8 / 17** | Cureus & BMC/Springer Nature (`EUROPE_PMC_METADATA`); Hogrefe, JNS, Ingenta Connect, Scholarly Publishing Collective, AAN Neurology, Medwin (`CROSSREF_METADATA`) |

See [reports/publisher_platform_analysis.md](reports/publisher_platform_analysis.md), [reports/publisher_coverage_report.csv](reports/publisher_coverage_report.csv), [reports/publisher_stage9_coverage_report.csv](reports/publisher_stage9_coverage_report.csv), and [reports/architecture_stage12.md](reports/architecture_stage12.md) for full details.

---

## 3. Windows Setup & Installation

Requirements: **Windows 11**, **PowerShell 5.1+**, **Python 3.11+**.

```powershell
# 1. Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Install Playwright Chromium (for JS-rendered SPAs such as Scholastica & SciLTP)
python -m playwright install chromium

# 4. Copy environment template and fill in your credentials
Copy-Item .env.example .env
```

---

## 4. Environment Configuration (`.env`)

Configure secrets exclusively in `.env` (never committed):

| Variable | Purpose |
|---|---|
| `FIREBASE_PROJECT_ID` | Firebase project ID |
| `FIREBASE_STORAGE_BUCKET` | Firebase bucket identifier |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to local service-account JSON file |
| `FIREBASE_DATABASE_URL` | Optional Firebase database URL |
| `GROBID_URL` | Optional GROBID endpoint (not required) |
| `REQUEST_TIMEOUT_SECONDS` | HTTP timeout (default `30`) |
| `REQUEST_DELAY_SECONDS` | Polite per-request delay (default `1.0`) |
| `MAX_PAGES_PER_CRAWL` | Default max pages per crawl (default `100`) |
| `MAX_PDFS_PER_CRAWL` | Default max PDFs per crawl (default `500`) |
| `USER_AGENT` | HTTP User-Agent string |
| `LOCAL_DATA_DIR` | Local PDF storage directory (default `./data`) |

---

## 5. Running the API & Worker

Start FastAPI:
```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

### API Endpoints
- `GET /health` — Health check (`firebase_configured`, `grobid_configured`).
- `POST /api/v1/crawl/ojs` — Launches an independent OJS worker subprocess (`200 QUEUED` + `worker_pid`). Supports optional `force_reprocess` and `skip_existing` (both default `false`).
- `POST /api/v1/crawl/publisher` — Launches an independent publisher worker subprocess (`200 QUEUED` + `worker_pid`). Supports `download_pdfs`, `persist_to_firestore`, and `enable_public_api_fallback` (all default `true`).
- `POST /api/v1/crawl/custom-archive` — Launches a Custom HTML/PHP Archive worker (`--engine custom_archive`).
- `POST /api/v1/crawl/repository` — Launches a Medical Repository / Preprint Server worker (`--engine medical_repository`, default `persist_to_firestore=false`).
- `POST /api/v1/crawl/api-index` — Launches an API-First Medical Literature Index worker (`--engine api_index`, 19 verified unauthenticated APIs across 12 reusable adapters). Request body: `{"url": "https://europepmc.org/", "keyword": "brain tumor", "max_results": 5, "persist_to_firestore": false}`. Returns `422` for invalid URL/empty keyword and `400` for excluded/unsupported domains.
- `GET /api/v1/jobs/{job_id}` — Polls job status, counts, `support_status`, `source_strategy`, `adapter_used`, and `failure_category`.

### Direct Worker CLI
```powershell
# OJS crawl (default --engine ojs)
.\.venv\Scripts\python.exe -m app.worker --job-id test-ojs --journal-url "https://revistes.ub.edu/index.php/joned/issue/archive" --keyword "research" --max-pages 2 --max-pdfs 1

# Publisher dry-run crawl (no Firestore writes)
.\.venv\Scripts\python.exe -m app.worker --engine publisher --job-id test-pub --journal-url "https://www.frontiersin.org/journals/medicine" --keyword "" --max-pages 2 --max-pdfs 1 --dry-run --no-download-pdfs

# Pattern 5 API-first worker dry-run crawl (no Firestore writes)
.\.venv\Scripts\python.exe -m app.worker --engine api_index --job-id test-api --journal-url "https://europepmc.org/" --keyword "brain tumor" --max-pages 1 --max-pdfs 3 --dry-run

# Pattern 5 standalone CLI (exact 11-column CSV export)
.\.venv\Scripts\python.exe -m app.api_index_crawler --url "https://europepmc.org/" --keyword "brain tumor" --max-results 5 --csv reports\europepmc_brain_tumor.csv
```

---

## 6. CSV Export

Generate the deterministic, Excel-compatible UTF-8 BOM single CSV (read-only against Firestore):
```powershell
.\.venv\Scripts\python.exe export_clean_csv.py
```

Output path: `exports/cleaned_titles_authors_emails.csv`

Exact 11-column schema:
`article_url, title, title_source, author_order, author_name, author_source, author_email, email_match_confidence, article_emails, unassigned_emails, keyword`

---

## 7. Testing

Run all **9 test suites (76 tests)** and syntax verification:
```powershell
.\.venv\Scripts\python.exe -m py_compile app\main.py app\schemas.py app\worker.py app\ojs.py app\firebase_store.py app\html_metadata_extractor.py app\metadata_extractor.py app\author_email_extractor.py app\author_merger.py app\adapter_profiles.py app\crawl_intelligence.py app\quality_monitor.py app\publisher_profiles.py app\publisher_metadata.py app\publisher_discovery.py app\publisher_adapters.py app\publisher_parser.py app\publisher_crawler.py app\publisher_public_sources.py export_clean_csv.py

.\.venv\Scripts\python.exe tests\test_stage12_publisher_worker.py
.\.venv\Scripts\python.exe tests\test_advanced_intelligence.py
.\.venv\Scripts\python.exe tests\test_ojs_model_robustness.py
.\.venv\Scripts\python.exe tests\test_spreadsheet_regressions.py
.\.venv\Scripts\python.exe tests\eval_metadata_extractor.py
.\.venv\Scripts\python.exe tests\eval_email_extractor.py
.\.venv\Scripts\python.exe tests\test_publisher_engine.py
.\.venv\Scripts\python.exe tests\test_stage9_public_sources.py
.\.venv\Scripts\python.exe tests\test_stage10_integration.py
```

---

## 8. Known Limitations

- **Access restrictions (not bypassed):** Sites protected by Cloudflare Turnstile/challenges, CAPTCHA, CloudFront 403, Varnish 503, or `/bc.php` browser verification are classified cleanly and routed only to permitted official public APIs/OAI-PMH feeds (`PLOS`, `Via Medica`, `Europe PMC`, `Crossref`).
- **Transient Europe PMC XML timeouts:** `fullTextXML` requests occasionally time out; the fetcher falls back gracefully to Europe PMC core metadata (`METADATA_ONLY`).
- **Incremental crawling:** `skip_existing` defaults to `false` on `CrawlRequest` until explicitly enabled by callers.
- **Unvalidated profiles:** Learned site profiles in `data/adapter_profiles.json` and `data/publisher_profiles.json` start as `candidate` and never influence production extraction rules until explicitly promoted to `validated`.
- **Live Firestore write test:** Mocked worker persistence and live dry-run crawls (`persist_to_firestore=False`) are verified; run a small live Firestore write smoke test before large-scale production batches.
