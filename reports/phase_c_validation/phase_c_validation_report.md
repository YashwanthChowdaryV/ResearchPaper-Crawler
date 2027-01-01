# Phase C — Targeted Live End-to-End Revalidation Report (All Six Crawler Patterns)

- **Branch:** `integration/pattern-6-international`
- **Validated code commit:** `0052d34` (Phase B)
- **Run timestamp:** `2026-12-31T17:30Z` – `17:54Z` (`23m 53s` wall-clock)
- **Keyword:** `"mental health"`
- **Caps & isolation:** `max_pdfs=10`, `max_pages=3`, `site_timeout=240s`, `persist_to_firestore=False`, isolated temp PDF directory, all 4 profile stores redirected to temp dir
- **Runner:** `scripts/run_phase_c_validation.py`
- **Artifacts:** `phase_c_site_summary.csv`, `phase_c_pattern_summary.csv`, `phase_c_authors_11col.csv`, `phase_c_results.json`

---

## 1. Executive Summary

- **30 representative websites tested (5 per pattern across all 6 patterns)**, including **10 distinct Pattern 4 & Pattern 5 platforms** missing from the earlier 99-site `100plus_validation` campaign.
- **Download-cap violations:** **`0 / 30`** (both reported `pdfs_downloaded` and actual `disk_pdfs_written` ≤ `10` on every site — eliminating the earlier `88`, `58`, `41`, `24`, `22` PDF over-downloads).
- **CSV schema & provenance:** Exact **11-column `export_clean_csv.CSV_COLUMNS`** verified (`656` author rows, `144` unique article URLs, `0` empty titles, `0` mismatched keywords).
- **Total yield:** `145` processed records, `145` valid titles, `645` authors extracted, `253` published emails detected, `81` matched author-email pairs, `172` unassigned emails, `1` timeout (`API_04` `helda.helsinki.fi`), `0` crashes.
- **Strongest pattern:** **Pattern 4 — Medical Repositories (`PATTERN_4_MEDICAL_REPOSITORY`)** — `5/5` sites yielded records (`4 FULL_EXTRACTION`, `1 PARTIAL_NO_EMAIL`), `50/50` titles, `305` authors, `21/30` matched emails, `0` timeouts/errors.
- **Weakest pattern:** **Pattern 3 — Custom HTML/PHP Archives (`PATTERN_3_CUSTOM_ARCHIVE`)** — only `2` matching articles, `2` authors, and `2/2` matched emails from `22` downloaded PDFs (**9.1% conversion**). Bottleneck: blind sequential PDF downloads without HTML row-level keyword pre-filtering, plus archive-vs-issue misclassification on `SITE_071`.
- **Zero mutations to repository data:** `data/adapter_profiles.json` SHA-256 unchanged (`9F2D303BE5B0189D0FD6E04F0261EF17C6636DDCAEBBF39B1E98760A13623556`). Zero real Firestore writes.

---

## 2. Per-Pattern Results

