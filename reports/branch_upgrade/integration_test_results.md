# Integration Branch Test Results (`integration/pattern-6-international` — `7868eaf`)

- **Compilation:** `python -m compileall -q app` — **PASS**
- **CSV Schema:** `export_clean_csv.CSV_COLUMNS` (exact 11 columns) — **PASS**
- **Firestore writes:** **`0`** (mocked / `NullFirestoreStore` / `persist_to_firestore=False`)
- **Code parity vs `improvement/bulk-validation-pattern-optimization` (`a45abbc`):** **0 diff** across `app/`, `tests/`, `scripts/`

## Automated Test Suites (22/22 PASS)
- **Existing 20 suites:** **20/20 PASS**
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
- **New optimization & bulk validation suites:** **2/2 suites (14/14 tests) PASS**
  - `tests/test_pattern_optimization_fixes.py` (6/6)
  - `tests/test_bulk_validation.py` (8/8)

## API & Worker Integration Checks
- **FastAPI ASGI HTTP smoke test:** **8/8 routes PASS** (`200/400/422`, 0 Firestore writes)
- **Worker engine dispatch check:** **6/6 engines PASS** (`ojs`, `publisher`, `custom_archive`, `medical_repository`, `api_index`, `javascript`, 0 Firestore writes)
