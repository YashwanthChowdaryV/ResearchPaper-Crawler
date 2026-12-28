# Preprints.org Extraction Analysis (Stage 2 Deep Dive)

**Branch:** `feature/medical-repository-enhancements` (branched from `feature/medical-repository-extractor` at `2943cff`)
**Date:** 2026-12-28
**Policy:** Strictly respects `robots.txt` and Akamai Bot Manager gates. Zero bypassing; zero Firestore writes.

---

## 1. Observed Website Architecture

- **Frontend / CMS:** Nuxt.js SSR (`@nuxtjs/sitemap v7.0.1`).
- **`robots.txt` (`https://www.preprints.org/robots.txt`, HTTP 200):**
  - Explicitly **disallows:** `/search*`, `/generate-captcha*`, `/manuscript/peer/reviewed/article*`, `/manuscriptcitation*`.
  - Declares sitemap: `https://www.preprints.org/sitemap_index.xml`.
  - Therefore, `/search*` is **intentionally not scraped**.
- **Access gates observed honestly:**
  - Individual manuscript detail pages (`/manuscript/202512.1733/v1`) return a `2,663`-byte Akamai Bot Manager HTML challenge (`/_sec/akamai-logo.svg`, `ak_bmsc`, `bm-verify` meta refresh) to Chrome UA, or HTTP 404 (`application/json`) to `ResearchReachBot/1.0`.
  - `/manuscript/.../v1/download` similarly returns Akamai HTML (`2,703` bytes, `text/html`, `is_pdf=False`) or HTTP 404 (`application/json`). **Rejected strictly as `ANTI_BOT_CHALLENGE` / `HTTP_404` — never counted as a downloaded PDF.**

## 2. Official Public Sources Verified & Used (HTTP 200, Zero Akamai)

| Source | Endpoint | Data Available |
|---|---|---|
| **Subject Browse HTML** | `https://www.preprints.org/subject/browse/medicine-and-pharmacology` (`577KB` SSR HTML) | Title, ordered authors, abstract, categories, publication type, DOI (`10.20944/preprintsYYYYMM.NNNN.v1`), version URL |
| **Official RSS 2.0 Feeds** | `/rss/medicine-and-pharmacology.xml`, `/rss/newest.xml` (`116KB`) | Title, link, `pubDate`, categories, abstract, canonical ID |
| **Sitemap Index** | `https://www.preprints.org/sitemap/index.xml` | Per-subject `.xml.gz` manuscript inventories (e.g. `medicine_and_pharmacology.xml.gz`) |
| **Crossref REST API** | `prefix:10.20944` + `/works/{doi}` | Title, ordered authors, affiliations (when deposited), JATS abstract, license, `posted`/`created`/`accepted` dates, `group-title`, `relation.is-preprint-of` (linked peer-reviewed journal DOI!) |
| **Europe PMC PPR** | `SRC:PPR AND PUBLISHER:"Preprints.org"` | Fallback if all primary sources return empty |

## 3. Before vs. After Comparison

| Dimension | Stage 1 (`2943cff`) | Stage 2 (`feature/medical-repository-enhancements`) |
|---|---|---|
| Discovery Strategy | `CROSSREF_PREFIX_API` only | `SUBJECT_HTML+RSS+CROSSREF_10.20944` + direct DOI lookup + Europe PMC fallback |
| `robots.txt` Compliance | Not checked | Explicitly verified; `/search*` never scraped |
| Keyword Relevance | Crossref query only | Strict filter across **title, abstract, keywords, AND subject categories** |
| Metadata Fields | Title, authors, DOI, date | Adds `canonical_article_id`, `version`, `version_history`, `submission_date`, `revision_dates`, `license`, `subject_categories`, `external_ids.published_version_doi` |
| PDF Validation | None (0/0) | Attempts official `/download`, strictly rejects Akamai HTML (`ANTI_BOT_CHALLENGE`) & HTTP 404 (`FAILED`) with full audit dict |
| Version Tracking | Unaware of revisions | `v1` vs `v2` preserved separately under shared `canonical_article_id` |
| Status Classification | `METADATA_ONLY` | **`PARTIAL_EXTRACTION`** (honest — PDF remains Akamai-gated!) |
| Dedicated Test Suite | None | `tests/test_preprints_org_adapter.py` (**`6/6 PASS`**) |

## 4. Live Multi-Article & DOI Validation (`download_pdfs=True`, `persist_to_firestore=False`)

- **Keyword search (`"neurology"`, `max_articles=3`):** `strategy=SUBJECT_HTML+RSS+CROSSREF_10.20944`, `total_available=16`, `3/3` relevant records returned:
  1. `10.20944/preprints202612.3009.v1` (`v1`, `4` authors) — *Green-Synthesized Metal-Oxide Nanocarriers for Non-Invasive Regenerative Therapy...* — PDF attempt: `HTTP_404` (`FAILED`, honestly recorded).
  2. `10.20944/preprints202612.2997.v1` (`v1`, `2` authors) — *A Tri-Systems Approach to Performance Anxiety in Competitive Athletes...* — PDF attempt: `HTTP_404` (`FAILED`).
  3. `10.20944/preprints202512.1733.v1` (`v1`, `3` authors, linked published DOI **`10.3390/ph19020330`**) — *Cannabidiol in Neurology: Current Insights and Translational Perspectives* — PDF attempt: `HTTP_404` (`FAILED`).
- **Direct DOI lookup (`10.20944/preprints202512.1733.v1`):** `strategy=PREPRINTS_ORG_DOI_LOOKUP`, `3` authors, `license=http://creativecommons.org/licenses/by/4.0`, `published_version_doi=10.3390/ph19020330`, `ver=v1`.

## 5. Known Limitations

1. **Direct manuscript PDF download is Akamai-gated** (`/manuscript/.../download` returns HTTP 404 to bot UA or Akamai `bm-verify` HTML to browser UA). Not bypassed; `support_status` stays honestly at `PARTIAL_EXTRACTION`.
2. **Affiliations & author emails** are absent from Crossref `10.20944` payloads and subject cards; when a linked peer-reviewed DOI exists (`relation.is-preprint-of`, e.g., MDPI `10.3390/ph19020330`), downstream enrichment can optionally fetch full metadata/PDF from the published OA version.
3. **Pagination:** Subject browse currently fetches page 1 + RSS feed + Crossref keyword query; deep historical pagination can use the gzipped subject sitemaps discovered in `sitemap/index.xml`.
