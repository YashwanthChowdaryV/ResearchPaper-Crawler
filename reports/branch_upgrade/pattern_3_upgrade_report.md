# Pattern 3 Upgrade Report — Custom HTML/PHP Archives

- **Existing branch used:** `fix/custom-archive-hardening` *(supersedes `feature/custom-html-php-archives` `f52bdf1`)*
- **Initial commit:** `82e4a16`
- **Final commit:** `5381a45`
- **Files modified:**
  - `app/custom_archive_crawler.py` — enforced hard `diagnostics["pdf_downloaded"] < max_pdf_limit` cap and `seen_pdf_urls` deduplication across **all 4 loops** (Mode A direct-PDF, Mode B HTML articles, Mode B inline cards, Mode B fallback PDFs), added pre-download metadata keyword filtering (HTML articles + inline cards), expanded Mode A and fallback-PDF keyword matching across the first 3 pages of PDF text instead of title only, added per-record `pdf_downloaded` and `pdfs_checked_no_keyword_match`.
- **Root cause addressed:** Original 99-site campaign downloaded `471` PDFs with only `7` processed because of missing download caps + title-only Mode A filtering + post-download filtering. Not a PDF parser failure.
- **Independent tests passed on `fix/custom-archive-hardening`:**
  - `python -m compileall -q app`: PASS
  - `tests/test_custom_archive_engine.py`: **15/15 PASS**
