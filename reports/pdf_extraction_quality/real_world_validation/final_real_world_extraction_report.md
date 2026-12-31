# Final Real-World PDF Extraction Accuracy Report

- **Branch:** `integration/pattern-6-international` (baseline `9095c5f`, prior baseline `7c64168`; **zero new branches**; `main` untouched at `dd430e9`).
- **Corpus:** **112 unique real PDFs** across all 6 patterns (`PATTERN_1_OJS`: 20, `PATTERN_2_PUBLISHER`: 10, `PATTERN_3_CUSTOM_ARCHIVE`: 20, `PATTERN_4_MEDICAL_REPOSITORY`: 20, `PATTERN_5_API_INDEX`: 10, `PATTERN_6_JAVASCRIPT`: 20, `REAL_IMAGE_BASED`: 4, `REAL_MIXED`: 8).
- **Ground-Truth Subset (`ground_truth_dataset.csv`, 42 manually inspected PDFs):** **29 `VERIFIED`** (28 native/mixed + 1 real OCR scan), **9 `NEEDS_MANUAL_REVIEW`**, **4 `NON_ARTICLE`**.
- **Reconciliation Note:** Previous report prose contained a minor count typo (`28 VERIFIED` vs actual `29 VERIFIED = 28 native/mixed + 1 OCR`, `9 NEEDS_MANUAL_REVIEW`, `4 NON_ARTICLE`). All metrics and totals below are computed **directly from the actual CSV outputs**.
- **Safety:** Zero real Firestore writes; exact 11-column `export_clean_csv.CSV_COLUMNS` preserved.

## 1. Verified Accuracy (Manually Verified Ground-Truth Subset Only)

| Metric | `7c64168` (Native n=28) | `9095c5f` (Native n=28) | **Final (Native n=28)** | **Final OCR (`RW_006`, n=1)** |
|---|---:|---:|---:|---:|
| **Title** | P=0.852, R=0.821, F1=0.836 | P=1.000, R=1.000, F1=1.000 | **P=1.000, R=1.000, F1=1.000** | **P=1.000, R=1.000, F1=1.000** |
| **Authors** | P=0.899, R=0.406, F1=0.559 | P=0.987, R=0.880, F1=0.930 | **P=0.994, R=0.954, F1=0.974** | **P=1.000, R=1.000, F1=1.000** |
| **Author Order (exact doc)** | *(not separated)* | 19/20 (95.0%) | **22/22 (100.0%)** | N/A (1 author) |
| **Author Order (pairwise)** | *(not separated)* | 735/737 (99.7%) | **800/800 (100.0%)** | N/A (1 author) |
| **Email Detection** | P=0.977, R=1.000, F1=0.988 | P=0.977, R=1.000, F1=0.988 | **P=0.977, R=1.000, F1=0.988** | N/A (0 published) |
| **Author-Email Association** | *(not in baseline CSV)* | P=0.939, R=0.738, F1=0.827 | **P=1.000, R=0.976, F1=0.988** | N/A (0 published) |

> **Strict distinction:** Section 1 measures **verified** P/R/F1 against the 29 manually verified ground-truth PDFs. Section 2 reports **observed extraction coverage** across all 112 real PDFs (including unverified and non-article documents).

## 2. Observed Extraction Coverage Across All 112 Real PDFs (3-Way Comparison)

| Group | N | Titles (`7c`→`90`→Fin) | Auth>0 (`7c`→`90`→Fin) | Authors (`7c`→`90`→Fin) | Matched/Found Emails (`7c`→`90`→Fin) | Rate | Ed | OCR | Avg s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PATTERN_1_OJS` | 20 | 20→20→20 | 17→18→19 | 44→47→49 | 16/20→17/20→18/20 | 90.0% | 0 | 0 | 0.24 |
| `PATTERN_2_PUBLISHER` | 10 | 10→10→10 | 10→10→10 | 29→29→29 | 10/10→10/10→10/10 | 100.0% | 0 | 0 | 0.16 |
| `PATTERN_3_CUSTOM_ARCHIVE` | 20 | 20→20→20 | 17→18→18 | 78→83→83 | 20/25→20/25→21/25 | 84.0% | 0 | 0 | 0.28 |
| `PATTERN_4_MEDICAL_REPOSITORY` | 20 | 20→19→19 | 15→19→19 | 79→135→138 | 16/35→26/35→30/35 | 85.7% | 0 | 0 | 0.37 |
| `PATTERN_5_API_INDEX` | 10 | 10→10→10 | 6→8→8 | 19→29→33 | 5/8→5/8→5/8 | 62.5% | 1 | 0 | 0.18 |
| `PATTERN_6_JAVASCRIPT` | 20 | 19→20→20 | 20→20→20 | 118→120→123 | 14/19→16/19→18/19 | 94.7% | 0 | 0 | 0.13 |
| `REAL_IMAGE_BASED` | 4 | 2→1→4 | 3→3→1 | 7→8→1 | 1/3→1/3→0/3 | 0.0% | 0 | 4 | 189.18 |
| `REAL_MIXED` | 8 | 7→7→7 | 6→6→6 | 21→21→23 | 13/19→13/19→15/19 | 78.9% | 1 | 1 | 0.67 |
| **TOTAL** | **112** | **108→107→110** | **94→102→101** | **395→472→479** | **95/139→108/139→117/139** | **84.2%** | **2** | **5** | — |

## 3. Summary of Changes

- `app/metadata_extractor.py`: Spanish `universitari[ao]` & Cyrillic affiliation hints; multi-word publisher regex (preserving real surnames `Taylor`/`Francis`); semicolon-separated nickname stripping & wrapped line joining; tiny superscript-span filtering before visual-row grouping; `0.6pt` byline adjacency; `The HE2AT Centre` trailing-consortium preservation; stacked bold lowercase-author fallback; `ocr_page_with_layout` integration with `18%` OCR-only bbox-height tolerance.
- `app/author_email_extractor.py`: Unicode-preserving `_name_key` (stops dropping pure-Cyrillic authors); parenthesized 2–4-letter initials matching (`(M.A.)`); symmetric `surname.initial` + conservative single-vowel long-surname transliteration; multi-email corresponding-author retention (`published_emails`).
- `app/ocr_extractor.py`: Added `ocr_page_with_layout(page, dpi=240)` preserving RapidOCR pixel bounding boxes (converted to PDF points) while keeping `ocr_page` backward-compatible.
- `tests/test_pdf_ocr_quality.py`: Added `test_09` and `test_10` (positive + negative regression tests covering all Phase-1 & Phase-2 fixes).
