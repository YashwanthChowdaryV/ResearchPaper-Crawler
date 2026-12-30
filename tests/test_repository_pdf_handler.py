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
    assert ok_html is False and err_html == "ANTI_BOT_CHALLENGE"
    ok_plain_html, err_plain_html = is_valid_pdf_bytes(b"<html><body>Not found</body></html>" * 5, "text/html")
    assert ok_plain_html is False and err_plain_html == "HTML_RESPONSE_NOT_PDF"
    ok_json, err_json = is_valid_pdf_bytes(b'{"error": "forbidden"}' * 5, "application/json")
    assert ok_json is False and err_json == "JSON_RESPONSE_NOT_PDF"
    ok_xml, err_xml = is_valid_pdf_bytes(b'<?xml version="1.0"?><error>nope</error>' * 4, "application/xml")
    assert ok_xml is False and err_xml == "XML_RESPONSE_NOT_PDF"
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
        rh = RepositoryPdfHandler(tmp, max_file_size_bytes=500)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r1 = await rh.download_and_validate(client, "https://example.org/a.pdf")
            assert r1["validated"] is True and r1["pdf_signature_valid"] is True
            assert r1["download_result"] == "SUCCESS" and r1["http_status"] == 200
            r2 = await rh.download_and_validate(client, "https://example.org/a.pdf")
            assert r2["duplicate_skipped"] is True and r2["download_result"] == "DUPLICATE_SKIPPED"
            r3 = await rh.download_and_validate(client, "https://example.org/mirror.pdf")
            assert r3["validated"] is True and r3["duplicate_skipped"] is True
            r4 = await rh.download_and_validate(client, "https://example.org/blocked.pdf")
            assert r4["validated"] is False and r4["failure_reason"] == "HTTP_403"
            r5 = await rh.download_and_validate(client, "https://example.org/challenge.pdf")
            assert r5["validated"] is False and r5["failure_reason"] == "ANTI_BOT_CHALLENGE"


async def _test_corrupt_pdf_structure_flagged():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=FAKE_PDF)

    with tempfile.TemporaryDirectory() as tmp:
        rh = RepositoryPdfHandler(tmp, max_file_size_bytes=5000)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await rh.download_and_validate(client, "https://example.org/corrupt.pdf", extract_text_meta=True)
            # FAKE_PDF has valid %PDF- magic bytes but no valid page tree -> flagged cleanly without crashing.
            assert res["pdf_signature_valid"] is True
            assert res["pdf_structure_valid"] is False
            assert res["page_count"] == 0
            assert res["failure_reason"] in ("PDF_EMPTY_PAGE_TREE",) or str(res["failure_reason"]).startswith("PDF_CORRUPT_STRUCTURE:")


def main():
    test_pdf_byte_validation()
    print("PASS: test_pdf_byte_validation")
    asyncio.run(_test_handler_dedup())
    print("PASS: test_handler_dedup_and_error_classification")
    asyncio.run(_test_corrupt_pdf_structure_flagged())
    print("PASS: test_corrupt_pdf_structure_flagged")
    print("\nALL 3/3 REPOSITORY PDF HANDLER TESTS PASSED")


if __name__ == "__main__":
    main()
