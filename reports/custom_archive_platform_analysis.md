# Custom HTML / PHP Archive Platform Analysis (19 Target Websites)

**Branch:** `feature/custom-html-php-archives` (branched from `main` at `af03f69`)
**Date:** 2026-12-27
**Method:** Sequential, read-only HTTPX probes (zero Cloudflare, CAPTCHA, Sucuri, or WAF bypassing).

---

## 1. Summary

| Status | Count | Sites |
|---|---:|---|
| Accessible (HTTP 200, no challenge) | **17 / 19** | #1–#8, #10, #12–#19 |
| Redirect / WAF gate (HTTP 307 Sucuri) | **1 / 19** | #11 `sciencexcel.com` |
| Network / server disconnect | **1 / 19** | #9 `cliospsyche.org` |

---

## 2. Site-by-Site Verified Technical Analysis

| No. | Website | HTTP | Verified Tech / Server | Archive / Issue / Article Pattern | PDF Pattern | Metadata / DOI / RSS |
|---:|---|---:|---|---|---|---|
| 1 | `czasopisma.pan.pl/ppb/150350#tabs` | 200 | **dLibra / PAS Journals** (openresty) | Issue/journal portal (`343` links) | Direct: `/Content/{id}/PDF/{name}.pdf?handler=pdf` | `og:*` (5), DOIs `10.24425/ppb.2024.*`, email (`1`) |
| 2 | `ajns.paans.org/archives/` | 200 | **WordPress / PHP 7.2** (Apache, table) | `/archives/` → `/journals/ajns-{y}-vol-{v}-n{i}/` | Issue/article pages | Minimal meta on archive |
| 3 | `aucpp.ro/archive/` | 200 | Custom CMS (Cloudflare, card DOM) | `/archive/` → `/archive/volume-{v}-issue-{i}/` | Issue/article pages | `og:*` (6), email (`1`) |
| 4 | `southsudanmedicaljournal.com/archive/` | 200 | Custom **PHP** (Cloudflare) | `/archive/` → `/archive/archive/{month}-{year}/` | Issue/article pages | Minimal meta on archive |
| 5 | `najp.us/issues` | 200 | **Scholastica Angular SPA** (Heroku) | `/issues` (0 static links; same stack as `nzjp.scholasticahq.com`) | Requires JS rendering (reuses `ScholasticaAdapter` pattern) | `og:*` (2), emails (`2`) |
| 6 | `mppt.hu/en/journal/` | 200 | **WordPress + Divi 4.27.6** (Apache) | `/en/journal/` + `/folyoirat/` | Embedded PDFs | RSS available |
| 7 | `insights.eaipp.org/en/arhiva/` | 200 | Static / JAMstack (Netlify) | `/en/arhiva/`, `/en/tekuci-broj`, multilingual `/sr/`, `/ru/` | Issue/article pages | `og:*` (5), email (`1`) |
| 8 | `journal.psyntegra.com/2026/4/` | 200 | Custom Apache directory/CMS | `/2026/`, `/2026/toc/`, `/2026/{id}/` | Article pages | `og:*` (5), emails (`3`) |
| 9 | `cliospsyche.org/issue/...` | ERR | Unknown (`RemoteProtocolError`) | Server disconnected without response | Inaccessible | None |
| 10 | `tqmp.org/RegularArticles.html` | 200 | **Static HTML Table** (LiteSpeed) | Single table page (`820` links) | Direct: `/RegularArticles/vol{v}-{i}/p{p}/p{p}.pdf` | RSS available, OSF/PsychArchives DOIs |
| 11 | `sciencexcel.com/...` | 307 | **Sucuri / Cloudproxy** | Redirect gate (`You are being redirected...`) | Inaccessible (do not bypass) | None |
| 12 | `jelsciences.com/archive` | 200 | Custom CMS (Plesk/Cloudflare) | `/archive` (`285` links) | Article pages | DOI prefix `10.37871/jbres`, email (`1`) |
| 13 | `ojafr.ir/main/` | 200 | **Joomla! 1.5** (PHP, LiteSpeed, table) | `index.php?option=com_content&view=article&id={id}` | Direct: `/main/attachments/article/{id}/OJAFR...pdf` | RSS available |
| 14 | `japsonline.com/past-issue.php` | 200 | Custom **PHP** (Cloudflare) | `/past-issue.php` → `/past-articles.php?issueid={id}` | Article pages | Minimal meta on archive |
| 15 | `reseaprojournals.com/.../archive/{slug}` | 200 | **Next.js SSR** (Apache/Ubuntu) | Direct article URL; archive at `/journals/{j}/archive` | Direct: `.../fulltext.pdf` | **`10` `citation_*` tags**, `og:*` (6), DOI `10.61577/jnh.2026.100004`, emails (`4`) |
| 16 | `foodchemistryjournal.com/open-access/` | 200 | **WordPress 7.1.3** (Apache/Ubuntu) | `/open-access/` entry; archive at `/archive/` | Issue/article pages | RSS available |
| 17 | `pediatriconcall.com/pediatric-journal/all-issues` | 200 | **ASP.NET / IIS 10.0** (table) | `/pediatric-journal/all-issues` + `/articles/...` | Issue/article pages | `og:*` (3), RSS `/rss/rssfeeder.xml` |
| 18 | `reesme.com/archivo/` | 200 | **WordPress 7.2** (nginx) | `/archivo/numero/{n}` + `/ARCHIVO_REESME/index` | Issue/article pages | RSS available |
| 19 | `neuralpress.org/issues/jmn` | 200 | **Wix.com** (Cloudflare) | `/issues/jmn` → `/issues/jmn/{v}/{i}` | Issue/article pages | `og:*` (4) |

