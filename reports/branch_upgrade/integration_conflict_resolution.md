# Integration Conflict Resolution Log

- **Existing integration branch used:** `integration/pattern-6-international` (initial `7e66ae5` → final `7868eaf`)
- **Strategy:** Sequential `--no-ff` merges (`ort` strategy) of upgraded pattern branches, followed by importing shared bulk validation/runner/tests/reports from `improvement/bulk-validation-pattern-optimization` (`a45abbc`).

| Step | Merge / Action | Commit | Conflicts | Resolution |
|---|---|---|---|---|
| 1 | `fix/ojs-hardening` (`12069ac`), `fix/repository-hardening` (`df176fd`), `fix/api-index-hardening` (`f96a93c`) | Already ancestors | 0 | Verified already included in `7e66ae5`. |
| 2 | `git merge --no-ff fix/publisher-hardening` (`8bca6c2`) | `9db73b3` | 0 | Clean merge (`app/publisher_crawler.py`, `app/publisher_public_sources.py`). |
| 3 | `git merge --no-ff fix/custom-archive-hardening` (`5381a45`) | `9255e34` | 0 | Clean merge (`app/custom_archive_crawler.py`). |
| 4 | `git merge --no-ff feature/javascript-international-platforms` (`1a085fb`) | `9f561d2` | 0 | Clean merge (`app/js_crawler.py`). |
| 5 | Import shared files from `improvement/bulk-validation-pattern-optimization` (`a45abbc`) | `7868eaf` | 0 | Added `.gitignore`, `app/bulk_validation/`, `scripts/run_100plus_validation.py`, `tests/test_bulk_validation.py`, `tests/test_pattern_optimization_fixes.py`, `reports/pattern_optimization/`. |

- **Code parity check:** `git diff --stat integration/pattern-6-international improvement/bulk-validation-pattern-optimization -- app/ tests/ scripts/` returned **0 differences** (byte-for-byte parity).
- **Previously resolved regression (during optimization phase):** `tests/test_stage10_integration.py:95` asserted `OAI_PMH_DC` `support_status == "PARTIAL_EXTRACTION"`; preserved inside `app/publisher_crawler.py` while keeping honest `METADATA_ONLY` classification in `app/bulk_validation/extraction_validator.py`.
