# Final Optimization Report — 100+ Medical Research Website Validation

- **Branch:** `improvement/bulk-validation-pattern-optimization` (`main` untouched at `dd430e9`)
- **Primary CSV schema:** Exact 11 columns (`export_clean_csv.CSV_COLUMNS`) preserved (`True` across master + all 6 pattern CSVs)
- **Firestore writes:** **`0`** (`NullFirestoreStore` + `persist_to_firestore=False`)
- **Anti-bot / WAF bypasses:** **`0`** (all restrictions preserved honestly)

## 1. What Was Wrong & What Was Fixed

1. **Unbounded PDF downloads (>20 cap on 9 sites):** `publisher_crawler.py`, `custom_archive_crawler.py`, and `js_crawler.py` checked `len(results) >= max_pdfs` (keyword matches) instead of `pdf_downloaded >= max_pdfs`. Fixed with hard `pdf_downloaded < max_pdf_limit` checks + `seen_pdf_urls` deduplication across every loop.
2. **Custom Archive wasted downloads & title-only Mode A filter (`471` downloads → `7` processed):** Added pre-download metadata keyword filtering (HTML articles + inline cards) and expanded Mode A/fallback keyword checks across first 3 pages of extracted PDF text. Result: **`SITE_032` sped up 18.3× (`277s → 15s`, `dl 88 → 3`)**; **`SITE_002` sped up 2.1× (`219s → 106s`, `dl 58 → 2`)**; **`SITE_044` sped up 1.9× (`95s → 50s`, `dl 22 → 1`)**; **`SITE_034` capped cleanly (`dl 41 → 20`, `259s → 80s`)**.
3. **Corrupted OAI-PMH `<dc:creator>` author names (`SITE_068`, all 60 suspicious rows):** Fixed `parse_oai_dc_xml()` in `app/publisher_public_sources.py` to split `;` affiliations out of `name` into `affiliations`. Verified live: clean names (`"Frączek-Szczepkowska, Anna"`, etc.).
4. **Zero-email Crossref fallback on Pattern 2:** Upgraded `app/publisher_crawler.py::_try_public_api_fallback()` to try official ISSN-scoped Europe PMC OA + NCBI EFetch `db=pmc` JATS XML ahead of Crossref. Verified live on `SITE_026` (`econtent.hogrefe.com/loi/epo`): **`METADATA_ONLY → FULL_EXTRACTION`, `0 → 3` real verified author emails** in `9.77s`.
5. **Scholastica 20/20 cross-journal duplicate pollution (`SITE_036` vs `SITE_042`):** Scoped `/api/v1/articles?search=` strictly to `start_host` in `app/js_crawler.py`. Verified live: `SITE_036` (`najp.us`) returned **4 genuine `najp.us` articles** (0 cross-journal leakage); `SITE_042` (`nzjp.scholasticahq.com`) filtered all 20 foreign records cleanly.
6. **Non-academic brand pseudo-author (`SITE_047` `therapyroute.com`):** Added domain-stem brand author guard in `app/js_crawler.py`. Verified live: `FULL_EXTRACTION → PARTIAL_EXTRACTION`, `4 → 0` pseudo-authors, `1 → 0` hotline email.
7. **Honest extraction provenance & status scoring (`app/bulk_validation/extraction_validator.py` & `site_test_runner.py`):** Distinguished `DIRECT_PDF`, `DIRECT_HTML`, `SCHOLASTICA_PUBLIC_API`, `EMBEDDED_JS_JSON`, `OAI_PMH_DC`, `CROSSREF_FALLBACK`, `EUROPE_PMC_JATS_XML`, `NCBI_EFETCH_FALLBACK`, `OFFICIAL_PUBLISHER_API`. Marked timed-out partial saves as `PARTIAL_EXTRACTION` (verified live on `SITE_004`), and recorded explicit `CHECKED_<N>_PDFS_NO_KEYWORD_MATCH` / `PDF_DOWNLOADED_PROCESSING_FAILED` reasons.

## 2. Files Modified / Created

