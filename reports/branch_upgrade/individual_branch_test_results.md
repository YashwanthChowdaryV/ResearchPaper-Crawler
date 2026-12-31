# Individual Existing Branch Test Results

| Pattern | Existing Branch | Commit | Tests Passed | Tests Failed | Status |
|---|---|---|---:|---:|---|
| Pattern 1 — OJS | `fix/ojs-hardening` | `12069ac` | 28 (`12+6+10`) | 0 | PASS |
| Pattern 2 — Publisher | `fix/publisher-hardening` | `8bca6c2` | 22 (`8+6+3+5`) | 0 | PASS |
| Pattern 3 — Custom Archive | `fix/custom-archive-hardening` | `5381a45` | 15 (`15`) | 0 | PASS |
| Pattern 4 — Medical Repository | `fix/repository-hardening` | `df176fd` | 27 (9/9 suites) | 0 | PASS |
| Pattern 5 — API-First Index | `fix/api-index-hardening` | `f96a93c` | 15 (`9+6`) | 0 | PASS |
| Pattern 6 — JavaScript | `feature/javascript-international-platforms` | `1a085fb` | 10 (20 scenarios) | 0 | PASS |

All six branches compiled cleanly (`python -m compileall -q app`), preserved the exact 11-column CSV schema, and made **0 real Firestore writes**.
