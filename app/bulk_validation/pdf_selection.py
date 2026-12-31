"""Deduplication and keyword-relevance helpers for capping PDFs at 20 per site."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse, urlunparse


def canonical_key(record: dict[str, Any]) -> str:
    doi = str(record.get("doi") or "").strip().lower()
    if doi:
        doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi)
        return f"doi:{doi}"
    raw_url = str(record.get("article_url") or record.get("pdf_url") or "").strip()
    if raw_url:
        p = urlparse(raw_url)
        return f"url:{p.netloc.lower().removeprefix('www.')}{p.path.rstrip('/')}"
    title = re.sub(r"\W+", " ", str(record.get("title") or record.get("article_title") or "").lower()).strip()
    return f"title:{title}" if title else ""


def matches_keyword(text_blob: str, keyword: str) -> bool:
    kw = (keyword or "").strip().lower()
    if not kw:
        return True
    hay = (text_blob or "").lower()
    if kw in hay:
        return True
    tokens = [t for t in re.split(r"\s+", kw) if len(t) >= 3]
    return bool(tokens) and all(t in hay for t in tokens)


def deduplicate_and_cap_records(
    records: list[dict[str, Any]],
    max_pdfs: int,
) -> list[dict[str, Any]]:
    """Deduplicate by DOI / canonical URL / title and cap strictly at ``max_pdfs``."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rec in records:
        key = canonical_key(rec)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(rec)
        if len(out) >= max_pdfs:
            break
    return out
