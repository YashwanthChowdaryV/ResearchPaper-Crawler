# Pattern 6 — JavaScript-Rendered Crawler Live Validation Report

- **Branch:** `feature/javascript-rendered-crawler` (base `dbd15ff`)
- **Firestore writes:** `0` (`persist_to_firestore=False` across every single run)
- **Browser lifecycle:** ONE reused headless Chromium instance (`JsBrowserEngine`) across the entire 17-site live batch (no per-article Chromium launches)
- **Exact 11-column CSV schema:** Preserved (`export_clean_csv.CSV_COLUMNS`)
- **Anti-bot / WAF policy:** Zero bypassing of Cloudflare, AWS WAF, JS challenges, or `Client Challenge` gates.

---

## 1. Archive / Listing Discovery & Extraction Matrix (17 Sites)

| # | Website | URL | Classification | Query Mode | Status | Disc. | Titles | Authors | PDFs | Emails Matched/Found | Time (s) | Sample / Notes |
|---:|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| 1 | SMRJ | `smrj.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 17 | 2 | 8 | 2 | 1/1 | 36.7 | `akenamif@msu.edu` ↔ Francis Akenami |
| 2 | JBHM | `bhm.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 17 | 2 | 12 | 2 | 2/2 | 34.8 | `hudafaisal1996@gmail.com` ↔ Huda Salih |
| 3 | IJPT | `ijpt.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 5 | 2 | 8 | 2 | 0/0 | 45.6 | No public emails in sampled PDFs |
| 4 | NZJP | `nzjp.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 6 | 2 | 7 | 2 | 3/3 | 29.6 | `mfer555@aucklanduni.ac.nz`, `danny.osborne@auckland.ac.nz` |
| 5 | NAJP | `najp.us/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 17 | 2 | 4 | 2 | 2/2 | 25.5 | `variimyron@gmail.com` ↔ Myron Varii (reused browser fixed prior 60s timeout!) |
| 6 | Academic Med & Surg | `academic-med-surg.scholasticahq.com/articles` | `PUBLIC_API_AVAILABLE` | `archive_or_listing` | **`METADATA_ONLY`** | 2 | 2 | 8 | 0 | 0/0 | — | `/issues` had 0 links (continuous publishing); `/articles` succeeded via API |
| 7 | Clinical Hematology Intl | `chi.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 8 | 2 | 9 | 2 | 2/2 | 36.6 | `raeshun.glover@uhhospitals.org` ↔ Raeshun T. Glover |
| 8 | J. Surgical Simulation | `jss.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 1 | 1 | 2 | 1 | 0/1 | 25.8 | `dhanshar@gmail.com` discovered (unassigned) |
| 9 | ADTT Dental | `adtt.scholasticahq.com/articles` | `PUBLIC_API_AVAILABLE` | `archive_or_listing` | **`METADATA_ONLY`** | 2 | 2 | 2 | 0 | 0/0 | — | `/issues` had 0 links; `/articles` succeeded via API |
| 10 | JHEOR | `jheor.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 17 | 2 | 12 | 2 | 2/2 | 42.3 | `sabine.oskar@merck.com` ↔ Sabine Oskar (1st title truncated to `"and Outcomes Research"`) |
| 11 | JOGHEP | `joghep.scholasticahq.com/issues` | `JS_REQUIRED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 17 | 2 | 20 | 2 | 3/3 | 34.9 | `laura.munthali@ceshhar.org`, `lmunthali@mlw.mw` |
| 12 | Nature Medicine | `www.nature.com/nm/` | `STATIC_HTML` | `archive_or_listing` | **`FULL_EXTRACTION`** | 24 | 2 | 18 | 0 | 0/1 | 37.4 | Original candidate #17; SSR HTML |
| 13 | JCI | `www.jci.org/` | `STATIC_HTML` | `archive_or_listing` | **`FULL_EXTRACTION`** | 41 | 2 | 38 | 2 | 1/3 | 46.0 | Original candidate #18; 1 PDF email had trailing `.into` prose artifact |
| 14 | SciLTP IJCTM | `www.sciltp.com/journals/ijctm/volumes-and-issues` | `JS_ENHANCED` | `archive_or_listing` | `NO_ARTICLES_FOUND` | 0 | 0 | 0 | 0 | 0/0 | 16.1 | Handled by P2 `nuxt_publisher` (navigates `/\d+_\d+_\d+$` issue sub-routes) |
| 15 | Frontiers Medicine | `www.frontiersin.org/journals/medicine/articles` | `JS_ENHANCED` | `archive_or_listing` | `METADATA_ONLY` | 24 | 2 | 13 | 0 | 0/0 | 23.2 | Handled by P2 `frontiers` for JATS XML |
| 16 | eLife Medicine | `elifesciences.org/subjects/medicine` | `STATIC_HTML` | `archive_or_listing` | `BLOCKED` (article challenge) | 12 | 2 | 0 | 0 | 0/0 | 17.3 | Article pages returned `Client Challenge` (guard added to `js_site_detector.py`) |
| 17 | ReseaPro Nutraceuticals | `www.reseaprojournals.com/journals/nutraceuticals-health/archive` | `JS_ENHANCED` | `archive_or_listing` | **`FULL_EXTRACTION`** | 34 | 2 | 6 | 2 | 2/2 | 23.2 | `loveleenkataria122@gmail.com` ↔ Loveleen Kataria |

### Highlights
- **11/11** Scholastica Angular SPA medical journals extracted (`9/11` `JS_REQUIRED` **`FULL_EXTRACTION`** with **17 verified PDFs** and **15/16 matched author emails** + `2/11` continuous-publishing `/articles` **`METADATA_ONLY`**).
- **Zero Firestore writes** across all runs.
- **Reused Chromium performance win:** `NAJP` completed in **`25.5s`** with **2 PDFs & 2/2 matched emails** (previously timed out at `55s–60s` with per-page Chromium launches!).

---

## 2. Keyword-Search Validation (`brain tumor` & `diabetes`)

Verified against the real Scholastica public JSON API (`GET /api/v1/articles?embed=authors,section&per_page={limit}&search={keyword}`):

| Target | Keyword | Query Mode | Status | Disc. | Records | Time (s) | Sample Title |
|---|---|---|---|---:|---:|---:|---|
| SMRJ, JBHM, AMS, CHI, JHEOR | `brain tumor` | `keyword_search` | `METADATA_ONLY` | 4 | 2 | 1.2–2.1 | `Blood-Brain Barrier Development and Treatment...` |
| SMRJ, JBHM, AMS, CHI, JHEOR | `diabetes` | `keyword_search` | `METADATA_ONLY` | 4 | 2 | 0.5–1.3 | `Predicting 30-Day Hospital Readmission in Diabetes...` |

**Honest scope note:** Scholastica's `/api/v1/articles?search=` searches **platform-wide** across Scholastica-hosted journals rather than filtering to a single journal ID (hence identical top matches across hosts). Scoping by `journal_id` (from `show_journal_website`) is noted as a clean follow-up enhancement.

---

## 3. Manual Quality Observations (Reported Honestly)

- **0 editorial emails** misclassified as author emails across all 17 sites.
- **All verified matched emails** (`SMRJ`, `JBHM`, `NZJP`, `NAJP`, `CHI`, `JHEOR`, `JOGHEP`, `ReseaPro`) correspond cleanly to real ordered authors.
- **Minor quality artifacts noticed during spot-check:**
  - `JHEOR` sample title returned `"and Outcomes Research"` (PDF fragment; needs tighter title-selection guard on Scholastica PDFs where `citation_title` HTML meta is available).
  - `JCI` PDF text yielded `"uchida.s.3450@m.isct.ac.jp.into"` alongside the clean address (`author_email_extractor.py` trailing prose boundary candidate — kept outside Pattern 6 minimal scope).
  - `eLife Medicine` article pages returned `<title>Client Challenge</title>` — **fixed** by adding `<title>Client Challenge</title>` to `_ANTI_BOT_RE` in `app/js_site_detector.py` (never bypassed!).
