# Preprints.org Extraction Analysis (Stage 4 — Metadata Completeness & Original Full-Text Recovery)

**Branch:** `feature/preprints-org-quality-upgrade` (branched from `feature/preprints-org-deep-extraction` at `7ba518a`)  
**Date:** 2026-12-28  
**Policy:** Strictly respects `robots.txt` (`Disallow: /search*`, `/generate-captcha*`, `/manuscript/peer/reviewed/article*`, `/manuscriptcitation*`) and Akamai Bot Manager gates. Zero bypassing, zero Firestore writes (`persist_to_firestore=False`).

---

## 1. Stage 4 Breakthrough — Original Preprint PDF Recovery

During the 75-DOI multi-source audit, OpenAlex's official public API (`locations[].pdf_url`, `version: "submittedVersion"`) exposed **original Preprints.org PDF routes** of the form:

```
https://www.preprints.org/frontend/manuscript/{hash}/download_pub
```

- **Allowed by `robots.txt`** (not under any `Disallow:` rule; verified against Stage 1 `robots.txt` capture).
- **Accessible via plain, honest bot User-Agent (`ResearchReachBot/1.0`)** — zero spoofing, zero Akamai circumvention.
- **6 / 6 (`100%`)** of OpenAlex-discovered `download_pub` URLs in the 53-record live validation downloaded and passed real `%PDF-` signature validation with SHA-256 hashes (`1.28 MB` – `2.17 MB`).
- By contrast, legacy `/manuscript/YYYYMM.NNNN/vN/download` URLs remain blocked/unavailable (`0 / 3` succeeded; all `3` returned `HTTP_404` `application/json`).

| Validated Original Preprint DOI | Size (bytes) | SHA-256 Prefix | Route |
|---|---:|---|---|
| `10.20944/preprints202409.0508.v1` | `2,167,062` | `fc12f22fbd909a20` | `/frontend/manuscript/3eb8d843.../download_pub` |
| `10.20944/preprints202607.0717.v1` | `1,916,971` | `e92c5a8b1b46409a` | `/frontend/manuscript/d27332e0.../download_pub` |
| `10.20944/preprints202604.0409.v1` | `1,302,739` | `9b705e40c3d599c4` | `/frontend/manuscript/a3595501.../download_pub` |
| `10.20944/preprints202603.2097.v1` | `1,281,972` | `152be443df5d5093` | `/frontend/manuscript/ed97b115.../download_pub` |
| `10.20944/preprints202512.0989.v1` | `1,580,516` | `75f3dac465969b07` | `/frontend/manuscript/11817f8a.../download_pub` |
| `10.20944/preprints202504.0238.v7` | `1,548,302` | `a8053a807320f661` | `/frontend/manuscript/efdd7300.../download_pub` |

Notably, `10.20944/preprints202409.0508.v1` validated **both** its original Preprints.org preprint PDF (`2,167,062` B) and its linked *Biomolecules* published OA PDF (`10.3390/biom14111383`), stored in **strictly separate** fields (`preprint_pdf_url` vs. `published_version_pdf_url`).

---

## 2. 75-DOI Baseline Multi-Source Audit

Before coding Stage 4, a read-only audit sampled `75` unique DOIs across all six public sources:

- **Subject HTML** (`/subject/browse/medicine-and-pharmacology`): `20/20` authors, abstracts, DOIs, dates, versions; `0/20` licenses.
- **RSS newest** (`/rss/newest.xml`): `50/50` abstracts and DOIs; **`0/50` authors** (RSS 2.0 omits `<author>`).
- **Europe PMC PPR**: transiently returned HTTP `503` during the audit, confirming the need for resilient degradation (returned `200` with full hits during the 53-record validation run).
- **Crossref `10.20944`** (`4,863` hits): `20/20` authors, **`18/20` ORCIDs**, `20/20` abstracts, `20/20` licenses, `13/20` `relation.is-preprint-of`, `0/20` affiliations; relation keys include `is-preprint-of`, `has-version`, `is-version-of`.
- **OpenAlex probe** (`9` DOIs): `6/9` found; `5/6` affiliations, `5/6` ORCIDs, `6/6` `abstract_inverted_index`, `6/6` preprint PDF locations (including `download_pub`), `4/6` published journal OA PDF locations (MDPI + PMC).
- **Gzipped sitemap** (`medicine_and_pharmacology.xml.gz`): `25,915` manuscript URLs (`1,458` `/v2+`), `0` `.pdf` / `/download` URLs.

---

## 3. Stage 4 Code Upgrades

