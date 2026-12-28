# Medical Research Repositories & Preprint Servers — Platform Analysis

**Branch:** `feature/medical-repository-extractor` (branched from `main` at `af03f69`)
**Date:** 2026-12-28
**Method:** Live read-only HTTPX probes against official APIs & public endpoints (zero anti-bot, CAPTCHA, Cloudflare, or WAF bypassing; zero Firestore writes).

---

## 1. Platform-by-Platform Verified Technical Analysis (15 Target Websites)

| # | Platform | URL | Category | Primary Verified Mechanism | XML / PDF Availability | Rate Limit / Restrictions | Live Validation Status (`keyword="neurology"`) |
|---:|---|---|---|---|---|---|---|
| 1 | **PubMed Central (PMC)** | `https://pmc.ncbi.nlm.nih.gov/` | Biomedical repository | NCBI E-utilities (`esearch.fcgi` + `efetch.fcgi` JATS XML) | Full JATS XML; `/pdf/` returns HTML wrapper to non-browser clients | ~3 req/s without key (`0.4s` delay) | **`FULL_EXTRACTION`** (`405,721` hits; `PMC13898597`, `3` authors, `3` affs, DOI, email) |
| 2 | **Europe PMC** | `https://europepmc.org/` | Biomedical repository | Europe PMC REST API (`resultType=core`) + `/{pmcid}/fullTextXML` | Full JATS XML; `?pdf=render` returns HTTP 403 | Polite `0.4s` delay | **`FULL_EXTRACTION`** (`396,192` hits; `PMC13885887`, `2` authors, `1` aff, DOI) |
| 3 | **NCBI PMC** | `https://www.ncbi.nlm.nih.gov/pmc/` | Biomedical repository | **Same canonical repo & adapter as #1 (`repository_id="pmc"`)** | Full JATS XML (auto-deduplicated with #1) | ~3 req/s without key | **`FULL_EXTRACTION`** (merged with #1 via DOI in cross-repo dedup) |
| 4 | **medRxiv** | `https://www.medrxiv.org/` | Preprint server | Europe PMC PPR (`SRC:PPR AND PUBLISHER:"medRxiv"`) + official `api.biorxiv.org/details/medrxiv/` fallback | Direct OA PDF (`.full.pdf` verified `%PDF-` + SHA-256) | `0.6s` delay | **`FULL_EXTRACTION`** (`1,454` hits; `PDF=1/1`, `3` authors, DOI, email) |
| 5 | **bioRxiv** | `https://www.biorxiv.org/` | Preprint server | Europe PMC PPR (`SRC:PPR AND PUBLISHER:"bioRxiv"`) + official `api.biorxiv.org/details/biorxiv/` fallback | Direct OA PDF (`.full.pdf` verified `%PDF-` + SHA-256) | `0.6s` delay | **`FULL_EXTRACTION`** (`1,135` hits; `PDF=1/1`, `26` authors, DOI, `3` emails) |
| 6 | **Preprints.org** | `https://www.preprints.org/` | Preprint server | Crossref REST API (`prefix:10.20944`) + Europe PMC PPR fallback | Metadata via Crossref; no direct PDF URL in Crossref record | `0.6s` delay | **`METADATA_ONLY`** (`16` hits; `3` authors, DOI `10.20944/preprints202512.1733.v1`) |
| 7 | **Research Square** | `https://www.researchsquare.com/` | Preprint platform | Europe PMC PPR (`SRC:PPR AND PUBLISHER:"Research Square"`) + Crossref `prefix:10.21203` fallback | Metadata via Europe PMC PPR; no PDF URL in PPR JSON | `0.5s` delay | **`METADATA_ONLY`** (`1,117` hits; `11` authors, DOI `10.21203/rs.3.rs-11680870/v1`) |
| 8 | **OSF Preprints** | `https://osf.io/preprints/` | Preprint platform | OSF v2 API (`/v2/preprints/`) with Crossref `prefix:10.31234` fallback | OSF v2 returned HTTP 500 intermittently; Crossref fallback works | `0.7s` delay | **`METADATA_ONLY`** (`4` Crossref hits; `1` author, DOI `10.31234/osf.io/9mbuv`) |
| 9 | **JMIR Preprints** | `https://www.jmir.org/preprints/` | Publishing platform | Crossref REST API (`prefix:10.2196,type:posted-content`) | `preprints.jmir.org` returns HTTP 202 challenge (not bypassed) | `0.6s` delay | **`METADATA_ONLY`** (`19` hits; `1` author, DOI `10.2196/preprints.98695`) |
| 10 | **SciELO** | `https://www.scielo.org/en/` | Indexing platform | Europe PMC fallback + official `articlemeta.scielo.org/api/v1/article/` | `search.scielo.org` returns HTTP 403 (not bypassed); ArticleMeta lacks keyword search | `0.6s` delay | **`METADATA_ONLY`** (returned non-keyword-filtered ArticleMeta sample; limitation noted) |
| 11 | **F1000Research** | `https://f1000research.com/` | Publishing platform | Europe PMC REST (`JOURNAL:"F1000Res"`) + `fullTextXML` | Full JATS XML; `?pdf=render` returned HTTP 403 | `0.4s` delay | **`PARTIAL_EXTRACTION`** (`513` hits; `12` authors, `8` affs, DOI `10.12688/f1000research.179831.3`) |
| 12 | **Wellcome Open Research** | `https://wellcomeopenresearch.org/` | Publishing platform | Europe PMC REST (`JOURNAL:"Wellcome Open Res"`) + `fullTextXML` (shared `F1000PlatformAdapter`) | Full JATS XML; `?pdf=render` returned HTTP 403 | `0.4s` delay | **`FULL_EXTRACTION`** (`107` hits; `9` authors, `5` affs, DOI, email) |
| 13 | **SSRN — Health Sciences** | `https://www.ssrn.com/index.cfm/en/health/` | Research repository | Crossref REST API (`prefix:10.2139`) | `ssrn.com` returns HTTP 403 (not bypassed); metadata-only | `0.7s` delay | **`METADATA_ONLY`** (`31` hits; `1` author, DOI `10.2139/ssrn.5530358`) |
| 14 | **Zenodo** | `https://zenodo.org/` | Multidisciplinary repository | Official Zenodo REST API (`/api/records?type=publication&access_status=open`) | Direct OA PDF download verified (`%PDF-` + SHA-256) | `0.5s` delay | **`FULL_EXTRACTION`** (`7,704` hits; `PDF=1/1`, `1` author, DOI `10.1037/h0069188`) |
| 15 | **Figshare** | `https://figshare.com/` | Multidisciplinary repository | Official Figshare REST API v2 (`POST /v2/articles/search` + `GET /v2/articles/{id}`) | PDF available only on records that attach a PDF (sampled item was an image figure) | `0.5s` delay | **`METADATA_ONLY`** (`8` authors, DOI `10.3389/fneur.2026.1892287.s001`) |