---

## 3. Reusable Adapter Families (Consolidating 19 Sites into 6 Reusable Families + Fallback)

| Adapter Family | Sites Covered | Core Discovery Pattern |
|---|---|---|
| `DirectPdfTableAdapter` | #1 `czasopisma.pan.pl` (dLibra), #10 `tqmp.org` (static HTML table), #13 `ojafr.ir` (Joomla 1.5 table) | Extracts direct `.pdf` rows (`href` + link/row title text) directly from archive tables/dLibra listings, feeding PDFs straight into existing `metadata_extractor.py` |
| `WordPressJournalAdapter` | #2 `ajns.paans.org`, #6 `mppt.hu`, #16 `foodchemistryjournal.com`, #18 `reesme.com` | Detects `/archive/`, `/archivo/numero/{n}`, `/journals/...-vol-.../`, and RSS feeds; extracts WordPress post/issue links |
| `PhpQueryArchiveAdapter` | #4 `southsudanmedicaljournal.com`, #14 `japsonline.com`, #17 `pediatriconcall.com` (ASP.NET query/table variant) | Follows PHP/ASP.NET archive → issue (`?issueid=N`, `/archive/archive/{m}-{y}/`) → article chains |
| `CustomCardArchiveAdapter` | #3 `aucpp.ro`, #7 `insights.eaipp.org`, #8 `journal.psyntegra.com`, #12 `jelsciences.com`, #19 `neuralpress.org` | Card/issue route discovery (`/archive/volume-`, `/en/arhiva/`, `/2026/{id}/`, `/issues/jmn/{v}/{i}`) + generic HTML/PDF fallback |
| `NextJsDirectArticleAdapter` | #15 `reseaprojournals.com` | Supports direct article URLs, `citation_*` tags (`10` observed), `/archive` discovery, and `/fulltext.pdf` |
| `SpaScholasticaReuseAdapter` | #5 `najp.us` | Reuses existing `app.publisher_adapters.ScholasticaAdapter` (`requires_js_rendering = True`, JATS XML support) |
| `GenericCustomArchiveAdapter` | Unknown custom sites + gated/unavailable (#9 `cliospsyche.org`, #11 `sciencexcel.com`) | Generic discovery + honest failure classification (`CONNECTION_ERROR`, `HTTP_307_REDIRECT_GATE`, `ANTI_BOT_CHALLENGE`) |

---

## 4. Reusable Modules Confirmed in Stage 1
- **Existing OJS & Core:** `app/html_metadata_extractor.py`, `app/metadata_extractor.py`, `app/ocr_extractor.py`, `app/author_email_extractor.py`, `app/author_merger.py`, `app/crawl_intelligence.py`, `app/adapter_profiles.py`, `app/firebase_store.py`, `app/ojs.py` (`classify_failure`, `detect_anti_bot_challenge`).
- **Existing Publisher Engine:** `app/publisher_metadata.py` (`parse_jats_xml`, `extract_embedded_json_metadata`, `extract_publisher_html_metadata`), `app/publisher_discovery.py`, `app/publisher_parser.py`, `app/publisher_adapters.py` (`ScholasticaAdapter`), `app/publisher_crawler.py` (`_render_js_page` pattern).

---

## 5. Access Restrictions & Risks
- **#9 `cliospsyche.org`**: server disconnects immediately (`RemoteProtocolError`).
- **#11 `sciencexcel.com`**: Sucuri/Cloudproxy HTTP 307 redirect gate — do **not** bypass.
- **#1 `czasopisma.pan.pl`**, **#10 `tqmp.org`**, and **#13 `ojafr.ir`** link directly to PDFs rather than rich HTML meta pages — article metadata extraction uses our existing layout-first `app/metadata_extractor.py`, `app/author_email_extractor.py`, and additive `app/pdf_affiliation_extractor.py`.

---

## 6. Verified Live Validation Summary (Updated 2026-12-28)

All accessible sites were validated with `persist_to_firestore=False` and `download_pdfs=True` (zero Firestore writes; zero anti-bot/WAF bypassing).

| Status | Count | Sites |
|---|---:|---|
| **`FULL_EXTRACTION`** (verified PDF download + title + authors; DOI where present) | **14 / 19** | `czasopisma.pan.pl`, `aucpp.ro`, `najp.us`, `mppt.hu`, `insights.eaipp.org`, `tqmp.org`, `jelsciences.com`, `ojafr.ir`, `japsonline.com`, `reseaprojournals.com`, `foodchemistryjournal.com`, `pediatriconcall.com`, `reesme.com`, `neuralpress.org` |
| **`PARTIAL_EXTRACTION`** | **3 / 19** | `ajns.paans.org` (article pages discovered, PDF missing), `southsudanmedicaljournal.com` (editorial PDF, DOI + editorial email extracted, false-positive author `'In Sudan'` filtered), `journal.psyntegra.com` (flipbook viewer, no PDFs) |
| **`NO_ARTICLES_FOUND`** | **0 / 19** | — |
| **`BLOCKED` / Inaccessible** | **2 / 19** | `cliospsyche.org` (`UNKNOWN_ERROR`), `sciencexcel.com` (`HTTP_307_REDIRECT_GATE`) |

### Key Verified Fixes in Latest Quality Pass
- **MPPT (`mppt.hu`)**: Mode B direct-PDF fallback on issue pages with zero HTML article links recovered `5/5` genuine article PDFs (`v28i3p142.pdf`–`v28i3p199.pdf`, `5/5` author emails matched at `0.96`, `1/5` PDF affiliation extracted; `SzerkesztoiLevel` editorial letter and GDPR PDF excluded). DOIs are absent in the PDFs.
- **REESME (`reesme.com`)**: Excluded `informacion-para-autores`/`bibliotecarios` info pages from the WordPress slug fallback and prioritized `/ARCHIVO_REESME/issues/\d+`, reaching `/ARCHIVO_REESME/issues/34.html` → `/ARCHIVO_REESME/articles/215.html` (`disc=5`, `pdf_dl=1`, `OJS3_DOM` title, author, and affiliation). Duplicate HTML/PDF author records (`María Teresa Moreno-Casbas` + `M. Teresa Moreno-Casbas RN`) are now conservatively merged (`merged_identity_confidence=0.92`, `author_order=1`, `credentials=["RN"]` preserved).
- **South Sudan Medical Journal (`southsudanmedicaljournal.com`)**: Conservative prepositional-phrase author guard cleanly filtered `'In Sudan'` while retaining legitimate particles (`Van`, `Von`, `De`, `Da`, `Del`, `Di`, `Du`, `La`, `Le`). Editorial email `southsudanmedicaljournal@gmail.com` stays isolated in `editorial_emails`.
- **Food Chemistry (`foodchemistryjournal.com`)**: Conservative glued-conjunction splitter turned `'Abenet Beleteand Michael Akwasi Antwi'` into `['Abenet Belete', 'Michael Akwasi Antwi']` (3 total ordered authors), preserving real `-and` names and clearing any email from the newly split right-hand author.

---

## 7. Release-Readiness Provenance & Quality Audit

| Provenance Category | Source Tags Used in Custom Archive Engine | Examples |
|---|---|---|
| **HTML-derived** | `HTML_CITATION`, `JATS_XML`, `JSON_LD`, `OJS3_DOM`, `HTML_CARD`, `HTML_OPEN_GRAPH`, `HTML_TITLE_TAG` | Titles/authors/DOIs on `najp.us`, `insights.eaipp.org`, `japsonline.com`, `reseaprojournals.com`, `jelsciences.com`, `aucpp.ro`, `reesme.com` |
| **PDF-derived** | `PDF_LAYOUT`, `PDF_PRETITLE_LAYOUT`, `PDF_CONTEXT`, `PDF_SUPERSCRIPT_MARKER` | Direct-PDF metadata on `czasopisma.pan.pl`, `tqmp.org`, `ojafr.ir`, `mppt.hu`; author emails & superscript affiliations on `foodchemistryjournal.com`, `pediatriconcall.com`, `neuralpress.org` |
| **Crossref-derived** | *(None — not invoked by `CustomArchiveCrawler`)* | Zero Crossref enrichment applied to the 19 custom archive sites |
| **Inferred / Heuristic** | `ARCHIVE_ROW_HINT`, `PDF_SINGLE_AFFILIATION_HEADER`, `merged_identity_confidence` | Row-title fallback on `ojafr.ir` (`ARCHIVE_ROW_HINT`); single-header affiliation assignment (`0.85`); REESME author merge (`0.92`, `credentials=["RN"]`) |

### Release-Readiness Verification & Known Issues
- **Editorial email audit:** `0` editorial leaks into `emails` or author-matched emails across all 19 sites (`southsudanmedicaljournal@gmail.com`, `journal.integrative.psy@gmail.com`, `support@jelsciences.com`, `chief.editor@neuralpress.org` all isolated in `editorial_emails`).
- **Known extraction caveat (`jelsciences.com`):** Page 1 PDF contains a Unicode hyphen line wrap (`Email: complexityre‐\nsearch@yahoo.com`) causing the email extractor to emit and match the truncated fragment `search@yahoo.com` (`0.96`). Flagged for manual review / future line-wrap fix in shared `app/author_email_extractor.py`.
- **CSV & Firestore:** Exact 11-column schema (`export_clean_csv.CSV_COLUMNS`) verified; `firebase_saved: 0` / `persist_to_firestore=False` across all validation runs.
- **Regression suites:** `8/8` suites passing (`60/60` tests).