| Pattern | Sites | Full | Partial | Blocked | No Match | Fail/Timeout | Discovered | DL (Disk) | Cap Viol. | Records | Titles | Authors | Pub. Emails | Matched | Unassigned | OCR | Avg Time | Timeouts | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PATTERN_1_OJS` | 5 | 3 | 1 | 1 | 0 | 0 | 178 | 35 (21) | 0 | 16 | 16 | 86 | 184 | 25 | 159 | 0 | 72.49s | 0 | 0 |
| `PATTERN_2_PUBLISHER` | 5 | 1 | 1 | 0 | 3 | 0 | 641,885 | 0 (0) | 0 | 13 | 13 | 65 | 3 | 3 | 0 | 0 | 27.84s | 0 | 0 |
| `PATTERN_3_CUSTOM_ARCHIVE` | 5 | 2 | 0 | 1 | 2 | 0 | 449 | 22 (22) | 0 | 2 | 2 | 2 | 2 | 2 | 0 | 0 | 23.66s | 0 | 0 |
| `PATTERN_4_MEDICAL_REPOSITORY` | 5 | 4 | 1 | 0 | 0 | 0 | 2,537,475 | 17 (17) | 0 | 50 | 50 | 305 | 30 | 21 | 9 | 0 | 52.67s | 0 | 0 |
| `PATTERN_5_API_INDEX` | 5 | 2 | 2 | 0 | 0 | 1 | 6,633,765 | 0\* (14) | 0 | 40 | 40 | 138 | 21 | 19 | 2 | 0 | 58.56s | 1 | 1 |
| `PATTERN_6_JAVASCRIPT` | 5 | 1 | 2 | 0 | 2 | 0 | 43 | 10 (10) | 0 | 24 | 24 | 49 | 13 | 11 | 2 | 0 | 50.81s | 0 | 0 |
| **Total** | **30** | **13** | **7** | **2** | **7** | **1** | **9,813,795** | **84 (84)** | **0** | **145** | **145** | **645** | **253** | **81** | **172** | **0** | **47.67s** | **1** | **1** |

*\*Metric bug discovered:* `ApiIndexCrawler` downloaded **14 PDFs to disk** (`API_02`: 2, `API_03`: 10, `API_04`: 1, `API_05`: 1), but `enrich_from_local_pdf()` does not set `pdf_downloaded=True` or `pdf_info["local_path"]` on the returned record, so `site_test_runner.py` counted `pdfs_downloaded=0`.

*(Note on `PATTERN_1_OJS` `dl=35 (disk=21)`: SHA-256 deduplication stores identical files once on disk.)*

---

## 3. Site-Level Results & Comparison vs. `100plus_validation`

| Site ID | Pattern | Baseline (`100plus_validation`, `max_pdfs=20`) | Phase C (`max_pdfs=10`) | Key Observation |
|---|---|---|---|---|
| `SITE_003` | OJS | `FULL`, dl=20, rec=9, auth=41, em=29, un=343, 143.78s | `FULL`, dl=10 (disk=5), rec=4, auth=19, em=15/172, un=157, 80.47s | 1 conference-proceedings PDF (`article/view/45467`) drives 157 legitimate unassigned emails. |
| `SITE_004` | OJS | `FULL`, dl=10, rec=6, auth=18, em=6, 122.27s | `FULL`, dl=5 (disk=5), rec=4, auth=14, em=4/4, 71.45s | Clean & 1.7× faster. |
| `SITE_007` | OJS | `FULL`, dl=20, rec=8, auth=52, em=8, 124.67s | `FULL`, dl=10 (disk=6), rec=6, auth=35, em=6/6, 83.16s | Clean & 1.5× faster. |
| `SITE_023` | OJS | `METADATA_ONLY`, dl=20, rec=2, auth=10, em=0, 437.88s | `PARTIAL_NO_EMAIL`, dl=10 (disk=5), rec=2, auth=18, em=0/2, 119.89s | **3.7× faster**, +8 authors recovered; 2 unassigned emails remain. |
| `SITE_012` | OJS | `BLOCKED`, HTTP 403, 0s | `BLOCKED`, HTTP 403, 7.48s | Honest restriction classification preserved. |
| `SITE_002` | Publisher | `FULL`, **dl=58**, rec=1, auth=6, em=1, 219.19s | `NO_MATCHING_PAPERS`, dl=0, disc=37, 64.89s | Cap violation eliminated; HTML pre-filter skipped non-matching articles within `max_pages=3`. |
| `SITE_085` | Publisher | `NO_MATCH`, **dl=24**, 173.97s | `NO_MATCHING_PAPERS`, dl=0, disc=12, 40.41s | Cap violation eliminated; 4.3× faster. |
| `SITE_096` | Publisher | `NO_MATCH`, dl=5, 35.33s | `NO_MATCHING_PAPERS`, dl=0, disc=3, 10.19s | 3.5× faster, zero wasted PDF downloads. |
| `SITE_039` | Publisher | `METADATA_ONLY`, dl=0, rec=20, auth=128, em=0, 5.81s | `PARTIAL_METADATA_ONLY`, dl=0, rec=10, auth=55, em=0, 4.03s | Honest `HTTP_403_BLOCKED` on direct access; Crossref fallback active. |
| `SITE_026` | Publisher | `METADATA_ONLY`, dl=0, rec=20, auth=39, em=0, 5.78s | **`FULL`**, dl=0, rec=3, auth=10, **em=3/3**, 19.70s | **Upgraded:** honest `ANTI_BOT_CHALLENGE` on direct access; JATS/public fallback recovered matched emails! |
| `SITE_032` | Custom | `FULL`, **dl=88**, rec=3, auth=3, em=2, 277.03s | `FULL`, **dl=1** (disk=1), rec=1, auth=1, em=1/1, **6.31s** | Cap violation eliminated; **44× faster**. |
| `SITE_034` | Custom | `FULL`, **dl=41**, rec=2, auth=1, em=1, 258.69s | `NO_MATCHING_PAPERS`, dl=10 (disk=10), 56.50s | Cap-vs-recall tradeoff: matching papers sit past #10 without HTML pre-filter. |
| `SITE_044` | Custom | `FULL`, **dl=22**, rec=1, auth=1, em=1, 95.36s | `FULL`, **dl=1** (disk=1), rec=1, auth=1, em=1/1, 36.77s | Cap violation eliminated; **2.6× faster**. |
| `SITE_048` | Custom | `FAILED`, `UNKNOWN_ERROR`, 9.45s | `BLOCKED`, `HTTP_403_BLOCKED`, 4.94s | Fixed misclassification; honestly respects server 403. |
| `SITE_052` | Custom | `FAILED`, `SITE_TIMEOUT`, 1800.02s | `NO_MATCHING_PAPERS`, dl=10 (disk=10), **13.80s** | **130× faster**; see Section 4 root-cause audit. |
| `REPO_01` | Repository | *Missing from baseline* | `FULL`, dl=0, rec=10, auth=50, em=9/10, 9.94s | `JATS_XML` full-text extraction without PDF download. |
| `REPO_02` | Repository | *Missing from baseline* | `FULL`, dl=0, rec=10, auth=57, em=3/4, 134.03s | `JATS_XML` extraction; slow per-record XML fetches. |
| `REPO_03` | Repository | *Missing from baseline* | `FULL`, dl=6, rec=10, auth=89, em=1/4, 33.05s | `EUROPE_PMC_REST` + medRxiv PDFs. |
| `REPO_04` | Repository | *Missing from baseline* | `FULL`, dl=10, rec=10, auth=56, em=8/10, 54.89s | `ZENODO_REST_API` + direct PDFs (triggered ~37s RapidOCR cold init). |
| `REPO_05` | Repository | *Missing from baseline* | `PARTIAL_NO_EMAIL`, dl=1, rec=10, auth=53, em=0/2, 31.42s | Multi-source (`EUROPE_PMC_REST` + `PREPRINTS_ORG_SUBJECT_HTML` + `RSS`). |
| `API_01` | API Index | *Missing from baseline* | `PARTIAL_METADATA_ONLY`, dl=0, rec=10, auth=53, em=0, 7.17s | `PUBMED_EFETCH_XML`. |
| `API_02` | API Index | *Missing from baseline* | `FULL`, dl=0\* (disk=2), rec=10, auth=27, em=5/6, 17.23s | `OPENALEX_API` + OA PDF enrichment. |
| `API_03` | API Index | *Missing from baseline* | `FULL`, dl=0\* (disk=10), rec=10, auth=31, em=14/15, 16.67s | `ARXIV_ATOM` + direct OA PDFs (strongest email rate: 93% matched). |
| `API_04` | API Index | *Missing from baseline* | **`TIMEOUT`**, dl=0\* (disk=1), rec=0, 240.64s | Hung during synchronous `enrich_from_local_pdf()` on a DSpace 7 PDF! |
| `API_05` | API Index | *Missing from baseline* | `PARTIAL_METADATA_ONLY`, dl=0\* (disk=1), rec=10, auth=27, em=0, 11.09s | `HAL_API`. |
| `SITE_036` | JS | `METADATA_ONLY`, dl=0, rec=20, auth=54, em=0, 2.36s | `PARTIAL_METADATA_ONLY`, dl=0, rec=4, auth=16, em=0, 1.86s | Fast `JS_JSON_API` discovery; only 4 keyword matches returned. |
| `SITE_042` | JS | `METADATA_ONLY`, dl=0, rec=20, auth=54, em=0, 2.61s | **`FULL`**, dl=10 (disk=10), rec=10, auth=33, **em=11/12**, 144.38s | **Major upgrade:** PDF download + author-email matching now succeeds live! |
| `SITE_047` | JS | `FULL`, dl=0, rec=17, auth=4, em=1, 71.25s | `PARTIAL_INCOMPLETE`, dl=0, rec=10, auth=0, em=0/1, 71.09s | First 10 URLs are directory/guide pages (`Articles about Addiction`, etc.) without authors. |
| `SITE_063` | JS | `NO_MATCH`, disc=0, 25.83s | `NO_MATCHING_PAPERS`, disc=0, 22.48s | Unchanged. |
| `SITE_105` | JS | `NO_MATCH`, disc=1, 14.36s | `NO_MATCHING_PAPERS`, disc=1, 14.23s | Unchanged. |

---

## 4. Deep Investigation: `SITE_052` (`tqmp.org`) and `SITE_071` (`hippocampus.de`)

`NO_ARTICLES` / `NO_MATCHING_PAPERS` must NOT be treated as "no articles on the site":

1. **`SITE_052` (`https://www.tqmp.org/RegularArticles.html`):**
   - HTTP 200 (`308,151` chars), exposes **346 individual article PDFs** AND individual `"Full information"` HTML pages (e.g. `vol22-3/p119/index.html`, which lacks `citation_*` / `DC.*` meta tags).
   - In the full archive HTML text: `'mental health'` = **0**, `'mental'` = **11**, `'clinical'` = **9**, `'psychology'` = **8**, `'anxiety'` = **2**, and `48` entries contain `mental`/`health`/`psych`.
   - **Verdict:** Genuine keyword mismatch for exact `"mental health"`, **masked by blind sequential PDF downloading** (`p119.pdf`.. first 10 tutorials without reading row titles/context first). Phase B guardrails reduced runtime from `1,800.02s` → `13.80s`.

