"""Phase A isolated end-to-end release smoke test (zero network, zero Firestore writes).

Covers:
  1. FastAPI routes for all 6 patterns + /health + /jobs/{id} + failure paths
  2. Worker run_job dispatch for all 6 engines + timeout/exception handling
  3. Firestore REST encode/decode wire-format round-trip compatibility
  4. Idempotent author ID generation across re-crawls
  5. Exact 11-column CSV export across representative records from all 6 patterns
     (including Cyrillic, Spanish diacritics, PDF_OCR provenance, editorial email
     exclusion, unassigned email retention, and missing keyword safety)
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.main as main_mod
import app.worker as worker_mod
import export_clean_csv
from app.firebase_store import FirebaseStore


class _InMemoryStore:
    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.docs: dict[tuple[str, str], dict] = {}

    def save_job(self, job: dict):
        self.jobs[job["job_id"]] = dict(job)

    def get_job(self, job_id: str):
        j = self.jobs.get(job_id)
        return dict(j) if j is not None else None


class _FakeAsyncCrawler:
    def __init__(self, result: dict | None = None, exc: Exception | None = None):
        self._result = result or {}
        self._exc = exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def crawl(self, **kwargs):
        if self._exc is not None:
            raise self._exc
        return self._result


def _make_worker_args(engine: str, job_id: str, url: str = "https://example.org/", keyword: str = "mental health"):
    return argparse.Namespace(
        engine=engine,
        job_id=job_id,
        journal_url=url,
        keyword=keyword,
        max_pages=2,
        max_pdfs=5,
        force_reprocess=False,
        skip_existing=False,
        subject=None,
        date_from=None,
        date_to=None,
        no_download_pdfs=True,
        no_public_api_fallback=False,
        dry_run=True,
    )


class TestPhaseAReleaseSmoke(unittest.TestCase):
    def test_01_fastapi_all_six_routes_and_error_handling(self):
        fake_store = _InMemoryStore()
        spawned: list[list[str]] = []

        def fake_popen(cmd, **kwargs):
            spawned.append(list(cmd))
            proc = MagicMock()
            proc.pid = 10000 + len(spawned)
            return proc

        with tempfile.TemporaryDirectory() as tmp_logs, \
             patch.object(main_mod, "store", fake_store), \
             patch.object(main_mod, "LOG_DIR", Path(tmp_logs)), \
             patch.object(main_mod.subprocess, "Popen", side_effect=fake_popen):
            client = TestClient(main_mod.app)

            # /health
            h = client.get("/health")
            self.assertEqual(h.status_code, 200)
            self.assertEqual(h.json()["status"], "ok")

            # All 6 pattern POST routes
            cases = [
                ("/api/v1/crawl/ojs", {"journal_url": "https://revistes.ub.edu/index.php/Anuario-psicologia", "keyword": "mental health"}, None),
                ("/api/v1/crawl/publisher", {"journal_url": "https://www.termedia.pl/Journal/Neuropsychiatria_i_Neuropsychologia-46/Archive", "keyword": "depression", "persist_to_firestore": False, "download_pdfs": False}, "publisher"),
                ("/api/v1/crawl/custom-archive", {"journal_url": "https://www.southsudanmedicaljournal.com/archive/", "keyword": "mental health", "persist_to_firestore": False, "download_pdfs": False}, "custom_archive"),
                ("/api/v1/crawl/repository", {"journal_url": "https://www.medrxiv.org/", "keyword": "brain tumor", "persist_to_firestore": False, "download_pdfs": False}, "medical_repository"),
                ("/api/v1/crawl/api-index", {"url": "https://europepmc.org/", "keyword": "brain tumor", "persist_to_firestore": False}, "api_index"),
                ("/api/v1/crawl/javascript", {"url": "https://www.jheor.org/", "keyword": "mental health", "persist_to_firestore": False, "download_pdfs": False}, "javascript"),
            ]
            job_ids = []
            for route, payload, expected_engine in cases:
                resp = client.post(route, json=payload)
                self.assertEqual(resp.status_code, 200, f"{route} failed: {resp.text}")
                body = resp.json()
                self.assertEqual(body["status"], "QUEUED")
                jid = body["job_id"]
                job_ids.append(jid)
                cmd = spawned[-1]
                if expected_engine:
                    self.assertIn("--engine", cmd)
                    self.assertEqual(cmd[cmd.index("--engine") + 1], expected_engine)
                    self.assertIn("--dry-run", cmd)
                # Poll job status
                jr = client.get(f"/api/v1/jobs/{jid}")
                self.assertEqual(jr.status_code, 200)
                self.assertEqual(jr.json()["status"], "QUEUED")

            # 404 on unknown job
            self.assertEqual(client.get("/api/v1/jobs/does-not-exist").status_code, 404)
            # 422 on empty api-index keyword
            self.assertEqual(client.post("/api/v1/crawl/api-index", json={"url": "https://europepmc.org/", "keyword": "   "}).status_code, 422)
            # 400 on unsupported api-index domain
            self.assertEqual(client.post("/api/v1/crawl/api-index", json={"url": "https://unsupported-example.invalid/", "keyword": "diabetes"}).status_code, 400)

        # Launch failure marks job FAILED and returns 500
        with tempfile.TemporaryDirectory() as tmp_logs, \
             patch.object(main_mod, "store", fake_store), \
             patch.object(main_mod, "LOG_DIR", Path(tmp_logs)), \
             patch.object(main_mod.subprocess, "Popen", side_effect=OSError("spawn failed")):
            client = TestClient(main_mod.app)
            err = client.post("/api/v1/crawl/publisher", json={"journal_url": "https://example.org/", "keyword": "test", "persist_to_firestore": False})
            self.assertEqual(err.status_code, 500)
            failed_jobs = [j for j in fake_store.jobs.values() if j["status"] == "FAILED"]
            self.assertEqual(len(failed_jobs), 1)
            self.assertEqual(failed_jobs[0]["failure_category"], "SUBPROCESS_LAUNCH_ERROR")

    def test_02_worker_all_six_engines_and_failure_states(self):
        fake_store = _InMemoryStore()

        engine_mocks = [
            ("ojs", "app.worker.OJSCrawler", {
                "discovered_article_count": 3, "matching_pdf_count": 2,
                "diagnostics": {"pdf_downloaded": 2, "valid_titles": 2, "valid_authors": 4, "emails_found": 2, "emails_matched": 2},
                "journal": {"platform_detection": {"platform": "OJS_3X"}},
                "search": {"search_status": "OK"},
            }),
            ("publisher", "app.publisher_crawler.PublisherCrawler", {
                "discovered_article_count": 5, "matching_pdf_count": 2, "adapter_used": "termedia",
                "support_status": "FULL_EXTRACTION", "source_strategy": "DIRECT_HTML",
                "diagnostics": {"pdf_downloaded": 2, "valid_titles": 2, "valid_authors": 6, "emails_found": 2, "emails_matched": 2},
                "journal": {"platform_detection": {"platform": "TERMEDIA"}},
            }),
            ("custom_archive", "app.custom_archive_crawler.CustomArchiveCrawler", {
                "discovered_article_count": 4, "matching_pdf_count": 1, "adapter_used": "php_archive",
                "support_status": "FULL_EXTRACTION",
                "diagnostics": {"pdf_downloaded": 1, "valid_titles": 1, "valid_authors": 3, "emails_found": 1, "emails_matched": 1},
                "journal": {"platform_detection": {"technology": "PHP", "archive_pattern": "issue_list"}},
            }),
            ("medical_repository", "app.repository_crawler.MedicalRepositoryCrawler", {
                "repository_id": "medrxiv", "repository_name": "medRxiv", "adapter_used": "medrxiv_api",
                "support_status": "FULL_EXTRACTION", "strategy_used": "API", "total_available": 10, "article_count": 2,
                "records": [{"title": "T1", "authors": [{"name": "A1", "email": "a1@u.edu"}], "emails": ["a1@u.edu"]}],
                "diagnostics": {"pdf_downloaded": 1, "pdf_validated": 1},
            }),
            ("api_index", "app.api_index_crawler.ApiIndexCrawler", {
                "source_id": "europepmc", "display_name": "Europe PMC", "support_class": "API_FULLTEXT",
                "adapter_used": "europepmc_api", "status": "OK", "total_available": 20, "record_count": 2,
                "dedup_stats": {"unique_count": 2},
                "diagnostics": {"valid_titles": 2, "valid_authors": 5, "emails_found": 1, "emails_matched": 1, "ocr_records": 0},
            }),
            ("javascript", "app.js_crawler.JsRenderedCrawler", {
                "profile_used": "scholastica_spa", "site_detection": {"classification": "ANGULAR_SPA"},
                "query_mode": "API", "support_status": "FULL_EXTRACTION", "discovered_article_count": 3, "record_count": 2,
                "diagnostics": {"pdf_downloaded": 2, "valid_titles": 2, "valid_authors": 6, "emails_found": 2, "emails_matched": 2},
            }),
        ]

        with patch.object(worker_mod, "store", fake_store):
            for engine, target, fake_result in engine_mocks:
                jid = f"smoke-{engine}"
                fake_store.save_job({"job_id": jid, "status": "QUEUED", "engine": engine})
                with patch(target, return_value=_FakeAsyncCrawler(result=fake_result)):
                    asyncio.run(worker_mod.run_job(_make_worker_args(engine, jid)))
                done = fake_store.get_job(jid)
                self.assertEqual(done["status"], "COMPLETED", f"{engine} did not complete")
                self.assertIn("completed_at", done)

            # Timeout failure path
            t_jid = "smoke-timeout"
            fake_store.save_job({"job_id": t_jid, "status": "QUEUED", "engine": "publisher"})
            with patch("app.publisher_crawler.PublisherCrawler", return_value=_FakeAsyncCrawler(exc=TimeoutError("timed out"))):
                with self.assertRaises(TimeoutError):
                    asyncio.run(worker_mod.run_job(_make_worker_args("publisher", t_jid)))
            tj = fake_store.get_job(t_jid)
            self.assertEqual(tj["status"], "FAILED")
            self.assertEqual(tj["failure_category"], "TIMEOUT")

    def test_03_firestore_wire_roundtrip_and_idempotent_author_ids(self):
        fs = FirebaseStore()
        sample = {
            "article_id": "art-123",
            "title": "Скрябин: Клинические аспекты",
            "title_source": "PDF_OCR",
            "author_count": 2,
            "confidence": 0.985,
            "ocr_used": True,
            "doi": None,
            "emails": ["alice@univ.edu", "bob@clinic.org"],
            "pdf_verification": {"pdf_type": "MIXED", "ocr_pages": [1]},
        }
        encoded = {k: fs._encode(v) for k, v in sample.items()}
        wire_json = json.loads(json.dumps(encoded))
        decoded = {k: fs._decode_firestore_value(v) for k, v in wire_json.items()}
        self.assertEqual(decoded, sample)

        # Author IDs remain identical when email/order changes, differ across articles
        id1 = fs._make_author_id({"name": "Álvaro Ramírez Botero", "email": None}, "art-1", 1)
        id2 = fs._make_author_id({"name": "Álvaro Ramírez Botero", "email": "aramirez@correo.iue.edu.co"}, "art-1", 3)
        id3 = fs._make_author_id({"name": "Álvaro Ramírez Botero", "email": "aramirez@correo.iue.edu.co"}, "art-2", 1)
        self.assertEqual(id1, id2)
        self.assertNotEqual(id1, id3)

    def test_04_csv_export_exact_11_columns_across_six_patterns(self):
        EXPECTED_COLS = [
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
        self.assertEqual(export_clean_csv.CSV_COLUMNS, EXPECTED_COLS)

        articles = [
            {"article_id": "p1", "article_url": "https://journal1.example/a1", "title": "«Клуб 27» как системный феномен", "title_source": "PDF_LAYOUT", "emails": ["sardonios@yandex.ru", "editor@journal1.example"], "keyword": "mental health"},
            {"article_id": "p2", "article_url": "https://termedia.pl/a2", "title": "Neurobiological correlates of TRD", "title_source": "HTML_CITATION", "emails": ["ferensztajnewa@gmail.com"], "keyword": "depression"},
            {"article_id": "p3", "article_url": "https://archive.example/a3", "title": "Notas sobre la delincuencia de menores y el papel del psicólogo", "title_source": "PDF_OCR", "emails": [], "keyword": ""},
            {"article_id": "p4", "article_url": "https://medrxiv.org/a4", "title": "Long-term clinical outcomes in diabetes", "title_source": "PDF_LAYOUT", "emails": ["miguel.garciabello@sescs.es", "di@bet.es"], "keyword": "diabetes"},
            {"article_id": "p5", "article_url": "https://europepmc.org/a5", "title": "Early exit from the labour force", "title_source": "API_METADATA", "emails": ["olli.kurkela@tuni.fi"], "keyword": "diabetes"},
            {"article_id": "p6", "article_url": "https://jheor.org/a6", "title": "Caracterización del uso de IA", "title_source": "PDF_LAYOUT", "emails": ["aramirez@correo.iue.edu.co", "jprestrepou@gmail.com"], "keyword": "mental health"},
        ]
        authors = [
            {"author_id": "a1", "article_id": "p1", "author_order": 1, "name": "Скрябин В.Ю.", "source": "PDF_LAYOUT", "email": "sardonios@yandex.ru", "email_match_confidence": 0.85},
            {"author_id": "a2", "article_id": "p2", "author_order": 1, "name": "Joanna Kot", "source": "JATS_XML", "email": None},
            {"author_id": "a3", "article_id": "p2", "author_order": 2, "name": "Ewa Ferensztajn-Rochowiak", "source": "JATS_XML", "email": "ferensztajnewa@gmail.com", "email_match_confidence": 0.98},
            {"author_id": "a4", "article_id": "p3", "author_order": 1, "name": "Ernesto COY FERRER", "source": "PDF_OCR", "email": None},
            {"author_id": "a5", "article_id": "p4", "author_order": 1, "name": "Yolanda Ramallo-Fariña", "source": "PDF_LAYOUT", "email": None},
            {"author_id": "a6", "article_id": "p4", "author_order": 2, "name": "Miguel Angel Garcia-Bello", "source": "PDF_LAYOUT", "email": "miguel.garciabello@sescs.es", "email_match_confidence": 0.98},
            {"author_id": "a7", "article_id": "p5", "author_order": 1, "name": "Olli Kurkela", "source": "PDF_LAYOUT", "email": "olli.kurkela@tuni.fi", "email_match_confidence": 0.95},
            {"author_id": "a8", "article_id": "p6", "author_order": 1, "name": "ÁLVARO RAMÍREZ BOTERO", "source": "PDF_LAYOUT", "email": "aramirez@correo.iue.edu.co", "email_match_confidence": 0.94},
            {"author_id": "a9", "article_id": "p6", "author_order": 2, "name": "JUAN PABLO RESTREPO URIBE", "source": "PDF_LAYOUT", "email": "jprestrepou@gmail.com", "email_match_confidence": 0.94},
        ]
        links = [
            {"article_id": a["article_id"], "author_id": a["author_id"], "author_order": a["author_order"], "email": a["email"]}
            for a in authors
        ]

        rows = export_clean_csv.build_clean_rows(articles, authors, links, use_local_pdfs=False)
        with tempfile.TemporaryDirectory() as tmp:
            out_csv = Path(tmp) / "smoke.csv"
            export_clean_csv.write_csv(rows, out_csv)
            with out_csv.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                self.assertEqual(reader.fieldnames, EXPECTED_COLS)
                loaded = list(reader)

        self.assertEqual(len(loaded), 9)
        self.assertEqual(len({r["article_url"] for r in loaded}), 6)

        by_url: dict[str, list[dict]] = {}
        for r in loaded:
            by_url.setdefault(r["article_url"], []).append(r)

        # Editorial email excluded on p1; Cyrillic author preserved
        p1 = by_url["https://journal1.example/a1"][0]
        self.assertEqual(p1["author_name"], "Скрябин В.Ю.")
        self.assertNotIn("editor@journal1.example", p1["article_emails"])
        self.assertEqual(p1["author_email"], "sardonios@yandex.ru")

        # PDF_OCR provenance preserved & missing keyword safely empty on p3
        p3 = by_url["https://archive.example/a3"][0]
        self.assertEqual(p3["title_source"], "PDF_OCR")
        self.assertEqual(p3["author_source"], "PDF_OCR")
        self.assertEqual(p3["keyword"], "")

        # Unassigned study email preserved ONLY on first row of p4
        p4_rows = by_url["https://medrxiv.org/a4"]
        self.assertEqual([r["author_order"] for r in p4_rows], ["1", "2"])
        self.assertEqual(p4_rows[0]["unassigned_emails"], "di@bet.es")
        self.assertEqual(p4_rows[1]["unassigned_emails"], "")
        self.assertEqual(p4_rows[1]["article_emails"], "")

        # Diacritics preserved on p6
        p6_rows = by_url["https://jheor.org/a6"]
        self.assertEqual(p6_rows[0]["author_name"], "ÁLVARO RAMÍREZ BOTERO")
        self.assertEqual(p6_rows[0]["keyword"], "mental health")


if __name__ == "__main__":
    unittest.main()