---

## 2. Reusable Architecture (9 Isolated Modules — Zero Changes to OJS/Publisher/Main)

- `app/repository_profiles.py` — Registry for all 15 URLs (14 canonical specs; `pmc` shared by PMC and NCBI PMC), rate limits, aliases, and `AdapterProfileStore` reuse (`data/repository_profiles.json`).
- `app/repository_metadata.py` — Normalized record schema, field provenance & confidence tracking, validation, and strict completeness classification.
- `app/repository_public_sources.py` — Polite async clients with retries & `Retry-After` handling for NCBI E-utilities, Europe PMC REST/JATS, bioRxiv/medRxiv Content API, Crossref REST, Zenodo REST, Figshare v2, OSF v2, and SciELO ArticleMeta.
- `app/repository_discovery.py` — Keyword query builders, date-range/subject filters, pagination helper, and tracking-stripped URL canonicalizer.
- `app/repository_adapters.py` — 12 reusable adapters (`NcbiPmcAdapter`, `EuropePmcAdapter`, `ColdSpringHarborPreprintAdapter`, `PreprintsOrgAdapter`, `ResearchSquareAdapter`, `OsfPreprintsAdapter`, `JmirPreprintsAdapter`, `ScieloAdapter`, `F1000PlatformAdapter`, `SsrnAdapter`, `ZenodoAdapter`, `FigshareAdapter`).
- `app/repository_parser.py` — Reuses `app.publisher_metadata.parse_jats_xml` and `app.author_email_extractor.build_author_email_records`; normalizes all API formats.
- `app/repository_pdf_handler.py` — `%PDF-` signature + content-type validation, SHA-256 duplicate prevention, and reuse of `app.metadata_extractor.extract_pdf_metadata`.
- `app/repository_deduplication.py` — Cross-repository deduplication (`DOI → PMID → PMCID → repo_id → canonical URL → normalized title + author surname similarity`) preserving multi-repository provenance (`repositories: [...]`).
- `app/repository_crawler.py` — Independent async `MedicalRepositoryCrawler` + optional standalone `create_repository_router()` (not mounted in `app/main.py` yet).

---

## 3. Known Limitations & Honest Gaps

