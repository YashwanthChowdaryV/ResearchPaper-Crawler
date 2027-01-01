# Pattern 6 — JavaScript-Rendered Platforms PDF Extraction Audit

- **Existing branch:** `feature/javascript-international-platforms` (`1a085fb`)
- **Sample audited:** 10 real local PDFs from `data/js_pdfs/` (`10 TEXT_BASED`, `0 CORRUPT`).
- **Critical real PDF bug found & rescued:**
  - `69ffa866*.pdf`: truncated title **`"and Outcomes Research"`** → **`"Identifying Minimum Threshold Level of Trial Crossover Rates Yielding Nonsignifi..."` (6 authors, 1/1 matched email)**!
- **Pipeline bugs fixed (`app/js_metadata_extractor.py`):**
  - Preserved actual `PDF_OCR` source from `pdf_meta["metadata_sources"]` instead of hardcoding `"PDF_LAYOUT"`.
  - Added additive `pdf_verification` (`pdf_type`, `ocr_pages`, `pdf_title_source`, `pdf_author_source`, `pdf_title_matches_html`).
  - Trailing-prose email bug (`uchida.s.3450@m.isct.ac.jp.into` on JCI) fixed in shared `app/author_email_extractor.py`.
