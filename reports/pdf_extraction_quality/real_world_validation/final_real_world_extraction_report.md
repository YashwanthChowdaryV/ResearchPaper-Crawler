# Final Real-World PDF Extraction Accuracy Report

- **Branch:** `integration/pattern-6-international` (baseline commit `7c64168`; **zero new branches created**; `main` untouched at `dd430e9`).
- **Dataset:** **112 unique real PDFs** across all 6 patterns (including **10 Pattern 2 publisher PDFs**, **4 genuine `IMAGE_BASED`**, and **8 genuine `MIXED`** PDFs). Zero synthetic PDFs in validation.
- **Ground-Truth Subset:** **42 manually inspected PDFs** (`ground_truth_dataset.csv`): **29 `VERIFIED`** (28 native/mixed + 1 real OCR scan), **9 `NEEDS_MANUAL_REVIEW`**, **4 `NON_ARTICLE`**. Zero fabricated ground truth.
- **Firestore Safety:** Zero real Firestore writes. Exact 11-column `export_clean_csv.CSV_COLUMNS` preserved.
- **Regression Suites:** **23/23 PASS** (`compileall` OK, 20/20 existing suites, `test_pdf_ocr_quality.py` 8/8, `test_pattern_optimization_fixes.py` 6/6, `test_bulk_validation.py` 8/8).

## 1. Verified Accuracy (Measured on Manually Verified Ground-Truth Subset Only)

| Metric | Baseline (`7c64168`, Native/Mixed n=28) | Post-Fix (Native/Mixed n=28) | Verified OCR (`RW_006`, n=1) |
|---|---:|---:|---:|
| **Title** | P=0.852, R=0.821, F1=0.836 | **P=1.000, R=1.000, F1=1.000** | P=0.000, R=0.000, F1=0.000 *(masthead picked)* |
| **Authors** | P=0.899, R=0.406, F1=0.559 | **P=0.987, R=0.880, F1=0.930** | **P=1.000, R=1.000, F1=1.000** *(`Ernesto COY FERRER`)* |
| **Author Order (exact doc)** | *(not separated)* | **19/20 (95.0%)** | N/A (1 author) |
| **Author Order (pairwise)** | *(not separated)* | **735/737 (99.7%)** | N/A (1 author) |
| **Email Detection** | P=0.977, R=1.000, F1=0.988 | **P=0.977, R=1.000, F1=0.988** | N/A (0 published) |
| **Author-Email Association** | *(not recorded in baseline CSV)* | **P=0.939, R=0.738, F1=0.827** | N/A (0 published) |

> **Important distinction:** Metrics in the table above are **verified** strictly against the 29 manually inspected ground-truth PDFs. Metrics in Section 2 below are **observed extraction coverage** across all 112 real PDFs (which include unverified and non-article documents) and must NOT be confused with verified ground-truth accuracy.

## 2. Observed Extraction Coverage Across All 112 Real PDFs

