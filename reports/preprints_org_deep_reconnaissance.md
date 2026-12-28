# Preprints.org Deep Infrastructure Reconnaissance

**Branch:** `feature/preprints-org-deep-extraction` (branched from `feature/medical-repository-enhancements` at `841e30b`)
**Date:** 2026-12-28
**Policy:** Strictly read-only reconnaissance. Zero Akamai/CAPTCHA bypasses, zero `robots.txt` violations, zero retries on blocked endpoints, zero Firestore writes.

---

## 1. Publicly Accessible Endpoints Verified Live

| Source / Endpoint | HTTP | Akamai Gated? | Size / Volume | Capabilities & Observed Fields |
|---|---:|---|---:|---|
| `https://www.preprints.org/` (Homepage) | 200 | No | `325 KB` | Nuxt.js SSR landing page; exposes subject browse routes |
| `https://www.preprints.org/robots.txt` | 200 | No | `250 B` | **Disallows** `/search*`, `/generate-captcha*`, `/manuscript/peer/reviewed/article*`, `/manuscriptcitation*`; declares `sitemap_index.xml` |
| `https://www.preprints.org/sitemap/index.xml` | 200 | No | `1.6 KB` | Lists per-subject `.xml.gz` sitemaps |
| `.../sitemap/medicine_and_pharmacology.xml.gz` | 200 | No | `127 KB` gz | **`25,893` manuscript URLs**, including `/v2+` versions; **zero `.pdf` URLs** |
| `.../subject/browse/medicine-and-pharmacology` | 200 | No | `583 KB` | **20 rich SSR preprint cards**: title, ordered authors, abstract, categories, DOI, version URL |
| `.../subject/browse/medicine-and-pharmacology?page=2` | 200 | No | `583 KB` | Returns **identical 20 cards** (`overlap=20, p2_new=0`) — server ignores `?page=2` |
| `.../subject/browse/biology-and-life-sciences` | 200 | No | `581 KB` | 20 SSR preprint cards |
| `.../rss/newest.xml` | 200 | No | `118 KB` | RSS 2.0: title, link, `pubDate`, categories, abstract; **no `.pdf` links** |
| `.../rss/medicine-and-pharmacology.xml` & `biology-...` | 200 | No | `118 KB` | Identical byte size (`118,645 B`) to `newest.xml` — subject RSS aliases to main newest feed |
| **Europe PMC PPR** (`SRC:PPR AND PUBLISHER:"Preprints.org"`) | 200 | No | **`149` neurology hits** | Title, authors, ORCIDs, abstract, DOI (`.v2` etc.), **`versionList` with `v1`/`v2` dates**; `hasPDF="N"` |
| **Crossref REST API** (`prefix:10.20944` & `/works/{doi}`) | 200 | No | `16` neurology hits | JATS abstract, authors (**0 affiliations**), license (`CC-BY 4.0`), `posted`/`created` dates, **`.v1`/`.v2`/`.v3` DOIs**, **`relation.is-preprint-of`** (published journal DOI) |
| **OpenAlex API** (`api.openalex.org/works/doi:{doi}`) | 200 | No | Per-DOI lookup | **Real ordered author-to-institution affiliations** (`6` affiliations on `10.20944/preprints202512.1733.v1`!), `best_oa_location.pdf_url` (**linked published MDPI OA PDF verified HTTP 200, `1,073,719 B`, `%PDF-`**!) |

---

## 2. Gated / Restricted Endpoints (Respected — Not Bypassed)

| Endpoint | Observed Response | Handling |
|---|---|---|
| `/search*` | Explicitly `Disallow: /search*` in `robots.txt` | **Never scraped** |
| `/manuscript/YYYYMM.NNNN/vN` | `2,663 B` Akamai Bot Manager HTML (`bm-verify`, `ak_bmsc`) or HTTP 404 JSON to bot UA | Single check only; flagged `ARTICLE_PAGE_AKAMAI_GATED`, never retried |
| `/manuscript/YYYYMM.NNNN/vN/download` | `2,703 B` Akamai challenge HTML (`is_pdf=False`) or HTTP 404 JSON | Strictly rejected as `ANTI_BOT_CHALLENGE` / `HTTP_404` |

---

## 3. Key Strategic Findings

1. **Europe PMC PPR (`149` neurology hits)** gives **~9× higher recall** than Crossref (`16` hits) AND supplies full **`versionList`** (`v1`/`v2` dates) and author ORCIDs.
2. **OpenAlex** closes the #1 metadata gap (**affiliations**!) without needing credentials, AND exposes the legitimate public OA PDF of the **linked peer-reviewed published version** (e.g., `https://www.mdpi.com/1424-8247/19/2/330/pdf` — kept strictly separate from the preprint PDF field as `published_version_pdf_url`!).
3. **Aliased RSS feeds:** Fetching `/rss/newest.xml` once avoids redundant downloads of identical subject RSS payloads.
4. **Pagination limit:** `?page=2` on `/subject/browse/...` returns identical cards; our pagination loop stops cleanly when zero new items appear.
5. **Preprint PDF availability:** No unauthenticated, non-Akamai direct preprint PDF endpoint exists on `preprints.org` itself. Preprint metadata is preserved completely, while any verified OA PDF of the linked published journal version is clearly labeled separately.
