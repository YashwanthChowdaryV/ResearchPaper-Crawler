OCR FALLBACK UPGRADE
====================

Files:
- app/ocr_extractor.py             New optional RapidOCR helper
- app/metadata_extractor.py        Updated full metadata extractor
- apply_ojs_ocr_patch.py           Safely patches OJSCrawler.extract_pdf in your current app/ojs.py
- requirements-ocr.txt             Two dependencies to add to requirements.txt

IMPORTANT
---------
This upgrade preserves PyMuPDF as the primary PDF text extractor. OCR is attempted
only on pages with missing, very short, or likely corrupted native text. OCR text is
then used for metadata/email extraction and keyword matching. It does not require
Tesseract or GROBID.

INSTALL / APPLY (PowerShell, from C:\\ojs_academic_crawler)
------------------------------------------------------------
1. Back up your current files (the patch script also creates app/ojs.py.before_ocr.bak).
2. Replace app\\metadata_extractor.py with the supplied upgraded file.
3. Copy app\\ocr_extractor.py into your app folder.
4. Copy apply_ojs_ocr_patch.py into the project root.
5. Add the following lines to your existing requirements.txt:
       rapidocr==3.10.0
       onnxruntime>=1.20,<2
6. Install:
       python -m pip install -r requirements.txt
7. Patch OJS integration:
       python apply_ojs_ocr_patch.py
8. Syntax check:
       python -m py_compile app\\metadata_extractor.py app\\ocr_extractor.py app\\ojs.py
9. Verify OCR package:
       python -c "from rapidocr import RapidOCR; print('RapidOCR import OK')"
10. Start the API as before:
       uvicorn main:app --reload

NOTES
-----
- The first OCR page can take longer because model initialization is lazy.
- If RapidOCR/ONNX Runtime cannot load because Windows blocks a native DLL, the
  crawler records an OCR warning and continues; native PyMuPDF extraction remains.
- No OCR success is claimed until you run the test against your Apuntes PDFs.
- Keyword matching is accent-insensitive (e.g. psicología/psicologia).
- OCR page numbers and OCR-derived email evidence are included in the extracted data.
