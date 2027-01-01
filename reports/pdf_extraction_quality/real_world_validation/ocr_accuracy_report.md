# OCR Accuracy Report — Multilingual Evaluation & Bounding-Box Upgrade

## 1. Local OCR Engine & Multilingual Model Investigation

- **Active engine:** `RapidOCR` + `ONNX Runtime` (`PP-OCRv6_det_small.onnx`, `ch_ppocr_mobile_v2.0_cls_mobile.onnx`, `PP-OCRv6_rec_small.onnx`), `240 DPI`, rotation-aware, bounded `max_ocr_pages=3`.
- **Latin languages with diacritics (`es`, `fr`, `de`, `pl`, `pt`, `hr`, `hu`, `tr`, `ro`, `cs`, `sk`, `sl`, `it`, `nl`, `fi`, `sv`, `ca`, `gl`, `az`, 50+ total):** Already natively supported offline by bundled `PP-OCRv6_rec_small.onnx` (verified `0.98–1.00` confidence on Spanish `RW_006`).
- **Cyrillic & Arabic candidate models identified in `rapidocr/default_models.yaml`:**
  - `cyrillic_PP-OCRv5_rec_mobile.onnx` / `eslav_PP-OCRv5_rec_mobile.onnx` (Cyrillic / East Slavic)
  - `arabic_PP-OCRv5_rec_mobile.onnx` (Arabic / RTL)
  - **Not yet bundled locally** (hosted externally on ModelScope) and **no other local OCR engine** (`easyocr`, `paddleocr`, `pytesseract`, `tesseract`, `surya`, `doctr`) is installed in `.venv`.
  - Per project policy, the existing RapidOCR engine was **not replaced** without verified offline improvements on real PDFs.

## 2. Bounding-Box Layout Upgrade (`ocr_page_with_layout`)

- Added `ocr_page_with_layout(page, dpi=240)` in `app/ocr_extractor.py` converting RapidOCR pixel bounding boxes into PDF points so layout-first title/author extraction distinguishes **large scanned titles** from **smaller journal mastheads** without journal-specific heuristics.
- Added `18%` OCR-only bbox-height tolerance (native PDFs remain strict `5.5%`) so ascender/descender jitter across wrapped title lines stays merged (`RW_006`: `21.8pt` / `20.5pt` title vs `10.7pt` masthead & author).
- **`RW_006` fixed:** `'Notas sobre la delincuencia de menores y el papel del psicólogo'` (`PDF_OCR`) + `['Ernesto COY FERRER']` (`PDF_OCR`).

## 3. Per-Document Real `IMAGE_BASED` Results (Direct from `extraction_results.csv`)

| Case | OCR Pages | Extracted Title | Extracted Authors | Emails |
|---|---|---|---|---|
| `RW_005` | `1,2,5` | Parissis, D., Karakostas, I. Levetiracetam as alternative treatment | *(empty)* | *(none)* |
| `RW_006` | `1,2,11` | Notas sobre la delincuencia de menores y el papel del psicólogo | Ernesto COY FERRER | *(none)* |
| `RW_007` | `1,2,16` | Situación de la Neuropsicología Clínica entre los facultativos especialistas en Psicología Clínica y residentes de Psicología Clínica del Servicio Madrileño de Salud (SERMAS) | *(empty)* | neuropsicologiaclinicasermas@gmail.com |
| `RW_008` | `1,2,4` | 10. Novoa L.J., Nagra, R.M., Nakawatase, T., Edwards-Lee, T., | *(empty)* | doc_sashka@abv.bg | i.dimitrov.bs@heartandbrain.bg |