2. **`SITE_071` (`https://www.hippocampus.de/Archiv.12256.html`):**
   - HTTP 200 (`59,386` chars), exposes **5 giant multi-MB PDFs** (`/media/316/cms_65574285f05c4.pdf` = `22.7 MB`, `cms_657c1d4f61927.pdf` = `17.2 MB`, etc.) **alongside 15 HTML issue links** (`1|2026` → `2026-1.65787.html`, `2|2026`, ..., `2024`).
   - Probing `2026-1.65787.html` directly confirmed **28 PDF links**: **26 individual `[Volltext (pdf)]` articles**, 1 unlabeled PDF, and 1 full-issue PDF (`Download der gesamten Ausgabe >>`).
   - German neurology/rehabilitation content (`neuro`: 35, `rehabilitation`: 11, `psych`: 2, `mental health`: 0).
   - **Verdict:** **Real discovery-classification bug** — `CustomArchiveCrawler` treats `Archiv.12256.html` as a flat `DIRECT_PDF_TABLE` and downloads the giant index PDFs instead of traversing the HTML issue links.

---

## 5. Provenance Preservation Through 11-Column CSV Export

Verified directly against `phase_c_authors_11col.csv` (`export_clean_csv.CSV_COLUMNS`, 11 columns, `656` rows):

