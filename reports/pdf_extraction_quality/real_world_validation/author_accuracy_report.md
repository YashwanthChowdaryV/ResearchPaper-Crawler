# Author Accuracy Report — Final Targeted Real-World Validation

## Verified Ground-Truth Author Metrics (Native/Mixed PDFs, n=28)

- **Baseline (`7c64168`):** P=0.899, R=0.406, F1=0.559 (TP=71, FP=8, FN=104)
- **Previous (`9095c5f`):** P=0.987, R=0.880, F1=0.930 (TP=154, FP=2, FN=21)
- **Final (HEAD):** **P=0.994, R=0.954, F1=0.974** (TP=167, FP=1, FN=8)
- **Author-Order Accuracy (separate metric, multi-author verified docs):**
  - Previous (`9095c5f`): exact doc **19/20** (95.0%), pairwise **735/737** (99.7%)
  - **Final (HEAD):** exact doc **22/22** (100.0%), pairwise **800/800** (100.0%)
- **Verified Image-Based OCR PDF (`RW_006`, n=1):** **P=1.000, R=1.000, F1=1.000** (`['Ernesto COY FERRER']`).

## Observed Coverage Across All 112 Real PDFs (Reconciled from CSV)

- PDFs with ≥1 author: **`94` → `102` → `101`**
- Total extracted authors: **`395` → `472` → `479`**

## Remaining Verified Author Discrepancies

| Case | Pattern | TP | FP | FN | GT | Ext | Order OK |
|---|---|---:|---:|---:|---:|---:|---|
| RW_087 | `PATTERN_5_API_INDEX` | 4 | 1 | 1 | 5 | 5 | YES |
| RW_089 | `PATTERN_5_API_INDEX` | 5 | 0 | 7 | 12 | 5 | YES |
