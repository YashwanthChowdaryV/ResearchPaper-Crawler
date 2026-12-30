"""Stage 12 tests for independent publisher worker integration.

All persistence is mocked in-memory (zero Firestore reads/writes/deletions).
Covers:
  1. Publisher worker lifecycle (QUEUED -> RUNNING -> COMPLETED) & metadata fields.
  2. OJS worker regression (default engine="ojs" calls OJSCrawler unchanged).
  3. Worker exception & timeout handling (status=FAILED, failure_category set).
  4. FastAPI POST /api/v1/crawl/publisher subprocess launch + failure handling.
  5. Concurrent OJS + publisher dispatch isolation (unique job IDs, logs, cmds).
  6. GET /api/v1/jobs/{job_id} returning support_status and source_strategy.
  7. Real Windows CLI parser check (--engine publisher, --dry-run, etc.).
"""
from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import worker
from app.main import app


class _InMemoryStore:
    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.transitions: dict[str, list[str]] = {}

    def save_job(self, job: dict):
        jid = job["job_id"]
        self.jobs[jid] = dict(job)
        self.transitions.setdefault(jid, []).append(job["status"])

    def get_job(self, job_id: str):
        rec = self.jobs.get(job_id)
        return dict(rec) if rec is not None else None


def _make_args(**overrides) -> argparse.Namespace:
    base = {
        "job_id": "pub-job-1",
        "journal_url": "https://www.frontiersin.org/journals/medicine",
        "keyword": "research",
        "max_pages": 2,
        "max_pdfs": 1,
        "force_reprocess": False,
        "skip_existing": False,
        "engine": "publisher",
        "no_download_pdfs": True,
        "no_public_api_fallback": False,
        "dry_run": True,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def test_publisher_worker_lifecycle_and_fields():
    mem = _InMemoryStore()
    mem.save_job({"job_id": "pub-job-1", "status": "QUEUED", "engine": "publisher"})

    captured_kwargs = {}

    class _FakePubCrawler:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def crawl(self, **kwargs):
            captured_kwargs.update(kwargs)
            return {
                "platform": "publisher",
                "adapter_used": "frontiers",
                "support_status": "FULL_EXTRACTION",
                "source_strategy": "JATS_XML",
                "journal": {"platform_detection": {"platform": "FRONTIERS"}},
                "discovered_article_count": 7,
                "matching_pdf_count": 1,
                "diagnostics": {
                    "pdf_downloaded": 0,
                    "valid_titles": 1,
                    "valid_authors": 4,
                    "emails_found": 1,
                    "emails_matched": 1,
                    "firebase_saved": 0,
                    "failure_category": None,
                    "errors": [],
                },
            }

    with patch.object(worker, "store", mem), patch(
        "app.publisher_crawler.PublisherCrawler", _FakePubCrawler
    ):
        asyncio.run(worker.run_job(_make_args()))

    assert mem.transitions["pub-job-1"] == ["QUEUED", "RUNNING", "COMPLETED"]
    final = mem.get_job("pub-job-1")
    assert final["engine"] == "publisher"
    assert final["platform"] == "publisher"
    assert final["publisher_platform"] == "FRONTIERS"
    assert final["adapter_used"] == "frontiers"
    assert final["support_status"] == "FULL_EXTRACTION"
    assert final["source_strategy"] == "JATS_XML"
    assert final["discovered_article_count"] == 7
    assert final["valid_titles_count"] == 1
    assert final["valid_authors_count"] == 4
    assert captured_kwargs["persist_to_firestore"] is False  # --dry-run
    assert captured_kwargs["download_pdfs"] is False  # --no-download-pdfs
    assert captured_kwargs["enable_public_api_fallback"] is True


def test_ojs_worker_default_regression():
    mem = _InMemoryStore()
    mem.save_job({"job_id": "ojs-job-1", "status": "QUEUED"})

    ojs_called = {"flag": False}

    class _FakeOjsCrawler:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def crawl(self, **kwargs):
            ojs_called["flag"] = True
            return {
                "journal": {"platform_detection": {"platform": "OJS_3X"}},
                "search": {"search_status": "SUBMITTED"},
                "discovered_article_count": 12,
                "matching_pdf_count": 2,
                "diagnostics": {
                    "pdf_downloaded": 2,
                    "valid_titles": 2,
                    "valid_authors": 5,
                    "missing_author_names": 0,
                    "emails_found": 2,
                    "emails_matched": 2,
                    "unassigned_emails": 0,
                    "editorial_emails": 0,
                    "failed_extractions": 0,
                    "ocr_pages_processed": 0,
                    "pdfs_using_ocr": 0,
                    "firebase_saved": 0,
                    "skipped_existing_articles": 0,
                    "errors": [],
                },
            }

    # Omit engine explicitly to verify default="ojs" compatibility.
    args = argparse.Namespace(
        job_id="ojs-job-1",
        journal_url="https://revistes.ub.edu/index.php/joned/issue/archive",
        keyword="research",
        max_pages=1,
        max_pdfs=1,
        force_reprocess=False,
        skip_existing=False,
    )
    with patch.object(worker, "store", mem), patch.object(worker, "OJSCrawler", _FakeOjsCrawler):
        asyncio.run(worker.run_job(args))

    assert ojs_called["flag"] is True
    assert mem.transitions["ojs-job-1"] == ["QUEUED", "RUNNING", "COMPLETED"]
    assert mem.get_job("ojs-job-1")["search_status"] == "SUBMITTED"
    assert mem.get_job("ojs-job-1")["platform"] == "OJS_3X"


def test_worker_timeout_and_exception_handling():
    mem = _InMemoryStore()
    mem.save_job({"job_id": "pub-timeout", "status": "QUEUED", "engine": "publisher"})

    class _TimeoutCrawler:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def crawl(self, **kwargs):
            raise TimeoutError("simulated timeout")

    with patch.object(worker, "store", mem), patch(
        "app.publisher_crawler.PublisherCrawler", _TimeoutCrawler
    ):
        raised = False
        try:
            asyncio.run(worker.run_job(_make_args(job_id="pub-timeout")))
        except TimeoutError:
            raised = True
    assert raised is True
    rec = mem.get_job("pub-timeout")
    assert rec["status"] == "FAILED"
    assert rec["failure_category"] == "TIMEOUT"
    assert "simulated timeout" in rec["error"]


def test_api_concurrent_dispatch_and_subprocess_failure():
    mem = _InMemoryStore()
    spawned_commands: list[list[str]] = []

    class _FakeProc:
        def __init__(self, pid):
            self.pid = pid

    def _fake_popen(cmd, **kw):
        spawned_commands.append(list(cmd))
        return _FakeProc(1000 + len(spawned_commands))

    client = TestClient(app)
    with patch("app.main.store", mem), patch("app.main.subprocess.Popen", _fake_popen):
        r_ojs = client.post("/api/v1/crawl/ojs", json={
            "journal_url": "https://revistes.ub.edu/index.php/joned/issue/archive",
            "keyword": "research",
            "max_pages": 1,
            "max_pdfs": 1,
        })
        r_pub = client.post("/api/v1/crawl/publisher", json={
            "journal_url": "https://plos.org/",
            "keyword": "depression",
            "max_pages": 2,
            "max_pdfs": 2,
            "download_pdfs": False,
            "persist_to_firestore": False,
            "enable_public_api_fallback": True,
        })

    assert r_ojs.status_code == 200 and r_ojs.json()["status"] == "QUEUED"
    assert r_pub.status_code == 200 and r_pub.json()["status"] == "QUEUED"
    assert r_pub.json()["platform"] == "publisher"
    assert r_ojs.json()["job_id"] != r_pub.json()["job_id"]
    assert r_ojs.json()["worker_pid"] != r_pub.json()["worker_pid"]
    assert len(spawned_commands) == 2

    # Ensure OJS command never receives publisher flags; publisher command gets exact flags.
    ojs_cmd, pub_cmd = spawned_commands
    assert "--engine" not in ojs_cmd
    assert "--engine" in pub_cmd and "publisher" in pub_cmd
    assert "--no-download-pdfs" in pub_cmd
    assert "--dry-run" in pub_cmd

    # Simulate completed publisher job queried via GET /api/v1/jobs/{job_id}.
    pub_id = r_pub.json()["job_id"]
    mem.jobs[pub_id].update({
        "status": "COMPLETED",
        "support_status": "FULL_EXTRACTION",
        "source_strategy": "PLOS_API_JATS_XML",
    })
    with patch("app.main.store", mem):
        jr = client.get(f"/api/v1/jobs/{pub_id}")
    assert jr.status_code == 200
    assert jr.json()["support_status"] == "FULL_EXTRACTION"
    assert jr.json()["source_strategy"] == "PLOS_API_JATS_XML"

    # Simulate subprocess launch failure -> HTTP 500 and job marked FAILED.
    def _boom(*a, **kw):
        raise OSError("cannot spawn worker")

    with patch("app.main.store", mem), patch("app.main.subprocess.Popen", _boom):
        fail_resp = client.post("/api/v1/crawl/publisher", json={
            "journal_url": "https://www.frontiersin.org/journals/medicine",
            "persist_to_firestore": False,
        })
    assert fail_resp.status_code == 500
    failed_jobs = [j for j in mem.jobs.values() if j.get("status") == "FAILED"]
    assert len(failed_jobs) == 1
    assert failed_jobs[0]["failure_category"] == "SUBPROCESS_LAUNCH_ERROR"


def test_real_worker_cli_flags():
    proc = subprocess.run(
        [sys.executable, "-m", "app.worker", "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    for flag in ("--engine", "{ojs,publisher,custom_archive,medical_repository,api_index,javascript}", "--no-download-pdfs", "--no-public-api-fallback", "--dry-run"):
        assert flag in proc.stdout, f"Missing {flag} in worker --help:\n{proc.stdout}"


def main():
    tests = [
        test_publisher_worker_lifecycle_and_fields,
        test_ojs_worker_default_regression,
        test_worker_timeout_and_exception_handling,
        test_api_concurrent_dispatch_and_subprocess_failure,
        test_real_worker_cli_flags,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} STAGE 12 PUBLISHER WORKER TESTS PASSED")


if __name__ == "__main__":
    main()