- **`title_source` distribution:** `EUROPE_PMC_REST` (132), `JATS_XML` (112), `HTML_CITATION` (73), `ZENODO_REST_API` (56), `CROSSREF_API` (55), `PUBMED_EFETCH_XML` (53), `PDF_LAYOUT` (43), `ARXIV_ATOM` (31), `OPENALEX_API` (27), `HAL_API` (27), `JS_JSON_API` (16), `PREPRINTS_ORG_SUBJECT_HTML` (10), `JS_HTML_METADATA` (10), `NCBI_PMC_JATS_XML` (5), `JSON_LD` (4), `HTML_CARD` (1), `PREPRINTS_ORG_RSS` (1).
- **`author_source` distribution:** `EUROPE_PMC_REST` (132), `JATS_XML` (117), `HTML_CITATION` (68), `ZENODO_REST_API` (56), `CROSSREF_API` (55), `PUBMED_EFETCH_XML` (53), `JS_HTML_METADATA` (33), `ARXIV_ATOM` (31), `OPENALEX_API` (27), `HAL_API` (27), `PDF_LAYOUT` (19), `JS_JSON_API` (16), `""` (11 — unauthored guide pages), `PREPRINTS_ORG_SUBJECT_HTML` (10), `HTML_CARD` (1).
- **`PDF_OCR`:** **0** of the 145 live records fell back to `PDF_OCR` (though RapidOCR cold-initialized inside `REPO_04` `zenodo.org`, adding ~37s). End-to-end `PDF_OCR` provenance preservation in CSV export remains covered by `tests/test_phase_a_release_smoke.py` and `tests/test_pdf_ocr_quality.py`.

