# ResearchReach — Five-Pattern Hardening Audit & Implementation Plan

- **Baseline commit:** `5cd0b23` (`main`, `origin/main`)
- **Active working tree:** Clean except preserved untracked `reports/europepmc_brain_tumor.csv`
- **Scope:** All 5 crawler patterns (`ojs`, `publisher`, `custom_archive`, `medical_repository`, `api_index`), shared extraction utilities, FastAPI routes, worker dispatch, Firestore persistence, and 11-column CSV export.
- **Safety constraints:** Zero Firestore writes during testing; zero anti-bot/Cloudflare/Akamai/WAF bypassing; exact 11-column CSV schema preserved; Windows `.venv` / PowerShell compatible; no merge to `main` without explicit approval.

---

## 1. Executive Summary

Direct code inspection and analysis of the 50-site baseline validation (`reports/five_pattern_50_site_validation.md`) confirmed **12 concrete, reproducible defects** across the five patterns and shared infrastructure (0 Critical security/data-loss issues, 6 High reliability/accuracy issues, 5 Medium quality/observability issues, 1 Low cleanup observation). All previously fixed release items (`BMC` `start_url` redirect detection and `PLOS` `NO_ARTICLES_FOUND` fallback in `app/publisher_crawler.py`, plus Crossref `[[None]]` `date-parts` handling in `app/repository_parser.py`) were verified directly in `5cd0b23`.

The highest-value fixes are:
1. Soft-404 detection + Playwright `browser_search` cleanup + bounded `Retry-After` cap in **Pattern 1 (`app/ojs.py`)**.
2. Bounded Europe PMC XML timeout + Crossref front-matter filtering + bounded `Retry-After` cap in **Pattern 2 (`app/publisher_crawler.py`, `app/publisher_public_sources.py`)**.
3. Playwright `domcontentloaded` navigation + exception diagnostics + inline-card author guard in **Pattern 3 (`app/custom_archive_crawler.py`)**, plus `<title>` journal-prefix stripping (`app/html_metadata_extractor.py`) and issue-heading rejection (`app/author_merger.py`).
4. Accurate `email_source` provenance + malformed-PDF structure check in **Pattern 4 (`app/repository_crawler.py`, `app/repository_pdf_handler.py`)**.
5. Zenodo test-record/publication filtering + honest worker `failure_category` surfacing for upstream `HTTP_503`/`ERROR` in **Pattern 5 (`app/api_index_adapters.py`, `app/worker.py`)**.
6. Transient HTTP retry on `FirebaseStore.get_document` (`app/firebase_store.py`) and `export_clean_csv._fetch_all`.

---

## 2. Current Architecture Assessment

| Engine | Crawler Module | API Route | Worker Flag | Shared Dependencies |
|---|---|---|---|---|
| P1 OJS / PKP | `app/ojs.py` | `POST /api/v1/crawl/ojs` | `--engine ojs` | `html_metadata_extractor`, `metadata_extractor`, `author_email_extractor`, `author_merger`, `ocr_extractor`, `firebase_store` |
| P2 Publisher | `app/publisher_crawler.py` | `POST /api/v1/crawl/publisher` | `--engine publisher` | `publisher_metadata`, `publisher_discovery`, `publisher_adapters`, `publisher_public_sources`, `firebase_store` |
| P3 Custom HTML/PHP | `app/custom_archive_crawler.py` | `POST /api/v1/crawl/custom-archive` | `--engine custom_archive` | `custom_archive_adapters`, `custom_archive_discovery`, `publisher_parser`, `pdf_affiliation_extractor`, `ojs.classify_failure`, `firebase_store` |
| P4 Repository / Preprint | `app/repository_crawler.py` | `POST /api/v1/crawl/repository` | `--engine medical_repository` | `repository_adapters`, `repository_metadata`, `repository_parser`, `repository_pdf_handler`, `ojs.classify_failure`, `firebase_store` |
| P5 API-First Index | `app/api_index_crawler.py` | `POST /api/v1/crawl/api-index` | `--engine api_index` | `api_index_adapters`, `api_index_discovery`, `api_index_profiles`, `api_metadata_normalizer`, `api_fulltext_resolver`, `repository_parser`, `export_clean_csv.CSV_COLUMNS` |

