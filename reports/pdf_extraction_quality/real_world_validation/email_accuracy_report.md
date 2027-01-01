# Email Detection & Author-Email Association Report

Email **detection** (finding published emails) and **author-email association** (linking each email to the right author without guessing) are reported **independently**.

## 1. Email Detection (Verified Native/Mixed PDFs, n=28)

- Baseline (`7c64168`): P=0.977, R=1.000, F1=0.988 (TP=42, FP=1, FN=0)
- Previous (`9095c5f`): P=0.977, R=1.000, F1=0.988 (TP=42, FP=1, FN=0)
- **Final (HEAD):** **P=0.977, R=1.000, F1=0.988** (TP=42, FP=1, FN=0)
  - Single apparent FP: `di@bet.es` in `RW_004` (`13a7e1df`) — a study acronym printed in the PDF that was **correctly left unassigned**.

## 2. Author-Email Association (Verified Native/Mixed PDFs, n=28)

- Previous (`9095c5f`): P=0.939, R=0.738, F1=0.827 (TP=31, FP=2, FN=11)
- **Final (HEAD):** **P=1.000, R=0.976, F1=0.988** (TP=41, FP=0, FN=1)

## 3. Observed Coverage Across All 112 Real PDFs (Reconciled from CSV)

- Matched / found author emails: **`95/139` → `108/139` → `117/139` (84.2%)**
- Editorial emails flagged & excluded from author assignment: **`2`**

## 4. Per-Document Verified Email Discrepancies

| Case | Detect TP/FP/FN | Assoc TP/FP/FN | Extra Emails | Missed Emails | Wrong Pairs | Missed Pairs |
|---|---|---|---|---|---|---|
| RW_004 | 1/1/0 | 1/0/0 | `di@bet.es` | `` | `` | `` |
| RW_089 | 1/0/0 | 0/0/1 | `` | `` | `` | `('s yla herttuala', 'seppo.ylaherttuala@uef.fi')` |