---

## 6. Weakest Pattern & Bottleneck Analysis

- **Weakest pattern:** **`PATTERN_3_CUSTOM_ARCHIVE`**
  - Only `2` extracted articles, `2` authors, and `2` matched emails from `22` PDFs downloaded across 5 sites (**9.1% conversion**).
  - **Root bottlenecks:** (1) Mode A downloads PDFs blindly without pre-filtering row/caption text; (2) `SITE_071` archive index is misclassified as `DIRECT_PDF_TABLE` instead of following HTML issue links; (3) cap-vs-recall tradeoff on `SITE_034` when matching articles sit beyond PDF #10; (4) honest `HTTP_403_BLOCKED` on `SITE_048`.
- **Secondary bottleneck (`PATTERN_5_API_INDEX`):**
  - `app/api_fulltext_resolver.py:276-277` executes `enrich_from_local_pdf()` synchronously on the event loop without `asyncio.wait_for(asyncio.to_thread(...), timeout=settings.pdf_processing_timeout_seconds)`, causing `API_04` (`helda.helsinki.fi`) to hang for `240.64s`, and fails to flag `pdf_downloaded=True` / `pdf_info["local_path"]` on enriched records.

---

## 7. Recommended Next Steps (Phase D)

1. **Fix `app/api_fulltext_resolver.py` (Pattern 5):** Run `enrich_from_local_pdf()` in `asyncio.wait_for(asyncio.to_thread(...), timeout=settings.pdf_processing_timeout_seconds)` and set `pdf_downloaded=True` + `pdf_info["local_path"]` so DSpace 7 PDFs cannot stall a crawl and download counts stay accurate.
2. **Improve `app/custom_archive_crawler.py` Mode A (Pattern 3):**
   - Prefer HTML issue traversal when an archive page has both HTML issue links and multi-MB PDF links (fixes `SITE_071`).
   - Add row/surrounding-text keyword pre-filtering before downloading direct PDFs when captions contain titles (improves `SITE_052` / `SITE_034` recall without breaking `max_pdfs`).
3. **Filter directory/navigation pages in `SITE_047` (Pattern 6):** Exclude generic `"Articles about ..."`, emergency-number directories, and non-article listings before applying `max_articles`.
4. **Repository hygiene (awaiting user approval):** Untrack `data/adapter_profiles.json` (`git rm --cached`) and add `data/adapter_profiles.json` and `data/js_pdfs/` to `.gitignore`; review the 655 tracked PDFs in `data/pdfs/`.
5. **Multilingual OCR gap:** Add optional offline Cyrillic/Arabic RapidOCR recognition models to improve `RW_008`-style scanned PDFs and non-Latin titles.

---

## 8. Safety Verification

- Zero new branches created; nothing pushed; `main` untouched at `dd430e9`.
- Zero historical pattern branches modified.
- Zero real Firestore writes (`persist_to_firestore=False` + `NullFirestoreStore`).
- `data/adapter_profiles.json` unchanged (`SHA-256: 9F2D303BE5B0189D0FD6E04F0261EF17C6636DDCAEBBF39B1E98760A13623556`).
- All HTTP 403 / anti-bot gates (`SITE_012`, `SITE_026`, `SITE_039`, `SITE_048`) honestly classified and never bypassed.