**Strengths confirmed:** All five patterns execute independently, share `export_clean_csv.CSV_COLUMNS` (exact 11 columns), isolate persistence behind `persist_to_firestore` / mocked store, and respect Cloudflare/Akamai/WAF/`/bc.php` gates.

**Structural weaknesses noted (not rewritten):**
- `app/main.py` repeats subprocess-launch boilerplate across 5 endpoints (low risk, left alone unless a bug requires editing).
- Several `.backup_*` files exist under `app/` from earlier iterations (informational only; not deleted to avoid destructive cleanup).

---

## 3. Confirmed Defects (Evidence-Backed)

| ID | Sev | Pattern | File & Location | Confirmed Issue & Evidence |
|---|---|---|---|---|
| **H1** | High | P1 OJS | `app/ojs.py:488-572` | `browser_search()` launches Chromium without `try ... finally: await browser.close()`. Any timeout, exception, or cancellation leaks a headless Chromium process. |
| **H2** | High | P1 OJS | `app/ojs.py:267-295, 1988` | Soft-404 pages (HTTP `200` with `<title>404 Not Found</title>`, verified live on `AJMRHS`) are not detected in `fetch_soup()` and are misclassified as `NO_ISSUES_FOUND`. |
| **H3** | High | P1 / P2 / P3 | `app/ojs.py:145-149`, `app/publisher_crawler.py:103-107` | `_retry_after_seconds()` caps sleep at `30.0s` (unlike P5's `12.0s`). Two retries on a `503` can burn `60s+`, causing `65s`/`90s` timeouts (`Panacea`, `LMJ`, `BMC`). |
| **H4** | High | P2 Publisher | `app/publisher_public_sources.py:203-260` | `fetch_europe_pmc_articles()` uses `timeout=30.0` for both search and sequential `fullTextXML` fetches, causing `70.1s` (`Cureus diabetes`) and `90s` timeout (`BMC`). |
| **H5** | High | P3 Custom | `app/custom_archive_crawler.py:353-367` | `_render_js_page()` launches Chromium with `wait_until="networkidle"` (hangs on keep-alive/analytics, causing `NAJP diabetes` `60s` `TimeoutError`/`TargetClosedError`) and silently swallows all exceptions without recording diagnostics. |
| **H6** | High | P5 API-First | `app/api_index_adapters.py:559-563` | `ZenodoIndexAdapter.search()` does not filter `type=publication` or down-rank obvious test/sandbox records, returning `"Contributor Test"` by `"Diabetes Prueba"` for `"diabetes"`. |
| **M1** | Medium | P2 Publisher | `app/publisher_public_sources.py:296-359` | `fetch_crossref_journal_works()` performs zero front-matter/calendar filtering, returning `"Meeting Calendar"` (`Hogrefe`) and `"JPI volume 8 issue 2 Cover and Front matter"` (`Ingenta Connect`). |
| **M2** | Medium | P3 / Shared | `app/html_metadata_extractor.py:677-683` | `HTML_TITLE_TAG` fallback preserves journal-name prefixes and WordPress `»` separators verbatim (e.g., `AJNS – African Journal of Neurological Sciences | » MYASTHENIE ...`). |
| **M3** | Medium | P3 / Shared | `app/author_merger.py:45-47, 169-195` | `_VOL_ISSUE_ONLY_RE` rejects `"Vol. 8, No. 2"` but misses `"<ACRONYM> Number 8, 2026"` (`Journal PsyNtegra`), allowing pure issue headings to pass `is_bad_title()`. |
| **M4** | Medium | P3 Custom | `app/custom_archive_crawler.py:766` | Inline-card extraction path does not run `_clean_author_records()`, unlike Mode A and Mode B HTML article paths. |
| **M5** | Medium | P4 Repository | `app/repository_crawler.py:204` | Profile observation hardcodes `email_source="JATS_XML"` whenever any record has emails, even if emails originated from PDF extraction. |
| **M6** | Medium | P4 Repository | `app/repository_pdf_handler.py:194-205` | When `extract_text_meta=True`, a `%PDF-` file with a corrupt/empty page tree can still report `pdf_signature_valid=True` without flagging `pdf_structure_valid=False`. |
| **M7** | Medium | P5 / Worker | `app/worker.py:216-240` | `api_index` worker job writes `"status": "COMPLETED"` with no `failure_category` even when `extraction_status` is `"HTTP_503"` or `"ERROR"`. |
| **M8** | Medium | Shared | `app/firebase_store.py:157-166`, `export_clean_csv.py:66-72` | Read paths (`get_document`, `_fetch_all`) do not retry transient `429`/`500`/`502`/`503`/`504` responses (unlike `_save_document`). |

---

## 4. Suspected / Intentionally Unresolved Items

- **Anti-bot / WAF-gated websites (intentionally NOT bypassed):** `Cureus` (Cloudflare 403), `Via Medica` (`/bc.php`), `Hogrefe`, `Ingenta Connect`, `Neurology.org`, `Preprints.org` (Akamai on detail/PDF pages), `SSRN` (WAF). Public metadata/XML fallbacks are used strictly as permitted.
- **`AJMRHS` soft-404 under default UA:** Once `SOFT_404_OR_BOT_GATE` detection is added (**H2**), it will be classified accurately without attempting UA spoofing or anti-bot evasion.
- **Zero-keyword specialized archives:** `UWOMJ`, `SRIMEDJ`, `Frontiers` (`journals/medicine`), `Termedia`, `Pensoft` return 0 hits for `"brain tumor"`/`"diabetes"` on first 2 pages — this reflects journal scope/recency, not a crawler bug.
- **`app/main.py` boilerplate consolidation:** Deferred (Low severity; zero runtime defect, avoids unnecessary edits across working endpoints).
- **Backup files (`app/*.backup_*`):** Left untouched to preserve history.

---

## 5. Prioritized Implementation Plan (Isolated Branches)

1. **`fix/ojs-hardening`** (branched from `5cd0b23`):
   - **H1:** Wrap `browser_search()` in `try ... finally: await browser.close()`.
   - **H2:** Detect soft-404 `<title>` / body signatures on HTTP `200` in `fetch_soup()` → raise `JournalAccessBlocked(..., category="SOFT_404_OR_BOT_GATE")` (handled cleanly in `crawl()` without masking as `NO_ISSUES_FOUND`).
   - **H3 (OJS):** Cap `_retry_after_seconds()` at `12.0s`.
   - Add regression tests in `tests/test_ojs_model_robustness.py`.

2. **`fix/publisher-hardening`** (branched from `5cd0b23`):
   - **H3 (Publisher):** Cap `_retry_after_seconds()` at `12.0s`.
   - **H4:** Split Europe PMC search (`15.0s`) and `fullTextXML` (`12.0s`) timeouts so slow XML falls back swiftly to `EUROPE_PMC_METADATA`.
   - **M1:** Filter front-matter/calendar/cover records in `fetch_crossref_journal_works()` (requesting `max_results + 5` rows; safe fallback if all filtered).
   - Add regression tests in `tests/test_stage9_public_sources.py`.

3. **`fix/custom-archive-hardening`** (branched from `5cd0b23`):
   - **H5:** Switch `_render_js_page()` to `wait_until="domcontentloaded"` with bounded post-load wait (`1.5s`) and return/log error details on failure without leaking the browser.
   - **M2:** Strip leading `"<Journal> | » "` / `"» "` prefixes on `HTML_TITLE_TAG` fallback in `app/html_metadata_extractor.py`.
   - **M3:** Extend `_VOL_ISSUE_ONLY_RE` / add `_ISSUE_NUMBER_YEAR_RE` in `app/author_merger.py` to reject pure issue headings like `"IJSP Number 8, 2026"`.
   - **M4:** Apply `_clean_author_records()` on inline-card authors in `app/custom_archive_crawler.py`.
   - Add regression tests in `tests/test_custom_archive_engine.py` and `tests/test_spreadsheet_regressions.py`.

4. **`fix/repository-hardening`** (branched from `5cd0b23`):
   - **M5:** Derive `email_source` from actual record metadata (`field_sources` / `pdf_info`) instead of hardcoding `"JATS_XML"`.
   - **M6:** Record `pdf_structure_valid` (and `page_count`) safely via `fitz.open()` when `extract_text_meta=True`, flagging corrupt/0-page PDFs without crashing.
   - Add regression tests in `tests/test_repository_pdf_handler.py` and `tests/test_repository_engine.py`.

5. **`fix/api-index-hardening`** (branched from `5cd0b23`):
   - **H6:** Prefer publication records in `ZenodoIndexAdapter.search()` (`resource_type.type == "publication"` / filter out obvious sandbox/test titles like `"Contributor Test"` when genuine hits exist).
   - **M7:** Populate `failure_category` and `degraded` on `api_index` worker job updates when `extraction_status` is non-`OK` (keeping `status="COMPLETED"` backward-compatible with existing worker tests).
   - **M8:** Add transient retry loop (`429/500/502/503/504`) to `FirebaseStore.get_document()` and `export_clean_csv._fetch_all()`.
   - Add regression tests in `tests/test_api_index_engine.py` and `tests/test_five_pattern_integration.py`.

---

## 6. Regression Risks & Mitigation

- **Risk:** `M2` (`HTML_TITLE_TAG` prefix strip) or `M3` (`_ISSUE_NUMBER_YEAR_RE`) could alter valid titles containing `|` or `"Number"`.
  - **Mitigation:** Restrict `M2` strictly to `HTML_TITLE_TAG` (never citation/DOM titles) and require `»` or trailing journal-separator pattern; restrict `M3` to short anchored strings ending in a 4-digit year (`^[A-Za-z0-9.:\-\s]{2,20}\b(?:Number|No\.?|Issue)\s+\d{1,4}\s*[,(-]?\s*(?:19|20)\d{2}\)?\.?$`).
- **Risk:** `H6` (Zenodo filtering) could break mocked tests if params are asserted strictly.
  - **Mitigation:** Check `tests/test_api_index_engine.py` first; filter returned hits conservatively when genuine non-test hits exist rather than dropping all results.
- **Risk:** `M7` (`worker.py` status) could break existing worker tests asserting `status == "COMPLETED"`.
  - **Mitigation:** Keep `status == "COMPLETED"` for backward compatibility, adding explicit `failure_category` and `degraded: True` when `extraction_status` is `"HTTP_503"`, `"ERROR"`, or `"PARTIAL"`.

---

## 7. Dependencies & Sequence

1. `fix/ojs-hardening` (independent)
2. `fix/publisher-hardening` (independent)
3. `fix/custom-archive-hardening` (touches shared `author_merger.py` & `html_metadata_extractor.py` → re-run OJS + publisher + custom archive tests!)
4. `fix/repository-hardening` (independent)
5. `fix/api-index-hardening` (touches `worker.py`, `firebase_store.py`, `export_clean_csv.py` → re-run full cross-pattern integration!)
6. Merge all 5 fix branches cleanly into `integration/all-four-engines` (do **NOT** merge into `main` without explicit approval).

---

## 8. Final Acceptance Criteria

- `compileall -q app` passes with 0 errors.
- All 19 existing test suites + all new regression tests pass **100%**.
- Real ASGI HTTP smoke test passes across all 7 routes (`200/400/422`).
- Worker dispatch verified for all 5 engines (mocked persistence).
- `export_clean_csv.CSV_COLUMNS` matches the exact 11 required columns.
- Zero Firestore writes during all tests and live rechecks.
- Previously failing live targets rechecked where practical (`AJMRHS`, `NAJP`, `Cureus`/`BMC`, `Zenodo`).
- `git diff --stat main..integration/all-four-engines` contains only intended hardening fixes, tests, and reports (with `reports/europepmc_brain_tumor.csv` untouched).
- `main` remains untouched at `5cd0b23` pending explicit merge approval.
