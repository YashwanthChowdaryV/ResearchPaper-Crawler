# API-First Medical Literature Index — 30-Site Live Reconnaissance Report

**Branch:** `feature/api-first-literature-index` (from `main` at `369ff74`)  
**Date:** 2026-12-29  
**Test Query:** `"brain tumor"`  
**Policy:** Strictly unauthenticated, no API keys, no logins, no CAPTCHA/WAF bypassing, zero Firestore writes.

---

## Summary

- **30** candidate websites tested live with real HTTP keyword-search requests.
- **19 verified public unauthenticated keyword-search APIs** supported across **11 reusable adapters** (including **8 DSpace 7+** repositories served by one `DSpace7Adapter`).
- **1** enrichment-only passage API (`LitSense 2` — `PARTIAL`).
- **10** excluded (API key/WAF/403/404/DNS/maintenance/no public search API).

*(Note: Output sticks strictly to the existing ResearchReach contract — Title, Author Names, Author Emails, and the exact 11-column CSV schema in `export_clean_csv.CSV_COLUMNS`.)*

---

## Group A — Bibliographic & Medical Literature APIs (13 targets)

| # | Website | Actual API Endpoint | Auth? | Keyword Search | Format | Live Hits (`"brain tumor"`) | Metadata | Full Text / PDF | Classification | Notes |
|---:|---|---|---|---|---|---:|---|---|---|---|
| 1 | [PubMed](https://pubmed.ncbi.nlm.nih.gov/) | `https://eutils.ncbi.nlm.nih.gov/entrez/eutils/` (`esearch` + `efetch`) | No | Yes | JSON + XML | `308,216` | Title, authors, affiliations, emails in affiliation, abstract, DOI, PMID | Links/abstract XML (`3 req/s`) | **FULL** | EFetch returns `PubmedArticleSet` XML |
| 2 | [PubMed Central](https://pmc.ncbi.nlm.nih.gov/) | `https://eutils.ncbi.nlm.nih.gov/entrez/eutils/` (`db=pmc`) | No | Yes | JSON + JATS XML | `896,684` | Title, authors, affs, emails, DOI, PMCID | Full JATS XML (`3 req/s`) | **EXISTING OVERLAP / FULL** | Overlaps Engine 4 `ncbi_pmc`; reused cleanly |
| 3 | [Europe PMC](https://europepmc.org/) | `https://www.ebi.ac.uk/europepmc/webservices/rest/search` | No | Yes | JSON + JATS XML | `788,692` | Title, authors, affs, abstract, DOI, PMCID | `fullTextXML` + OA PDF links | **FULL** | `cursorMark` pagination |
| 4 | [Crossref](https://www.crossref.org/) | `https://api.crossref.org/works` | No | Yes | JSON | `1,693,148` | Title, authors, ORCIDs, abstract, DOI, `link` | Publisher URL/PDF link (varies) | **METADATA** | `3 req/s` polite pool (`mailto`) |
| 5 | [DataCite](https://datacite.org/) | `https://api.datacite.org/dois` | No | Yes (when up) | JSON | `0` (`503` / timeout) | — | — | **EXCLUDED** | Returned `503 under heavy load` + `ReadTimeout` live |
| 6 | [OpenAIRE](https://explore.openaire.eu/) | `https://api.openaire.eu/graph/v2/researchProducts` | No | Yes | JSON | `175,828` | Title, descriptions, PIDs, instances | OA landing/PDF URLs where listed | **PARTIAL / METADATA** | `v1` returned `405`; **`v2` is live (`HTTP 200`)** |
| 7 | [OpenAlex](https://openalex.org/) | `https://api.openalex.org/works` | No* | Yes | JSON | `1,647,475` | Title, authorships, affs, ORCIDs, inverted abstract, DOI | OA PDF links (`locations`) | **FULL** *(budgeted)* | Anonymous `$0.10/day` (`100` searches/day, `x-ratelimit-limit-usd: 0.1`) |
| 8 | [arXiv](https://arxiv.org/) | `https://export.arxiv.org/api/query` | No | Yes | Atom XML | `2` (requested `2`) | Title, authors, abstract, arXiv ID | Direct PDF (`arxiv.org/pdf/...`) | **FULL** | Respect 1 req / 3 s |
| 9 | [PubTator 3](https://www.ncbi.nlm.nih.gov/research/pubtator3/) | `https://www.ncbi.nlm.nih.gov/research/pubtator3-api/search/` | No | Maintenance | JSON | `0` (`400`) | — | — | **EXCLUDED** | Live response: `"We are currently updating the Database"` |
| 10 | [LitSense 2](https://www.ncbi.nlm.nih.gov/research/litsense2/) | `https://www.ncbi.nlm.nih.gov/research/litsense2-api/api/sentences/` | No | Passage-only | JSON | `100` sentences | `pmid`, `pmcid`, `section`, `text`, `annotations` | No title/authors/DOI | **PARTIAL (Enrichment only)** | Not suitable as primary paper-discovery adapter |
| 11 | [Zenodo](https://zenodo.org/) | `https://zenodo.org/api/records` | No | Yes | JSON | `80,776` | Title, creators, affs, abstract, DOI | Direct PDF files (`30 req/min`) | **FULL** | Overlaps Engine 4 `zenodo`; reused cleanly |
| 12 | [Figshare](https://figshare.com/) | `https://api.figshare.com/v2/articles/search` | No | Yes (`POST`) | JSON | `2` (requested `2`) | Title, authors, DOI, descriptions (detail) | File download URLs (detail) | **FULL** | Overlaps Engine 4 `figshare`; reused cleanly |
| 13 | [BioMed Central](https://www.biomedcentral.com/) | `https://api.springernature.com/openaccess/json` | Yes (API key) | — | HTML `502` | `0` (`502`) | — | — | **EXCLUDED** | Springer Nature API requires API key; `502` live |

---

## Group B — Institutional & Research Repositories (17 targets)

| # | Website | Actual API Endpoint | Auth? | Keyword Search | Format | Live Hits (`"brain tumor"`) | PDF / Bundles | Classification | Notes |
|---:|---|---|---|---|---|---:|---|---|---|
| 14 | [Lund University Publications](https://lup.lub.lu.se/search/) | `/search/ws/export` (`404`) | — | No verified API | HTML `404` | `0` | — | **EXCLUDED** | Endpoint returned `404` |
| 15 | [University of Lausanne — IRIS](https://iris.unil.ch/) | `https://api.unil.ch/iris/server/api/discover/search/objects` | No | Yes | JSON | `3,643` | `bundles` link present | **FULL** | `DSpace7Adapter` |
| 16 | [UPF Repositori](https://repositori.upf.edu/) | `/server/api/discover/search/objects` | — | Unreachable | `ReadError` | `0` | — | **EXCLUDED** | Connection reset on both probes |
| 17 | [Imperial College — Spiral](https://spiral.imperial.ac.uk/) | `/server/api/discover/search/objects` | Blocked | No | HTML `405` | `0` | — | **EXCLUDED** | Human Verification gate (`405`) |
| 18 | [Waikato Research Commons](https://researchcommons.waikato.ac.nz/) | `/server/api/discover/search/objects` | Blocked | No | HTML `403` | `0` | — | **EXCLUDED** | System offline / blocked (`403`) |
| 19 | [University of Helsinki — Helda](https://helda.helsinki.fi/) | `https://helda.helsinki.fi/server/api/discover/search/objects` | No | Yes | JSON | `3,117` | `bundles` link present | **FULL** | `DSpace7Adapter` |
| 20 | [University of Gothenburg — GUPEA](https://gupea.ub.gu.se/) | `https://gupea.ub.gu.se/server/api/discover/search/objects` | No | Yes | JSON | `686` | `bundles` link present | **FULL** | `DSpace7Adapter` |
| 21 | [University of Cape Town — OpenUCT](https://open.uct.ac.za/) | `https://open.uct.ac.za/server/api/discover/search/objects` | No | Yes | JSON | `382` | `bundles` link present | **FULL** | `DSpace7Adapter` |
| 22 | [Melbourne — Minerva Access](https://minerva-access.unimelb.edu.au/) | `https://minerva-access.unimelb.edu.au/server/api/discover/search/objects` | No | Yes | JSON | `6,161` | DOI + `bundles` link | **FULL** | `DSpace7Adapter` |
| 23 | [Auckland — ResearchSpace](https://researchspace.auckland.ac.nz/) | `https://researchspace.auckland.ac.nz/server/api/discover/search/objects` | No | Yes | JSON | `1,959` | DOI + `bundles` link | **FULL** | `DSpace7Adapter` |
| 24 | [Toronto — TSpace (Scholaris)](https://utoronto.scholaris.ca/) | `https://utoronto.scholaris.ca/server/api/discover/search/objects` | No | Yes | JSON | `6,094` | `bundles` link present | **FULL** | `DSpace7Adapter` |
| 25 | [UBC cIRcle](https://circle.ubc.ca/) | `/server/api/discover/search/objects` | — | No JSON API | HTML SPA | `0` | — | **EXCLUDED** | Returns HTML SPA, not JSON REST |
| 26 | [Bergen — BORA](https://bora.uib.no/) | `https://api.nva.unit.no/search/resources` *(redirected to `nva.sikt.no`)* | No | Yes | JSON | `533` | NVA landing metadata | **PARTIAL / METADATA** | Retired OAI-PMH; migrated to Norway NVA API |
| 27 | [Rice University Repository](https://repository.rice.edu/) | `https://repository.rice.edu/server/api/discover/search/objects` | No | Yes | JSON | `526` | `bundles` link present | **FULL** | `DSpace7Adapter` |
| 28 | [Cranfield University Repository](https://dspace.lib.cranfield.ac.uk/) | `/server/api/discover/search/objects` | Blocked | No | HTML `403` | `0` | — | **EXCLUDED** | Cloudflare `"Just a moment..."` (`403`) |
| 29 | [University of Ostrava DSpace](https://dspace.osu.eu/) | `/server/api/discover/search/objects` | — | Unreachable | DNS error | `0` | — | **EXCLUDED** | `getaddrinfo failed` |
| 30 | [HAL Open Science](https://hal.science/) | `https://api.archives-ouvertes.fr/search/` | No | Yes | JSON | `2,791` (`1,657` w/ PDF) | Direct `fileMain_s` PDF | **FULL** | `HALIndexAdapter` |

---

## Implementation Plan (11 Reusable Adapters → 19 Verified Sites)

Only verified unauthenticated keyword-search APIs are implemented:
- `PubMedEutilsAdapter` (#1), `PMCEutilsAdapter` (#2), `EuropePMCIndexAdapter` (#3), `CrossrefIndexAdapter` (#4), `OpenAIREv2Adapter` (#6), `OpenAlexIndexAdapter` (#7), `ArXivAtomAdapter` (#8), `ZenodoIndexAdapter` (#11), `FigshareIndexAdapter` (#12), `DSpace7Adapter` (#15, #19, #20, #21, #22, #23, #24, #27), `NVABoraAdapter` (#26), `HALIndexAdapter` (#30).
