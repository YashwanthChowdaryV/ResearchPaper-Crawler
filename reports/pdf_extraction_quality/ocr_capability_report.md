# OCR Capability & Windows Environment Report

## Installed Environment (`C:\ojs_academic_crawler\.venv`)
- **PyMuPDF (`fitz`):** **Installed (`True`)** — primary native PDF text, layout, bounding-box, font-size, and raster rendering engine.
- **RapidOCR (`rapidocr`) + ONNX Runtime (`onnxruntime`):** **Installed (`True`)** — active offline Windows-native OCR engine with local models (`PP-OCRv6_det_small.onnx`, `ch_ppocr_mobile_v2.0_cls_mobile.onnx`, `PP-OCRv6_rec_small.onnx`).
- **Pillow (`PIL`) + NumPy (`numpy`):** **Installed (`True`)**.
- **Tesseract binary (`tesseract.exe`) & `pytesseract`:** **Not installed (`None` / `False`)**. *(Optional Windows install if desired later: `winget install UB-Mannheim.TesseractOCR` + `pip install pytesseract`; not required because RapidOCR + ONNX Runtime runs fully offline.)*
- **`pdfplumber`:** Not installed (`False`).

## Implemented OCR Improvements (`app/ocr_extractor.py` + `app/metadata_extractor.py`)
- **Per-PDF classification:** `classify_pdf_type()` classifies every document into `TEXT_BASED`, `IMAGE_BASED`, `MIXED`, or `EMPTY_OR_CORRUPT`.
- **Higher resolution & rotation handling:** Increased render resolution `190 → 240 DPI` and normalized `page.rotation` via `matrix.prerotate(-int(page.rotation))`.
- **Bounded OCR execution:** `select_ocr_candidate_indices(num_pages, max_ocr_pages=3)` runs OCR strictly on front pages (`0, 1`) and the last page (`num_pages - 1`, correspondence footnotes), preventing full-document hangs on 40+ page scans.
- **Mixed-PDF scanned cover/page-1 guard:** `metadata_extractor.py` now runs OCR on page 1 when page 1 lacks usable text and contains an image, even when page 2 has native text.
- **OCR email punctuation repair:** `repair_ocr_email_artifacts()` safely repairs `[at]`/`(at)`, spaced `@` / `.`, and comma-TLD (`name@domain,org`) without fabricating addresses.
- **No double-OCR:** `api_fulltext_resolver.py` reuses `pm["ocr_pages"]` rather than running RapidOCR twice on pages 1–2.

## Live Verified RapidOCR Tests (`tests/test_pdf_ocr_quality.py`)
- **Genuine image-only scanned PDF:** `pdf_type == "IMAGE_BASED"`, `ocr_pages == [1]`, `title_source == "PDF_OCR"`, extracted `"Clinical Resilience in Adolescent Mental Health"` and **`alice.johnson@medschool.edu`**.
- **Genuine mixed PDF (scanned page 1 + native text page 2):** `pdf_type == "MIXED"`, `ocr_pages == [1]` *(page 2 skipped!)*, `title_source == "PDF_OCR"`.
