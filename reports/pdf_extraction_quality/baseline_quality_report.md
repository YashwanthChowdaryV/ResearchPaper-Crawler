# Baseline PDF Content Extraction Quality Report

- **Integration baseline commit:** `integration/pattern-6-international` — `32f7dc4` (`main` untouched at `dd430e9`)
- **Local PDF corpus available on disk:** `1,856` PDFs (`data/pdfs`: 719 sampled/1,795 total, `data/repository_pdfs`: 30, `data/api_index_pdfs`: 10, `data/js_pdfs`: 21, `data/bulk_validation_pdfs/pdfs`: 1,076)
- **Audited baseline sample:** **46 real local PDFs** (full CSV: [baseline_extraction_metrics.csv](file:///c:/ojs_academic_crawler/reports/pdf_extraction_quality/baseline_extraction_metrics.csv))
- **Firestore writes:** `0`

## Corpus PDF Types (46 sampled real PDFs)

| Pattern | Available | Sampled | `TEXT_BASED` | `MIXED` | `IMAGE_BASED` | `CORRUPT` | Titles Extracted | Authors Extracted | Emails Found | Matched Pairs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PATTERN_1_OJS` | 719 | 6 | 6 | 0 | 0 | 0 | 6/6 | 5/6 | 4 | 3/4 |
| `PATTERN_3_CUSTOM_ARCHIVE` | 1,076 | 10 | 10 | 0 | 0 | 0 | 10/10 | 8/10 | 10 | 8/10 |
| `PATTERN_4_MEDICAL_REPOSITORY` | 30 | 10 | 8 | 2 | 0 | 0 | 7/10 | 4/10 | 6 | 3/6 |
| `PATTERN_5_API_INDEX` | 10 | 10 | 9 | 1 | 0 | 0 | 10/10 *(3 wrong!)* | 6/10 | 7 | 4/7 |
| `PATTERN_6_JAVASCRIPT` | 21 | 10 | 10 | 0 | 0 | 0 | 9/10 *(1 truncated!)* | 9/10 | 8 | 6/8 |

## Critical Baseline Quality Weaknesses Identified
1. **arXiv vertical identifier stamps mistaken for titles** (`17fbd634*.pdf` & `9d94e3a9*.pdf`), also breaking title-anchored author extraction.
2. **Truncated lowercase-conjunction fragment mistaken for title** (`69ffa866*.pdf` → `"and Outcomes Research"`).
3. **Author + degree + university line mistaken for title** (`1356d81c*.pdf` → `"Iqra yousaf Mphill Applied Chemistry University of Engineering and Technology Lahore"`).
4. **Mixed-PDF scanned cover/page-1 skipped** when page 2 contained native text (`app/metadata_extractor.py`).
5. **Unbounded OCR loop** across all pages on scanned documents instead of bounded first-2 + last-page OCR.
6. **OCR provenance erased** in `repository_parser.py` (P4), `api_fulltext_resolver.py` (P5), and `js_metadata_extractor.py` (P6) by hardcoding `"PDF_LAYOUT"`.
7. **Double RapidOCR execution** inside `api_fulltext_resolver.py` (P5).
8. **Trailing-prose email TLD contamination** (`uchida.s.3450@m.isct.ac.jp.into`) in `author_email_extractor.py`.
9. **Shared `<corresp id="...">` multi-email cross-attribution** in `publisher_metadata.py::parse_jats_xml`.
