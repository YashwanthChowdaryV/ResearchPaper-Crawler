"""Phase B regression tests: OCR timeouts, raster caps, engine reuse, and custom-archive resilience."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import fitz
import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings
from app.custom_archive_crawler import CustomArchiveCrawler
from app.metadata_extractor import extract_pdf_metadata
from app.ocr_extractor import (
    compute_safe_ocr_scale,
    extract_page_texts,
    ocr_page_with_layout,
)
import app.ocr_extractor as ocr_mod
from export_clean_csv import CSV_COLUMNS


def _make_image_only_pdf(path: Path, pages: int = 3) -> None:
    src = fitz.open()
    sp = src.new_page(width=612, height=792)
    sp.insert_text((72, 120), "Scanned Academic Title", fontsize=18, fontname="helv")
    pix = sp.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), colorspace=fitz.csRGB, alpha=False)
    img = pix.tobytes("png")
    src.close()

    dst = fitz.open()
    for _ in range(pages):
        p = dst.new_page(width=612, height=792)
        p.insert_image(p.rect, stream=img)
    dst.save(str(path))
    dst.close()


class TestPhaseBSafeguards(unittest.TestCase):
    def test_01_compute_safe_ocr_scale_normal_and_oversized(self):
        # Standard US Letter at 200 DPI fits well within 2400px / 4.5MP
        s_norm, down_norm = compute_safe_ocr_scale(612, 792, dpi=200, max_dimension=2400, max_pixels=4_500_000)
        self.assertFalse(down_norm)
        self.assertAlmostEqual(s_norm, 200 / 72.0, places=3)

        # Oversized poster scan (2400pt x 3600pt) MUST downscale under BOTH caps
        s_big, down_big = compute_safe_ocr_scale(2400, 3600, dpi=240, max_dimension=2400, max_pixels=4_500_000)
        self.assertTrue(down_big)
        self.assertLessEqual(2400 * s_big, 2400.5)
        self.assertLessEqual(3600 * s_big, 2400.5)
        self.assertLessEqual((2400 * s_big) * (3600 * s_big), 4_500_000 + 5000)

        # Standard page at 240 DPI downscales only if exceeding pixel/dimension cap
        s_a4, down_a4 = compute_safe_ocr_scale(595, 842, dpi=240, max_dimension=2400, max_pixels=4_500_000)
        self.assertLessEqual(max(595 * s_a4, 842 * s_a4), 2400.5)
        self.assertLessEqual((595 * s_a4) * (842 * s_a4), 4_500_000 + 5000)
        self.assertTrue(down_a4)

    def test_02_ocr_engine_singleton_thread_safe_reuse(self):
        init_count = 0
        count_lock = threading.Lock()

        class _FakeRapidOCR:
            def __init__(self):
                nonlocal init_count
                time.sleep(0.05)
                with count_lock:
                    init_count += 1

        orig = ocr_mod._ENGINE_INSTANCE
        ocr_mod._ENGINE_INSTANCE = None
        try:
            with patch.dict(sys.modules, {"rapidocr": MagicMock(RapidOCR=_FakeRapidOCR)}):
                results = []
                threads = [threading.Thread(target=lambda: results.append(ocr_mod._get_engine())) for _ in range(6)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            self.assertEqual(init_count, 1)
            self.assertEqual(len({id(x) for x in results}), 1)
        finally:
            ocr_mod._ENGINE_INSTANCE = orig

    def test_03_ocr_timeout_cancels_remaining_pages_and_recovers(self):
        def _slow_ocr(engine, image):
            time.sleep(0.8)
            return MagicMock(txts=["slow"], boxes=[])

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "scanned3.pdf"
            _make_image_only_pdf(pdf_path, pages=3)

            doc = fitz.open(str(pdf_path))
            try:
                t0 = time.monotonic()
                with patch.object(ocr_mod, "_get_engine", return_value=MagicMock()), \
                     patch.object(ocr_mod, "_run_engine_on_image", side_effect=_slow_ocr):
                    res = extract_page_texts(
                        doc,
                        max_ocr_pages=3,
                        page_timeout_seconds=0.15,
                        pdf_timeout_seconds=0.30,
                    )
                dt = time.monotonic() - t0
            finally:
                doc.close()

            self.assertTrue(res["ocr_timed_out"])
            self.assertEqual(res["ocr_timed_out_pages"], [1])  # Stopped after page 1 timeout!
            self.assertEqual(res["ocr_pages"], [])
            # Must finish well below 3 x 0.8s = 2.4s (proves pages 2-3 were not OCR'd);
            # 1.20s allows modest Windows CPU-scheduling jitter during sequential suites.
            self.assertLess(dt, 1.20)
            self.assertTrue(any("OCR_TIMEOUT" in w for w in res["ocr_warnings"]))

            # Wait briefly so background daemon OCR thread releases semaphore cleanly
            time.sleep(0.75)

            # extract_pdf_metadata recovers gracefully with ocr_timed_out=True
            with patch.object(ocr_mod, "_get_engine", return_value=MagicMock()), \
                 patch.object(ocr_mod, "_run_engine_on_image", side_effect=_slow_ocr), \
                 patch.object(settings, "ocr_page_timeout_seconds", 0.15), \
                 patch.object(settings, "ocr_pdf_timeout_seconds", 0.30):
                meta = extract_pdf_metadata(pdf_path)
            self.assertEqual(meta["extraction_status"], "COMPLETED")
            self.assertTrue(meta["ocr_timed_out"])
            self.assertTrue(any("OCR_TIMEOUT" in w for w in meta["warnings"]))
            time.sleep(0.75)

    def test_04_custom_archive_disconnect_retry_and_classification(self):
        async def _run():
            # Case A: First request disconnects (Chrome UA), retry with honest UA returns 200
            mock_resp_200 = httpx.Response(200, text="<html><title>Ok</title></html>", request=httpx.Request("GET", "https://cliospsyche.org/issue/1"))
            crawler = CustomArchiveCrawler(timeout_seconds=5, delay_seconds=0.0)
            async with crawler:
                with patch.object(crawler.client, "get", side_effect=httpx.RemoteProtocolError("Server disconnected without sending a response.")), \
                     patch("app.custom_archive_crawler.httpx.AsyncClient") as mock_cls:
                    fb_inst = AsyncMock()
                    fb_inst.get = AsyncMock(return_value=mock_resp_200)
                    mock_cls.return_value.__aenter__ = AsyncMock(return_value=fb_inst)
                    mock_cls.return_value.__aexit__ = AsyncMock(return_value=False)
                    r = await crawler._get("https://cliospsyche.org/issue/1")
                    self.assertEqual(r.status_code, 200)
                    # Verify honest crawler User-Agent + Connection: close used
                    passed_headers = mock_cls.call_args.kwargs["headers"]
                    self.assertEqual(passed_headers["User-Agent"], settings.user_agent)
                    self.assertEqual(passed_headers["Connection"], "close")

            # Case B: Persistent disconnect classifies as TRANSIENT_DISCONNECT (not UNKNOWN_ERROR)
            crawler2 = CustomArchiveCrawler(timeout_seconds=5, delay_seconds=0.0)
            async with crawler2:
                with patch.object(crawler2, "_get", side_effect=httpx.RemoteProtocolError("Server disconnected without sending a response.")):
                    out = await crawler2.crawl("https://cliospsyche.org/issue/1", persist_to_firestore=False, download_pdfs=False)
                    self.assertEqual(out["diagnostics"]["failure_category"], "TRANSIENT_DISCONNECT")

        asyncio.run(_run())

    def test_05_custom_archive_download_size_cap_and_processing_timeout(self):
        async def _run():
            # Oversized Content-Length rejected immediately before reading body
            crawler = CustomArchiveCrawler(timeout_seconds=5, delay_seconds=0.0)
            big_resp = MagicMock()
            big_resp.status_code = 200
            big_resp.headers = {"content-length": str(settings.max_pdf_bytes + 1024)}
            big_resp.url = "https://example.org/huge.pdf"

            stream_cm = AsyncMock()
            stream_cm.__aenter__ = AsyncMock(return_value=big_resp)
            stream_cm.__aexit__ = AsyncMock(return_value=False)

            async with crawler:
                with patch.object(crawler.client, "stream", return_value=stream_cm), \
                     tempfile.TemporaryDirectory() as tmp:
                    with self.assertRaises(ValueError) as ctx:
                        await crawler._download_pdf("https://example.org/huge.pdf", Path(tmp))
                    self.assertIn("PDF_TOO_LARGE", str(ctx.exception))

            # Direct-PDF Mode A enforces max_pdf_attempts AND handles per-PDF timeout cleanly
            html = "<html><body>" + "".join(
                f'<a href="https://www.tqmp.org/RegularArticles/v{i}/p{i}.pdf">Full text PDF {i}</a>'
                for i in range(25)
            ) + "</body></html>"
            home_resp = httpx.Response(200, text=html, request=httpx.Request("GET", "https://www.tqmp.org/RegularArticles.html"))

            def _hang_meta(path, url=None):
                time.sleep(0.5)
                return {"title": "Slow Paper", "authors": [], "emails": []}

            dl_count = 0

            async def _fake_dl(url, out_dir):
                nonlocal dl_count
                dl_count += 1
                return {"path": Path("dummy.pdf"), "sha256": f"h{dl_count}", "final_url": url, "size_bytes": 100}

            crawler2 = CustomArchiveCrawler(timeout_seconds=5, delay_seconds=0.0)
            async with crawler2:
                with patch.object(crawler2, "_get", return_value=home_resp), \
                     patch.object(crawler2, "_download_pdf", side_effect=_fake_dl), \
                     patch("app.custom_archive_crawler.extract_pdf_metadata", side_effect=_hang_meta), \
                     patch.object(settings, "pdf_processing_timeout_seconds", 0.08):
                    res = await crawler2.crawl(
                        "https://www.tqmp.org/RegularArticles.html",
                        keyword="mental health",
                        max_pdfs=2,
                        persist_to_firestore=False,
                        download_pdfs=True,
                    )
            # Attempts capped at max_pdfs*2 = 4 (NOT all 25!), and timeouts recorded cleanly
            self.assertLessEqual(dl_count, 4)
            self.assertEqual(res["diagnostics"]["pdf_timeouts"], dl_count)
            self.assertEqual(len(CSV_COLUMNS), 11)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
