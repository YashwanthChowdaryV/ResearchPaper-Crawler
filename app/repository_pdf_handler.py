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

from app.metadata_extractor import extract_pdf_metadata
from app.ojs import _retry_after_seconds, detect_anti_bot_challenge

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
        max_file_size_bytes: int = DEFAULT_MAX_PDF_BYTES,
        timeout_seconds: float = 25.0,
        retries: int = 2,
    ):
        self.output_dir = Path(output_dir)
        self.max_file_size_bytes = int(max_file_size_bytes)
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

        resp: httpx.Response | None = None
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                resp = await client.get(pdf_url, follow_redirects=True, timeout=self.timeout_seconds)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    wait_s = _retry_after_seconds(resp, float(2 ** attempt)) if resp.status_code in (429, 503) else float(2 ** attempt)
                    await asyncio.sleep(min(wait_s, 8.0))
                    continue
                break
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last_exc = exc
                if attempt >= self.retries:
                    break
                await asyncio.sleep(min(float(2 ** attempt), 5.0))

        if resp is None:
            reason = f"{type(last_exc).__name__}" if last_exc else "NETWORK_ERROR"
            base_result["failure_reason"] = reason
            base_result["error"] = f"{reason}: {last_exc}" if last_exc else reason
            return base_result

        base_result["http_status"] = resp.status_code
        base_result["resolved_url"] = str(resp.url)
        base_result["final_url"] = str(resp.url)
        ct = resp.headers.get("content-type", "")
        base_result["content_type"] = ct

        if resp.status_code != 200:
            reason = f"HTTP_{resp.status_code}"
            base_result["failure_reason"] = reason
            base_result["error"] = reason
            return base_result

        content = resp.content or b""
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
            cached["resolved_url"] = str(resp.url)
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
            try:
                import fitz

                with fitz.open(out_path) as doc:
                    page_count = len(doc)
                base_result["page_count"] = page_count
                base_result["pdf_structure_valid"] = page_count > 0
                if page_count <= 0:
                    base_result["failure_reason"] = "PDF_EMPTY_PAGE_TREE"
            except Exception as exc:
                base_result["page_count"] = 0
                base_result["pdf_structure_valid"] = False
                base_result["failure_reason"] = f"PDF_CORRUPT_STRUCTURE:{type(exc).__name__}"
            try:
                base_result["pdf_metadata"] = extract_pdf_metadata(out_path, pdf_url=base_result["resolved_url"])
            except Exception as exc:
                base_result["pdf_metadata_error"] = f"{type(exc).__name__}: {exc}"

        self._seen_urls[pdf_url] = base_result
        self._seen_hashes[digest] = base_result
        return base_result
