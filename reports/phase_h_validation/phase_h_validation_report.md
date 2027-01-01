# Phase H Validation Report — Critical Correctness Fixes & Release Gate

- **Branch:** `integration/pattern-6-international`
- **Starting commit:** `b5ca712` (`main` untouched at `dd430e9`)
- **Validation date:** `2027-01-01`
- **Scope:** Critical correctness, rendering reuse, redirect-gate classification, dependency pinning, opt-in Firestore Emulator routing, Phase I proceedings investigation (design only), and release gate. No Pattern 7 created; no site inventory expanded; zero production Firestore writes.

---

## 1. Changes Implemented

| File | Change Summary |
|---|---|
| `app/publisher_public_sources.py` | Added `record_matches_journal_identity()` (validates ISSN, DOI prefix, and normalized `container-title`); added `expected_issn`, `expected_doi_prefix`, `expected_container_title` + `rejected_count` and returned `issn`/`container_title` fields in `fetch_crossref_journal_works()` (preserving `+5` headroom for ISSN queries, `+10` for broad `prefix`/`query_title` queries). |
| `app/publisher_crawler.py` | Replaced platform-family `_CROSSREF_FALLBACK_SPECS` with journal/host+path-scoped `_JOURNAL_FALLBACK_SPECS`, `extract_journal_identity_from_html()`, and `resolve_journal_fallback_spec()` (defense-in-depth record validation; never substitutes another journal's metadata); replaced duplicated `networkidle` Playwright block in `_render_js_page()` with reusable `JsBrowserEngine` (`domcontentloaded`, bounded waits, `TargetClosedError` handling, structured diagnostics, clean `__aexit__` teardown). |
| `app/publisher_adapters.py` | Added optional `wait_selector: str | None = None` on `BasePublisherAdapter` and set hydrated article/issue selector on `NuxtPublisherAdapter`. |
| `app/custom_archive_crawler.py` | Preserved `http_status` and `redirect_location` on redirect-gate responses; extended detection to cover generic access-gate redirects (`301/302/303/307/308` to challenge/captcha/sucuri/cloudflare/cdn-cgi/verify/blocked paths). |
| `app/bulk_validation/extraction_validator.py` | Updated `classify_site_status()` to classify `HTTP_307_REDIRECT_GATE`, `HTTP_REDIRECT_GATE`, `REDIRECT_GATE`, `SUCURI`, and `ACCESS_GATE` as `BLOCKED_OR_RESTRICTED` (tracked shared helper used by tests/CI). |
| `app/bulk_validation/site_test_runner.py` | Added `HTTP_307_REDIRECT_GATE` and `HTTP_REDIRECT_GATE` to `BLOCKED_OR_RESTRICTED` mapping for both `publisher` and `custom_archive`. |
| `scripts/run_phase_g_validation.py` | Updated `_classify_status()` to classify `307`, `REDIRECT_GATE`, `SUCURI`, and `ACCESS_GATE` as `("BLOCKED_OR_RESTRICTED", "HTTP_RESTRICTION")` instead of `KEYWORD_MISMATCH` (existing Phase G CSV/MD reports were **not** overwritten). |
| `requirements.txt` | Explicitly pinned `requests==2.34.2` (matches installed `.venv`, `pip check` clean). |
| `app/firebase_store.py` | Added loopback-validated `resolve_firestore_emulator_base_url()` and opt-in `FIRESTORE_EMULATOR_HOST` branch in `FirebaseStore.initialize()` (skips `firebase_admin`/OAuth credentials in emulator mode, omits `Authorization` header, guards 401 refresh with `and not self.emulator_mode`). |
| `tests/test_phase_h_correctness.py` | New 11-test regression suite covering Crossref journal isolation, `JsBrowserEngine` lifecycle/errors, redirect-gate classification, Firestore Emulator validation/routing, 6-engine store singleton check, and `requests` pin. |
| `scripts/run_all_tests.py` & `.github/workflows/ci.yml` | Registered `test_phase_h_correctness.py` (total **29** sequential offline regression suites) and updated CI step label. |

---

## 2. Crossref Fallback Correctness Verification

- **Unit tests (`test_01`–`test_04`):** Verified sibling journals sharing `ATYPON_LITERATUM`, `INGENTA`, `SILVERCHAIR`, and `neurology.org` subdomains/sub-journals never inherit another journal's ISSN or DOI prefix; anti-bot challenge HTML is never trusted for `citation_issn`; broad `prefix`/`query.container-title` queries reject mismatched records (`rejected_count > 0`).
- **Live verification (controlled, `persist_to_firestore=False`):**
  - `HOGREFE_EPO` (`econtent.hogrefe.com/loi/epo`): `spec_resolved=true`, `FULL_EXTRACTION` via `EUROPE_PMC_JATS_XML`, `3` articles (`10.1027/1016-9040/...`).
  - `HOGREFE_CRI` (`econtent.hogrefe.com/loi/cri`, same `ATYPON_LITERATUM` family): `spec_resolved=false`, `0` records, `FALLBACK_IDENTITY_UNKNOWN` — **zero cross-journal leakage.**
  - `MEDWIN_ACT` (`medwinpublishers.com/journals/act`): Crossref `prefix:10.23880` returned 13 mixed Medwin articles; identity filter **`rejected_count=12`** and retained **`1` verified `Advances in Clinical Toxicology` (`10.23880/act-16000110`)** record.
  - `JNS_CASELESSONS` (`thejns.org/caselessons`): returned **`3` verified `Journal of Neurosurgery: Case Lessons`** (`10.3171/case...`) records (`rejected_count=0`).

---

## 3. Publisher JS Rendering Improvements

- Replaced fresh-browser-per-page `wait_until="networkidle"` logic in `PublisherCrawler._render_js_page()` with a lazily initialized, single-browser `JsBrowserEngine` closed in `__aexit__`.
- **Unit test (`test_05`):** Verified single-engine reuse, successful rendering, `TIMEOUT`, `TARGET_CLOSED`, `EMPTY_RENDERED_CONTENT` structured diagnostics, and awaited `close()` cleanup.
- **Live validation (`SITE_104` — `sciltp.com/journals/ijctm/volumes-and-issues`):**
  - Phase G: **`183.23s` `TIMEOUT`** + unretrieved `TargetClosedError`.
  - Phase H: **`28.3s`** (**6.5× faster**), `js_render_failures=0`, zero timeout, zero `TargetClosedError`, honest `NO_ARTICLES_FOUND`. *(Minor polish noted: `publisher_crawler.py` maps any truthy `failure_category`, including `NO_ARTICLES_FOUND`, to `support_status="BLOCKED"` — flagged for Phase I.)*

---

## 4. Redirect-Gate Classification Results

- **Unit tests (`test_06`–`test_07`):** Verified `HTTP_307_REDIRECT_GATE` and `HTTP_REDIRECT_GATE` preserve `status_code` + `redirect_location` and classify as `("BLOCKED_OR_RESTRICTED", "HTTP_RESTRICTION")`.
- **Live validation (`SITE_084` — `sciencexcel.com`):**
  - Phase G: misbucketed as `NO_MATCHING_PAPERS` / `KEYWORD_MISMATCH`.
  - Phase H: **`1.09s`**, `http_status=307`, `failure_category="HTTP_307_REDIRECT_GATE"`, `direct_access="BLOCKED_OR_RESTRICTED"`, **`classified_status="BLOCKED_OR_RESTRICTED"`**, **`classified_class="HTTP_RESTRICTION"`**. *(Sucuri returned HTTP 307 without a `Location` header — JS-set cookie redirect gate.)*

---

## 5. Dependency Changes

- Pinned **`requests==2.34.2`** explicitly in `requirements.txt` (matches `.venv` version; `pip check` reports **`No broken requirements found.`**). Zero unrelated upgrades.

---

## 6. Firestore Emulator Implementation & Verification Status

- **Implemented (code + mocked tests):** Loopback-only `resolve_firestore_emulator_base_url()` accepts `127.0.0.1`, `localhost`, `::1` (with explicit port `1..65535`, optional `http://` scheme), strictly rejecting `https://`, credentials in URL, paths/queries, missing/invalid ports, and non-loopback hosts (`firestore.googleapis.com`, `10.0.0.5`, `example.com`).
- **Mocked unit tests (`test_08`–`test_10`):** Verified absent env preserves production mode, valid loopback hosts skip `firebase_admin`/OAuth credentials and omit `Authorization` headers, invalid hosts raise `ValueError`, and all 6 crawler engines share `app.firebase_store.store`.
- **Live Emulator status (separate from mocked coverage):** **NOT YET EXECUTED** — `firebase-tools` (`firebase` CLI) is not installed in this environment (Java is installed). Round-trip procedure remains documented in `reports/firestore_emulator_verification_plan.md`:
  1. One-time install: `npm install -g firebase-tools`
  2. Start: `firebase emulators:start --only firestore --project demo-researchreach`
  3. Set `$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8080"` and `$env:FIREBASE_PROJECT_ID="demo-researchreach"` (never production creds).
  4. Run 6-engine `save_pdf_and_records()` → `get_document()` → `export_clean_csv.build_clean_rows()` round-trip.

---

## 7. Full Regression Suite Results (29 Suites)

- **Compile check (`compileall app+scripts`):** **PASS**
- **CSV schema check (`CSV_COLUMNS`, 11 cols):** **PASS**
- **Initial run (`task-4288`):** `28/29 PASS` — only `test_stage9_public_sources.py` failed (`params["rows"] == 7`, fixed by keeping `+5` headroom on ISSN queries in `app/publisher_public_sources.py`). `test_pdf_ocr_quality.py` passed in **`11.95s`**.
- **Post-fix unified run (`task-4313`):** `28/29 PASS` (`test_stage9_public_sources.py`, `test_phase_b_safeguards.py`, and `test_phase_h_correctness.py` all **PASS**). Only `test_pdf_ocr_quality.py` timed out during a transient Windows host CPU spike where RapidOCR ONNX cold-init alone spanned `~62s` (`22:19:54 → 22:20:56`), exceeding the `20s` default per-page OCR timeout.
- **Diagnostic verification (`task-4330`):** Re-running `tests/test_pdf_ocr_quality.py` with diagnostic env overrides `OCR_PAGE_TIMEOUT_SECONDS=60` / `OCR_PDF_TIMEOUT_SECONDS=90` (zero code/test edits) returned **`Ran 10 tests in 68.204s — OK` (`10/10 PASS`)**.
- **No tests weakened, modified, or skipped.**

---

## 8. Targeted Live-Validation Summary

| Target | Result | Elapsed | Verified Outcome |
|---|---|---:|---|
| `SITE_104` (`sciltp.com`) | `NO_ARTICLES_FOUND` (no timeout/crash) | `28.30s` | Fixed `183.23s TIMEOUT` & `TargetClosedError` (`js_render_failures=0`) |
| `SITE_084` (`sciencexcel.com`) | `BLOCKED_OR_RESTRICTED` / `HTTP_RESTRICTION` | `1.09s` | Fixed `KEYWORD_MISMATCH` misbucketing (`http_status=307`) |
| `HOGREFE_EPO` (`ATYPON_LITERATUM`) | `FULL_EXTRACTION` (`EUROPE_PMC_JATS_XML`) | `24.12s` | `3` verified `10.1027/1016-9040` articles |
| `HOGREFE_CRI` (`ATYPON_LITERATUM`) | `FALLBACK_IDENTITY_UNKNOWN` (`0` records) | `0.61s` | Refused `HOGREFE_EPO`'s ISSN — zero cross-journal leakage |
| `MEDWIN_ACT` (`MEDWIN`) | `METADATA_ONLY` (`CROSSREF_METADATA`) | `3.64s` | Rejected `12` wrong-journal records; kept `1` (`10.23880/act-16000110`) |
| `JNS_CASELESSONS` (`JNS`) | `METADATA_ONLY` (`CROSSREF_METADATA`) | `2.89s` | `3` verified `Journal of Neurosurgery: Case Lessons` records |

---

## 9. Phase I Proposal — OJS Multi-Abstract Proceedings Detection (Design Only, Not Implemented)

Verified directly from Phase G `phase_g_authors_11col.csv`:
- **SITE_003** (`Anuario-psicologia`):
  - `article/view/8637`: `3` authors, **`0` unassigned emails** (normal article).
  - `article/view/41803`: `9` authors, **`0` unassigned emails** (normal article).
  - **`article/view/45467`**: `2` authors, **`157` unassigned emails** — *"Comunicacions 76a Jornada de Primavera de la Societat Catalana de Neuropsicologia"*.
- **SITE_077** (`headachemedicine.com.br`):
  - `article/view/1652`: `6` authors, **`0` unassigned emails** (normal article).
  - `article/view/1046`: `5` authors, **`0` unassigned emails** (normal article).
  - **`article/view/31`**: `5` authors, **`84` unassigned emails** — *"XXXIII CONGRESSO BRASILEIRO DE CEFALEIA"*.

**Safe generalization proposal for Phase I (zero OJS edits made in Phase H):**
1. Extract a shared helper `is_multi_abstract_proceedings_pdf(title, page_count, author_count, detected_email_count, unassigned_email_count)` combining:
   - Multilingual proceedings/abstract-book title regex (`congreso|congresso|congress|jornada|comunicaci[oó]n(?:es|s)|abstract\s+book|book\s+of\s+abstracts|proceedings|anais|suplemento|supplement|symposium|simposio|resúmenes|resumos`).
   - Structural PDF gate (`page_count >= 10` AND `detected_email_count >= 12` AND `detected_email_count >= 4 * max(1, author_count)`).
   - Fallback structural-only gate for untitled books (`page_count >= 25` AND `unassigned_email_count >= 25`).
2. **Never silently drop the record.** When flagged: set `document_type="MULTI_ABSTRACT_PROCEEDINGS"`, add `"MULTI_ABSTRACT_PROCEEDINGS"` to `review_flags`, keep article metadata + any high-confidence organizer/lead author emails, and quarantine bulk body emails into a separate `proceedings_emails` / `proceedings_email_count` field so normal `unassigned_emails` telemetry stays clean.
3. Also bundle `SITE_104`'s minor `support_status` fix (`NO_ARTICLES_FOUND` should report `NO_MATCHING_PAPERS`/`UNAVAILABLE`, not `"BLOCKED"`).

---

## 10. Remaining Limitations & Release Gate

- **GitHub Actions CI:** `gh` CLI is not installed locally; after pushing to `origin/integration/pattern-6-international`, **verify both `ubuntu-latest` and `windows-latest` Python 3.11 jobs green directly in GitHub UI** before merging into `main`.
- **Live Firestore Emulator:** Code + mocked tests complete; live REST round-trip awaits local `firebase-tools` installation.
- **Safety verified:** `data/adapter_profiles.json` SHA-256 unchanged (`9F2D303BE5B0189D0FD6E04F0261EF17C6636DDCAEBBF39B1E98760A13623556`); zero secrets in diff; Phase G reports untouched; `main` untouched at `dd430e9`.
- **Verdict:** **READY for GitHub Actions CI verification and `main` merge review.** (Do **not** merge into `main` until both CI jobs pass and merge is explicitly approved.)
