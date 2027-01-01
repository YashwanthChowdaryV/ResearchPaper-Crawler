# Pattern 1 Upgrade Report — OJS / PKP

- **Existing branch used:** `fix/ojs-hardening` *(supersedes `feature/ojs-crawler` `c7eddae`, 34 commits behind `main`)*
- **Initial / final commit:** `12069ac` → `12069ac` (unchanged — verified healthy)
- **Files modified:** None required (`app/ojs.py` already enforced the 20-PDF cap, zero duplicate articles, zero editorial emails, and 63.2% full extraction across 57 OJS sites in the 99-site campaign).
- **Shared validation upgrades (on `integration/pattern-6-international` `7868eaf`):**
  - Partial timeout saves (`SITE_TIMEOUT_PARTIAL_SAVED`) now report `PARTIAL_EXTRACTION` rather than `FULL_EXTRACTION`.
  - Sites checking 14–20 PDFs with 0 keyword hits now populate explicit `CHECKED_<N>_PDFS_NO_KEYWORD_MATCH` reasons.
- **Independent tests passed on `fix/ojs-hardening`:**
  - `python -m compileall -q app`: PASS
  - `tests/test_ojs_model_robustness.py`: **12/12 PASS**
  - `tests/test_spreadsheet_regressions.py`: **6/6 PASS**
  - `tests/test_advanced_intelligence.py`: **10/10 PASS**