| Pattern / Group | N | Titles (Base→Post) | Auth>0 PDFs (Base→Post) | Total Authors (Base→Post) | Matched/Found Emails (Base→Post) | Match Rate | Editorial | OCR | Avg s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PATTERN_1_OJS` | 20 | 20→20 | 17→18 | 44→47 | 16/20→17/20 | 85.0% | 0 | 0 | 0.17 |
| `PATTERN_2_PUBLISHER` | 10 | 10→10 | 10→10 | 29→29 | 10/10→10/10 | 100.0% | 0 | 0 | 0.12 |
| `PATTERN_3_CUSTOM_ARCHIVE` | 20 | 20→20 | 17→18 | 78→83 | 20/25→20/25 | 80.0% | 0 | 0 | 0.13 |
| `PATTERN_4_MEDICAL_REPOSITORY` | 20 | 20→19 | 15→19 | 79→135 | 16/35→26/35 | 74.3% | 0 | 0 | 0.16 |
| `PATTERN_5_API_INDEX` | 10 | 10→10 | 6→8 | 19→29 | 5/8→5/8 | 62.5% | 1 | 0 | 0.10 |
| `PATTERN_6_JAVASCRIPT` | 20 | 19→20 | 20→20 | 118→120 | 14/19→16/19 | 84.2% | 0 | 0 | 0.11 |
| `REAL_IMAGE_BASED` | 4 | 2→1 | 3→3 | 7→8 | 1/3→1/3 | 33.3% | 0 | 4 | 17.05 |
| `REAL_MIXED` | 8 | 7→7 | 6→6 | 21→21 | 13/19→13/19 | 68.4% | 1 | 1 | 0.56 |
| **TOTAL** | **112** | **108→107** | **94→102** | **395→472 (+77)** | **95/139→108/139 (+13)** | **77.7%** | **2** | **5** | — |

## 3. Targeted Shared Fixes Applied (`app/metadata_extractor.py`)

1. **Baseline-aligned same-row span merging** (`abs(y0_diff)<=3` or `abs(y1_diff)<=2.5` for horizontal lines): fixes Google Docs Skia word-per-span titles & scrambled author order (`RW_004` `13a7e1df`) and superscript-shifted lines (`RW_099` `563c58cf`).
2. **Contiguous-index grouping for author blocks:** prevents stacked author/affiliation preprints (Research Square `RW_071`, `RW_083`) from concatenating all authors without commas.
3. **Explicit `Title:` / `Authors:` prefix & inline `ORCID` token handling** (`RW_070`, `RW_073`, `RW_078`).
4. **Majority-character bold computation:** prevents bold `'Authors:'` label from toggling line boldness away from continuation lines (`RW_073` 4→20 authors).
5. **Slavic/English academic title stripping & Cyrillic initial preservation** (`RW_002` `доц. д-р Николай Иванов Минковски`).
6. **Semicolon `Surname, Given` repository cover-sheet parsing** (`RW_093` Helda 0→5 authors).
7. **Allowed `Editorial Notice for <Article Title>`** (`RW_003` `48300274`, 20/20 authors) while rejecting bare `Editorial`/`Editorial Notice`.
8. **Preserved compound hyphenated words across line wraps** (`Transferase-to-High-Density` in `RW_083`).
9. **Tightened font-size title clustering tolerance (`5.5%`)** so 13pt titles never swallow 12pt authors (`RW_088` ETH Zurich) while keeping 18pt/17.1pt multi-line titles intact (`RW_012`).
10. **Translated-subtitle & OCR noise guards:** prevented 5-word non-bold bylines from being skipped (`RW_028` NAJP), rejected lowercase-start fragments (`and Postnatal Stages in Cuenca`, `dex.`), `Results:`, and citation tails (`2015, Pt A, 52, 260-263.`).
11. **OCR-safe institution filter:** fixed a medical-word false rejection so titles containing `'Health'` pass OCR title validation.

## 4. Investigation of the 4 Named Difficult Cases

- **`00fbd5f3` (`RW_001`):** 1-page SSMJ letter/response; author signed at bottom; `eluzaihakim@doctors.org.uk` honestly left unassigned.
- **`02394163` (`RW_002`):** Bulgarian Cyrillic paper — **FIXED** (`0` → `1` author `Николай Иванов Минковски`).
- **`48300274` (`RW_003`):** JCI Editorial Notice — **FIXED** (`None` → exact full title + **20/20** authors in exact order).
- **`13a7e1df` (`RW_004`):** 44-page Google Docs Skia `MIXED` PDF — **FIXED** (truncated title → exact full title; `['Miguel Angel Rebeca']` → **8/8** exact order + `1/1` author email matched; `di@bet.es` cleanly unassigned).

## 5. Deliverables Index

1. `ground_truth_dataset.csv`
2. `extraction_results.csv`
3. `title_accuracy_report.md`
4. `author_accuracy_report.md`
5. `email_accuracy_report.md`
6. `ocr_accuracy_report.md`
7. `pattern_comparison.csv`
8. `remaining_extraction_failures.md`
9. `final_real_world_extraction_report.md`
