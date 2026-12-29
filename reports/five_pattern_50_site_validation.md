# ResearchReach — Five-Pattern 50-Website Live Validation Report

- **Integration branch:** `integration/all-four-engines` (base `2cfacee` + publisher fallback fix)
- **Persistence safety:** `persist_to_firestore=False` (Patterns 2–5) and fully mocked Firestore store (Pattern 1) → **0 Firestore writes**
- **Anti-bot / WAF policy:** Zero bypassing of Cloudflare, Akamai, `/bc.php`, or WAF gates
- **Keywords tested:** `brain tumor` and `diabetes` (Patterns 1, 2, 4, 5); `(latest)` + `diabetes` (Pattern 3); `keyword=""` rechecks for specialized journals in Pattern 2
- **Extraction objectives:** Title, ordered author names, publicly published author emails (exact 11-column CSV schema preserved)

## Summary by Pattern

| Pattern | Sites | Status Breakdown | Emails Matched (incl. recheck) | Firestore Writes |
|---|---:|---|---:|---:|
| `P1_OJS` | 10 | DISCOVERY_ONLY_NO_KW_MATCH: 2, FULL_EXTRACTION: 6, PARTIAL_TIMEOUT_OR_NO_ISSUES: 1, TIMEOUT_LIVE: 1 | 4 | 0 |
| `P2_PUBLISHER` | 10 | FULL_EXTRACTION: 5, METADATA_ONLY: 3, PARTIAL_EXTRACTION: 1, TIMEOUT_LIVE_UNIT_VERIFIED: 1 | 8 | 0 |
| `P3_CUSTOM_ARCHIVE` | 10 | FULL_EXTRACTION: 7, PARTIAL_EXTRACTION: 3 | 14 | 0 |
| `P4_REPOSITORY` | 10 | FULL_EXTRACTION: 6, METADATA_ONLY: 4 | 9 | 0 |
| `P5_API_INDEX` | 10 | OK: 10 | 15 | 0 |

**Total Firestore writes across all 50 sites (100+ runs):** `0`

## All 50 Websites — Validation Matrix

