# Author Accuracy Report — Real-World Validation

## Verified Ground-Truth Author Metrics (Native/Mixed PDFs, n=28)

- **Baseline (`7c64168`):** P=0.899, R=0.406, F1=0.559 (TP=71, FP=8, FN=104)
- **Post-fix (HEAD):** **P=0.987, R=0.880, F1=0.930** (TP=154, FP=2, FN=21)
- **Author-Order Accuracy (separate metric, multi-author verified docs):**
  - Exact sequence match: **19/20** (95.0%)
  - Pairwise relative order accuracy: **735/737** (99.7%)
- **Verified Image-Based OCR PDF (`RW_006`, n=1):** P=1.000, R=1.000, F1=1.000 — exact match `['Ernesto COY FERRER']`.

## Key Observed Author Fixes (Before → After on All 112 PDFs)

- `RW_002` (Bulgarian Cyrillic `доц. д-р`): `0` → `1` (`Николай Иванов Минковски`)
- `RW_004` (`13a7e1df` Google Docs Skia 44-page mixed): `['Miguel Angel Rebeca']` → **`8/8`** exact order
- `RW_028` (NAJP 5-word non-bold byline): `0` → `2` (`Yuliana Terletska`, `Myron Varii`)
- `RW_070` (MDPI inline `ORCID` icon tokens): `0` → `3/3` (`Şule Asri`, `Dilara Tüfek Öztan`, `Mustafa Ay`)
- `RW_071` (Research Square stacked blocks): `0` → `9/9`
- `RW_073` (medRxiv `Authors:` prefix + bold label): `0` → `20/20`
- `RW_078` (MDPI inline `ORCID` + 8 authors): `4` → `8/8`
- `RW_083` (Research Square #2): `0` → `7/9` (first 2 authors lowercase in source PDF)
- `RW_088` (ETH Zurich 13pt/12pt): `0` → `1/1` (`Vahid Hosseini`)
- `RW_089` (Helda cover sheet): `['Spandidos Publications']` → `5/5` visible cover authors
- `RW_093` (Helda semicolon `Surname, Given`): `0` → `5/5`
- `RW_099` (Brown Hospital Medicine superscript baseline shift): recovered `Stanley Kim` (8/9)
- `RW_105` (CHEAQI–MNCH protocol): stopped merging `Sibusisiwe Audrey Laura Munthali` (15/17)
- Total authors across all 112 PDFs: **395 → 469 (+74)** across **94 → 102 (+8)** PDFs with authors.

## Remaining Verified Author Discrepancies

| Case | Pattern | TP | FP | FN | GT | Ext | Order OK |
|---|---|---:|---:|---:|---:|---:|---|
| RW_012 | `REAL_MIXED` | 0 | 1 | 3 | 3 | 1 | YES |
| RW_037 | `PATTERN_1_OJS` | 0 | 0 | 1 | 1 | 0 | YES |
| RW_083 | `PATTERN_4_MEDICAL_REPOSITORY` | 7 | 0 | 2 | 9 | 7 | YES |
| RW_087 | `PATTERN_5_API_INDEX` | 0 | 1 | 5 | 5 | 1 | YES |
| RW_089 | `PATTERN_5_API_INDEX` | 5 | 0 | 7 | 12 | 5 | YES |
| RW_095 | `PATTERN_6_JAVASCRIPT` | 3 | 0 | 0 | 3 | 3 | NO |
| RW_099 | `PATTERN_6_JAVASCRIPT` | 8 | 0 | 1 | 9 | 8 | YES |
| RW_105 | `PATTERN_6_JAVASCRIPT` | 15 | 0 | 2 | 17 | 15 | YES |
