"""Unit tests for PDF signature validation, integrity checks, and duplicate download prevention."""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_pdf_handler import RepositoryPdfHandler, is_valid_pdf_bytes

FAKE_PDF = b"%PDF-1.4\n" + (b"0" * 200) + b"\n%%EOF\n"


def test_pdf_byte_validation():
    ok, err = is_valid_pdf_bytes(FAKE_PDF, "application/pdf")
    assert ok is True and err is None
    ok_html, err_html = is_valid_pdf_bytes(b"<html><body>Just a moment...</body></html>" * 5, "text/html")
    assert ok_html is False and err_html == "HTML_RESPONSE_NOT_PDF"
    ok_small, err_small = is_valid_pdf_bytes(b"%PDF-1.4", "application/pdf")
    assert ok_small is False and err_small == "PDF_TOO_SMALL_OR_EMPTY"


async def _test_handler_dedup():
    def handler(request: httpx.Request) -> httpx.Response:
        if "blocked" in str(request.url):
            return httpx.Response(403, text="Forbidden")
        if "challenge" in str(request.url):
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<html>Just a moment...</html>" * 5)
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=FAKE_PDF)

    with tempfile.TemporaryDirectory() as tmp:
        rh = RepositoryPdfHandler(tmp)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r1 = await rh.download_and_validate(client, "https://example.org/a.pdf")
            assert r1["validated"] is True and r1["duplicate_skipped"] is False
            r2 = await rh.download_and_validate(client, "https://example.org/a.pdf")
            assert r2["duplicate_skipped"] is True
            r3 = await rh.download_and_validate(client, "https://example.org/mirror.pdf")
            assert r3["validated"] is True and r3["duplicate_skipped"] is True
            r4 = await rh.download_and_validate(client, "https://example.org/blocked.pdf")
            assert r4["validated"] is False and r4["error"] == "HTTP_403"
            r5 = await rh.download_and_validate(client, "https://example.org/challenge.pdf")
            assert r5["validated"] is False and r5["error"] == "HTML_RESPONSE_NOT_PDF"


def main():
    test_pdf_byte_validation()
    print("PASS: test_pdf_byte_validation")
    asyncio.run(_test_handler_dedup())
    print("PASS: test_handler_dedup_and_error_classification")
    print("\nALL 2/2 REPOSITORY PDF HANDLER TESTS PASSED")


if __name__ == "__main__":
    main()