Implemented in [app/preprints_org_adapter.py](file:///c:/ojs_academic_crawler/app/preprints_org_adapter.py) (with a 4-line status-sync hook in [app/repository_crawler.py](file:///c:/ojs_academic_crawler/app/repository_crawler.py)):

1. **Author Recovery & Cross-Source Comparison:** Recovers missing authors from Europe PMC PPR, Crossref `10.20944`, and OpenAlex `authorships`; extracts ORCIDs across all three sources; logs count/order disagreements in `author_comparison` without merging distinct people.
2. **Strict Author-Affiliation Mapping:** Removed blind positional fallback and surname-only collisions. Matches strictly by (1) exact normalized ORCID, (2) exact normalized full name (supporting both `"Given Family"` and Europe PMC `"Family GI"`), or (3) unique `(surname, first_initial)`. Records `affiliation_source` and `affiliation_match_method` per author.
3. **Abstract Normalization & Recovery:** `normalize_abstract_preserving_paragraphs` preserves `\n\n` breaks across JATS/HTML; `reconstruct_openalex_abstract` decodes `abstract_inverted_index`; truncated snippets (e.g. `...`) are replaced by substantially fuller abstracts while complete official abstracts are never overwritten by shorter secondary text.
4. **Original Preprint vs. Published PDF Separation:** Separate `preprint_pdf_url`, `preprint_pdf_candidates`, `preprint_pdf_download_status`, `published_version_pdf_url`, and `published_pdf_download_status` fields; `download_pub` (`priority=1`) always ranks above `/download` (`priority=5`/`10`).
5. **Structured Published-Version Resolver:** Populates `published_version` (`preprint_doi`, `published_doi`, `publication_title`, `publication_date`, `journal_name`, `published_pdf_url`, `published_pdf_candidates`, `relationship_source`, `published_pdf_download_status`) via Crossref `relation.is-preprint-of`, cached Crossref `/works/{published_doi}`, OpenAlex locations, and Europe PMC PPR without merging preprint and published records.
6. **Ranked Field-Level Reconciliation:** `SOURCE_RANK` + `reconcile_field` maintain `field_metadata` (source, confidence, rank, `retrieved_at` UTC ISO timestamp, and `conflicts`) alongside backward-compatible `field_sources` / `field_confidence`.
7. **Separate Completeness Reporting:** `metadata_completeness_score` averages the 9 core metadata booleans (`title, authors, affiliations, abstract, doi, keywords, dates, version, license`), strictly separated from `published_version_relationship_complete`, `preprint_pdf_available`, and `published_pdf_download_status`.

---

## 4. 53-Record Live Validation (`download_pdfs=True`, `persist_to_firestore=False`)

Batches: `neurology` (`max=20`), `cancer` (`max=15`), `diabetes` (`max=10`), `mental health` (`max=10`) → **`53` unique records**, **`0` Firestore writes**. Full CSV: [preprints_org_coverage_report.csv](file:///c:/ojs_academic_crawler/reports/preprints_org_coverage_report.csv).

| Field / Metric | Count | Percentage (`N = 53`) |
|---|---:|---:|
| Title | `53 / 53` | **`100.0%`** |
| Abstract | `53 / 53` | **`100.0%`** |
| DOI | `53 / 53` | **`100.0%`** |
| Dates | `53 / 53` | **`100.0%`** |
| Version | `53 / 53` | **`100.0%`** |
| Authors | `50 / 53` | **`94.3%`** (`3` same-day RSS-only items) |
| License | `48 / 53` | **`90.6%`** |
| Author ORCID | `42 / 53` | **`79.2%`** |
| Affiliations (strictly mapped) | `19 / 53` | **`35.8%`** |
| Published-Version DOI | `19 / 53` | **`35.8%`** |
| Published Journal Name | `19 / 53` | **`35.8%`** (`100%` of linked DOIs resolved!) |
| Published OA PDF URL | `15 / 53` | **`28.3%`** |
| Published OA PDF Validated (`10` probed) | `5 / 10` probed | `9.4%` overall (`4` `VALID_PDF`, `1` `DUPLICATE_SKIPPED`, `5` `FAILED:HTML_RESPONSE_NOT_PDF`) |
| Original Preprint PDF URL Discovered | `9 / 53` | **`17.0%`** (`6` `download_pub` + `3` `/download`) |
| **Original Preprint PDF Validated (`%PDF-`)** | **`6 / 53`** | **`11.3%`** (**`6 / 6` = `100%` of `download_pub`!**) |
| Original Preprint PDF Failed | `3 / 53` | `5.7%` (`FAILED:HTTP_404` on `/manuscript/.../download`) |
| **Mean Metadata Completeness Score** | — | **`0.912`** |

Author sources: `EUROPE_PMC_REST` (`47`), `PREPRINTS_ORG_SUBJECT_HTML` (`2`), `CROSSREF_API` (`1`), `NONE` (`3` same-day RSS-only postings).  
Abstract sources: `EUROPE_PMC_REST` (`47`), `PREPRINTS_ORG_RSS` (`4`), `PREPRINTS_ORG_SUBJECT_HTML` (`2`).

---

## 5. Known Limitations

1. **Newer / unindexed preprints** lack OpenAlex `download_pub` hashes until OpenAlex indexes them; their legacy `/manuscript/.../download` URLs remain HTTP 404 / Akamai-gated and are reported honestly as unavailable.
2. **Same-day RSS-only items** (`3039.v1`, `3017.v1`, `3009.v1`) lack author names because RSS 2.0 omits `<author>` and Crossref/Europe PMC deposit lags behind posting. Authors remain empty rather than invented.
3. **Affiliations** are currently available (`35.8%`) primarily via OpenAlex for indexed/published-linked preprints; Crossref `10.20944` deposits `0` affiliations.
4. **Publisher OA PDF links** occasionally return HTML wrapper/gate pages (`5/10` probed MDPI links failed as `HTML_RESPONSE_NOT_PDF` and were strictly rejected).
5. **Author email addresses** remain unavailable in public RSS, subject browse HTML, Europe PMC PPR, Crossref `10.20944`, and OpenAlex payloads.
6. **Europe PMC PPR** can transiently return HTTP `503` (observed during baseline audit); the adapter degrades gracefully to Subject HTML + RSS + Crossref.