1. **PMC / Europe PMC direct PDF endpoints:** JATS XML provides complete structured text, authors, affiliations, and emails; however, `pmc.ncbi.nlm.nih.gov/articles/.../pdf/` returns an HTML wrapper and `europepmc.org/articles/...?pdf=render` returns HTTP 403 to non-browser clients (never bypassed).
2. **SciELO keyword filtering:** `search.scielo.org` returns HTTP 403; `articlemeta.scielo.org` returns HTTP 200 but does not support keyword search, so the fallback sample was not filtered to `"neurology"`.
3. **OSF v2 API instability:** `api.osf.io/v2/preprints/` returned HTTP 500 during probes; automatic fallback to Crossref (`prefix:10.31234`) succeeded cleanly.
4. **Access-gated hosts (respected, not bypassed):** `preprints.jmir.org` (HTTP 202), `www.ssrn.com` (HTTP 403), `search.scielo.org` (HTTP 403).
5. **Figshare item type diversity:** Figshare hosts datasets/figures alongside papers; Stage 2 searches `item_type=12` (preprints) first, returning genuine papers rather than figure supplements.

---

## 4. Stage 2 Enhancements & Before/After Coverage (`feature/medical-repository-enhancements`)

All 15 platforms were re-validated live with `keyword="neurology"`, `download_pdfs=True`, and `persist_to_firestore=False` (zero Firestore writes; zero anti-bot bypassing).

| Metric | Stage 1 (`2943cff`) | Stage 2 (`feature/medical-repository-enhancements`) |
|---|---:|---:|
| **`FULL_EXTRACTION`** | `7 / 15` | **`8 / 15`** (`pmc` × 2, `medrxiv`, `biorxiv`, `researchsquare`, `scielo`, `f1000research`, `zenodo`) |
| **`PARTIAL_EXTRACTION`** | `1 / 15` | **`4 / 15`** (`preprints_org`, `europepmc`, `wellcome_open_research`, `figshare`) |
| **`METADATA_ONLY`** | `7 / 15` | **`3 / 15`** (`osf_preprints`, `jmir_preprints`, `ssrn_health`) |
| **`BLOCKED` / `NOT_IMPLEMENTED`** | `0 / 15` | **`0 / 15`** |
| **Live Validated PDFs (`%PDF-` + SHA-256)** | **`3` platforms** (`medrxiv`, `biorxiv`, `zenodo`) | **`5` platforms** (`medrxiv`, `biorxiv`, `researchsquare`, `scielo`, `zenodo`) |

### Key Stage 2 Upgrades
- **Preprints.org (`preprints_org`):** Upgraded from Crossref-only to `SUBJECT_HTML+RSS+CROSSREF_10.20944` + direct DOI lookup, respecting `robots.txt` (`Disallow: /search*`) and Akamai gates (`PARTIAL_EXTRACTION`, linked `published_version_doi` extracted). See [preprints_org_extraction_analysis.md](file:///c:/ojs_academic_crawler/reports/preprints_org_extraction_analysis.md).
- **Research Square (`researchsquare`):** Upgraded `METADATA_ONLY` → **`FULL_EXTRACTION`** via HTML `citation_*` enrichment, **`PDF=1/1` validated (`807KB`)**, and `5` supplementary files cleanly separated (`supplementary_files`).
- **SciELO (`scielo`):** Upgraded `METADATA_ONLY` (unfiltered ArticleMeta) → **`FULL_EXTRACTION`** via keyword-filtered Crossref `prefix:10.1590`, **`PDF=1/1` validated**, `2` authors, `2` affiliations, `1` author email.
- **F1000Research (`f1000research`):** Upgraded `PARTIAL_EXTRACTION` → **`FULL_EXTRACTION`** (`12` authors, `8` affiliations, DOI, version info). Note: `?pdf=render` returned HTTP 403 to non-browser clients (not bypassed).
- **Figshare (`figshare`):** Upgraded `METADATA_ONLY` (image figure) → **`PARTIAL_EXTRACTION`** preprint search (`item_type=12`, *Cognitive Offloading in the Digital Age...*).
- **PDF Handler & Version-Aware Dedup:** Added full audit fields (`original_url`, `resolved_url`, `http_status`, `content_type`, `file_size`, `sha256`, `pdf_signature_valid`, `download_result`, `failure_reason`), JSON/XML/Akamai rejection, supplementary separation, `max_file_size_bytes` cap, and strict `v1` vs `v2` non-merging (`distinct_versions_preserved=2` on live run).
- **Regression Suites:** `16/16` suites passing (`67/67` tests: `21/21` repository + `46/46` OJS/Publisher).
