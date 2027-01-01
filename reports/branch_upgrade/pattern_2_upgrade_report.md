# Pattern 2 Upgrade Report — Publisher-Hosted Platforms

- **Existing branch used:** `fix/publisher-hardening` *(Note: `feature/publisher-extractor` sits at Initial Commit `ed2cd36` without publisher modules; `fix/publisher-hardening` is the existing branch owning `app/publisher_crawler.py` and `app/publisher_public_sources.py`.)*
- **Initial commit:** `f82014d`
- **Final commit:** `8bca6c2`
- **Files modified:**
  - `app/publisher_crawler.py` — hard `pdf_downloaded < max_pdf_limit` cap, `seen_pdf_urls` dedup, HTML/JATS metadata keyword pre-filtering before downloading PDFs, per-record `pdf_downloaded`, `pdfs_checked_no_keyword_match`, and ISSN-scoped Europe PMC OA + NCBI EFetch `db=pmc` JATS XML fallback ahead of Crossref (lazy import so standalone branch stays decoupled; `OAI_PMH_DC` `PARTIAL_EXTRACTION` contract preserved).
  - `app/publisher_public_sources.py` — `parse_oai_dc_xml()` splits `<dc:creator>` on `;`, keeping clean person names in `name` and moving affiliation strings into `affiliations` (eliminates all 60 corrupted `SITE_068` rows).
- **Independent tests passed on `fix/publisher-hardening`:**
  - `python -m compileall -q app`: PASS
  - `tests/test_publisher_engine.py`: **8/8 PASS**
  - `tests/test_stage9_public_sources.py`: **6/6 PASS**
  - `tests/test_stage10_integration.py`: **3/3 PASS**
  - `tests/test_stage12_publisher_worker.py`: **5/5 PASS**
