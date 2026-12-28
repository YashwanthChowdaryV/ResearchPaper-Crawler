# Preprints.org Extraction Analysis (Stage 3 Deep Extraction Upgrade)

**Branch:** `feature/preprints-org-deep-extraction` (branched from `feature/medical-repository-enhancements` at `841e30b`)  
**Date:** 2026-12-28  
**Policy:** Strictly respects `robots.txt` (`Disallow: /search*`) and Akamai Bot Manager gates. Zero bypassing, zero retries against blocked endpoints, zero Firestore writes (`persist_to_firestore=False`).

---

## 1. Observed Website Architecture & Deep Reconnaissance

Full Stage 1 reconnaissance details are documented in [preprints_org_deep_reconnaissance.md](file:///c:/ojs_academic_crawler/reports/preprints_org_deep_reconnaissance.md).

- **Frontend / CMS:** Nuxt.js SSR (`@nuxtjs/sitemap v7.0.1`).
- **`robots.txt` (`https://www.preprints.org/robots.txt`, HTTP 200):**
  - Explicitly **disallows:** `/search*`, `/generate-captcha*`, `/manuscript/peer/reviewed/article*`, `/manuscriptcitation*`.
  - Declares sitemap: `https://www.preprints.org/sitemap_index.xml`.
  - Therefore, `/search*` is **never scraped**.
- **Access gates observed honestly (not bypassed):**
  - Individual manuscript detail pages (`/manuscript/YYYYMM.NNNN/vN`) return a `2,663`-byte Akamai Bot Manager HTML challenge (`/_sec/akamai-logo.svg`, `ak_bmsc`, `bm-verify`) to Chrome UA, or HTTP 404 (`application/json`) to bot UA.
  - `/manuscript/.../download` returns a `2,703`-byte Akamai HTML challenge (`is_pdf=False`) or HTTP 404 (`application/json`). Strictly rejected as `ANTI_BOT_CHALLENGE` / `HTTP_404` — **never counted as a downloaded PDF**.
- **Key structural findings:**
  - **Aliased RSS feeds:** `/rss/newest.xml`, `/rss/medicine-and-pharmacology.xml`, and `/rss/biology-and-life-sciences.xml` returned identical `118,645`-byte payloads → `PreprintsOrgDeepAdapter` fetches `newest.xml` once and caches it.
  - **Static subject pagination:** `?page=2` on `/subject/browse/medicine-and-pharmacology` returns identical 20 SSR cards (`overlap=20, p2_new=0`) → pagination stops cleanly on repeat.
  - **Gzipped subject sitemaps:** `medicine_and_pharmacology.xml.gz` (`127 KB` gz) yields `25,893` manuscript URLs (including `/v2+` versions) and zero `.pdf` URLs.

## 2. Official Public Sources Verified & Integrated (Provenance Order)

| Priority | Source | Endpoint | Data Extracted |
|---:|---|---|---|
| 1 | **Subject Browse HTML** | `/subject/browse/{slug}` (SSR HTML, visited-page cache) | Title, ordered authors, abstract, categories, DOI, version URL |
| 2 | **RSS 2.0 Newest Feed** | `/rss/newest.xml` (fetched once & cached) | Title, link, `pubDate`, categories, abstract, canonical ID (authors omitted in RSS 2.0) |
| 3 | **Europe PMC PPR API** | `SRC:PPR AND PUBLISHER:"Preprints.org"` (`149` neurology hits!) | Title, ordered authors, abstract, ORCIDs, `versionNumber`, **`versionList`** (`v1`–`vN` dates & IDs) |
| 4 | **Crossref REST API** | `prefix:10.20944` + cached `/works/{doi}` | JATS abstract, license, `posted`/`created` dates, `.v1`/`.v2`/`.v3` DOIs, `relation.is-preprint-of` (`published_version_doi`) |
| 5 | **OpenAlex API** | `https://api.openalex.org/works/doi:{doi}` (no key) | **Institutional affiliations**, ORCIDs, `is_oa`, and **separately labeled `published_version_pdf_url`** |
| 6 | **Gzipped Subject Sitemap** | `/sitemap/{slug}.xml.gz` (`fetch_sitemap_manuscript_urls`) | Historical manuscript URL inventory (`25,893` URLs in `medicine_and_pharmacology.xml.gz`) |

Higher-confidence primary fields are never overwritten by weaker secondary sources.

## 3. Before (`841e30b`) vs. After (`feature/preprints-org-deep-extraction`)

| Dimension | Stage 2 (`841e30b`) | Stage 3 Deep Upgrade |
|---|---|---|
| Adapter | `PreprintsOrgAdapter` in `app/repository_adapters.py` | Dedicated `PreprintsOrgDeepAdapter` in [app/preprints_org_adapter.py](file:///c:/ojs_academic_crawler/app/preprints_org_adapter.py) (lazy-registered) |
| Discovery Strategy | `SUBJECT_HTML+RSS+CROSSREF_10.20944` (`16` neurology hits) | `SUBJECT_HTML+RSS_NEWEST+EUROPE_PMC_PPR+CROSSREF_10.20944` (**`149`** neurology hits — ~9×!) |
| Institutional Affiliations | `0` (absent from Crossref `10.20944` & subject cards) | Real author-level affiliations + ORCIDs via OpenAlex API (`2`–`4` institutions per published-linked preprint) |
| Version History | Basic `v1`/`v2` DOI detection | Europe PMC `versionList` (`version_history` with per-version IDs & dates), non-merged `v1`/`v2`/published journal records |
| Linked Published OA PDF | Not discovered | Separately captured & `%PDF-` validated as `published_version_pdf_url` (**strictly separated** from preprint `pdf_url`) |
| RSS & API Caching | Re-fetched per call | `_rss_cache` (single fetch), `_seen_listing_pages`, `_crossref_cache`, `_openalex_cache`, `_gated_urls` (no retries) |
| Pagination & Sitemap | Page 1 only | Stops cleanly when `?page=2` repeats page 1; `fetch_sitemap_manuscript_urls` supports `.xml.gz` |
| Completeness Scoring | Binary classification | 10-field explainable `completeness_assessment` keeping metadata score **separate** from PDF availability |
| Direct URL Input | DOI only | Both DOI (`10.20944/...`) and manuscript URL (`/manuscript/YYYYMM.NNNN/vN`) via `manuscript_url_to_doi` |
| Dedicated Tests | `6` tests | **`11/11` tests (`20` scenarios)** in [tests/test_preprints_org_adapter.py](file:///c:/ojs_academic_crawler/tests/test_preprints_org_adapter.py) |

## 4. Stage 9 Live Validation (`download_pdfs=True`, `persist_to_firestore=False`)

Full tabular output saved in [preprints_org_coverage_report.csv](file:///c:/ojs_academic_crawler/reports/preprints_org_coverage_report.csv). Zero Firestore writes (`fb_saved=0` on every case).

| Case | Strategy | Total Avail | Status | Key Live Results |
|---|---|---:|---|---|
| `kw_neurology` (`max=4`) | `SUBJECT_HTML+RSS_NEWEST+EUROPE_PMC_PPR+CROSSREF_10.20944` | `149` | `PARTIAL_EXTRACTION` | `3017.v1` (`A=4`, `score=0.778`, preprint PDF `HTTP_404`); `3009.v1` (`A=4`, `score=0.778`, preprint PDF `HTTP_404`); `2997.v1` (RSS-only same-day item, `A=0`, `score=0.667`); **`1034.v2` (`vh=2`, `A=8`, `AFF=4`, `score=1.0`, `pub_doi=10.3390/medsci14080804`, linked published OA PDF `True`, `1,041,124 B`)** |
| `kw_mental_health` (`subject=psychology`, `max=3`) | `SUBJECT_HTML+RSS_NEWEST+EUROPE_PMC_PPR+CROSSREF_10.20944` | `10,111` | `METADATA_ONLY` | `1318.v1` (`score=0.889`); `0737.v1` (`score=0.889`); **`0717.v1` (`A=3`, `AFF=3`, `score=1.0`, `pub_doi=10.3390/nu18162601`)** |
| `kw_cancer_v2` (`subject=medicine`, `max=4`) | `SUBJECT_HTML+RSS_NEWEST+EUROPE_PMC_PPR+CROSSREF_10.20944` | `4,064` | `PARTIAL_EXTRACTION` | `0818.v1` (`score=0.889`); `0950.v1` (`A=4`, `AFF=2`, `score=1.0`, `pub_doi=10.3390/jpm14060561`, preprint PDF `HTTP_404`); **`0508.v1` (`A=1`, `AFF=2`, `score=1.0`, `pub_doi=10.3390/biom14111383`, linked published OA PDF `True`, `2,704,329 B`)**; `1951.v1` (`A=9`, `score=0.889`) |
| `doi_lookup_1733` (`10.20944/preprints202512.1733.v1`) | `PREPRINTS_ORG_DOI_LOOKUP` | `1` | `METADATA_ONLY` | `A=3`, `AFF=2`, `score=1.0`, `license=CC BY 4.0`, `pub_doi=10.3390/ph19020330`, **linked published OA PDF `True` (`1,073,719 B`, `SUCCESS`)** |
| `url_lookup_1733` (`/manuscript/202512.1733/v1`) | `PREPRINTS_ORG_DOI_LOOKUP` | `1` | `METADATA_ONLY` | Identical resolved record; linked published OA PDF verified as `DUPLICATE_SKIPPED` (already downloaded & hashed) |
| Gzipped Sitemap Sample | `fetch_sitemap_manuscript_urls` | `10` sampled | — | e.g. `https://www.preprints.org/manuscript/202312.0449/v1` |

### Strict PDF Distinction
- **Preprint PDFs (`/manuscript/.../download`):** `0/3` attempted downloads succeeded — all `3` (`3017.v1`, `3009.v1`, `0950.v1`) returned `HTTP_404` (`application/json`). Preprint PDF acquisition remains honestly blocked/unavailable due to Akamai protection.
- **Linked Published-Version OA PDFs (`published_version_pdf_url` via OpenAlex):** `3/3` distinct MDPI OA PDFs passed real `%PDF-` signature validation (`1,041,124 B`, `2,704,329 B`, `1,073,719 B`; duplicate check confirmed `DUPLICATE_SKIPPED` on repeat URL lookup). These are **never** mislabeled as Preprints.org preprint PDFs.

## 5. Known Limitations & Restrictions

1. **Preprints.org detail pages and `/download` PDFs are Akamai-gated** (or return HTTP 404 JSON to bot UAs). Not bypassed or retried. Therefore, overall preprint-level extraction status remains honestly `PARTIAL_EXTRACTION` / `METADATA_ONLY` — **not** `FULL_EXTRACTION`.
2. **Same-day RSS-only records** (e.g., `202612.2997.v1`) lack author names because RSS 2.0 omits `<author>` and Crossref/Europe PMC deposit lags behind publication. Authors remain empty (`0`) rather than invented.
3. **Affiliations, ORCIDs, and linked published OA PDFs** are available via OpenAlex primarily for preprints that have a deposited peer-reviewed journal link (`relation.is-preprint-of`) or institutional indexing.
4. **Author email addresses** are not exposed in public RSS, subject browse HTML, Europe PMC PPR, Crossref `10.20944`, or OpenAlex payloads.
5. **Subject browse pagination** ignores `?page=2` server-side; historical traversal relies on Europe PMC PPR, Crossref, and `.xml.gz` subject sitemaps.
