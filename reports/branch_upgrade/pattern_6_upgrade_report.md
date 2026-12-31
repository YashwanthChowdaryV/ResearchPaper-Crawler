# Pattern 6 Upgrade Report — JavaScript-Rendered Platforms

- **Existing branch used:** `feature/javascript-international-platforms` *(contains `feature/javascript-rendered-crawler` `b97fd97`)*
- **Initial commit:** `a5f13a8`
- **Final commit:** `1a085fb`
- **Files modified:**
  - `app/js_crawler.py` — host-scoped Scholastica `/api/v1/articles?search=` results strictly to `start_host` (eliminating 20/20 cross-journal duplicate pollution between `SITE_036` and `SITE_042`; tracks `platform_wide_filtered_out`), added hard `pdf_downloaded < max_articles` download cap, added domain-stem brand pseudo-author guard (eliminating `SITE_047` `author_name="TherapyRoute"` and hotline email `pat@papyrus-uk.org`), and tagged explicit `extraction_mode` (`SCHOLASTICA_PUBLIC_API`, `DIRECT_PDF`, `PLAYWRIGHT_DOM`, `STATIC_HTTP_HTML`).
- **Independent tests passed on `feature/javascript-international-platforms`:**
  - `python -m compileall -q app`: PASS
  - `tests/test_javascript_engine.py`: **10/10 PASS** (20 scenarios)
