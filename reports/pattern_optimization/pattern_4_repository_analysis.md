# Pattern 4 — Medical Repositories & Preprint Servers Analysis

## Baseline Status
- **Excel inventory sites assigned:** **0 / 107**
- **Reason:** Neither attached Excel workbook (`workbook_1_psychology_neurology.xlsx`, `workbook_2_additional_journals.xlsx`) contained any repository or preprint server URL (all 107 rows are individual journal sites, direct PDFs, or publisher/directory portals). No misclassification occurred into another pattern.

## Engine Inspection
- Inspected `app/repository_profiles.py` and `app/repository_crawler.py`.
- Supported verified registry (`REPOSITORY_SPECS`): PMC/NCBI PMC, Europe PMC, medRxiv, bioRxiv, Preprints.org, Research Square, OSF Preprints, JMIR Preprints, SciELO, F1000Research, Wellcome Open Research, SSRN Health Sciences, Zenodo, Figshare.
- **Improvement made in validation layer (`app/bulk_validation/extraction_validator.py`):** Distinguished `DIRECT_PDF` (actual PDF downloaded & parsed) from `OFFICIAL_PUBLISHER_API` (metadata/API record without PDF download) so repository API records are never mislabeled as PDF extractions.
- **Verification:** Existing 9 repository regression suites (`test_preprints_org_adapter.py` + 8 `test_repository_*` suites) all **PASS**. Live check run against `https://www.medrxiv.org/` (`LIVE_P4_MEDRXIV`, `keyword="mental health"`, `max_pdfs=5`) — see `before_after_comparison.csv`.
