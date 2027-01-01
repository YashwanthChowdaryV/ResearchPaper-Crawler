"""Open-access PDF validation, integrity checking, dedup download, and extraction handler.

Every download attempt records:
  - original_url, resolved_url, http_status, content_type, file_size, sha256
  - pdf_signature_valid, download_result, failure_reason
  - Safe filenames & configurable max_file_size_bytes
  - Strict rejection of HTML, JSON, XML, and Akamai/Cloudflare anti-bot pages
  - Separation of supplementary files from the main article PDF
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.metadata_extractor import extract_pdf_metadata
from app.ojs import _retry_after_seconds, detect_anti_bot_challenge
from app.pdf_guard import PdfTooLargeError, run_pdf_task_async, stream_download_pdf_bytes

PDF_SIGNATURE = b"%PDF-"
DEFAULT_MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB safety cap

_SUPPLEMENTARY_RE = re.compile(
    r"(?i)(?:additional[-_\s]*file|supplement(?:ary|al)?|dataset|table[-_\s]*s\d|"
    r"fig(?:ure)?[-_\s]*s\d|checklist|\.(?:xlsx?|csv|tsv|docx?|pptx?|zip|tar\.gz|mp4|avi)$)"
)
_AKAMAI_CHALLENGE_RE = re.compile(r"(?i)(?:akamai-logo|bm-verify|ak_bmsc|powered by akamai)")


def is_supplementary_file_url(url: str, link_text: str = "") -> bool:
    """Return True if a link represents a supplementary file rather than the main PDF."""
    return bool(_SUPPLEMENTARY_RE.search(url or "") or _SUPPLEMENTARY_RE.search(link_text or ""))


def is_valid_pdf_bytes(content: bytes, content_type: str = "") -> tuple[bool, str | None]:
    """Validate PDF magic signature and reject HTML, JSON, XML, and anti-bot challenges."""
    if not content or len(content) < 64:
        return False, "PDF_TOO_SMALL_OR_EMPTY"

    head = content[:3000].lstrip()
    ct_low = (content_type or "").lower()

    if PDF_SIGNATURE in content[:1024]:
        return True, None

    sample = head.decode("latin-1", errors="ignore")
    if _AKAMAI_CHALLENGE_RE.search(sample) or detect_anti_bot_challenge(sample):
        return False, "ANTI_BOT_CHALLENGE"
    if "text/html" in ct_low or sample.lower().startswith(("<!doctype html", "<html")):
        return False, "HTML_RESPONSE_NOT_PDF"
    if "application/json" in ct_low or sample.startswith(("{", "[")):
        return False, "JSON_RESPONSE_NOT_PDF"
    if "xml" in ct_low or sample.startswith("<?xml"):
        return False, "XML_RESPONSE_NOT_PDF"
    return False, "INVALID_PDF_SIGNATURE"


def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def safe_pdf_filename(digest: str) -> str:
    """Build a Windows-safe filename strictly from the validated SHA-256 hex digest."""
    clean = re.sub(r"[^a-fA-F0-9]", "", digest or "")[:64].lower()
    return f"{clean or 'unknown'}.pdf"


class RepositoryPdfHandler:
    """Safe, retrying, deduplicating PDF downloader and metadata extractor."""

    def __init__(
        self,
        output_dir: Path | str,
        max_file_size_bytes: int | None = None,
        timeout_seconds: float = 25.0,
        retries: int = 2,
    ):
        self.output_dir = Path(output_dir)
        self.max_file_size_bytes = int(
            max_file_size_bytes
            if max_file_size_bytes is not None
            else getattr(settings, "max_pdf_bytes", DEFAULT_MAX_PDF_BYTES)
        )
        self.timeout_seconds = float(timeout_seconds)
        self.retries = int(retries)
        self._seen_urls: dict[str, dict[str, Any]] = {}
        self._seen_hashes: dict[str, dict[str, Any]] = {}

    def validate_local_pdf(self, path: Path | str) -> tuple[bool, str | None]:
        p = Path(path)
        if not p.is_file():
            return False, "FILE_NOT_FOUND"
        return is_valid_pdf_bytes(p.read_bytes())

    async def download_and_validate(
        self,
        client: httpx.AsyncClient,
        pdf_url: str,
        extract_text_meta: bool = False,
    ) -> dict[str, Any]:
        """Download an accessible OA PDF with full audit metadata, retries, and deduplication."""
        base_result: dict[str, Any] = {
            "original_url": pdf_url,
            "resolved_url": pdf_url,
            "pdf_url": pdf_url,
            "final_url": pdf_url,
            "http_status": None,
            "content_type": None,
            "file_size": 0,
            "size_bytes": 0,
            "sha256": None,
            "local_path": None,
            "pdf_signature_valid": False,
            "validated": False,
            "downloaded": False,
            "duplicate_skipped": False,
            "download_result": "FAILED",
            "failure_reason": None,
            "error": None,
        }
        if not pdf_url:
            base_result["failure_reason"] = "NO_PDF_URL"
            base_result["error"] = "NO_PDF_URL"
            return base_result

        if pdf_url in self._seen_urls:
            cached = dict(self._seen_urls[pdf_url])
            cached["original_url"] = pdf_url
            cached["duplicate_skipped"] = True
            cached["download_result"] = "DUPLICATE_SKIPPED" if cached.get("pdf_signature_valid") else cached.get("download_result", "FAILED")
            return cached

        try:
            content, status_code, resolved_url, resp_headers = await stream_download_pdf_bytes(
                client,
                pdf_url,
                max_bytes=self.max_file_size_bytes,
                timeout=self.timeout_seconds,
                retries=self.retries,
                retry_after_fn=_retry_after_seconds,
                follow_redirects=True,
            )
        except PdfTooLargeError as exc:
            base_result["failure_reason"] = "PDF_EXCEEDS_MAX_SIZE"
            base_result["error"] = str(exc)[:200]
            return base_result
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            reason = f"{type(exc).__name__}"
            base_result["failure_reason"] = reason
            base_result["error"] = f"{reason}: {exc}"
            return base_result

        base_result["http_status"] = status_code
        base_result["resolved_url"] = resolved_url
        base_result["final_url"] = resolved_url
        ct = resp_headers.get("content-type", "")
        base_result["content_type"] = ct

        if status_code != 200:
            reason = f"HTTP_{status_code}"
            base_result["failure_reason"] = reason
            base_result["error"] = reason
            return base_result

        base_result["file_size"] = len(content)
        base_result["size_bytes"] = len(content)

        if len(content) > self.max_file_size_bytes:
            base_result["failure_reason"] = "PDF_EXCEEDS_MAX_SIZE"
            base_result["error"] = "PDF_EXCEEDS_MAX_SIZE"
            return base_result

        ok, err = is_valid_pdf_bytes(content, ct)
        if not ok:
            base_result["failure_reason"] = err
            base_result["error"] = err
            return base_result

        digest = compute_sha256(content)
        base_result["sha256"] = digest
        base_result["pdf_signature_valid"] = True
        base_result["validated"] = True

        if digest in self._seen_hashes:
            cached = dict(self._seen_hashes[digest])
            cached["original_url"] = pdf_url
            cached["resolved_url"] = resolved_url
            cached["duplicate_skipped"] = True
            cached["download_result"] = "DUPLICATE_SKIPPED"
            self._seen_urls[pdf_url] = cached
            return cached

        self.output_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.output_dir / safe_pdf_filename(digest)
        if not out_path.exists():
            out_path.write_bytes(content)

        base_result["local_path"] = str(out_path)
        base_result["downloaded"] = True
        base_result["download_result"] = "SUCCESS"

        if extract_text_meta:
            def _inspect_and_extract() -> tuple[int, dict[str, Any]]:
                import fitz

                with fitz.open(out_path) as doc:
                    pcount = len(doc)
                meta = extract_pdf_metadata(out_path, pdf_url=base_result["resolved_url"]) if pcount > 0 else {}
                return pcount, meta

            try:
                page_count, pdf_meta = await run_pdf_task_async(
                    _inspect_and_extract,
                    timeout=float(settings.pdf_processing_timeout_seconds),
                )
                base_result["page_count"] = page_count
                base_result["pdf_structure_valid"] = page_count > 0
                if page_count <= 0:
                    base_result["failure_reason"] = "PDF_EMPTY_PAGE_TREE"
                else:
                    base_result["pdf_metadata"] = pdf_meta
            except TimeoutError as exc:
                base_result["pdf_metadata_error"] = f"PDF_PROCESSING_TIMEOUT: {exc}"
                base_result["failure_reason"] = "PDF_PROCESSING_TIMEOUT"
            except Exception as exc:
                base_result["page_count"] = 0
                base_result["pdf_structure_valid"] = False
                base_result["pdf_metadata_error"] = f"{type(exc).__name__}: {exc}"
                base_result["failure_reason"] = f"PDF_CORRUPT_STRUCTURE:{type(exc).__name__}"

        self._seen_urls[pdf_url] = base_result
        self._seen_hashes[digest] = base_result
        return base_result
