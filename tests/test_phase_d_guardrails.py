"""Phase D regression tests: bounded PDF guard, byte caps, API reporting, worker timeouts/telemetry."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app.api_fulltext_resolver as afr
import app.api_index_crawler as aic
import app.custom_archive_crawler as cac
import app.ojs as ojs_mod
import app.publisher_crawler as pc_mod
import app.publisher_parser as pp_mod
import app.repository_pdf_handler as rph_mod
import app.worker as worker_mod
from app.config import settings
from app.pdf_guard import BoundedPdfExecutor, PdfTooLargeError, stream_download_pdf_bytes


class _FakeStreamResponse:
    def __init__(self, status_code: int, headers: dict[str, str], chunks: list[bytes], url: str = "https://example.org/p.pdf"):
        self.status_code = status_code
        self.headers = headers
        self._chunks = chunks
        self.url = url
        self.chunks_read = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aiter_bytes(self):
        for ch in self._chunks:
            self.chunks_read += 1
            yield ch


class _FakeStreamClient:
    def __init__(self, resp: _FakeStreamResponse):
        self._resp = resp

    def stream(self, method: str, url: str, **kwargs):
        return self._resp


class PhaseDGuardrailsTests(unittest.TestCase):
    def test_01_bounded_executor_threads_saturation_cancel_and_reentrancy(self):
        # Verify strictly bounded worker threads, pre-start cancellation, queue saturation, and re-entrancy.
        ex = BoundedPdfExecutor(max_workers=1, max_pending=2)
        gate = threading.Event()
        started_ids: list[int] = []

        def slow_job(jid: int) -> int:
            started_ids.append(jid)
            gate.wait(timeout=1.5)
            return jid

        # Fill worker slot 1 and wait briefly until it starts.
        t1 = threading.Thread(target=lambda: self._swallow_timeout(ex.run_sync, slow_job, 1, timeout=0.15))
        t1.start()
        time.sleep(0.05)

        # Queue job 2 (will time out before worker finishes job 1 -> must be cancelled before start!).
        with self.assertRaises(TimeoutError):
            ex.run_sync(slow_job, 2, timeout=0.05)

        # Fill the queue (max_pending=2) using background callers, then verify saturation rejects immediately.
        q_threads = [
            threading.Thread(target=lambda i=i: self._swallow_timeout(ex.run_sync, slow_job, i, timeout=0.4))
            for i in (3, 4)
        ]
        for qt in q_threads:
            qt.start()
        time.sleep(0.04)

        with self.assertRaises(TimeoutError) as ctx:
            ex.run_sync(lambda: 99, timeout=0.2)
        self.assertIn("SATURATED", str(ctx.exception))

        gate.set()
        t1.join(timeout=2.0)
        for qt in q_threads:
            qt.join(timeout=2.0)

        st = ex.stats()
        self.assertEqual(st["threads_created"], 1)
        self.assertGreaterEqual(st["cancelled_before_start"], 1)
        self.assertNotIn(2, started_ids)
        self.assertGreaterEqual(st["rejected_saturated"], 1)

        # Re-entrant call inside guard worker must run inline without deadlocking.
        def outer():
            return ex.run_sync(lambda: "nested-ok", timeout=0.2)

        self.assertEqual(ex.run_sync(outer, timeout=0.5), "nested-ok")

    @staticmethod
    def _swallow_timeout(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except TimeoutError:
            return None

    def test_02_streaming_download_size_cap_all_engines(self):
        # Test Content-Length overflow AND chunked overflow (missing/lying Content-Length).
        big_cl_resp = _FakeStreamResponse(200, {"content-length": "999999", "content-type": "application/pdf"}, [b"%PDF-1.4"])
        with self.assertRaises(PdfTooLargeError):
            asyncio.run(stream_download_pdf_bytes(_FakeStreamClient(big_cl_resp), "https://example.org/big.pdf", max_bytes=100))
        self.assertEqual(big_cl_resp.chunks_read, 0)

        chunked_resp = _FakeStreamResponse(200, {"content-type": "application/pdf"}, [b"%PDF-" + b"x" * 60, b"y" * 60, b"z" * 60])
        with self.assertRaises(PdfTooLargeError):
            asyncio.run(stream_download_pdf_bytes(_FakeStreamClient(chunked_resp), "https://example.org/chunk.pdf", max_bytes=100))
        self.assertEqual(chunked_resp.chunks_read, 2)  # aborted mid-stream!

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            # Pattern 1: OJS fetch_pdf
            ojs_crawler = ojs_mod.OJSCrawler()
            ojs_crawler.client = _FakeStreamClient(_FakeStreamResponse(200, {"content-length": "5000", "content-type": "application/pdf"}, [b"%PDF-"]))
            with patch.object(settings, "max_pdf_bytes", 100):
                res = asyncio.run(ojs_crawler.fetch_pdf("https://example.org/ojs.pdf", out_dir))
            self.assertIsNone(res)
            self.assertEqual((ojs_crawler.last_pdf_failure or {}).get("failure_category"), "PDF_TOO_LARGE")

            # Pattern 2: Publisher _download_pdf
            pub_crawler = pc_mod.PublisherCrawler()
            pub_crawler.delay = 0.0
            pub_crawler.client = _FakeStreamClient(_FakeStreamResponse(200, {"content-length": "5000", "content-type": "application/pdf"}, [b"%PDF-"]))
            with patch.object(settings, "max_pdf_bytes", 100):
                with self.assertRaises(PdfTooLargeError):
                    asyncio.run(pub_crawler._download_pdf("https://example.org/pub.pdf", out_dir))

            # Pattern 3: Custom Archive _download_pdf
            ca_crawler = cac.CustomArchiveCrawler()
            ca_crawler.client = _FakeStreamClient(_FakeStreamResponse(200, {"content-length": "5000", "content-type": "application/pdf"}, [b"%PDF-"]))
            with patch.object(settings, "max_pdf_bytes", 100):
                with self.assertRaises(PdfTooLargeError):
                    asyncio.run(ca_crawler._download_pdf("https://example.org/ca.pdf", out_dir))

            # Patterns 4, 5, 6: Shared RepositoryPdfHandler
            handler = rph_mod.RepositoryPdfHandler(out_dir, max_file_size_bytes=100, retries=0)
            client = _FakeStreamClient(_FakeStreamResponse(200, {"content-length": "5000", "content-type": "application/pdf"}, [b"%PDF-"]))
            rep_res = asyncio.run(handler.download_and_validate(client, "https://example.org/repo.pdf"))
            self.assertFalse(rep_res["downloaded"])
            self.assertEqual(rep_res["failure_reason"], "PDF_EXCEEDS_MAX_SIZE")

    def test_03_api_resolver_bounded_ocr_and_disk_count_reporting(self):
        import fitz

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "scan.pdf"
            with fitz.open() as doc:
                doc.new_page(width=400, height=500)
                doc.new_page(width=400, height=500)
                doc.save(pdf_path)

            seen_kwargs: list[dict] = []

            def _fake_ocr(page, dpi=None, *, timeout_seconds=None, max_dimension=None, max_pixels=None):
                seen_kwargs.append({
                    "dpi": dpi,
                    "timeout_seconds": timeout_seconds,
                    "max_dimension": max_dimension,
                    "max_pixels": max_pixels,
                })
                raise TimeoutError("simulated OCR timeout")

            rec: dict = {"title": None, "authors": [], "emails": [], "pdf_url": "https://example.org/scan.pdf"}
            fake_pm = {"title": None, "authors": [], "emails": [], "ocr_pages": [], "pdf_type": "IMAGE_BASED"}
            with (
                patch.object(afr, "extract_pdf_metadata", return_value=fake_pm),
                patch.object(afr, "ocr_page", side_effect=_fake_ocr),
                patch.object(settings, "ocr_page_timeout_seconds", 2.5),
                patch.object(settings, "ocr_pdf_timeout_seconds", 5.0),
                patch.object(settings, "ocr_max_raster_dimension", 2400),
                patch.object(settings, "ocr_max_pixels", 4_500_000),
            ):
                afr.enrich_from_local_pdf(rec, pdf_path, pdf_url=rec["pdf_url"], enable_ocr=True, max_ocr_pages=2)

            # Must have passed bounded timeout & raster caps, stopped on page 1 timeout, and flagged file on disk!
            self.assertEqual(len(seen_kwargs), 1)
            self.assertIsNotNone(seen_kwargs[0]["timeout_seconds"])
            self.assertLessEqual(seen_kwargs[0]["timeout_seconds"], 2.5)
            self.assertEqual(seen_kwargs[0]["max_dimension"], 2400)
            self.assertEqual(seen_kwargs[0]["max_pixels"], 4_500_000)
            self.assertTrue(rec.get("ocr_timed_out"))
            self.assertTrue(rec.get("pdf_downloaded"))
            self.assertEqual(rec.get("local_pdf_path"), str(pdf_path))
            self.assertEqual((rec.get("pdf_info") or {}).get("local_path"), str(pdf_path))

            # ApiIndexCrawler must report pdf_downloaded == actual files written and total author count!
            async def _run_api_crawl():
                crawler = aic.ApiIndexCrawler(pdf_dir=tmp)
                crawler.client = MagicMock()
                fake_rec = {
                    "title": "Sample Paper",
                    "article_url": "https://example.org/1",
                    "pdf_url": "https://example.org/1.pdf",
                    "authors": [{"name": "Alice Smith"}, {"name": "Bob Jones"}, {"name": "Carol Lee"}],
                    "emails": [],
                    "local_pdf_path": str(pdf_path),
                    "pdf_downloaded": True,
                    "pdf_info": {"local_path": str(pdf_path)},
                }
                with patch.object(aic, "discover_via_api", new=AsyncMock(return_value={
                    "source_id": "arxiv", "display_name": "arXiv", "support_class": "FULL",
                    "adapter_used": "arxiv_atom", "status": "OK", "total_available": 1, "records": [fake_rec],
                })):
                    return await crawler.crawl("https://arxiv.org/", "mental health", enrich_fulltext=False, persist_to_firestore=False)

            res = asyncio.run(_run_api_crawl())
            diag = res["diagnostics"]
            self.assertEqual(diag["pdf_downloaded"], 1)
            self.assertEqual(diag["pdf_files_written"], 1)
            self.assertEqual(diag["valid_authors"], 3)
            self.assertEqual(diag["articles_with_authors"], 1)

    def test_04_publisher_and_repository_pdf_processing_timeouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "tiny.pdf"
            import fitz
            with fitz.open() as doc:
                p = doc.new_page()
                p.insert_text((72, 72), "Hello world test paper")
                doc.save(pdf_path)

            def _slow_extract(*args, **kwargs):
                time.sleep(0.5)
                return {"title": "Late"}

            # Publisher parser sync guard
            with (
                patch.object(pp_mod, "extract_pdf_metadata", side_effect=_slow_extract),
                patch.object(settings, "pdf_processing_timeout_seconds", 0.08),
            ):
                parsed = pp_mod.parse_publisher_article(
                    article_url="https://example.org/a",
                    html_text="<html><head><title>HTML Title</title></head><body></body></html>",
                    pdf_path=pdf_path,
                    pdf_url="https://example.org/tiny.pdf",
                )
            self.assertTrue(any("PDF_PROCESSING_TIMEOUT" in w for w in parsed.get("warnings") or []))

            # RepositoryPdfHandler async guard (shared by P4, P5, P6)
            raw_bytes = pdf_path.read_bytes()
            handler = rph_mod.RepositoryPdfHandler(tmp, max_file_size_bytes=10 * 1024 * 1024, retries=0)
            client = _FakeStreamClient(_FakeStreamResponse(200, {"content-type": "application/pdf"}, [raw_bytes]))
            with (
                patch.object(rph_mod, "extract_pdf_metadata", side_effect=_slow_extract),
                patch.object(settings, "pdf_processing_timeout_seconds", 0.08),
            ):
                rr = asyncio.run(handler.download_and_validate(client, "https://example.org/tiny2.pdf", extract_text_meta=True))
            self.assertTrue(rr["downloaded"])
            self.assertEqual(rr["failure_reason"], "PDF_PROCESSING_TIMEOUT")

            # Wait briefly so background slow_extract exits cleanly before temp cleanup on Windows.
            time.sleep(0.55)

    def test_05_worker_timeout_and_consistent_valid_authors_count(self):
        jobs: dict[str, dict] = {
            "job-timeout": {"job_id": "job-timeout", "status": "QUEUED"},
            "job-repo": {"job_id": "job-repo", "status": "QUEUED"},
            "job-api": {"job_id": "job-api", "status": "QUEUED"},
        }

        class _MemStore:
            def get_job(self, jid):
                return jobs.get(jid)

            def save_job(self, j):
                jobs[j["job_id"]] = dict(j)

        async def _hang(*args, **kwargs):
            await asyncio.sleep(2.0)

        # 1. Worker top-level job timeout
        args_to = types.SimpleNamespace(
            job_id="job-timeout", journal_url="https://example.org", keyword="k",
            max_pages=1, max_pdfs=1, engine="api_index", dry_run=True, job_timeout=0.05,
        )
        with patch.object(worker_mod, "store", _MemStore()), patch.object(worker_mod, "_execute_engine_job", side_effect=_hang):
            with self.assertRaises((TimeoutError, asyncio.TimeoutError)):
                asyncio.run(worker_mod.run_job(args_to))
        self.assertEqual(jobs["job-timeout"]["status"], "FAILED")
        self.assertEqual(jobs["job-timeout"]["failure_category"], "TIMEOUT")

        # 2. medical_repository valid_authors_count must count total authors (not articles)
        class _FakeRepoCrawler:
            def __init__(self, *a, **kw):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            async def crawl(self, **kw):
                return {
                    "repository_id": "pmc", "repository_name": "PMC", "adapter_used": "ncbi_pmc",
                    "support_status": "FULL_EXTRACTION", "strategy_used": "API",
                    "total_available": 2, "article_count": 2,
                    "records": [
                        {"title": "T1", "authors": [{"name": "A1"}, {"name": "A2"}, {"name": "A3"}], "emails": []},
                        {"title": "T2", "authors": [{"name": "B1"}, {"name": "B2"}], "emails": []},
                    ],
                    "diagnostics": {"pdf_downloaded": 0, "pdf_validated": 0, "firebase_saved": 0, "errors": []},
                }

        args_repo = types.SimpleNamespace(
            job_id="job-repo", journal_url="https://pmc.ncbi.nlm.nih.gov/", keyword="k",
            max_pages=1, max_pdfs=2, engine="medical_repository", dry_run=True, job_timeout=None,
        )
        with (
            patch.object(worker_mod, "store", _MemStore()),
            patch("app.repository_crawler.MedicalRepositoryCrawler", _FakeRepoCrawler),
        ):
            asyncio.run(worker_mod.run_job(args_repo))
        self.assertEqual(jobs["job-repo"]["valid_authors_count"], 5)
        self.assertEqual(jobs["job-repo"]["articles_with_authors_count"], 2)

        # 3. api_index must persist pdf_downloaded_count and total valid_authors_count
        class _FakeApiCrawler:
            def __init__(self, *a, **kw):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            async def crawl(self, **kw):
                return {
                    "source_id": "arxiv", "display_name": "arXiv", "support_class": "FULL",
                    "adapter_used": "arxiv_atom", "status": "OK", "total_available": 1, "record_count": 1,
                    "dedup_stats": {"unique_count": 1},
                    "diagnostics": {
                        "valid_titles": 1, "valid_authors": 4, "articles_with_authors": 1,
                        "pdf_downloaded": 1, "pdf_files_written": 1, "pdf_timeouts": 0,
                        "emails_found": 1, "emails_matched": 1, "ocr_records": 0,
                        "firebase_saved": 0, "errors": [],
                    },
                }

        args_api = types.SimpleNamespace(
            job_id="job-api", journal_url="https://arxiv.org/", keyword="k",
            max_pages=1, max_pdfs=1, engine="api_index", dry_run=True, job_timeout=None,
        )
        with (
            patch.object(worker_mod, "store", _MemStore()),
            patch("app.api_index_crawler.ApiIndexCrawler", _FakeApiCrawler),
        ):
            asyncio.run(worker_mod.run_job(args_api))
        self.assertEqual(jobs["job-api"]["pdf_downloaded_count"], 1)
        self.assertEqual(jobs["job-api"]["pdf_files_written_count"], 1)
        self.assertEqual(jobs["job-api"]["valid_authors_count"], 4)
        self.assertEqual(jobs["job-api"]["articles_with_authors_count"], 1)


if __name__ == "__main__":
    unittest.main()
