# Pattern 3 — Custom HTML/PHP Archives PDF Extraction Audit

- **Existing branch:** `fix/custom-archive-hardening` (`5381a45`)
- **Sample audited:** 10 real local PDFs from `data/bulk_validation_pdfs/pdfs/` (`10/10 TEXT_BASED`, `0 CORRUPT`).
- **Baseline metrics:** `10/10` valid titles, `8/10` had authors extracted (`00fbd5f3` 1-page response and `02394163` Cyrillic PDF had `0` authors and `1` unassigned email each), `8/10` emails correctly matched (`100%` attribution on articles with extracted authors).
- **Shared fixes inherited:** `app/ocr_extractor.py` (240 DPI, rotation normalization, OCR email punctuation repair, bounded OCR, `classify_pdf_type`), `app/author_email_extractor.py` (`strip_trailing_prose_tld`), `app/metadata_extractor.py` (arXiv/truncated/degree title guards + mixed-PDF scanned page-1 OCR).
