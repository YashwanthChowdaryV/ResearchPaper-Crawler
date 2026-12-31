# Pattern 4 Upgrade Report — Medical Repositories & Preprint Servers

- **Existing branch used:** `fix/repository-hardening` *(supersedes `feature/preprints-org-quality-upgrade` `dcf7b64` and `feature/medical-repository-extractor` `2943cff`)*
- **Initial / final commit:** `df176fd` → `df176fd` (unchanged — verified healthy)
- **Shared validation improvement (on `integration/pattern-6-international` `7868eaf`):** `extraction_validator.py` distinguishes `DIRECT_PDF` (actual PDF downloaded) from `OFFICIAL_PUBLISHER_API` (API/metadata-only record).
- **Independent tests passed on `fix/repository-hardening`:**
  - `python -m compileall -q app`: PASS
  - **9/9 suites (27/27 tests) PASS**: `test_preprints_org_adapter.py` (11/11), `test_repository_discovery.py` (3/3), `test_repository_metadata.py` (2/2), `test_repository_adapters.py` (1/1), `test_repository_deduplication.py` (2/2), `test_repository_pdf_handler.py` (3/3), `test_repository_engine.py` (2/2), `test_repository_public_sources.py` (1/1), `test_repository_integration.py` (2/2).
