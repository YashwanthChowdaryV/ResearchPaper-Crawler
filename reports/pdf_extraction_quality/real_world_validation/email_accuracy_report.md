# Email Accuracy Report — Real-World Validation

Email **detection** (finding published author emails anywhere in the PDF) and **author-email association** (linking an email to the right author without guessing) are measured **separately**. Not all authors are expected to have published emails.

## Verified Ground-Truth Metrics (Native/Mixed PDFs, n=28)

- **Email Detection (Baseline `7c64168`):** P=0.977, R=1.000, F1=0.988 (TP=42, FP=1, FN=0)
- **Email Detection (Post-fix HEAD):** **P=0.977, R=1.000, F1=0.988** (TP=42, FP=1, FN=0)
  - Note: single apparent FP is `di@bet.es` in `RW_004` (`13a7e1df`) — a real study acronym/address printed in the PDF that was **correctly left unassigned** (`unassigned_emails`), never attached to an author.
- **Author-Email Association (Post-fix HEAD):** **P=0.939, R=0.738, F1=0.827** (TP=31, FP=2, FN=11)
  - Note: baseline CSV did not record explicit `(author, email)` pairs; post-fix audit confirms **precision = 0.939**.

## Observed Coverage Across All 112 Real PDFs

- Matched / found author emails rose from **95/139 (68.3%) → 108/139 (77.7%, +13 matched pairs)**.
- **Pattern 2 (Publisher):** **10/10 (100.0%)** matched.
- **Pattern 4 (Medical Repository):** **16/35 (45.7%) → 26/35 (74.3%)**.
- **Pattern 6 (JavaScript):** **14/19 (73.7%) → 16/19 (84.2%)**.
- **Pattern 1 (OJS):** **16/20 (80.0%) → 17/20 (85.0%)**.
- Editorial emails cleanly flagged and excluded from author matching: **2** (`redaccion@revistaaen.es` in `RW_014`, `support@camdiab.com` in `RW_091`).

## Per-Document Email Discrepancies (Verified Subset)

| Case | Detect TP/FP/FN | Assoc TP/FP/FN | Extra Emails | Wrong Pairs |
|---|---|---|---|---|
| RW_002 | 1/0/0 | 0/0/1 | `` | `` |
| RW_004 | 1/1/0 | 1/0/0 | `di@bet.es` | `` |
| RW_012 | 3/0/0 | 0/1/3 | `` | `('universitaria de envigado', 'blancamiriam@gmail.com')` |
| RW_037 | 1/0/0 | 0/0/1 | `` | `` |
| RW_070 | 3/0/0 | 2/0/1 | `` | `` |
| RW_078 | 8/0/0 | 6/0/2 | `` | `` |
| RW_087 | 1/0/0 | 0/1/1 | `` | `('biomed central', 'mikko.honkasalo@nurmijarvi.fi')` |
| RW_089 | 1/0/0 | 0/0/1 | `` | `` |
| RW_105 | 2/0/0 | 1/0/1 | `` | `` |
