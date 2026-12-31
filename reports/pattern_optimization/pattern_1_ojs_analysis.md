# Pattern 1 — OJS / PKP Analysis

## Baseline Metrics (57 sites)
- **Full Extraction:** 36 / 57 (**63.2%**)
- **Metadata-Only:** 3 / 57 (**5.3%**) — `SITE_023` (2 papers, 10 authors, 2 unassigned), `SITE_024` (1 paper, 1 author, 0 emails), `SITE_055` (9 papers, 4 authors, 3 unassigned)
- **Blocked / Restricted:** 9 / 57 (**15.8%**) — Cloudflare/403/Anubis PoW (`SITE_005`, `SITE_006`, `SITE_012`, `SITE_025`, `SITE_027`, `SITE_033`, `SITE_057`, `SITE_058`, `SITE_101`). Properly respected without bypassing.
- **No Matching Papers:** 6 / 57 (**10.5%**) — `SITE_077` (headache journal, 18 PDFs), `SITE_086` (food research, 0 PDFs), `SITE_089` (quality assurance, 14 PDFs), `SITE_090` (food sci, 20 PDFs), `SITE_093` (functional foods, 20 PDFs), `SITE_098` (food sci, 14 PDFs). Domain mismatch with `mental health`.
- **Failed:** 3 / 57 (**5.3%**) — `SITE_015` (unreachable `ConnectError`), `SITE_100` (unreachable `ConnectError`), `SITE_054` (HTTP 404).
- **Downloads & Cap Compliance:** `818` PDFs downloaded; **0 / 57 sites exceeded the 20-PDF cap** (`max=20`).
- **Output:** `278` downloaded & processed PDFs, `276` valid titles (2 missing), `906` authors (`3.26`/paper), **`335` matched emails (`37.0%`, `1.21`/paper)**, `404` unassigned emails, average `165.5s`/site.

## Findings & Improvements
- **Strength:** Pattern 1 is already the strongest and most accurate engine (`DIRECT_PDF` provenance, strict 20-PDF cap, zero duplicate articles, zero editorial emails, strong Unicode preservation).
- **Partial timeout classification fix:** `SITE_008` (`apuntesdepsicologia.es`) timed out after `1,867.83s` saving 3 papers (`SITE_TIMEOUT_PARTIAL_SAVED`) yet was labeled `FULL_EXTRACTION`. Fixed in `app/bulk_validation/extraction_validator.py` so timed-out partial runs are labeled `PARTIAL_EXTRACTION`.
- **Explicit no-match reasons:** 5 OJS sites (`SITE_077`, `SITE_089`, `SITE_090`, `SITE_093`, `SITE_098`) downloaded 14–20 PDFs with 0 matches and empty `failure_reason`. Now recorded explicitly via `CHECKED_<N>_PDFS_NO_KEYWORD_MATCH`.
- **Remaining OJS items to track (low risk, not rewritten):**
  - 2 missing titles (`SITE_028` article `/view/2`, `SITE_080` article `/view/11231`).
  - `SITE_023` & `SITE_055` had 2–3 unassigned emails that could not be attributed with high confidence (preserved honestly in `unassigned_emails`).
  - Non-regression verified live on `SITE_004` (`ejop.psychopen.eu`).
