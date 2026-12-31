# Pattern 5 — API-First Medical Literature Index PDF Extraction Audit

- **Existing branch:** `fix/api-index-hardening` (`f96a93c`)
- **Sample audited:** 10 real local PDFs from `data/api_index_pdfs/` (`9 TEXT_BASED`, **`1 MIXED`**, `0 CORRUPT`).
- **Critical real PDF bugs found & rescued:**
  1. `17fbd634*.pdf`: `"arXiv:2011.11052v1 [cs.CV] 22 Nov 2020"` (1 author) → **`"Efficient embedding network for 3D brain tumor segmentation"` (8 authors, 1 email)**!
  2. `9d94e3a9*.pdf`: `"arXiv:2509.12259v1 [cs.LG] 12 Sep 2025"` (0 authors) → **`"Quantum-Inspired Stacked Integrated Concept Graph Model (QISICGM) for Diabetes R..."` (1 author)**!
  3. `1356d81c*.pdf`: `"Iqra yousaf Mphill Applied Chemistry University of Engineering and Technology Lahore"` → **`"The Current and Future Perspectives of Zinc Oxide Nanoparticles in the Treatment..."`**!
- **Pipeline bugs fixed (`app/api_fulltext_resolver.py`):**
  - Preserved real `PDF_OCR` provenance instead of hardcoding `"PDF_LAYOUT"`.
  - Eliminated duplicate RapidOCR pass (reuses `pm["ocr_pages"]` from `extract_pdf_metadata()`).
  - Added additive `record["pdf_verification"]` (`pdf_type`, `ocr_pages`, `pdf_title_source`, `pdf_author_source`, `pdf_title_matches_api`).
