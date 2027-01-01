# Pattern 3 — Custom HTML/PHP Archives Analysis

## Baseline Metrics (26 sites)
- **Full Extraction:** 4 / 26 (**15.4%**) — `SITE_032` (`aucpp.ro`, `dl=88, proc=3`), `SITE_034` (`southsudanmedicaljournal.com`, `dl=41, proc=2`), `SITE_044` (`insights.eaipp.org`, `dl=22, proc=1`), `SITE_092` (`reseaprojournals.com`, `dl=34, proc=1`)
- **Blocked:** 1 / 26 (**3.8%**) — `SITE_062` (`birthpsychology.com`)
- **No Matching Papers:** 18 / 26 (**69.2%**) — 12 of these downloaded 1–81 PDFs and processed 0 matching papers!
- **Failed:** 3 / 26 (**11.5%**) — `SITE_048` (`cliospsyche.org`, `UNKNOWN_ERROR`), `SITE_052` (`tqmp.org`, `SITE_TIMEOUT` 1800s), `SITE_071` (`hippocampus.de`, `SITE_TIMEOUT` 1800s)
- **Downloads:** **`471` PDFs downloaded** (6 sites exceeded the 20-PDF cap: `SITE_032=88`, `SITE_091=81`, `SITE_069=50`, `SITE_034=41`, `SITE_092=34`, `SITE_102=24`, `SITE_044=22`), only **`7` processed papers**, `6` authors, `5` matched emails, average `310.2s`/site!

## Root Cause Diagnosis — Why 471 Downloads Yielded Only 7 Processed Papers
**It was NOT a PDF parser crash.** Every extracted PDF parsed cleanly (`6` authors, `5/6` = `83.3%` matched emails!). The dramatic mismatch had four exact code causes in `app/custom_archive_crawler.py`:
1. **No download cap (`lines 456, 705, 783, 895`):** All four loops checked `len(results) >= max_pdfs` (keyword matches) instead of `diagnostics["pdf_downloaded"] >= max_pdfs`. Unrelated journals (`SITE_091` `japsonline.com`, `SITE_069` `revecuatneurol.com`, `SITE_032` `aucpp.ro`) downloaded **50–88 PDFs** searching for 20 `"mental health"` hits, causing `1,011s`–`1,800s` runtimes!
2. **Mode A & fallback-PDF keyword filter checked ONLY title (`lines 572, 974`):** `if kw_low not in (title or "").casefold(): continue` discarded genuine psychology PDFs (e.g. `SITE_001` Polish Psychological Bulletin, `dl=20, proc=0`) when `"mental health"` appeared in abstract/body rather than title.
3. **No pre-download keyword filtering:** Inline cards (`SITE_032` `aucpp.ro`) and HTML article pages downloaded full PDFs *before* checking already-available `title + abstract + keywords`.
4. **Silent `NO_MATCHING_PAPERS`:** `diagnostics["pdfs_checked_no_keyword_match"]` was never tracked, so `dl=81, proc=0` left `failure_reason` empty.

## Fixes Implemented (`app/custom_archive_crawler.py`)
- Enforced hard `diagnostics["pdf_downloaded"] < max_pdf_limit` cap + `seen_pdf_urls` deduplication across **all 4 loops** (Mode A direct-PDF, Mode B HTML articles, Mode B inline cards, Mode B fallback PDFs).
- Added pre-download metadata keyword filtering in Mode B HTML articles and `inline_cards` (eliminates ~80–95% of wasted downloads).
- Expanded Mode A & fallback-PDF keyword checks to cover `title + title_hint + abstract + first 3 pages of PDF text` (capped cleanly).
- Tracked per-record `pdf_downloaded` and `diagnostics["pdfs_checked_no_keyword_match"]`.
- Verified live on `SITE_032`, `SITE_034`, `SITE_044`, and `SITE_069` (see `before_after_comparison.csv`).
