# Pattern 6 Upgrade — International Medical Publishing Platform Analysis (25 Sites)

- **Branch:** `feature/javascript-international-platforms` (branched from `feature/javascript-rendered-crawler` commit `b97fd97`)
- **`main` untouched:** Yes (`dbd15ff`)
- **Non-evasive policy:** Zero bypassing of Cloudflare, CloudFront, WAF, CAPTCHA, or subscription controls.

---

## 1. Executive Summary

Direct HTTP reconnaissance across all **25 international medical journal candidates** verified:
- **23/25** return **Cloudflare HTTP `403 Just a moment...`** (`LWW` 6/6, `AHA` 4/4, `ASCO` 3/3, `SAGE` 4/4, `Wiley` 6/6).
- **1/25** (`JNS`) returns **CloudFront HTTP `403`** (`ERROR: The request could not be satisfied`).
- **1/25** (`JBJS`) returns an **empty-body Wolters Kluwer marketing shell** (`383` bytes of `<body>`, `storeapp.jbjs.org/SsoAdapter/WkSignin`, full articles hosted on Cloudflare-gated `journals.lww.com`).
- **25/25** across **all 7 publishing ecosystems** are legitimately accessible via **official unauthenticated public APIs** (**Europe PMC OA + NCBI EFetch `db=pmc` JATS XML** and **Crossref Works API by official ISSN**).

---

## 2. Complete 25-Website Platform & Classification Matrix

