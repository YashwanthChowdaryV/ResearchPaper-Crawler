# Publisher Platform Analysis (17 Initial Target Websites)

**Branch:** `feature/publisher-extractor`
**Date:** 2026-12-27
**Method:** Sequential, read-only HTTPX probes (no CAPTCHA, Cloudflare, or WAF bypassing). Follow-up probes checked representative archive/article pages on accessible HTTP-200 hosts.

---

## 1. Summary by Verified Technical Accessibility

| Status | Count | Sites |
|---|---:|---|
| Accessible (HTTP 200) | 8 | #1 Termedia, #4 Scholastica, #7 Pensoft/ARPHA, #9 SciPub, #10 Via Medica*, #15 Frontiers, #16 IJMR, #17 SciLTP |
| Cloudflare Challenge (HTTP 403) | 5 | #2 Hogrefe, #5 Ingenta Connect, #6 Scholarly Publishing Collective, #11 Neurology.org, #14 Cureus |
| Non-Challenge HTTP 403 (WAF / CloudFront) | 3 | #3 Journal of Neurosurgery, #8 Medwin Publishers, #12 PLOS (`plos.org`)* |
| HTTP 503 (Varnish / Service Gate) | 1 | #13 BMC / Springer Nature |

\* Notes:
- **#10 Via Medica** returns HTTP 200 on `/issue/archive` (OJS `2.3.6.0`), but article pages redirect to `/bc.php?target=...` ("Browser verification").
- **#12 PLOS** returns HTTP 403 on the supplied marketing homepage `https://plos.org/`, whereas `https://journals.plos.org/plosone/` returns HTTP 200 (and PLOS provides a documented public search API).

---

## 2. Site-by-Site Verified Technical Analysis

