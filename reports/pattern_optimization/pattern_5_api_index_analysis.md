# Pattern 5 — API-First Medical Literature Index Analysis

## Baseline Status
- **Excel inventory sites assigned:** **0 / 107**
- **Reason:** Neither attached Excel workbook contained any verified unauthenticated API-first literature portal (PubMed, PMC, Europe PMC, Crossref, OpenAIRE, OpenAlex, arXiv, Zenodo, Figshare, HAL, NVA/BORA, or the 8 DSpace 7+ repositories). Zero sites were misclassified out of Pattern 5.

## Engine Inspection
- Inspected `app/api_index_profiles.py` and `app/api_index_crawler.py`.
- All 19 verified unauthenticated API targets across 12 reusable adapters remain intact and tested.
- **Improvement made in validation layer (`app/bulk_validation/extraction_validator.py`):** Provenance now cleanly separates `DIRECT_PDF` (when `pdf_downloaded=True`) from `OFFICIAL_PUBLISHER_API` (metadata/JATS records without local PDF download), preserving honest counts.
- **Verification:** Existing `tests/test_api_index_engine.py` (**9/9 PASS**) and `tests/test_five_pattern_integration.py` (**6/6 PASS**). Live check run against `https://europepmc.org/` (`LIVE_P5_EUROPEPMC`, `keyword="mental health"`, `max_pdfs=5`) — see `before_after_comparison.csv`.