| # | Platform Group | Journal | URL | Official ISSN | Direct HTTP | Server / Gate | Primary Classification | Reusable Profile | Existing Pattern Overlap |
|---:|---|---|---|---|---:|---|---|---|---|
| 1 | LWW / WK | Anesthesiology | `journals.lww.com/anesthesiology` | `0003-3022` | 403 | Cloudflare (`Just a moment...`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `lww_wolters_kluwer` | P5 (`europepmc`/`crossref`) |
| 2 | LWW / WK | Obstetrics & Gynecology | `journals.lww.com/greenjournal` | `0029-7844` | 403 | Cloudflare (`Just a moment...`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `lww_wolters_kluwer` | P5 |
| 3 | LWW / WK | Annals of Surgery | `journals.lww.com/annalsofsurgery` | `0003-4932` | 403 | Cloudflare (`Just a moment...`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `lww_wolters_kluwer` | P5 |
| 4 | LWW / WK | Spine | `journals.lww.com/spinejournal` | `0362-2436` | 403 | Cloudflare (`Just a moment...`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `lww_wolters_kluwer` | P5 |
| 5 | LWW / WK | Plastic & Reconstr. Surgery | `journals.lww.com/plasreconsurg` | `0032-1052` | 403 | Cloudflare (`Just a moment...`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `lww_wolters_kluwer` | P5 |
| 6 | LWW / WK | Clin. Orthop. Relat. Res. | `journals.lww.com/clinorthop` | `0009-921X` | 403 | Cloudflare (`Just a moment...`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `lww_wolters_kluwer` | P5 |
| 7 | AHA | Circulation | `www.ahajournals.org/journal/circ` | `0009-7322` | 403 | Cloudflare / Atypon Literatum | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `aha_journals` | P5 |
| 8 | AHA | Stroke | `www.ahajournals.org/journal/str` | `0039-2499` | 403 | Cloudflare / Atypon Literatum | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `aha_journals` | P5 |
| 9 | AHA | Circulation Research | `www.ahajournals.org/journal/res` | `0009-7330` | 403 | Cloudflare / Atypon Literatum | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `aha_journals` | P5 |
| 10 | AHA | Hypertension | `www.ahajournals.org/journal/hyp` | `0194-911X` | 403 | Cloudflare / Atypon Literatum | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `aha_journals` | P5 |
| 11 | ASCO | J. Clinical Oncology | `ascopubs.org/journal/jco` | `0732-183X` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `asco_pubs` | P5 |
| 12 | ASCO | JCO Oncology Practice | `ascopubs.org/journal/op` | `2688-1527` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `asco_pubs` | P5 |
| 13 | ASCO | JCO Global Oncology | `ascopubs.org/journal/go` | `2687-8941` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `asco_pubs` | P5 |
| 14 | JNS | Journal of Neurosurgery | `thejns.org/` | `0022-3085` | 403 | CloudFront (`The request could not be satisfied`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `jns_publishing` | P2 (`generic`) / P5 |
| 15 | JBJS | J. Bone & Joint Surgery | `www.jbjs.org/` | `0021-9355` | 200 | Apache empty-body WK SSO marketing shell (`journals.lww.com`) | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `jbjs_wk` | P5 |
| 16 | SAGE | SAGE Open Medicine | `journals.sagepub.com/home/smo` | `2050-3121` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `sage_journals` | P5 |
| 17 | SAGE | J. Int. Medical Research | `journals.sagepub.com/home/imr` | `0300-0605` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `sage_journals` | P5 |
| 18 | SAGE | Ther. Adv. Neurol. Disord. | `journals.sagepub.com/home/tan` | `1756-2856` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `sage_journals` | P5 |
| 19 | SAGE | Ther. Adv. Med. Oncology | `journals.sagepub.com/home/tam` | `1758-8340` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `sage_journals` | P5 |
| 20 | Wiley | Alzheimer's & Dementia | `alz-journals.onlinelibrary.wiley.com/journal/15525279` | `1552-5260` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `wiley_onlinelibrary` | P5 |
| 21 | Wiley | European J. Neurology | `onlinelibrary.wiley.com/journal/14681331` | `1351-5101` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `wiley_onlinelibrary` | P5 |
| 22 | Wiley | J. Cachexia Sarcopenia Muscle | `onlinelibrary.wiley.com/journal/21901511` | `2190-5991` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `wiley_onlinelibrary` | P5 |
| 23 | Wiley | Clin. & Exp. Allergy | `onlinelibrary.wiley.com/journal/13652222` | `0954-7894` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `wiley_onlinelibrary` | P5 |
| 24 | Wiley | J. Clin. Pharm. Therapeutics | `onlinelibrary.wiley.com/journal/13652710` | `0269-4727` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `wiley_onlinelibrary` | P5 |
| 25 | Wiley | J. Medical Virology | `onlinelibrary.wiley.com/journal/10969071` | `0146-6615` | 403 | Cloudflare / Atypon | `BLOCKED_OR_RESTRICTED` → `PUBLIC_API_AVAILABLE` | `wiley_onlinelibrary` | P5 |

---

## 3. Shared Platform Architecture Findings & Adapter Reuse

- **4 ecosystems (`AHA`, `ASCO`, `SAGE`, `Wiley`)** share Atypon Literatum URL/DOI conventions (`/doi/(full|abs)/10.xxxx/...`) and Cloudflare gating.
- **2 ecosystems (`LWW`, `JBJS`)** share Wolters Kluwer infrastructure (`journals.lww.com` + WK SSO).
- **1 ecosystem (`JNS`)** uses CloudFront-fronted custom publishing (`thejns.org`).
- **Instead of 25 individual scrapers**, 7 compact, data-driven `JsSiteProfile` entries carry official `issn_map` tables and share ONE reusable public fallback (`fetch_public_journal_api_fallback`) built on `app.publisher_public_sources` + **NCBI EFetch `db=pmc` JATS XML**.
- **Critical discovery during live testing:** Europe PMC's `fullTextXML` endpoint returned HTTP `500` on valid OA PMCIDs (`PMC13769994`), yielding `0/0` emails. Adding the official **NCBI EFetch `db=pmc`** JATS XML fallback inside `js_api_discovery.py` immediately unlocked **HTTP 200 full JATS XML** with real, ordered authors and verified email addresses across all 7 platform families!
