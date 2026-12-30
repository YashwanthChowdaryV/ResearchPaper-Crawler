"""Dynamic PDF link discovery, validated download, and metadata extraction for Pattern 6.

Reuses ``app.repository_pdf_handler.RepositoryPdfHandler`` (SHA-256 dedup, %PDF- magic
validation, PyMuPDF structure check, anti-bot rejection) without duplicating logic.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx

from app.js_profiles import JsSiteProfile
from app.publisher_discovery import canonicalize_url, deduplicate_urls, same_host
from app.repository_pdf_handler import RepositoryPdfHandler

_GENERIC_PDF_HREF_RE = re.compile(r"(?:\.pdf(?:\?|$)|/download/pdf|/view-pdf/|/article/download/|/pdf/?$)", re.I)


def discover_pdf_links_dom(
    html_or_soup: str | BeautifulSoup,
    article_url: str,
    profile: JsSiteProfile | None = None,
    allow_cross_subdomain: bool = True,
) -> list[str]:
    """Discover dynamic PDF URLs from rendered DOM + citation_pdf_url meta tag."""
    soup = html_or_soup if isinstance(html_or_soup, BeautifulSoup) else BeautifulSoup(html_or_soup or "", "lxml")
    candidates: list[str] = []

    meta_pdf = soup.find("meta", attrs={"name": re.compile("^citation_pdf_url$", re.I)})
    if meta_pdf and meta_pdf.get("content"):
        candidates.append(urljoin(article_url, meta_pdf["content"].strip()))

    pats = [re.compile(p, re.I) for p in (profile.pdf_link_patterns if profile else ())]
    base_host = (article_url.split("/")[2] if "://" in article_url else "").lower().lstrip("www.")
    base_root = ".".join(base_host.split(".")[-2:]) if "." in base_host else base_host

    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(article_url, raw)
        is_same = same_host(article_url, full)
        if not is_same and allow_cross_subdomain and "://" in full:
            cand_host = full.split("/")[2].lower().lstrip("www.")
            is_same = cand_host.endswith("." + base_root) or cand_host == base_root
        if not is_same:
            continue
        if (pats and any(p.search(full) for p in pats)) or _GENERIC_PDF_HREF_RE.search(full):
            candidates.append(canonicalize_url(full))

    return deduplicate_urls(candidates)


class JsPdfHandler:
    """Thin wrapper around ``RepositoryPdfHandler`` with deduplicated PDF caching."""

    def __init__(self, pdf_dir: Path | str, timeout_seconds: float = 25.0):
        self.handler = RepositoryPdfHandler(pdf_dir, timeout_seconds=timeout_seconds)

    async def download_and_extract(
        self,
        client: httpx.AsyncClient,
        pdf_url: str,
        extract_text_meta: bool = True,
    ) -> dict[str, Any]:
        return await self.handler.download_and_validate(
            client,
            pdf_url,
            extract_text_meta=extract_text_meta,
        )