### Modified Core Modules
- [app/publisher_crawler.py](file:///c:/ojs_academic_crawler/app/publisher_crawler.py) — hard download cap, dedup, HTML pre-filter, per-record `pdf_downloaded`, `pdfs_checked_no_keyword_match`, ISSN-scoped Europe PMC/NCBI EFetch fallback before Crossref.
- [app/publisher_public_sources.py](file:///c:/ojs_academic_crawler/app/publisher_public_sources.py) — OAI-PMH `<dc:creator>` `;` affiliation splitting.
- [app/custom_archive_crawler.py](file:///c:/ojs_academic_crawler/app/custom_archive_crawler.py) — hard download cap & dedup across all 4 loops, pre-download metadata filter, Mode A/fallback PDF body keyword check, per-record `pdf_downloaded`, `pdfs_checked_no_keyword_match`.
- [app/js_crawler.py](file:///c:/ojs_academic_crawler/app/js_crawler.py) — Scholastica host scoping, hard PDF download cap, brand pseudo-author guard, explicit `extraction_mode`.
- [app/bulk_validation/extraction_validator.py](file:///c:/ojs_academic_crawler/app/bulk_validation/extraction_validator.py) — honest method provenance & status classification rules.
- [app/bulk_validation/site_test_runner.py](file:///c:/ojs_academic_crawler/app/bulk_validation/site_test_runner.py) — per-record `pdf_downloaded`, `pdfs_checked_no_keyword_match` / `invalid_or_failed_pdfs` failure reasons, timeout partial-save classification.

### New Tests & Reports
- [tests/test_pattern_optimization_fixes.py](file:///c:/ojs_academic_crawler/tests/test_pattern_optimization_fixes.py) (`6/6 PASS`)
- [tests/test_bulk_validation.py](file:///c:/ojs_academic_crawler/tests/test_bulk_validation.py) (`8/8 PASS`)
- All 11 deliverables in `reports/pattern_optimization/`:
  1. `initial_diagnosis.md`
  2. `pattern_1_ojs_analysis.md`
  3. `pattern_2_publisher_analysis.md`
  4. `pattern_3_custom_archive_analysis.md`
  5. `pattern_4_repository_analysis.md`
  6. `pattern_5_api_index_analysis.md`
  7. `pattern_6_javascript_analysis.md`
  8. `root_cause_analysis.md`
  9. `before_after_comparison.csv`
  10. `test_results.md`
  11. `final_optimization_report.md`

## 3. Pattern Status Summary

| Pattern | Status After Optimization |
|---|---|
| Pattern 1 (`ojs`) | Strongest production pattern (63.2% full, 335 emails, 0 cap violations). Improved partial-timeout classification & no-match diagnostics. |
| Pattern 2 (`publisher`) | **Major upgrade:** PDF cap enforced (`58 → 2`), 60 corrupted `<dc:creator>` rows fixed, `SITE_026` upgraded to `FULL_EXTRACTION` (`0 → 3` emails via `NCBI_EFETCH_FALLBACK`). |
| Pattern 3 (`custom_archive`) | **Major upgrade:** PDF cap enforced across all 4 loops (`88 → 3`, `41 → 20`, `22 → 1`), up to **18.3× faster**, Mode A PDF-body keyword matching enabled. |
| Pattern 4 (`medical_repository`) | Verified (`0` Excel sites; live `medrxiv.org` smoke `5` papers / `21` authors in `2.98s`). Honest `OFFICIAL_PUBLISHER_API` vs `DIRECT_PDF` provenance. |
| Pattern 5 (`api_index`) | Verified (`0` Excel sites; live `europepmc.org` smoke `FULL_EXTRACTION`, `5` papers / `16` authors / `3` emails in `8.75s`). |
| Pattern 6 (`javascript`) | **Major upgrade:** Eliminated 20/20 cross-journal Scholastica pollution, removed directory pseudo-author false positive, explicit provenance labels, hard PDF cap added. |

## 4. Remaining Limitations & Next Recommended Steps

1. **Non-mental-health journals in Excel list** (food science, agriculture, poultry, pharmacy, microbiology) genuinely have few or zero `"mental health"` matches — keyword mismatch, not extraction failure.
2. **Two OJS missing titles** (`SITE_028` `/view/2`, `SITE_080` `/view/11231`) and **one `custom_archive` `UNKNOWN_ERROR`** (`SITE_048` `cliospsyche.org`) remain candidates for targeted inspection.
3. **Corporate/journal author names in upstream API metadata:** Observed once on `LIVE_P5_EUROPEPMC` (`"The Lancet Planetary Health"` on `10.1016/j.lanplh.2026.101589`), passed through honestly from Europe PMC.
4. **Slow sites (`SITE_069`, `SITE_042` browser fallback):** Timed out under the 180s targeted-test cap; require either longer budget or site-level link/discovery tuning.
5. **Re-run full 99-site campaign:** Only after explicit approval, now ready to run cleanly with strict ≤20 PDF caps and much faster execution (estimated ~3–5× reduction in total runtime).
