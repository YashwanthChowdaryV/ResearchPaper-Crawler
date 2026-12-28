"""Open-access PDF validation, integrity checking, dedup download, and extraction handler.

Reuses ``app.metadata_extractor.extract_pdf_metadata`` directly without duplicating
PDF/OCR extraction logic. Never bypasses authentication, paywalls, or anti-bot gates.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import httpx

from app.metadata_extractor import extract_pdf_metadata
from app.ojs import detect_anti_bot_challenge

PDF_SIGNATURE = b"%PDF-"


def is_valid_pdf_bytes(content: bytes, content_type: str = "") -> tuple[bool, str | None]:
    """Validate PDF signature and content type without accepting HTML error/challenge pages."""
    if not content or len(content) < 64:
        return False, "PDF_TOO_SMALL_OR_EMPTY"
    ct_low = (content_type or "").lower()
    if "text/html" in ct_low and PDF_SIGNATURE not in content[:1024]:
        return False, "HTML_RESPONSE_NOT_PDF"
    if PDF_SIGNATURE not in content[:1024]:
        sample = content[:3000].decode("latin-1", errors="ignore")
        if detect_anti_bot_challenge(sample):
            return False, "ANTI_BOT_CHALLENGE"
        return False, "INVALID_PDF_SIGNATURE"
    return True, None


def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class RepositoryPdfHandler:
    """Safe, deduplicating PDF downloader and metadata extractor."""

    def __init__(self, output_dir: Path | str):
        self.output_dir = Path(output_dir)
        self._seen_urls: dict[str, dict[str, Any]] = {}
        self._seen_hashes: dict[str, dict[str, Any]] = {}

    def validate_local_pdf(self, path: Path | str) -> tuple[bool, str | None]:
        p = Path(path)
        if not p.is_file():
            return False, "FILE_NOT_FOUND"
        data = p.read_bytes()
        return is_valid_pdf_bytes(data)

    async def download_and_validate(
        self,
        client: httpx.AsyncClient,
        pdf_url: str,
        extract_text_meta: bool = False,
    ) -> dict[str, Any]:
        """Download an accessible OA PDF, validate signature & SHA-256, and deduplicate."""
        if not pdf_url:
            return {"downloaded": False, "validated": False, "error": "NO_PDF_URL"}
        if pdf_url in self._seen_urls:
            cached = dict(self._seen_urls[pdf_url])
            cached["duplicate_skipped"] = True
            return cached

        try:
            resp = await client.get(pdf_url, follow_redirects=True)
        except Exception as exc:
            return {"downloaded": False, "validated": False, "pdf_url": pdf_url, "error": f"{type(exc).__name__}: {exc}"}

        if resp.status_code != 200:
            return {
                "downloaded": False,
                "validated": False,
                "pdf_url": pdf_url,
                "status_code": resp.status_code,
                "error": f"HTTP_{resp.status_code}",
            }

        content = resp.content or b""
        ct = resp.headers.get("content-type", "")
        ok, err = is_valid_pdf_bytes(content, ct)
        if not ok:
            return {
                "downloaded": False,
                "validated": False,
                "pdf_url": pdf_url,
                "status_code": resp.status_code,
                "content_type": ct,
                "error": err,
            }

        digest = compute_sha256(content)
        if digest in self._seen_hashes:
            cached = dict(self._seen_hashes[digest])
            cached["duplicate_skipped"] = True
            self._seen_urls[pdf_url] = cached
            return cached

        self.output_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.output_dir / f"{digest}.pdf"
        if not out_path.exists():
            out_path.write_bytes(content)

        info: dict[str, Any] = {
            "downloaded": True,
            "validated": True,
            "duplicate_skipped": False,
            "pdf_url": pdf_url,
            "final_url": str(resp.url),
            "local_path": str(out_path),
            "sha256": digest,
            "size_bytes": len(content),
            "content_type": ct,
            "error": None,
        }
        if extract_text_meta:
            try:
                info["pdf_metadata"] = extract_pdf_metadata(out_path, pdf_url=info["final_url"])
            except Exception as exc:
                info["pdf_metadata_error"] = f"{type(exc).__name__}: {exc}"

        self._seen_urls[pdf_url] = info
        self._seen_hashes[digest] = info
        return info
