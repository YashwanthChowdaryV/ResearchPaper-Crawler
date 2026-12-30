# Pattern 6 Upgrade — International Platforms Live Validation Report (25 Sites)

- **Branch:** `feature/javascript-international-platforms` (base `b97fd97`)
- **Persistence:** `persist_to_firestore=False` (**`0` Firestore writes** across all 42 live runs)
- **Anti-bot / WAF policy:** **Zero bypassing** — every site reports `direct_access_status = "BLOCKED_OR_RESTRICTED"` honestly alongside its official public API fallback mode.
- **CSV schema:** Exact 11 columns (`export_clean_csv.CSV_COLUMNS`) preserved.

---

## 1. Full 25-Website Validation Matrix (Batch 1 + Batch 2)

### Batch 1 — Priority 10 Journals (`brain tumor` & `diabetes`)

| # | Group | Journal | Keyword | Direct Access | Fallback Source | Status | Records | Authors | Time (s) |
|---:|---|---|---|---|---|---|---:|---:|---:|
| 1 | LWW | Anesthesiology | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 40 / 30 | 1.6 / 1.5 |
| 2 | AHA | Circulation | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 55 / 33 | 1.6 / 1.7 |
| 3 | AHA | Stroke | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 11 / 38 | 1.5 / 1.5 |
| 4 | AHA | Hypertension | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 25 / 23 | 1.6 / 1.5 |
| 5 | ASCO | J. Clinical Oncology | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 46 / 34 | 1.6 / 1.6 |
| 6 | JNS | J. Neurosurgery | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CloudFront 403) | `europe_pmc` / `crossref` | **`FULL_EXTRACTION`** / `METADATA_ONLY` | 2 / 2 | 27 / 12 | 2.0 / 14.8 |
| 7 | SAGE | SAGE Open Medicine | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 10 / 7 | 2.1 / 1.5 |
| 8 | SAGE | J. Int. Medical Research | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 8 / 9 | 1.6 / 1.7 |
| 9 | Wiley | European J. Neurology | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 34 / 16 | 1.6 / 1.7 |
| 10 | Wiley | Alzheimer's & Dementia | `brain tumor` / `diabetes` | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** / **`FULL_EXTRACTION`** | 2 / 2 | 5 / 20 | 2.3 / 1.6 |

### Batch 2 — Remaining 15 Journals (`diabetes`)

| # | Group | Journal | Direct Access | Fallback Source | Status | Records | Authors | Time (s) |
|---:|---|---|---|---|---|---:|---:|---:|
| 11 | LWW | Obstetrics & Gynecology | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 10 | 1.6 |
| 12 | LWW | Annals of Surgery | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 14 | 1.6 |
| 13 | LWW | Spine | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 39 | 1.8 |
| 14 | LWW | Plastic & Reconstr. Surg. | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 15 | 1.6 |
| 15 | LWW | Clin. Orthop. Relat. Res. | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 17 | 1.6 |
| 16 | AHA | Circulation Research | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 24 | 1.6 |
| 17 | ASCO | JCO Oncology Practice | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 20 | 1.5 |
| 18 | ASCO | JCO Global Oncology | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 77 | 1.7 |
| 19 | JBJS | J. Bone & Joint Surgery | `BLOCKED_OR_RESTRICTED` (WK shell) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 12 | 2.9 |
| 20 | SAGE | Ther. Adv. Neurol. Disord. | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 20 | 2.1 |
| 21 | SAGE | Ther. Adv. Med. Oncology | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 10 | 1.6 |
| 22 | Wiley | J. Cachexia Sarcopenia Muscle | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 25 | 2.0 |
| 23 | Wiley | Clin. & Exp. Allergy | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 16 | 1.8 |
| 24 | Wiley | J. Clin. Pharm. Therapeutics | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 13 | 1.6 |
| 25 | Wiley | J. Medical Virology | `BLOCKED_OR_RESTRICTED` (CF 403) | `europe_pmc` | **`FULL_EXTRACTION`** | 2 | 29 | 1.6 |

**Coverage across all 25 sites (35 runs):** **34/35 `FULL_EXTRACTION`** + **1/35 `METADATA_ONLY`** (`JNS diabetes` via Crossref). **0 errors, 0 timeouts, 0 Firestore writes.**

---

## 2. NCBI EFetch `db=pmc` JATS XML Email Extraction Verification (All 7 Groups)

After Europe PMC's `fullTextXML` returned HTTP `500` during the initial sweep (`0/0` emails), adding the official **NCBI EFetch `db=pmc`** JATS XML fallback recovered full author-email pairings across every platform family:

| Platform Group | Representative Journal | Keyword | Mode | Authors | Emails Matched / Found | Time (s) | Sample Verified Pairings |
|---|---|---|---|---:|---:|---:|---|
| LWW / WK | Anesthesiology | `diabetes` | `PUBLIC_API_FALLBACK_EPMC_JATS` | 29 | **26/22** *(shared corresp)* | 3.9 | `Christian Reiterer` ↔ `christian.reiterer@meduniwien.ac.at` *(see note)* |
| AHA | Circulation | `diabetes` | `PUBLIC_API_FALLBACK_EPMC_JATS` | 33 | **26/26** | 3.7 | `Paweł Bogdański` ↔ `pawelbogdanski73@gmail.com`, `Helen M. Colhoun` ↔ `helen.colhoun@ed.ac.uk` |
| ASCO | JCO Global Oncology | `diabetes` | `PUBLIC_API_FALLBACK_EPMC_JATS` | 77 | **2/2** | 3.2 | `Kirk J. Wangensteen` ↔ `wangensteen.kirk@mayo.edu` |
| JNS | J. Neurosurgery | `brain tumor` | `PUBLIC_API_FALLBACK_EPMC_JATS` | 27 | **0/2** (kept unassigned) | 3.4 | Unassigned emails preserved honestly |
| JBJS | J. Bone & Joint Surgery | `diabetes` | `PUBLIC_API_FALLBACK_EPMC_JATS` | 11 | **9/9** | 4.6 | `Brandon G. Hill` ↔ `wandering.hill@gmail.com`, `Thomas E. Nyul` ↔ `tomnyul@gmail.com` |
| SAGE | SAGE Open Medicine | `diabetes` | `PUBLIC_API_FALLBACK_EPMC_JATS` | 7 | **2/2** | 4.2 | `Efrida` ↔ `efrida@med.unand.ac.id` |
| Wiley | J. Cachexia Sarcopenia Muscle | `diabetes` | `PUBLIC_API_FALLBACK_EPMC_JATS` | 25 | **3/3** | 3.4 | `Kyungdo Han` ↔ `hkd917@naver.com`, `Seung‐Hwan Lee` ↔ `hwanx2@catholic.ac.kr` |

**Quality note (reported honestly):** On `Anesthesiology`, shared JATS `<corresp>` attribution in `app/publisher_metadata.py` paired `Michael Eichinger` with `michael.eichlseder@medunigraz.at` (total matched `26` across `22` unique emails). Flagged for a future tighten-up inside shared `parse_jats_xml()` (kept outside Pattern 6 scope to avoid touching Pattern 2).
