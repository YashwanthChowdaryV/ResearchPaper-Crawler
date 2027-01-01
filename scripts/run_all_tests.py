"""Unified sequential regression test runner for all 29 ResearchPaper-Crawler suites.

Guarantees:
  - Executes every ``tests/test_*.py`` suite sequentially in an isolated subprocess
    (avoids parallel OCR / ONNX CPU contention and cross-suite global state leakage).
  - Preserves each suite's native execution semantics (``run_name="__main__"``).
  - Redirects all four runtime profile stores and ``settings.local_data_dir`` into an
    isolated temporary directory so repository files (including ``data/adapter_profiles.json``)
    are never mutated.
  - Clears Firebase credential env vars inside child processes so tests never touch
    real Firestore.
  - Verifies Python compilation (``app`` + ``scripts``) and exact 11-column CSV schema.
  - Reports per-suite status and timing plus total passed/failed/skipped; returns
    non-zero exit code if any check or suite fails.
"""
from __future__ import annotations

import compileall
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = REPO_ROOT / "tests"

# Canonical ordered list of all 29 regression suites (sequential execution).
EXPECTED_SUITES: tuple[str, ...] = (
    "test_ojs_model_robustness.py",
    "test_spreadsheet_regressions.py",
    "test_advanced_intelligence.py",
    "test_publisher_engine.py",
    "test_stage9_public_sources.py",
    "test_stage10_integration.py",
    "test_stage12_publisher_worker.py",
    "test_custom_archive_engine.py",
    "test_preprints_org_adapter.py",
    "test_repository_discovery.py",
    "test_repository_metadata.py",
    "test_repository_adapters.py",
    "test_repository_deduplication.py",
    "test_repository_pdf_handler.py",
    "test_repository_engine.py",
    "test_repository_public_sources.py",
    "test_repository_integration.py",
    "test_api_index_engine.py",
    "test_five_pattern_integration.py",
    "test_javascript_engine.py",
    "test_pattern_optimization_fixes.py",
    "test_bulk_validation.py",
    "test_pdf_ocr_quality.py",
    "test_phase_a_release_smoke.py",
    "test_phase_b_safeguards.py",
    "test_phase_d_guardrails.py",
    "test_phase_e_discovery.py",
    "test_phase_f_persistence.py",
    "test_phase_h_correctness.py",
)

_CHILD_BOOTSTRAP = r"""
import os, runpy, sys
from pathlib import Path

repo_root = sys.argv[1]
suite_path = sys.argv[2]
tmp_root = Path(sys.argv[3])

if repo_root not in sys.path:
    sys.path.insert(0, repo_root)

# Redirect all 4 profile stores and local_data_dir into the isolated temp dir.
import app.adapter_profiles
import app.config
import app.custom_archive_profiles
import app.publisher_profiles
import app.repository_profiles

profiles_dir = tmp_root / "profiles"
data_dir = tmp_root / "data"
profiles_dir.mkdir(parents=True, exist_ok=True)
data_dir.mkdir(parents=True, exist_ok=True)

app.adapter_profiles.default_adapter_store.path = profiles_dir / "adapter_profiles.json"
app.custom_archive_profiles.default_custom_archive_profile_store.path = profiles_dir / "custom_archive_profiles.json"
app.publisher_profiles.default_publisher_profile_store.path = profiles_dir / "publisher_profiles.json"
app.repository_profiles.default_repository_profile_store.path = profiles_dir / "repository_profiles.json"
app.config.settings.local_data_dir = str(data_dir)

# Preserve original argv expected by unittest.main() and standalone runners.
sys.argv = [suite_path]
runpy.run_path(suite_path, run_name="__main__")
"""

_FIREBASE_ENV_KEYS = (
    "GOOGLE_APPLICATION_CREDENTIALS",
    "FIREBASE_PROJECT_ID",
    "FIREBASE_STORAGE_BUCKET",
    "FIREBASE_DATABASE_URL",
)


