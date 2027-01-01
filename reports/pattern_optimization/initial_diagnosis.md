# Initial Diagnosis — 99-Site Live Validation Campaign (`mental health`)

- **Campaign source:** `reports/100plus_validation/` (baseline run on `test/100plus-medical-sites-validation` from `main` `dd430e9`)
- **Optimization branch:** `improvement/bulk-validation-pattern-optimization`
- **Firestore writes during campaign:** `0` (`NullFirestoreStore` + `persist_to_firestore=False`)
- **Primary CSV schema check:** Exact 11 columns (`export_clean_csv.CSV_COLUMNS`) verified `True` on `all_sites_extracted_authors.csv` and all 6 pattern CSVs.

## 1. Reconciled Campaign Totals vs Report

Every aggregate count in `100plus_medical_sites_validation_report.md` reconciles exactly against the underlying CSVs:

| Metric | Report | CSV Reconciled | Match |
|---|---:|---:|:---:|
| Source Excel URLs | 107 | 107 | Exact |
| Classified & tested sites | 99 | 99 | Exact |
| Review / unclassified sites | 8 | 8 | Exact |
| Sum of `pdfs_downloaded` | 1,391 | 1,391 | Exact |
| Sum of `pdfs_processed` | 463 | 463 | Exact |
| Valid titles (`title_extraction_status=OK`) | 461 | 461 | Exact |
| Missing titles | 2 | 2 | Exact |
| Author-level CSV rows | 1,460 | 1,460 | Exact |
| Non-empty `author_name` rows | 1,425 | 1,425 | Exact |
| Matched `author_email` rows | 342 | 342 | Exact |
| Unassigned article emails | 405 | 405 | Exact |
| `stage_timings.csv` rows | — | 1,108 | Exact |

> **Critical distinction:** Out of `463` processed paper rows in `paper_validation_details.csv`, only **`286`** were actually `DOWNLOADED` and `PROCESSED` PDFs (`278` OJS, `7` Custom Archive, `1` Publisher). The other **`177`** were `NO_PDF_URL` / `NOT_APPLICABLE` metadata/API/HTML records (`120` Publisher, `57` JavaScript).

## 2. Reconciled Pattern-by-Pattern Metrics

| Pattern | Sites | Full % | Meta-Only % | Blocked % | No Match % | Failed % | DL | Proc. | Avg Proc/Site | Titles | Authors | Avg Auth/Paper | Matched Emails | Email % | Unassigned | Avg Time |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PATTERN_1_OJS` | 57 | 63.2% (36) | 5.3% (3) | 15.8% (9) | 10.5% (6) | 5.3% (3) | 818 | 278 | 4.88 | 276 | 906 | 3.26 | 335 | 37.0% | 404 | 165.5s |
| `PATTERN_2_PUBLISHER` | 10 | 10.0% (1) | 60.0% (6) | 0.0% (0) | 30.0% (3) | 0.0% (0) | 102 | 121 | 12.10 | 121 | 401 | 3.31 | 1 | 0.2% | 0 | 72.8s |
| `PATTERN_3_CUSTOM_ARCHIVE` | 26 | 15.4% (4) | 0.0% (0) | 3.8% (1) | 69.2% (18) | 11.5% (3) | 471 | 7 | 0.27 | 7 | 6 | 0.86 | 5 | 83.3% | 1 | 310.2s |
| `PATTERN_4_MEDICAL_REPOSITORY` | 0 | — | — | — | — | — | 0 | 0 | — | 0 | 0 | — | 0 | — | 0 | — |
| `PATTERN_5_API_INDEX` | 0 | — | — | — | — | — | 0 | 0 | — | 0 | 0 | — | 0 | — | 0 | — |
| `PATTERN_6_JAVASCRIPT` | 6 | 16.7% (1) | 33.3% (2) | 0.0% (0) | 50.0% (3) | 0.0% (0) | 0 | 57 | 9.50 | 57 | 112 | 1.96 | 1 | 0.9% | 0 | 21.6s |

## 3. Data-Quality Audit Findings

- **Duplicate `article_url` records:** **20** exact duplicates in `paper_validation_details.csv` — **100% caused by `SITE_036` (`najp.us`) and `SITE_042` (`nzjp.scholasticahq.com`) sharing 20/20 identical platform-wide Scholastica API results**.
- **Duplicate email assigned to >1 author on same article:** **0** (clean!).
- **Editorial-like emails assigned as `author_email`:** **0** (clean!).
- **Suspicious `author_name` rows (len≤2, >70 chars, `@`, `university`, `department`):** **60** — **all originating from `SITE_068` (`journals.viamedica.pl/child_neurology`) OAI-PMH Dublin Core `<dc:creator>` packing `"Surname, Firstname; Affiliation..."`**.
- **Over-cap PDF downloads (`>20`):** **9** websites (`SITE_002=58`, `SITE_032=88`, `SITE_034=41`, `SITE_044=22`, `SITE_069=50`, `SITE_085=24`, `SITE_091=81`, `SITE_092=34`, `SITE_102=24`).
- **Sites with `pdfs_downloaded > 0` and `pdfs_processed == 0`:** **20** websites (12 Custom Archive, 5 OJS, 3 Publisher), all silently labeled `NO_MATCHING_PAPERS` with empty `failure_reason`.
- **Missing titles:** **2** (`SITE_028` `anamentalhealth.com/index.php/pub/article/view/2`, `SITE_080` `jptmh.com/index.php/jptmh/article/view/11231`).
- **False non-academic `FULL_EXTRACTION`:** `SITE_047` (`therapyroute.com`) — therapy directory emitting `"Articles about Addiction | TherapyRoute"`, `author_name="TherapyRoute"`, and hotline email `pat@papyrus-uk.org`.
