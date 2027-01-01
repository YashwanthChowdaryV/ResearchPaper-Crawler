# Pattern 2 — Publisher-Hosted Platforms Analysis

## Baseline Metrics (10 sites)
- **Full Extraction:** 1 / 10 (**10.0%**) — `SITE_002` (`termedia.pl`, `dl=58, proc=1, authors=6, emails=1`)
- **Metadata-Only:** 6 / 10 (**60.0%**) — 5 Crossref fallbacks (`SITE_026` Hogrefe, `SITE_039` JNS, `SITE_064` Ingenta, `SITE_082` SPC, `SITE_094` Medwin) + 1 OAI-PMH fallback (`SITE_068` Via Medica)
- **No Matching Papers:** 3 / 10 (**30.0%**) — `SITE_085` (`ejfa.pensoft.net`, `dl=24`), `SITE_096` (`thescipub.com/aji`, `dl=5`), `SITE_104` (`sciltp.com/journals/ijctm`, `dl=15`). Non-mental-health topics.
- **Downloads:** `102` total (`SITE_002=58` and `SITE_085=24` **both exceeded the 20-PDF cap!**).
- **Output:** `121` processed records (`1` `DIRECT_PDF`, `100` `CROSSREF_FALLBACK`, `20` `OAI_PMH_DC`), `401` authors, **`1` matched email (`0.2%`)**.

## Root Causes Found
1. **PDF download cap bug (`app/publisher_crawler.py`):** Checked `len(results) >= max_pdfs` (keyword matches), NOT `diagnostics["pdf_downloaded"] >= max_pdfs`. Caused `SITE_002` to download **58 PDFs** and `SITE_085` to download **24 PDFs**.
2. **Wasted PDF downloads before keyword check:** Downloaded & parsed PDFs even when HTML `citation_title`/`abstract`/`keywords` already excluded `"mental health"`.
3. **Corrupted `<dc:creator>` author names on `SITE_068` (`app/publisher_public_sources.py`):** OAI-PMH Dublin Core packs `"Surname, Name; Department of..., Hospital..."` inside `<dc:creator>`, producing **all 60 suspicious author-name rows** in the entire campaign.
4. **Zero-email Crossref fallback:** `_try_public_api_fallback` went straight to Crossref Works API (which never publishes author emails) instead of first checking official ISSN-scoped **Europe PMC OA + NCBI EFetch `db=pmc` JATS XML**.

## Fixes Implemented
- Enforced hard `diagnostics["pdf_downloaded"] < max_pdf_limit` cap + `seen_pdf_urls` deduplication in `app/publisher_crawler.py`.
- Added HTML/JATS metadata keyword pre-filtering before downloading PDFs.
- Added per-record `parsed["pdf_downloaded"] = bool(pdf_info)` and `diagnostics["pdfs_checked_no_keyword_match"]`.
- Fixed `parse_oai_dc_xml()` in `app/publisher_public_sources.py` to split `<dc:creator>` on `;`, storing clean author names in `name` and affiliation text separately in `affiliations`.
- Upgraded `_try_public_api_fallback()` to try official ISSN-scoped `fetch_public_journal_api_fallback()` (Europe PMC OA + NCBI EFetch `db=pmc` JATS XML) before falling back to `CROSSREF_METADATA`. Preserved existing `PARTIAL_EXTRACTION` contract expected by `tests/test_stage10_integration.py` for `OAI_PMH_DC` while `extraction_validator.py` classifies zero-email/zero-PDF OAI-PMH records honestly as `METADATA_ONLY`.