| No. | Publisher | Supplied URL | HTTP | Verified Platform / Tech | Discovery Route | Article / PDF Pattern | Metadata Signals Observed | Access Restriction |
|---:|---|---|---:|---|---|---|---|---|
| 1 | Termedia | `termedia.pl/Journal/.../Archive` | 200 | Custom CMS (Apache) | Archive page (`/Journal/.../Archive`), search present | Needs JS/DOM issue link inspection | `og:image*` on archive | None on archive |
| 2 | Hogrefe | `econtent.hogrefe.com/loi/epo` | 403 | Atypon / Literatum (`/loi/`) | `/loi/{code}` → `/toc/` | `/doi/abs/`, `/doi/full/`, `/doi/pdf/` (unverified live due to 403) | Blocked by challenge | Cloudflare `Just a moment...` |
| 3 | Journal of Neurosurgery | `thejns.org/caselessons/` | 403 | CloudFront-fronted (unverified backend due to 403) | Blocked | Blocked | Blocked | CloudFront HTTP 403 |
| 4 | Scholastica | `nzjp.scholasticahq.com/issues` | 200 | Scholastica (Heroku) | `/issues` (article links require further DOM/API inspection) | Scholastica issue/article routes | `og:*` on `/issues`, 2 editorial emails | None on `/issues` |
| 5 | Ingenta Connect | `ingentaconnect.com/content/napicu/jpic` | 403 | Ingenta Connect (`/content/{pub}/{j}`) | `/content/{pub}/{journal}` | Blocked | Blocked | Cloudflare `Just a moment...` |
| 6 | Scholarly Publishing Collective | `scholarlypublishingcollective.org/.../article-abstract/...` | 403 | Silverchair (`article-abstract/`) | Individual article URL supplied | Blocked | Blocked | Cloudflare `Just a moment...` |
| 7 | Pensoft / ARPHA | `ejfa.pensoft.net/about` | 200 | ARPHA / Pensoft (PHP 8.3, Cloudflare) | `/articles`, `/issues`, search | `/article/{id}/`, PDF `/article/{id}/download/pdf/{fid}`, JATS XML hint | `og:*`, DOI `10.3897/...` | None observed |
| 8 | Medwin Publishers | `medwinpublishers.com/journals/act/` | 403 | Cloudflare-fronted custom CMS (unverified due to 403) | Blocked | Blocked | Blocked | Cloudflare HTTP 403 |
| 9 | SciPub | `thescipub.com/aji/about` | 200 | Custom CMS (Cloudflare) | `/aji/archive` → `/aji/issue/{id}` (verified) | Issue pages expose articles | `og:*`, JSON-LD `Periodical`, `BreadcrumbList` | None observed |
| 10 | Via Medica | `journals.viamedica.pl/child_neurology/issue/archive` | 200 | **OJS 2.3.6.0** (nginx) | `/issue/archive` → `/issue/view/{id}`, `/article/view/{id}` | `/article/view/{id}` redirects to `/bc.php` | DOIs `10.5603/cnne.*` on archive | Browser verification redirect on articles |
| 11 | American Academy of Neurology | `www.neurology.org/` | 403 | Cloudflare-fronted (homepage blocked) | Blocked | Blocked | Blocked | Cloudflare `Just a moment...` |
| 12 | PLOS | `plos.org/` | 403 | Cloudflare on `plos.org`; `journals.plos.org` HTTP 200 | `journals.plos.org/{journal}/` or public PLOS API | XML/PDF via PLOS journal routes/API | `og:*` on journal home | 403 on `plos.org` homepage only |
| 13 | BMC / Springer Nature | `www.biomedcentral.com/` | 503 | Springer Nature (Varnish) | Blocked (homepage & `bmcmedicine.../articles` both 503) | Blocked | Blocked | HTTP 503 |
| 14 | Cureus | `www.cureus.com/` | 403 | Cureus (Cloudflare) | Blocked | Blocked | Blocked | Cloudflare `Just a moment...` |
| 15 | Frontiers | `frontiersin.org/journals/medicine` | 200 | Frontiers (Nuxt/Express SSR) | `/journals/{j}/articles`, `/volumes?volume-id=N`, search | `/articles/{doi}/full` & `/pdf` (verified) | **20 scholarly meta tags** (`citation_*`, `citation_xml_url`, `citation_pdf_url`, `citation_author_institution`, `dc.identifier`), JSON-LD `ScholarlyArticle` | None observed |
| 16 | IJMR | `ijmr.org.in/` | 200 | WordPress/custom CMS (Apache) | `/archives/` → `/issue/{year}-{vol}-{num}/` (verified) | `/view-pdf/?&article=...` (verified) | `og:*`, JATS/XML hints | None observed |
| 17 | Scientific Literature Publishing | `sciltp.com/journals/ijctm/volumes-and-issues` | 200 | Custom Nuxt SSR (nginx) | `/volumes-and-issues/{year}_{vol}_{issue}` | Embedded Nuxt payload / JS routes | `og:*`, search, 2 editorial emails | None observed |

---

## 3. Platform Families & Reusable Adapter Grouping

Rather than building 17 independent crawlers, the websites naturally group into **8 reusable adapter families** (plus a **GenericPublisherAdapter** fallback):

