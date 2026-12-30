# Pattern 6 Upgrade — International Platforms Final Report

- **Upgrade branch:** `feature/javascript-international-platforms` (branched from `feature/javascript-rendered-crawler` commit `b97fd97`)
- **`main` untouched:** Yes (`dbd15ff`; awaiting explicit approval before merging)
- **No Pattern 7 created:** Upgraded existing Pattern 6 cleanly and additively.
- **CSV schema:** Exact 11 columns (`export_clean_csv.CSV_COLUMNS`) preserved.
- **Firestore writes during validation:** `0` (`persist_to_firestore=False` across all runs).

---

## 1. Files Modified (No New Pattern, No Core Rewrite)

- [app/js_profiles.py](file:///c:/ojs_academic_crawler/app/js_profiles.py) — added `public_fallback_source` + `issn_map` + `resolve_profile_issn()` and 7 reusable international platform family profiles (`lww_wolters_kluwer`, `aha_journals`, `asco_pubs`, `jns_publishing`, `jbjs_wk`, `sage_journals`, `wiley_onlinelibrary`) covering all 25 journals.
- [app/js_site_detector.py](file:///c:/ojs_academic_crawler/app/js_site_detector.py) — added CloudFront `403` (`The request could not be satisfied`) and React/hydration/Web Component markers (`__INITIAL_STATE__`, `data-hydrated`, `customElements.define`).
- [app/js_api_discovery.py](file:///c:/ojs_academic_crawler/app/js_api_discovery.py) — added GraphQL Relay (`edges[].node` / `nodes[]`) unwrapping + `fetch_public_journal_api_fallback()` reusing `app.publisher_public_sources` **and** falling back to official **NCBI EFetch `db=pmc` JATS XML** when Europe PMC `fullTextXML` returns HTTP `500`/timeout.
- [app/js_metadata_extractor.py](file:///c:/ojs_academic_crawler/app/js_metadata_extractor.py) — guarded against truncated PDF title fragments (e.g., `JHEOR`'s `"and Outcomes Research"`) overriding complete HTML `citation_title` tags.
- [app/js_crawler.py](file:///c:/ojs_academic_crawler/app/js_crawler.py) — integrated `enable_public_api_fallback=True` for `BLOCKED_OR_RESTRICTED` / `WK_MARKETING_SHELL` profiles while preserving `direct_access_status="BLOCKED_OR_RESTRICTED"` honestly; kept `POST /api/v1/crawl/javascript` and `--engine javascript` 100% backward-compatible.
- [tests/test_javascript_engine.py](file:///c:/ojs_academic_crawler/tests/test_javascript_engine.py) — added `test_21_international_profiles_graphql_and_restricted_fallback` covering all 7 families, ISSN mapping, CloudFront detection, GraphQL parsing, truncated PDF title guard, and restricted fallback.

---

## 2. Verification & Regression Results

- **`python -m compileall -q app`:** PASS
- **11-column CSV schema (`export_clean_csv.CSV_COLUMNS`):** PASS
- **All 20/20 test suites:** PASS (19 existing + `tests/test_javascript_engine.py` **10/10 PASS**)
- **FastAPI ASGI smoke test (all 8 routes):** PASS (`200/400/422`, `0` Firestore writes)
- **Live validation across all 25 international journals:**
  - Direct frontend: `23` Cloudflare `403`, `1` CloudFront `403` (`JNS`), `1` empty-body WK marketing shell (`JBJS`). Zero anti-bot/WAF gates bypassed.
  - Official public API fallback (Batch 1 + Batch 2, 35 runs): **34/35 `FULL_EXTRACTION`**, **1/35 `METADATA_ONLY`** (`1.5s–2.9s` typical), **0 errors**, **0 timeouts**.
  - NCBI EFetch `db=pmc` JATS XML email verification (7/7 groups): **68 matched author emails** in `3.2s–4.6s` per journal.

---

## 3. Reports Created

- [javascript_international_platform_analysis.md](file:///c:/ojs_academic_crawler/reports/javascript_international_platform_analysis.md)
- [javascript_international_platform_validation.md](file:///c:/ojs_academic_crawler/reports/javascript_international_platform_validation.md)
- [javascript_international_upgrade_final_report.md](file:///c:/ojs_academic_crawler/reports/javascript_international_upgrade_final_report.md)

---

## 4. Remaining Limitations

1. **Direct frontend restrictions:** All 25 international sites remain blocked/restricted for direct browser crawling (`Cloudflare`/`CloudFront`/WK SSO shell); Pattern 6 transparently uses official public Europe PMC OA + NCBI EFetch `db=pmc` + Crossref APIs instead.
2. **Shared `<corresp>` attribution in `publisher_metadata.parse_jats_xml`:** Observed on *Anesthesiology* (`Michael Eichinger` ↔ `michael.eichlseder@medunigraz.at`, `26/22` emails). Worth tightening inside shared `parse_jats_xml()` in a dedicated Pattern 2 fix so it doesn't silently affect existing tests.
3. **Scholastica search scoping (from initial Pattern 6):** `/api/v1/articles?search=` searches across Scholastica-hosted journals unless scoped by `journal_id`.

---

## 5. Git Status

- Branch: `feature/javascript-international-platforms` (pushed to `origin`)
- Base preserved: `feature/javascript-rendered-crawler` (`b97fd97`)
- `main`: untouched at `dbd15ff`
- Untracked preserved: `reports/europepmc_brain_tumor.csv` and `data/js_pdfs/`
- Ready for explicit approval to integrate Pattern 6 into `main`.
