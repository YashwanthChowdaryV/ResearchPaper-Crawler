# Local Firestore Emulator Verification Plan (Phase F2)

## 1. Current Environment Feasibility Check
- **Java runtime (`java.exe`):** **Installed** (`C:\Program Files\Common Files\Oracle\Java\javapath\java.exe`).
- **Firebase CLI (`firebase` / `firebase-tools`):** **Not installed** in this environment.
- **Google Cloud CLI (`gcloud`):** **Not installed** in this environment.
- **Verdict:** A live local Firestore Emulator **cannot be launched right now** without installing `firebase-tools` (requires external network/Node.js CLI install, outside Phase F2 scope). **Do not claim real Firestore REST round-trip verification until executed against a running emulator or isolated staging project.**

## 2. How to Enable Emulator Testing Safely (Zero Production Writes)
1. Install Firebase CLI locally (one-time developer setup): `npm install -g firebase-tools` (requires Node.js + Java).
2. Create a local-only emulator config (`firebase.json` in a temp directory — do not commit credentials):
   ```json
   { "emulators": { "firestore": { "host": "127.0.0.1", "port": 8080 } } }
   ```
3. Start emulator with a disposable project ID:
   ```powershell
   firebase emulators:start --only firestore --project demo-researchreach
   ```
4. Configure the test runner strictly with emulator env vars (never `GOOGLE_APPLICATION_CREDENTIALS` or real project IDs):
   ```powershell
   $env:FIRESTORE_EMULATOR_HOST = "127.0.0.1:8080"
   $env:FIREBASE_PROJECT_ID = "demo-researchreach"
   ```

## 3. Minimal Code Prerequisite (Not Applied in F2)
`app/firebase_store.py` currently builds production `https://firestore.googleapis.com/v1/...` REST URLs using OAuth credentials. Before running against the emulator:
- Add an explicit opt-in branch when `FIRESTORE_EMULATOR_HOST` is set to route REST requests to `http://{FIRESTORE_EMULATOR_HOST}/v1/projects/{project_id}/databases/(default)/documents/...` without requiring service-account credentials.
- Guard strictly so `FIRESTORE_EMULATOR_HOST` rejects non-loopback hosts unless explicitly allowed.

## 4. Planned Emulator Integration Test Matrix
Once prerequisites are met, run one fixture per engine (`ojs`, `publisher`, `custom_archive`, `medical_repository`, `api_literature_index`, `javascript`) through:
`worker.py` → `FirebaseStore.save_pdf_and_records()` → REST read-back (`_decode_firestore_value`) → `export_clean_csv.build_clean_rows()`

Verify:
1. Metadata-only records encode/decode `local_path` as JSON `nullValue` (never `"None"`) and `storage_status="METADATA_ONLY"`.
2. Pattern 5 downloaded PDFs persist real `local_path`, `sha256`, `size_bytes`, and `storage_status="LOCAL_ONLY"`.
3. Pattern 4 (`JATS_XML`) and Pattern 6 (`PDF_OCR`) preserve `title_source` and `author_source` across REST encode/decode.
4. Structured JATS/XML/API author emails absent from PDF text survive CSV export, while legacy PDF-only invalid emails are pruned.
5. Exact 11-column `export_clean_csv.CSV_COLUMNS`, contiguous `author_order` (`1..N`), idempotent re-saves, and partial-record non-clobbering.
6. `worker.py` job state transitions (`QUEUED → RUNNING → COMPLETED`, and `FAILED/TIMEOUT` on `--job-timeout`).
