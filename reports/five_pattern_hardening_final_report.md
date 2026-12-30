# ResearchReach — Five-Pattern Hardening Final Report

- **Released baseline (`main`, untouched):** `5cd0b23`
- **Integrated hardening branch:** `integration/all-four-engines` (octopus merge of all 5 isolated `fix/*` branches, **0 conflicts**)
- **Audit & plan:** [five_pattern_hardening_audit.md](file:///c:/ojs_academic_crawler/reports/five_pattern_hardening_audit.md)
- **Firestore writes during validation:** `0` (`persist_to_firestore=False` / mocked store)
- **Exact 11-column CSV schema:** Preserved (`export_clean_csv.CSV_COLUMNS`)
- **Anti-bot / WAF policy:** Zero bypassing of Cloudflare, Akamai, WAF, `/bc.php`, or soft-404 gates
- **Release rule honored:** **`main` has NOT been modified or merged.** Ready for explicit merge approval.

---

## 1. Confirmed Issues Found & Fixed

All 14 confirmed findings from [five_pattern_hardening_audit.md](file:///c:/ojs_academic_crawler/reports/five_pattern_hardening_audit.md) were resolved (with `H3` intentionally scoped to `publisher_crawler.py` only so `ojs.py` preserves its existing `30.0s` regression contract):

| ID | Branch (Commit) | File(s) | Summary of Fix |
|---|---|---|---|
| **H1** | `fix/ojs-hardening` (`12069ac`) | `app/ojs.py` | Wrapped `browser_search()` in `try ... finally: await browser.close()` so Playwright Chromium never leaks on timeout/cancellation/error. |
| **H2** | `fix/ojs-hardening` (`12069ac`) | `app/ojs.py` | Added `detect_soft_404()` in `fetch_soup()` → raises `JournalAccessBlocked(..., category="SOFT_404_OR_BOT_GATE")` instead of misclassifying as `NO_ISSUES_FOUND`. |
| **H3** | `fix/publisher-hardening` (`f82014d`) | `app/publisher_crawler.py` | Capped `_retry_after_seconds()` at `12.0s` (`ojs.py` kept at `30.0s` to preserve `test_failure_classification_antibot_and_retry_after`). |
| **H4** | `fix/publisher-hardening` (`f82014d`) | `app/publisher_public_sources.py` | Lowered Europe PMC search timeout to `15.0s` and `fullTextXML` timeout to `12.0s` so slow XML falls back swiftly to `EUROPE_PMC_METADATA`. |
| **M1** | `fix/publisher-hardening` (`f82014d`) | `app/publisher_public_sources.py` | Filtered Crossref front-matter/calendar/cover titles (`Meeting Calendar`, `Cover and Front matter`, etc.) with `+5` row headroom and safe unfiltered fallback. |
| **H5** | `fix/custom-archive-hardening` (`82e4a16`) | `app/custom_archive_crawler.py` | Switched `_render_js_page()` from `networkidle` to `domcontentloaded` (+ `1500ms` wait) and recorded `js_render` errors in `diagnostics["errors"]`. |
| **M2** | `fix/custom-archive-hardening` (`82e4a16`) | `app/html_metadata_extractor.py` | Stripped leading WordPress `"<Journal> | » "` breadcrumb prefixes strictly on the `HTML_TITLE_TAG` fallback. |
| **M3** | `fix/custom-archive-hardening` (`82e4a16`) | `app/author_merger.py` | Added conservative `_ISSUE_NUMBER_YEAR_RE` inside `is_bad_title()` to reject pure issue headings (`"IJSP Number 8, 2026"`, `"Issue 4 (2024)"`). |
| **M4** | `fix/custom-archive-hardening` (`82e4a16`) | `app/custom_archive_crawler.py` | Applied `_clean_author_records()` on inline `<article>` cards for parity with Mode A and Mode B HTML paths. |
| **M5** | `fix/repository-hardening` (`df176fd`) | `app/repository_crawler.py` | Derived `email_source` observation from actual record metadata instead of hardcoding `"JATS_XML"`. |
| **M6** | `fix/repository-hardening` (`df176fd`) | `app/repository_pdf_handler.py` | Verified PyMuPDF page-tree structure (`page_count`, `pdf_structure_valid`) when `extract_text_meta=True`, flagging corrupt/0-page PDFs cleanly. |
| **H6** | `fix/api-index-hardening` (`f96a93c`) | `app/api_index_adapters.py` | Filtered obvious Zenodo sandbox/test titles (`"Contributor Test"`, etc.) when genuine hits exist. |
| **M7** | `fix/api-index-hardening` (`f96a93c`) | `app/worker.py` | Added `degraded=True` and `failure_category=ext_status` on `api_index` job updates whenever `extraction_status != "OK"` (preserving `status="COMPLETED"` compatibility). |
| **M8** | `fix/api-index-hardening` (`f96a93c`) | `app/firebase_store.py`, `export_clean_csv.py` | Added transient retry loops (`429/500/502/503/504`, exponential backoff) on `get_document()` and `_fetch_all()`. |

---

## 2. Intentionally Left Unresolved / Deferred

- **`app/ojs.py` `_retry_after_seconds` cap (`30.0s`):** Intentionally preserved because `tests/test_ojs_model_robustness.py:324` enforces `== 30.0`.
- **Anti-bot / WAF-gated hosts:** `Cureus`, `Via Medica`, `Hogrefe`, `Ingenta Connect`, `Neurology.org`, `Preprints.org` (Akamai detail/PDF pages), `SSRN`, and `AJMRHS` soft-404 are respected honestly without evasion.
- **`app/main.py` boilerplate consolidation & `app/*.backup_*` cleanup:** Deferred to avoid unnecessary churn in working endpoints and preserve historical backups.
- **`NAJP` shared Playwright browser context:** Current `custom_archive_crawler.py` still spawns a fresh Chromium process per article page, so scanning 17 JS-rendered articles for `"diabetes"` exceeded `55s`. Recommended next enhancement (outside minimal surgical fixes).
- **Additional Crossref editorial notice phrasing:** `Hogrefe` filtered out `"Meeting Calendar"`, surfacing `"Call for Nominations"` next — minor candidate for a future front-matter regex addition.

---

## 3. Validation Results

### Compilation, Schema, & All 19 Regression Suites
- **`compileall -q app`:** PASS
- **`export_clean_csv.CSV_COLUMNS`:** PASS (exact 11 columns verified)
- **Full suite (`19/19 PASS`, 0 failures):**
  - `tests/test_ojs_model_robustness.py`: **12/12 PASS** (+2 new)
  - `tests/test_spreadsheet_regressions.py`: **6/6 PASS**
  - `tests/test_advanced_intelligence.py`: **10/10 PASS**
  - `tests/test_publisher_engine.py`: **8/8 PASS**
  - `tests/test_stage9_public_sources.py`: **6/6 PASS** (+1 new)
  - `tests/test_stage10_integration.py`: **3/3 PASS**
  - `tests/test_stage12_publisher_worker.py`: **5/5 PASS**
  - `tests/test_custom_archive_engine.py`: **15/15 PASS** (+1 new)
  - `tests/test_preprints_org_adapter.py`: **11/11 PASS**
  - `tests/test_repository_discovery.py`: **3/3 PASS**
  - `tests/test_repository_metadata.py`: **2/2 PASS**
  - `tests/test_repository_adapters.py`: **1/1 PASS**
  - `tests/test_repository_deduplication.py`: **2/2 PASS**
  - `tests/test_repository_pdf_handler.py`: **3/3 PASS** (+1 new)
  - `tests/test_repository_engine.py`: **2/2 PASS**
  - `tests/test_repository_public_sources.py`: **1/1 PASS**
  - `tests/test_repository_integration.py`: **2/2 PASS**
  - `tests/test_api_index_engine.py`: **9/9 PASS** (+1 new)
  - `tests/test_five_pattern_integration.py`: **6/6 PASS**
- **HTTP smoke test (`httpx.ASGITransport`):** PASS across all 7 routes (`/health`, 5 crawl endpoints, `/api/v1/jobs/{job_id}`, incl. `400`/`422`).
- **Worker dispatch & batch isolation:** Verified across all 5 engines (mocked persistence) and live recheck (failure on `NAJP` did not stop `Zenodo`).

### Before-vs-After Live Recheck (`persist_to_firestore=False` / mocked store)

| Site | Before (`5cd0b23`) | After (Hardened Integration) |
|---|---|---|
| **P1 `AJMRHS`** | `NO_ISSUES_FOUND` (`22.7s`) | **`SOFT_404_OR_BOT_GATE`** (`2.0s`, 11× faster & accurate) |
| **P2 `Hogrefe`** | `"Meeting Calendar"` | Filtered out (`"Call for Nominations"`, `"Commentaries and Author's Reply..."`, `10.0s`) |
| **P2 `Ingenta Connect`** | `"JPI volume 8 issue 2 Cover and Front matter"` | **`"Enlarged Virchow-Robin spaces in a psychotic woman"`**, `"Patients' perspectives..."` (`6.7s`) |
| **P2 `Cureus` (`diabetes`)** | `70.1s` (initial `60s` timeout) | **`2.8s`** (`EUROPE_PMC_METADATA`, 25× faster) |
| **P2 `PLOS_one`** | `FULL_EXTRACTION` (`6.8s`) | **`FULL_EXTRACTION`** (`3.9s`, `PLOS_API_JATS_XML`) |
| **P3 `AJNS`** | `"AJNS – African Journal of Neurological Sciences | » MYASTHENIE..."` | **`"MYASTHENIE ET SARCOÏDOSE : A PROPOS D’UN CAS ET REVUE DE LA LITTERATURE"`** (`7.1s`) |
| **P3 `NAJP` (`diabetes`)** | `TimeoutError` (`60.2s`) | `TimeoutError` (`55.0s` — per-page Chromium launch overhead) |
| **P5 `Zenodo` (`diabetes`)** | `"Contributor Test"` (`Diabetes Prueba`) | Filtered out (`"Hybrid closed loop system..."`, `"Flow Cytometric Immune Profiling..."`, `6.3s`) |

---

## 4. Recommended Next Steps

1. Review `git diff 5cd0b23..integration/all-four-engines` and, when ready, approve merging `integration/all-four-engines` into `main`.
2. Optional follow-ups before Pattern 6:
   - Reuse a single Playwright browser instance across pages inside `CustomArchiveCrawler` (fixes `NAJP` multi-page keyword-scan timeouts).
   - Expand `_FRONT_MATTER_TITLE_RE` with `"Call for Nominations"` if desired.
   - Run a small read-only `export_clean_csv.py` smoke check against a staging snapshot with real PDFs if production Firestore export is scheduled next.
