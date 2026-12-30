# Pattern 6 — JavaScript-Rendered Medical Research Crawler Final Report

- **Feature branch:** `feature/javascript-rendered-crawler` (branched from released `main` commit `dbd15ff`)
- **`main` untouched:** Yes (`dbd15ff`; awaiting explicit approval before integration/merge)
- **Firestore writes during validation:** `0` (`persist_to_firestore=False` everywhere)
- **Exact 11-column CSV schema:** Preserved (`export_clean_csv.CSV_COLUMNS`)

---

## 1. Architecture Summary

Pattern 6 adds a clean, modular, reusable JavaScript-rendered crawler reusing existing ResearchReach PDF, HTML metadata, email matching, deduplication, Firebase, and CSV infrastructure:

| Module | Responsibility |
|---|---|
| `app/js_profiles.py` | Reusable site profiles (`scholastica_angular`, `sciltp_nuxt3`, `openalex_vue`, `osf_ember`, `europepmc_spa`, `frontiers_nuxt`, `reseapro_nextjs`, `nature_medicine`, `jci_journal`, `generic_js`). |
| `app/js_site_detector.py` | Raw-HTTP vs rendered-DOM classification (`JS_REQUIRED`, `JS_ENHANCED`, `PUBLIC_API_AVAILABLE`, `STATIC_HTML`, `BLOCKED_OR_RESTRICTED`, `UNSUPPORTED_OR_UNAVAILABLE`) + anti-bot/Cloudflare/WAF/`Client Challenge` detection. |
| `app/js_browser_engine.py` | Single reused headless Chromium context per crawl, `domcontentloaded` + targeted selector waits, `try/finally` cleanup, `TargetClosedError` auto-recovery, and XHR/Fetch JSON capture. |
| `app/js_api_discovery.py` | Filters out nav/analytics JSON endpoints (`show_journal_website`, `header`, `footer`, etc.) and extracts structured article records when authors/DOI are present. |
| `app/js_article_discovery.py` | Canonical DOM article & issue/archive link discovery. |
| `app/js_pagination_handler.py` | Loop-safe pagination (`PaginationState`), "Next" anchor discovery, bounded infinite scrolling, and "Load more" clicking. |
| `app/js_metadata_extractor.py` | Reuses `extract_publisher_html_metadata`, `build_author_email_records`, `is_editorial_email`, `deduplicate_author_records`, and `select_best_title`. |
| `app/js_pdf_handler.py` | Dynamic DOM PDF discovery + `RepositoryPdfHandler` reuse (SHA-256 dedup, `%PDF-` magic check, PyMuPDF structure check). |
| `app/js_crawler.py` | Orchestrator with public-API fast-path, strict status reporting, per-article failure isolation, optional Firestore persistence, 11-column CSV export, and standalone CLI. |

**Application integration (additive, zero breaking changes):**
- `app/schemas.py`: added `JavaScriptCrawlRequest`
- `app/main.py`: added `POST /api/v1/crawl/javascript`
- `app/worker.py`: added `--engine javascript`
- `tests/test_stage12_publisher_worker.py`: updated `--engine` choices assertion to include `javascript`
- `tests/test_javascript_engine.py`: added 9 tests covering all 20 required scenarios

---

## 2. Test & Regression Results

- **`python -m compileall -q app`:** PASS
- **11-column CSV schema (`export_clean_csv.CSV_COLUMNS`):** PASS
- **HTTP smoke test (`httpx.ASGITransport`, all 8 routes):** PASS (`/health`, 6 crawl endpoints incl. `/api/v1/crawl/javascript`, `/api/v1/jobs/{job_id}`, incl. `400`/`422`)
- **All 20/20 test suites:** PASS (19 existing + new `test_javascript_engine.py` 9/9 passing 20 scenarios; `test_stage12_publisher_worker.py` updated for `javascript` choice and re-verified 5/5 PASS)

---

## 3. Live Validation Summary

Full details:
- [javascript_pattern_site_analysis.md](file:///c:/ojs_academic_crawler/reports/javascript_pattern_site_analysis.md)
- [javascript_pattern_validation.md](file:///c:/ojs_academic_crawler/reports/javascript_pattern_validation.md)

- **Original 25 candidate websites:** `22` `BLOCKED_OR_RESTRICTED` (Cloudflare 403 / AWS WAF 202 / bot JS challenge — respected without bypassing), `2` `STATIC_HTML` (`Nature Medicine`, `Dove Medical Press`), `1` `JS_ENHANCED` (`JCI`), `0` `JS_REQUIRED`.
- **11 verified Scholastica Angular SPA medical journals (`JS_REQUIRED`):** **9/11 `FULL_EXTRACTION`** with **17 verified PDFs** and **15/16 matched author emails** + **2/11 `/articles` `METADATA_ONLY`** (`Academic Med & Surg`, `ADTT Dental`).
- **Additional diverse references:** `ReseaPro` (Next.js `JS_ENHANCED` `FULL_EXTRACTION`, 2 PDFs, 2/2 emails), `Nature Medicine` (`STATIC_HTML` `FULL_EXTRACTION`), `JCI` (`STATIC_HTML` `FULL_EXTRACTION`, 2 PDFs), `Frontiers Medicine` (`JS_ENHANCED` `METADATA_ONLY`).
- **Keyword search (`brain tumor` & `diabetes`):** Verified live via Scholastica's public JSON API `/api/v1/articles?search=` in `0.5s–2.1s`.

---

## 4. Remaining Limitations & Follow-Ups

1. **Scholastica search scoping:** `/api/v1/articles?search=` searches across all Scholastica-hosted journals; scoping by `journal_id` (from `show_journal_website`) is a clean follow-up.
2. **JHEOR PDF title fragment:** Spot-check noted `"and Outcomes Research"` on one JHEOR article — prefer `citation_title` over short PDF layout fragments inside `extract_js_article_metadata`.
3. **JCI glued PDF email suffix:** Observed `"uchida.s.3450@m.isct.ac.jp.into"` in shared `author_email_extractor.py` PDF text scan (outside Pattern 6 scope).
4. **Anti-bot gates:** 22/25 initial candidates and `eLife` article pages (`Client Challenge`) remain legitimately inaccessible without bypassing protections; continue using Pattern 5 public APIs (`Europe PMC`, `PubMed`, `Crossref`, `OpenAlex`) for those publishers.

---

## 5. Git Status

- Branch: `feature/javascript-rendered-crawler` (pushed to `origin`)
- `main`: untouched at `dbd15ff`
- `reports/europepmc_brain_tumor.csv`: preserved untracked
- Next step: awaiting explicit approval to integrate `feature/javascript-rendered-crawler` and merge into `main`.
