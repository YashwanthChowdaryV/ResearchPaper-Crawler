# Pattern 4 — Medical Repositories PDF Extraction Audit

- **Existing branch:** `fix/repository-hardening` (`df176fd`)
- **Sample audited:** 10 real local PDFs from `data/repository_pdfs/` (`8 TEXT_BASED`, **`2 MIXED`**, `0 CORRUPT`).
- **Issues found:**
  1. `app/repository_parser.py::enrich_record_with_pdf_metadata()` hardcoded `"PDF_LAYOUT"`, erasing real `"PDF_OCR"` provenance when OCR extracted a scanned title/author.
  2. No PDF-vs-API title verification or `pdf_type` / `ocr_pages` tracking.
  3. Large mixed PDFs (`13a7e1df` 44 pages, `3d0a7777` 28 pages) lacked `pdf_type` classification in `extract_pdf_metadata()`.
- **Fixes applied:**
  - Updated `app/repository_parser.py` to preserve actual `pm["metadata_sources"]` (`PDF_OCR` vs `PDF_LAYOUT`) with appropriate lower OCR confidence (`0.72` / `0.65`) and added `record["pdf_verification"]` (`pdf_type`, `ocr_pages`, `pdf_title_source`, `pdf_author_source`, `pdf_title_matches_api`).
  - Shared `ocr_extractor.py` + `metadata_extractor.py` + `author_email_extractor.py` improvements applied.