| Family / Adapter | Sites Covered | Verified Status | Shared Strategy |
|---|---|---|---|
| `FrontiersAdapter` | #15 Frontiers | Accessible (HTTP 200) | Highwire meta (`20` tags) + JSON-LD + `citation_pdf_url` + `citation_xml_url` (JATS XML) |
| `ArphaPensoftAdapter` | #7 Pensoft / ARPHA | Accessible (HTTP 200) | `/articles` & `/issues` discovery + `/article/{id}/download/pdf/{fid}` + JATS XML support |
| `ViaMedicaOjsAdapter` | #10 Via Medica (OJS 2.3.6.0) | Partially accessible | Reuses existing `OJSCrawler` archive discovery; flags `/bc.php` browser verification cleanly |
| `SciPubAdapter` | #9 SciPub | Accessible (HTTP 200) | `/archive` → `/issue/{id}` discovery + JSON-LD + generic HTML/PDF metadata |
| `IjmrAdapter` | #16 IJMR | Accessible (HTTP 200) | `/archives/` → `/issue/{y}-{v}-{n}/` discovery + `/view-pdf/?&article=...` download resolution |
| `ScholasticaAdapter` | #4 Scholastica | Accessible (HTTP 200) | `/issues` discovery + generic HTML/PDF metadata fallback |
| `NuxtPublisherAdapter` | #17 SciLTP (and similar Nuxt/JSON-hydrated sites) | Accessible (HTTP 200) | Extracts embedded `__NUXT__` / structured JSON payloads when static HTML omits article links |
| `TermediaAdapter` | #1 Termedia | Accessible (HTTP 200) | Archive discovery (`/Journal/.../Archive`) + generic fallback |
| `GenericPublisherAdapter` | Unknown / future sites + blocked-signature sites (#2, #3, #5, #6, #8, #11, #12, #13, #14) | Fallback / Blocked classification | Detects Atypon/Literatum, Silverchair, Ingenta, Cureus, PLOS, Springer Nature signatures cleanly; classifies Cloudflare/403/503 without bypassing |

### Note on Blocked Platforms
Sites #2, #3, #5, #6, #8, #11, #13, #14 (and `plos.org` homepage #12) enforce Cloudflare challenges, CloudFront 403, or Varnish 503 protections. Per project policy:
- We **will not** attempt to bypass CAPTCHAs, Cloudflare Turnstile, or WAF protections.
- Adapters for **Atypon/Literatum**, **Silverchair**, **Ingenta**, and **PLOS** (`journals.plos.org` + documented public API) can include clean signature detection and mocked-fixture unit tests so they are ready whenever permitted/public access or official API keys are used.

---

## 4. Reusable Existing Modules Confirmed in Stage 1

| Existing Module | Reused Functionality |
|---|---|
| `app/html_metadata_extractor.py` | Highwire (`citation_*`), Dublin Core (`dc.*`), bepress/ePrints/PRISM, Open Graph, JSON-LD, OJS DOM, `evidence_detail` |
| `app/metadata_extractor.py` | Layout-first PDF title & title-anchored multilingual authors, cover-page skip, `evidence_trace` |
| `app/author_email_extractor.py` | RFC-strict email extraction, editorial/suspicious filtering, evidence-based matching, shared/multiple emails |
| `app/author_merger.py` | Title validation, Unicode normalization, HTML/PDF dedup, sequential `author_order`, independent confidence scores |
| `app/ocr_extractor.py` | Usable-text check + lazy RapidOCR fallback |
| `app/crawl_intelligence.py` | `verify_cross_source`, `is_record_complete_for_skip`, `detect_cross_journal_duplicates`, `plan_extraction_strategy`, `StrategyTrace` |
| `app/adapter_profiles.py` | Lock-safe atomic JSON profile store (`candidate` vs `validated`) |
| `app/quality_monitor.py` | Per-journal/platform diagnostics CSV + candidate regression fixture generator |
| `app/firebase_store.py` | Existing Firestore REST persistence + read-only `find_article_by_doi()` |
| `app/ojs.py` | `classify_failure`, `detect_anti_bot_challenge`, `OJSCrawler` (untouched for existing OJS behavior) |
| `app/crossref_client.py` | Optional DOI lookup helper (not required for extraction) |

---

## 5. Unresolved Limitations
1. 9 of 17 supplied URLs returned 403/503/Cloudflare challenges on standard HTTPX requests; full article-page DOM verification for those 9 cannot be completed without permitted access or official publisher APIs.
2. `#10 Via Medica` exposes an OJS `2.3.6.0` archive (HTTP 200), but article pages trigger a `/bc.php` browser verification redirect — must be classified accurately rather than bypassed.
3. `#1 Termedia`, `#4 Scholastica`, and `#17 SciLTP` render partial/dynamic content on listing pages; their exact article-page metadata richness will be validated during Stage 6 (`publisher_coverage_report.csv`).