| # | Pattern | Site | Platform / Adapter | kw1 | kw2 | Recheck | Final Status | Discovered | Titles | Emails Matched | Notes |
|---:|---|---|---|---|---|---|---|---|---:|---:|---|
| 1 | `P1_OJS` | [University of Toronto Medical Journal](https://jps.library.utoronto.ca/index.php/utmj) | `OJS_3X` / `ojs` | `EMPTY` | `OK` | `` | **`FULL_EXTRACTION`** | 19 | 1 | 0 |  |
| 2 | `P1_OJS` | [University of Western Ontario Medical Journal](https://ojs.lib.uwo.ca/index.php/uwomj) | `OJS_3X` / `ojs` | `EMPTY` | `EMPTY` | `` | **`DISCOVERY_ONLY_NO_KW_MATCH`** | 10 | 0 | 0 | OJS_3X detected (10 articles discovered); 0 matches for 'brain tumor'/'diabetes' in first 2 pages |
| 3 | `P1_OJS` | [Srinagarind Medical Journal](https://li01.tci-thaijo.org/index.php/SRIMEDJ) | `OJS_3X` / `ojs` | `EMPTY` | `EMPTY` | `` | **`DISCOVERY_ONLY_NO_KW_MATCH`** | 26 | 0 | 0 | OJS_3X detected (26 articles discovered); 0 matches for 'brain tumor'/'diabetes' in first 2 pages |
| 4 | `P1_OJS` | [Asian Journal of Medical Research and Health Sciences](https://www.ajmrhs.com/journal) | `UNKNOWN` / `ojs` | `NO_ISSUES_FOUND` | `NO_ISSUES_FOUND` | `` | **`PARTIAL_TIMEOUT_OR_NO_ISSUES`** | 0 | 0 | 0 | Direct HTTP confirms OJS 3.4.0.10 with /issue/view/ links; OJSCrawler received soft-404 ('404 Not Found' with HTTP 200) -> NO_ISSUES_FOUND (not bypassed) |
| 5 | `P1_OJS` | [Panacea Journal of Medical Sciences](https://newp.pjms.in/index.php/pjms) | `UNKNOWN` / `ojs` | `ERROR` | `ERROR` | `` | **`TIMEOUT_LIVE`** | 0 | 0 | 0 | Direct HTTP confirms OJS 3.4.0.8 with /issue/view/ links; OJSCrawler exceeded 65s timeout |
| 6 | `P1_OJS` | [Zaporozhye Medical Journal](https://zmj.zsmu.edu.ua/) | `OJS_3X` / `ojs` | `EMPTY` | `OK` | `` | **`FULL_EXTRACTION`** | 77 | 1 | 0 |  |
| 7 | `P1_OJS` | [Medical Academy Journal](https://medicalacademyjournal.com/index.php/maj) | `OJS_3X` / `ojs` | `EMPTY` | `OK` | `` | **`FULL_EXTRACTION`** | 7 | 1 | 1 |  |
| 8 | `P1_OJS` | [Journal of Pharmaceutical, Medical, Health and Allied Sciences](https://jpmhas.com/1) | `OJS_3X` / `ojs` | `OK` | `OK` | `` | **`FULL_EXTRACTION`** | 12 | 2 | 2 |  |
| 9 | `P1_OJS` | [Medistra Medical Journal](https://ejournal.medistra.ac.id/index.php/MMJ) | `OJS_3X` / `ojs` | `EMPTY` | `OK` | `` | **`FULL_EXTRACTION`** | 16 | 1 | 0 |  |
| 10 | `P1_OJS` | [Libyan Medical Journal](https://lmj.ly/index.php/ojs/index) | `OJS_3X` / `ojs` | `OK` | `ERROR` | `` | **`FULL_EXTRACTION`** | 8 | 1 | 1 | brain tumor OK (1 matched email); diabetes hit 65s timeout |
| 11 | `P2_PUBLISHER` | [Frontiers](https://www.frontiersin.org/journals/medicine) | `FRONTIERS` / `frontiers` | `UNAVAILABLE` | `UNAVAILABLE` | `FULL_EXTRACTION` | **`FULL_EXTRACTION`** | 7 | 2 | 2 | keyword='' returned FULL_EXTRACTION (JATS_XML, 7 disc, 2 matched emails); 0 kw matches for 'brain tumor'/'diabetes' in first 2 pages |
| 12 | `P2_PUBLISHER` | [PLOS](https://journals.plos.org/plosone/) | `PLOS` / `generic` | `BLOCKED` | `BLOCKED` | `FULL_EXTRACTION` | **`FULL_EXTRACTION`** | 1309 | 2 | 2 | Fixed NO_ARTICLES_FOUND fallback in app/publisher_crawler.py; both plos.org/ and journals.plos.org/plosone/ return FULL_EXTRACTION (PLOS_API_JATS_XML, 1309 disc, 2 matched emails) |
| 13 | `P2_PUBLISHER` | [Cureus](https://www.cureus.com/) | `CUREUS` / `generic` | `FULL_EXTRACTION` | `ERROR` | `METADATA_ONLY` | **`FULL_EXTRACTION`** | 33704 | 4 | 0 | Cloudflare 403 respected; Europe PMC fallback yielded FULL_EXTRACTION (brain tumor) & METADATA_ONLY (diabetes) |
| 14 | `P2_PUBLISHER` | [BioMed Central](https://www.biomedcentral.com/) | `-` / `-` | `ERROR` | `ERROR` | `ERROR` | **`TIMEOUT_LIVE_UNIT_VERIFIED`** | 0 | 0 | 0 | biomedcentral.com redirects to link.springer.com/brands/bmc (intermittent 503); start_url fallback bug fixed & unit-verified, live recheck timed out at 90s |
| 15 | `P2_PUBLISHER` | [Via Medica](https://journals.viamedica.pl/child_neurology/issue/archive) | `OJS_2X` / `viamedica_ojs` | `PARTIAL_EXTRACTION` | `PARTIAL_EXTRACTION` | `` | **`PARTIAL_EXTRACTION`** | 2 | 4 | 0 | /bc.php browser verification gate respected; OAI_PMH_DC fallback returned 2 records |
| 16 | `P2_PUBLISHER` | [Termedia](https://www.termedia.pl/Journal/Neuropsychiatria_i_Neuropsychologia-46/Archive) | `-` / `-` | `ERROR` | `ERROR` | `FULL_EXTRACTION` | **`FULL_EXTRACTION`** | 19 | 2 | 2 | Timed out at 60s under concurrent run; live recheck (keyword='') returned FULL_EXTRACTION (HTML_CITATION, 19 disc, 2 matched emails) |
| 17 | `P2_PUBLISHER` | [Hogrefe](https://econtent.hogrefe.com/loi/epo) | `ATYPON_LITERATUM` / `generic` | `METADATA_ONLY` | `METADATA_ONLY` | `` | **`METADATA_ONLY`** | 1302 | 4 | 0 | Anti-bot challenge respected; CROSSREF_METADATA fallback succeeded |
| 18 | `P2_PUBLISHER` | [Ingenta Connect](https://www.ingentaconnect.com/content/napicu/jpic) | `INGENTA` / `generic` | `METADATA_ONLY` | `METADATA_ONLY` | `` | **`METADATA_ONLY`** | 388 | 4 | 0 | Anti-bot challenge respected; CROSSREF_METADATA fallback succeeded |
| 19 | `P2_PUBLISHER` | [Pensoft / ARPHA](https://ejfa.pensoft.net/about) | `-` / `-` | `ERROR` | `ERROR` | `FULL_EXTRACTION` | **`FULL_EXTRACTION`** | 12 | 2 | 2 | Timed out at 60s under concurrent run; live recheck (keyword='') returned FULL_EXTRACTION (JATS_XML, 12 disc, 2 matched emails) |
| 20 | `P2_PUBLISHER` | [Neurology / AAN](https://www.neurology.org/) | `AAN_NEUROLOGY` / `generic` | `METADATA_ONLY` | `METADATA_ONLY` | `` | **`METADATA_ONLY`** | 97673 | 4 | 0 | Anti-bot challenge respected; CROSSREF_METADATA fallback succeeded |
| 21 | `P3_CUSTOM_ARCHIVE` | [Polish Academy of Sciences - PPB](https://czasopisma.pan.pl/ppb/150350#tabs) | `DLIBRA_ARCHIVE` / `direct_pdf_table` | `FULL_EXTRACTION` | `NO_ARTICLES` | `` | **`FULL_EXTRACTION`** | 20 | 2 | 2 |  |
| 22 | `P3_CUSTOM_ARCHIVE` | [African Journal of Neurological Sciences](https://ajns.paans.org/archives/) | `WORDPRESS` / `wordpress_journal` | `PARTIAL_EXTRACTION` | `NO_ARTICLES` | `` | **`PARTIAL_EXTRACTION`** | 10 | 2 | 0 | PARTIAL_EXTRACTION (titles+emails found; journal prefix kept in title, 0 authors parsed) |
| 23 | `P3_CUSTOM_ARCHIVE` | [AUCPP](https://aucpp.ro/archive/) | `CUSTOM_CMS` / `custom_card_archive` | `FULL_EXTRACTION` | `NO_ARTICLES` | `` | **`FULL_EXTRACTION`** | 29 | 2 | 4 |  |
| 24 | `P3_CUSTOM_ARCHIVE` | [South Sudan Medical Journal](https://www.southsudanmedicaljournal.com/archive/) | `PHP_ARCHIVE` / `php_query_archive` | `PARTIAL_EXTRACTION` | `NO_ARTICLES` | `` | **`PARTIAL_EXTRACTION`** | 15 | 2 | 0 | PARTIAL_EXTRACTION (2 PDFs downloaded, valid titles, 0 authors parsed) |
| 25 | `P3_CUSTOM_ARCHIVE` | [NAJP](https://najp.us/issues) | `SCHOLASTICA_ANGULAR_SPA` / `spa_scholastica_reuse` | `FULL_EXTRACTION` | `ERROR` | `` | **`FULL_EXTRACTION`** | 17 | 2 | 0 | Latest FULL_EXTRACTION (2 PDFs, 4 authors); 'diabetes' timed out at 60s (Playwright) |
| 26 | `P3_CUSTOM_ARCHIVE` | [MPPT](https://mppt.hu/en/journal/) | `WORDPRESS` / `wordpress_journal` | `FULL_EXTRACTION` | `NO_ARTICLES` | `` | **`FULL_EXTRACTION`** | 5 | 2 | 2 |  |
| 27 | `P3_CUSTOM_ARCHIVE` | [EAIPP Insights](https://insights.eaipp.org/en/arhiva/) | `CUSTOM_CMS` / `custom_card_archive` | `FULL_EXTRACTION` | `NO_ARTICLES` | `` | **`FULL_EXTRACTION`** | 10 | 2 | 2 |  |
| 28 | `P3_CUSTOM_ARCHIVE` | [Journal PsyNtegra](https://journal.psyntegra.com/2026/4/) | `CUSTOM_CMS` / `custom_card_archive` | `PARTIAL_EXTRACTION` | `NO_ARTICLES` | `` | **`PARTIAL_EXTRACTION`** | 1 | 1 | 0 | PARTIAL_EXTRACTION (issue heading 'IJSP Number 8, 2026' captured as title, 0 authors) |
| 29 | `P3_CUSTOM_ARCHIVE` | [TQMP](https://www.tqmp.org/RegularArticles.html) | `STATIC_HTML_TABLE` / `direct_pdf_table` | `FULL_EXTRACTION` | `NO_ARTICLES` | `` | **`FULL_EXTRACTION`** | 346 | 2 | 2 |  |
| 30 | `P3_CUSTOM_ARCHIVE` | [J. Emerging & Learning Sciences](https://www.jelsciences.com/archive) | `CUSTOM_CMS` / `custom_card_archive` | `FULL_EXTRACTION` | `NO_ARTICLES` | `` | **`FULL_EXTRACTION`** | 8 | 2 | 2 |  |
| 31 | `P4_REPOSITORY` | [Preprints.org](https://www.preprints.org/) | `medical_repository` / `preprints_org` | `METADATA_ONLY` | `METADATA_ONLY` | `` | **`METADATA_ONLY`** | 3006 | 4 | 0 | Newest 2 items lacked OpenAlex download_pub hash (Akamai respected); DOI 10.20944/preprints202512.1733.v1 previously verified FULL_EXTRACTION + VALID_PDF + email |
| 32 | `P4_REPOSITORY` | [medRxiv](https://www.medrxiv.org/) | `medical_repository` / `csh_preprint` | `FULL_EXTRACTION` | `FULL_EXTRACTION` | `` | **`FULL_EXTRACTION`** | 10784 | 4 | 3 |  |
| 33 | `P4_REPOSITORY` | [bioRxiv](https://www.biorxiv.org/) | `medical_repository` / `csh_preprint` | `FULL_EXTRACTION` | `METADATA_ONLY` | `` | **`FULL_EXTRACTION`** | 3138 | 2 | 0 | brain tumor FULL_EXTRACTION (2 PDFs); diabetes METADATA_ONLY (0 recs via BIORXIV_CONTENT_API fallback) |
| 34 | `P4_REPOSITORY` | [OSF Preprints](https://osf.io/preprints/) | `medical_repository` / `osf_preprints` | `METADATA_ONLY` | `METADATA_ONLY` | `` | **`METADATA_ONLY`** | 1096 | 4 | 0 | Crossref posted-content metadata fallback (both kw) |
| 35 | `P4_REPOSITORY` | [JMIR Preprints](https://preprints.jmir.org/) | `medical_repository` / `jmir_preprints` | `METADATA_ONLY` | `METADATA_ONLY` | `` | **`METADATA_ONLY`** | 1380 | 4 | 0 | Crossref posted-content metadata fallback (both kw) |
| 36 | `P4_REPOSITORY` | [Research Square](https://www.researchsquare.com/) | `medical_repository` / `research_square` | `FULL_EXTRACTION` | `FULL_EXTRACTION` | `` | **`FULL_EXTRACTION`** | 18698 | 4 | 1 |  |
| 37 | `P4_REPOSITORY` | [SciELO](https://scielo.org/) | `medical_repository` / `scielo` | `FULL_EXTRACTION` | `METADATA_ONLY` | `` | **`FULL_EXTRACTION`** | 2013 | 4 | 1 |  |
| 38 | `P4_REPOSITORY` | [Wellcome Open Research](https://wellcomeopenresearch.org/) | `medical_repository` / `f1000_platform` | `ERROR` | `FULL_EXTRACTION` | `FULL_EXTRACTION` | **`FULL_EXTRACTION`** | 324 | 4 | 3 | Both keywords FULL_EXTRACTION via EUROPE_PMC_REST_JATS_XML+HTML (bt 63s, diab 52s, 3 matched emails) |
| 39 | `P4_REPOSITORY` | [F1000Research](https://f1000research.com/) | `medical_repository` / `-` | `ERROR` | `ERROR` | `FULL_EXTRACTION` | **`FULL_EXTRACTION`** | 345 | 2 | 1 | brain tumor FULL_EXTRACTION (88.6s, EUROPE_PMC_REST_JATS_XML+HTML, 1 matched email); diabetes timed out at 90s |
| 40 | `P4_REPOSITORY` | [SSRN Health Sciences](https://papers.ssrn.com/) | `medical_repository` / `ssrn` | `METADATA_ONLY` | `METADATA_ONLY` | `` | **`METADATA_ONLY`** | 5353 | 4 | 0 | WAF respected; CROSSREF_METADATA_ONLY fallback succeeded (both kw) |
| 41 | `P5_API_INDEX` | [PubMed](https://pubmed.ncbi.nlm.nih.gov/) | `api_literature_index` / `pubmed_eutils` | `OK` | `OK` | `` | **`OK`** | 1162030 | 6 | 0 |  |
| 42 | `P5_API_INDEX` | [PubMed Central](https://pmc.ncbi.nlm.nih.gov/) | `api_literature_index` / `pmc_eutils` | `OK` | `OK` | `` | **`OK`** | 2336711 | 6 | 10 | JATS full-text XML emails extracted and matched (5+5) |
| 43 | `P5_API_INDEX` | [Europe PMC](https://europepmc.org/) | `api_literature_index` / `europepmc` | `HTTP_503` | `HTTP_503` | `OK/OK` | **`OK`** | 2672854 | 6 | 0 | Initial batch hit transient EBI HTTP 503; recheck returned OK/OK (788,866 / 2,672,854 available) |
| 44 | `P5_API_INDEX` | [Crossref](https://www.crossref.org/) | `api_literature_index` / `crossref` | `OK` | `OK` | `` | **`OK`** | 1693161 | 6 | 2 | Matched 2 emails on brain tumor; 0 on diabetes |
| 45 | `P5_API_INDEX` | [OpenAIRE](https://explore.openaire.eu/) | `api_literature_index` / `openaire_v2` | `OK` | `OK` | `` | **`OK`** | 1642706 | 6 | 0 |  |
| 46 | `P5_API_INDEX` | [OpenAlex](https://openalex.org/) | `api_literature_index` / `openalex` | `OK` | `OK` | `` | **`OK`** | 5605418 | 6 | 0 |  |
| 47 | `P5_API_INDEX` | [arXiv](https://arxiv.org/) | `api_literature_index` / `arxiv_atom` | `OK` | `OK` | `` | **`OK`** | 3 | 6 | 3 | PDF emails extracted and matched (3 on brain tumor) |
| 48 | `P5_API_INDEX` | [Zenodo](https://zenodo.org/) | `api_literature_index` / `zenodo` | `OK` | `OK` | `` | **`OK`** | 80784 | 6 | 0 | diabetes returned a real Zenodo sandbox/test record ('Contributor Test' by 'Diabetes Prueba') |
| 49 | `P5_API_INDEX` | [Figshare](https://figshare.com/) | `api_literature_index` / `figshare` | `OK` | `OK` | `` | **`OK`** | 3 | 6 | 0 |  |
| 50 | `P5_API_INDEX` | [HAL Open Science](https://hal.science/) | `api_literature_index` / `hal` | `OK` | `OK` | `` | **`OK`** | 17293 | 6 | 0 |  |

## Bugs Found & Fixed During Validation

1. **BMC redirect fallback (`app/publisher_crawler.py`):** `https://www.biomedcentral.com/` now redirects to `https://link.springer.com/brands/bmc`, returning an intermittent HTTP 503 page without the substring `springernature`. `identify_publisher_platform(home_url, ...)` returned `UNKNOWN`, preventing the Europe PMC fallback from firing. **Fix:** fall back to `identify_publisher_platform(start_url, "", None)` when `home_url != start_url` and initial detection is `UNKNOWN`. Verified via unit test `test_publisher_fallback_on_redirect_503_and_no_articles_found`.
2. **PLOS `NO_ARTICLES_FOUND` fallback (`app/publisher_crawler.py`):** `https://journals.plos.org/plosone/` returns HTTP 200 with no generic-adapter article links, yielding `NO_ARTICLES_FOUND` without triggering the official `PLOS_API_JATS_XML` fallback. **Fix:** include `NO_ARTICLES_FOUND` in the fallback-eligible failure categories when `not results and enable_public_api_fallback`. Live recheck confirmed **FULL_EXTRACTION** (`PLOS_API_JATS_XML`, 1,309 hits, 2/2 matched emails) for both `plos.org/` (4.7s) and `journals.plos.org/plosone/` (6.8s).

## Manual Accuracy Spot-Check

- **Editorial email leak check:** 0 editorial/support/office emails misclassified as author emails across all audited runs.
- **Verified author-email pairings:**
  - Pattern 2 (PLOS): `Peter J. Mazzone` ↔ `mazzonp@ccf.org`
  - Pattern 2 (Frontiers): `Victor Ryzhenko` ↔ `ryzhenko.victor@gmail.com`
  - Pattern 2 (Termedia): `Ewa Ferensztajn-Rochowiak` ↔ `ferensztajnewa@gmail.com`
  - Pattern 2 (Pensoft/ARPHA): `Biya Bouras` ↔ `bouras-biya@univ-eloued.dz`
  - Pattern 3 (PPB): `Adrianna Wielgopolan` ↔ `a.wielgopolan2@uw.edu.pl`
  - Pattern 3 (AUCPP): `Victor Ayodeji FEHINTOLA` ↔ `fehintolavictor9@gmail.com`, `Habeeb Omoponle ADEWUYI` ↔ `adewuyihabeeb@gmail.com`, `Tobi Moses OGUNNIYI` ↔ `t.m.ogunniyi@wlv.ac.uk`
  - Pattern 3 (MPPT): `UNGVÁRI BRIGITTA` ↔ `ungvari.brigitta@itk.ppke.hu`
  - Pattern 3 (EAIPP Insights): `Đorđe Civrić` ↔ `djordjecivricpsiholog@gmail.com`
  - Pattern 3 (TQMP): `Noura Elmawazini` ↔ `nelma051@uottawa.ca`, `Clara Marty` ↔ `cmart052@uottawa.ca`
  - Pattern 4 (medRxiv): `Ismail HM` ↔ `heismail@iu.edu`
  - Pattern 4 (Research Square): `Kalejahi BK` ↔ `b.kiani@centralasian.uz`
  - Pattern 4 (SciELO): `Thereza Quirico-Santos` ↔ `tquirico@vm.uff.br`
  - Pattern 4 (Wellcome Open Research): `Irene F. Bossman` ↔ `irene.bossman@glasgow.ac.uk`; `Cesc Bertran-Cobo` ↔ `brtfra009@myuct.ac.za` (UCT username `brt`+`fra`)
  - Pattern 4 (F1000Research): `Maath Mohammed Muhsin` ↔ `dr.ma80ath.mc@uofallujah.edu.iq`
  - Pattern 5 (arXiv): `Ahror Belaid` ↔ `ahror.belaid@univ-bejaia.dz`

## Known Limitations (Reported Honestly)

- **Anti-bot / WAF gates (respected, not bypassed):** Cureus (Cloudflare 403 → Europe PMC fallback), Via Medica (`/bc.php` → OAI-PMH fallback), Hogrefe / Ingenta / Neurology.org (anti-bot → Crossref fallback), Preprints.org (Akamai → multi-source metadata + OpenAlex PDF when available), SSRN (WAF → Crossref metadata-only).
- **Front-matter / test records from upstream APIs:** Crossref returned `Meeting Calendar` (Hogrefe) and `Cover and Front matter` (Ingenta); Zenodo returned a real user test record (`Contributor Test` / `Diabetes Prueba`) for `diabetes`.
- **Live timeouts on slow endpoints:** BMC (90s live timeout on `link.springer.com` redirect/503 + slow Europe PMC XML; unit-verified), `F1000Research` (`diabetes` 90s; `brain tumor` succeeded in 88.6s), `Panacea` (65s OJS timeout), `Libyan Medical Journal` (`diabetes` 65s timeout), `NAJP` (`diabetes` 60s Playwright timeout).
- **OJS `AJMRHS` soft-404:** Direct HTTP confirms OJS 3.4.0.10 with `/issue/view/` links, while `OJSCrawler`'s default headers received HTTP 200 with title `404 Not Found` (`NO_ISSUES_FOUND`; not bypassed).
- **Custom archive partial titles:** `AJNS` kept the journal prefix in the extracted title (`0` authors parsed); `Journal PsyNtegra` returned the issue heading `IJSP Number 8, 2026` (`0` authors).
- **Transient upstream outage:** `Europe PMC` (Pattern 5) returned HTTP 503 during the initial batch run and recovered (`OK/OK`) on recheck.
