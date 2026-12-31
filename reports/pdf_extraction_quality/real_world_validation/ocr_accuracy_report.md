# OCR Accuracy Report — Real-World Scanned & Mixed PDFs

## Local OCR Stack (Verified Offline on Windows)

- **Active engine:** `RapidOCR` + `ONNX Runtime` (`PP-OCRv6_det_small.onnx`, `ch_ppocr_mobile_v2.0_cls_mobile.onnx`, `PP-OCRv6_rec_small.onnx`)
- **Tesseract / `pytesseract` / `pdfplumber`:** Not installed in `.venv`.
- **Bounding policy:** `240 DPI`, rotation-aware rendering, `max_ocr_pages=3` (pages 1, 2, last).

## Real Corpus Classification (516 Unique PDFs Scanned)

- **Real `IMAGE_BASED` PDFs found in corpus:** 8 (4 tested in 112-PDF set: `RW_005`, `RW_006`, `RW_007`, `RW_008`).
- **Real `MIXED` PDFs found in corpus:** 17 (8 tested in 112-PDF set: `RW_009..RW_016`, plus `RW_004`, `RW_071`, `RW_083`).
- **100% OCR trigger accuracy** on genuine image-based documents (**4/4** triggered, avg **17.05s/PDF** vs **0.10–0.17s/PDF** native text).
- **Sparse-cover guard:** `MIXED` PDFs with a sparse cover (`RW_009`, `RW_010`, `RW_012`, `RW_014..RW_016`) skipped OCR cleanly (**0.56s** avg) without wasting time on non-article cover pages.

## Per-Document Real `IMAGE_BASED` Results

| Case | File | Script / Content | OCR Pages | Extracted Title | Extracted Authors | Emails | Honest Assessment |
|---|---|---|---|---|---|---|---|
| `RW_005` | `0dc03368...` | PUA-encoded Cyrillic | `1,2,5` | *(empty — noise rejected)* | `zapcka Heßpoozu Bulgarian Neurology` | — | Correctly detected unreadable PUA font map; RapidOCR lacks Cyrillic dictionary |
| `RW_006` | `167207d3...` | Clean Spanish NAPS2 scan | `1,2,11` | `Apuntes de Psicología` *(journal header)* | **`Ernesto COY FERRER`** | — | **Author 100% exact.** Uniform synthetic OCR font size makes header vs title separation ambiguous without layout model |
| `RW_007` | `23c95ed2...` | Spanish Google Forms scan | `1,2,16` | *(empty)* | *(empty)* | `neuropsicologiaclinicasermas@gmail.com` | **Non-article web survey**; OCR accurately recovered contact email |
| `RW_008` | `2cd9de2d...` | PUA-encoded Cyrillic | `1,2,4` | *(empty)* | 6 noisy fragments | `doc_sashka@abv.bg`, `i.dimitrov.bs@heartandbrain.bg` | **Both real emails recovered cleanly** despite unreadable Cyrillic PUA text layer |

## Key OCR Limitation (Honest Finding)

- RapidOCR's default bundled recognition model (`PP-OCRv6_rec_small.onnx`) supports **Latin and Chinese**, NOT **Cyrillic or Arabic**. On PUA-encoded Cyrillic PDFs (`RW_005`, `RW_008`), OCR accurately detects text boxes and recovers ASCII emails, but Cyrillic titles/authors become Latin lookalikes (`zapcka Heßpoozu`). Adding a Cyrillic OCR model (e.g., PaddleOCR Cyrillic/multilingual or Tesseract `bul`/`rus`/`ara`) is the highest-impact future upgrade for scanned non-Latin journals.

## Regression Test Coverage

- `tests/test_pdf_ocr_quality.py` (**8/8 PASS**): includes real rasterized image-only PDFs (0 selectable chars) and mixed PDFs (image page 1 + native page 2), confirming page-1-only OCR, `PDF_OCR` provenance, and no regression on titles containing medical words like `Health`.