def _check_compile() -> bool:
    print("=== COMPILE CHECK ===", flush=True)
    ok_app = compileall.compile_dir(str(REPO_ROOT / "app"), quiet=1, force=False)
    ok_scripts = compileall.compile_dir(str(REPO_ROOT / "scripts"), quiet=1, force=False)
    ok = bool(ok_app and ok_scripts)
    print(f"compileall app+scripts: {'PASS' if ok else 'FAIL'}", flush=True)
    return ok


def _check_csv_schema() -> bool:
    print("=== CSV SCHEMA CHECK ===", flush=True)
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from export_clean_csv import CSV_COLUMNS

    expected = [
        "article_url",
        "title",
        "title_source",
        "author_order",
        "author_name",
        "author_source",
        "author_email",
        "email_match_confidence",
        "article_emails",
        "unassigned_emails",
        "keyword",
    ]
    ok = list(CSV_COLUMNS) == expected
    print(f"CSV_COLUMNS ({len(CSV_COLUMNS)} cols): {'PASS' if ok else 'FAIL'}", flush=True)
    if not ok:
        print(f"  expected={expected}\n  actual={list(CSV_COLUMNS)}", flush=True)
    return ok


def _discover_suites() -> list[Path]:
    actual = sorted(p.name for p in TESTS_DIR.glob("test_*.py"))
    ordered = list(EXPECTED_SUITES)
    extras = [name for name in actual if name not in ordered]
    missing = [name for name in ordered if name not in actual]
    if missing:
        raise RuntimeError(f"Expected test suites missing from tests/: {missing}")
    return [TESTS_DIR / name for name in (ordered + extras)]


def main() -> int:
    orig_env = dict(os.environ)
    orig_cwd = Path.cwd()
    os.chdir(REPO_ROOT)

    overall_start = time.monotonic()
    try:
        if not _check_compile():
            return 1
        if not _check_csv_schema():
            return 1

        suites = _discover_suites()
        print(f"\n=== RUNNING {len(suites)} REGRESSION SUITES SEQUENTIALLY ===", flush=True)

        base_env = dict(orig_env)
        for key in _FIREBASE_ENV_KEYS:
            base_env.pop(key, None)
        base_env["PYTHONPATH"] = str(REPO_ROOT)
        base_env["PYTHONIOENCODING"] = "utf-8"

        results: list[tuple[str, str, float, str]] = []
        passed = 0
        failed = 0
        skipped = 0

        with tempfile.TemporaryDirectory(prefix="crawler_ci_tests_") as tmp_str:
            tmp_root = Path(tmp_str)
            for idx, suite_path in enumerate(suites, 1):
                suite_tmp = tmp_root / f"s{idx:02d}_{suite_path.stem}"
                suite_tmp.mkdir(parents=True, exist_ok=True)
                suite_env = dict(base_env)
                suite_env["LOCAL_DATA_DIR"] = str(suite_tmp / "data")

                t0 = time.monotonic()
                proc = subprocess.run(
                    [sys.executable, "-c", _CHILD_BOOTSTRAP, str(REPO_ROOT), str(suite_path), str(suite_tmp)],
                    cwd=str(REPO_ROOT),
                    env=suite_env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                elapsed = time.monotonic() - t0
                if proc.returncode == 0:
                    status = "PASS"
                    passed += 1
                    detail = ""
                else:
                    status = "FAIL"
                    failed += 1
                    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                    detail = "\n".join(combined.splitlines()[-12:])

                results.append((suite_path.name, status, elapsed, detail))
                print(f"[{idx:02d}/{len(suites)}] {suite_path.name:38s} | {status} | {elapsed:6.2f}s", flush=True)
                if detail:
                    print(detail, flush=True)

        total_elapsed = time.monotonic() - overall_start
        print("\n=== UNIFIED TEST SUMMARY ===", flush=True)
        print(
            f"TOTAL={len(suites)} | PASSED={passed} | FAILED={failed} | SKIPPED={skipped} | "
            f"ELAPSED={total_elapsed:.2f}s",
            flush=True,
        )
        return 0 if failed == 0 else 1
    finally:
        os.environ.clear()
        os.environ.update(orig_env)
        os.chdir(orig_cwd)


if __name__ == "__main__":
    raise SystemExit(main())
