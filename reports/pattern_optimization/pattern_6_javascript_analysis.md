# Pattern 6 — JavaScript-Rendered Platforms Analysis

## Baseline Metrics (6 sites)
- **Full Extraction:** 1 / 6 (**16.7%**) — `SITE_047` (`therapyroute.com`, **FALSE POSITIVE** — therapy directory, NOT academic journal!)
- **Metadata-Only:** 2 / 6 (**33.3%**) — `SITE_036` (`najp.us`, 20 recs, 54 authors, 0 emails) and `SITE_042` (`nzjp.scholasticahq.com`, 20 recs, 54 authors, 0 emails)
- **No Matching Papers:** 3 / 6 (**50.0%**) — `SITE_063` (`jaacapconnect.org`), `SITE_074` (`revistaneumologiapediatrica.com`), `SITE_105` (`abjournals.org/journals`)
- **Downloads:** **`0` PDFs downloaded**, yet `57` processed records (`40` Scholastica JSON API + `17` HTML metadata)!

## Root Causes Found
1. **100% cross-journal duplicate pollution (`20/20` overlap between `SITE_036` and `SITE_042`):** Scholastica's public endpoint `/api/v1/articles?search=mental+health` searches **platform-wide across all Scholastica journals**, returning papers from `houstonhealthlaw.scholasticahq.com`, `crisisjournal.org`, `ijpt.scholasticahq.com`, `gmr.scholasticahq.com`, `janzssa.scholasticahq.com` as if they belonged to both `najp.us` and `nzjp.scholasticahq.com`.
2. **Non-academic directory pseudo-author (`SITE_047` `therapyroute.com`):** Emitted `author_name="TherapyRoute"` and hotline email `pat@papyrus-uk.org`, causing a false `FULL_EXTRACTION`.
3. **Conflated extraction provenance:** `SITE_047` (`STATIC_HTTP_HTML`, 0 PDFs) was reported as `DIRECT_WEBSITE`, and `SITE_036`/`SITE_042` (`SCHOLASTICA_PUBLIC_API`) were reported as `METADATA_ONLY_FALLBACK`.
4. **Missing hard PDF download cap** inside the article processing loop of `app/js_crawler.py`.

## Fixes Implemented (`app/js_crawler.py` & `app/bulk_validation/extraction_validator.py`)
- **Host-scoping Scholastica API results:** Filtered `/api/v1/articles?search=` records strictly to the requested journal's canonical host (`platform_wide_filtered_out` tracked in diagnostics). Eliminates 100% of cross-journal duplicate pollution!
- **Explicit provenance labels:** Tagged records as `SCHOLASTICA_PUBLIC_API`, `EMBEDDED_JS_JSON`, `DIRECT_HTML`, or `DIRECT_PDF`.
- **Site/brand pseudo-author guard:** Strips extracted author entries whose normalized name equals the website's own domain stem (e.g. `"TherapyRoute"` on `therapyroute.com`), moving unattributed emails into `unassigned_emails`.
- **Hard PDF download cap:** Guarded `download_pdfs and pdf_cands and diagnostics["pdf_downloaded"] < max_articles`.
