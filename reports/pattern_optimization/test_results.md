# Regression & Targeted Validation Test Results

- **Branch:** `improvement/bulk-validation-pattern-optimization` (created from `dd430e9`)
- **Firestore writes:** `0` (`NullFirestoreStore` + `persist_to_firestore=False` across all tests and live checks)
- **Primary CSV schema:** Exact 11 columns (`export_clean_csv.CSV_COLUMNS`) verified unchanged.

## 1. Local Automated Verification

- **`python -m compileall -q app`:** **PASS**
- **New regression tests (`tests/test_pattern_optimization_fixes.py`):** **6/6 PASS**
  - `test_01_oai_dc_strips_affiliation_from_author_name` — PASS
  - `test_02_publisher_crawler_enforces_pdf_download_cap_and_prefilter` — PASS
  - `test_03_custom_archive_enforces_hard_pdf_cap_and_deduplicates` — PASS
  - `test_04_custom_archive_mode_a_matches_keyword_in_pdf_body` — PASS
  - `test_05_scholastica_api_filters_out_cross_journal_articles` — PASS
  - `test_06_honest_extraction_method_and_status_rules` — PASS
- **Bulk validation tests (`tests/test_bulk_validation.py`):** **8/8 PASS**
- **All 20 existing regression suites:** **20/20 PASS** *(Note: first pass caught `tests/test_stage10_integration.py:95` asserting `OAI_PMH_DC` `support_status == "PARTIAL_EXTRACTION"`; restored that 1-line contract in `app/publisher_crawler.py` while keeping `METADATA_ONLY` honesty inside `extraction_validator.py`, and re-verified `tests/test_stage10_integration.py` **3/3 PASS**.)*
  - `test_ojs_model_robustness.py` (12/12)
  - `test_spreadsheet_regressions.py` (6/6)
  - `test_advanced_intelligence.py` (10/10)
  - `test_publisher_engine.py` (8/8)
  - `test_stage9_public_sources.py` (6/6)
  - `test_stage10_integration.py` (3/3)
  - `test_stage12_publisher_worker.py` (5/5)
  - `test_custom_archive_engine.py` (15/15)
  - `test_preprints_org_adapter.py` (11/11)
  - `test_repository_discovery.py` (3/3), `test_repository_metadata.py` (2/2), `test_repository_adapters.py` (1/1), `test_repository_deduplication.py` (2/2), `test_repository_pdf_handler.py` (3/3), `test_repository_engine.py` (2/2), `test_repository_public_sources.py` (1/1), `test_repository_integration.py` (2/2)
  - `test_api_index_engine.py` (9/9)
  - `test_five_pattern_integration.py` (6/6)
  - `test_javascript_engine.py` (10/10 / 20 scenarios)

## 2. Targeted Live Validation (`keyword="mental health"`, `max_pdfs=20` / `5` for P4–P5)

Full table in [before_after_comparison.csv](file:///c:/ojs_academic_crawler/reports/pattern_optimization/before_after_comparison.csv):

- **Hard PDF download cap (`≤ 20`):** **13/13 PASS** (0 sites exceeded cap).
- **Wasted download & speed reductions:**
  - `SITE_002` (`termedia.pl`): `dl 58 → 2` (**-96.6%**), `219.19s → 106.06s` (**2.1× faster**), same `1` paper / `6` authors / `1` email.
  - `SITE_032` (`aucpp.ro`): `dl 88 → 3` (**-96.6%**), `277.03s → 15.11s` (**18.3× faster**), same `3` papers / `3` authors / `2` emails.
  - `SITE_034` (`southsudanmedicaljournal.com`): `dl 41 → 20` (**-51.2%**), `258.69s → 80.48s` (**3.2× faster**), `1` paper / `1` author / `1` email.
  - `SITE_044` (`insights.eaipp.org`): `dl 22 → 1` (**-95.5%**), `95.36s → 50.22s` (**1.9× faster**), same `1` paper / `1` author / `1` email.
- **Data-quality improvements verified live:**
  - `SITE_026` (`econtent.hogrefe.com/loi/epo`): `METADATA_ONLY → FULL_EXTRACTION`, emails `0 → 3` (`florian.kaiser@ovgu.de`, `markw@berkeley.edu`, `vera.araujo-soares@newcastle.ac.uk` via `NCBI_EFETCH_FALLBACK` in `9.77s`, `ANTI_BOT_CHALLENGE` preserved honestly).
  - `SITE_068` (`journals.viamedica.pl/child_neurology`): all 60 embedded-affiliation strings stripped cleanly (`"Frączek-Szczepkowska, Anna"`, `"Winczewska-Wiktor, Anna"`, `"Komasińska-Piotrowska, Paulina"`, `"Gajewska, Ewa"`, `"Steinborn, Barbara"`).
  - `SITE_036` (`najp.us`): `20` cross-journal polluted records → `4` strictly `najp.us`-scoped records (`SCHOLASTICA_PUBLIC_API`, `2.8s`).
  - `SITE_042` (`nzjp.scholasticahq.com`): `20` cross-journal polluted records filtered to `0` (fell through to browser rendering, hit 180s test timeout with zero leakage).
  - `SITE_047` (`therapyroute.com`): `FULL_EXTRACTION → PARTIAL_EXTRACTION`, pseudo-author `"TherapyRoute"` removed (`4 → 0`), hotline email `pat@papyrus-uk.org` demoted (`1 → 0`), method corrected to `DIRECT_HTML`.
  - `SITE_004` (`ejop.psychopen.eu`): verified `DIRECT_PDF` extraction + live proof that timeout partial saves (`SITE_TIMEOUT_PARTIAL_SAVED (3 papers)`) report `PARTIAL_EXTRACTION` instead of `FULL_EXTRACTION`.
  - `LIVE_P4_MEDRXIV` (`medrxiv.org`): `METADATA_ONLY`, `5` papers, `21` authors, `2.98s` (`EUROPE_PMC_FALLBACK`).
  - `LIVE_P5_EUROPEPMC` (`europepmc.org`): `FULL_EXTRACTION`, `5` papers, `16` authors, `3` matched emails, `8.75s` (`EUROPE_PMC_FALLBACK`).
- **Site timed out under 180s targeted cap:** `SITE_069` (`revecuatneurol.com`, `dl=0`, `180.02s`, `SITE_TIMEOUT` — zero cap violation!).
