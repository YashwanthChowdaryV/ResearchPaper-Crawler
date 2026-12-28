"""Keyword query construction, date/subject filters, pagination, and URL canonicalization."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid"}


@dataclass(frozen=True)
class RepositoryQuery:
    """Structured medical research discovery request."""

    keyword: str
    date_from: str | None = None   # YYYY-MM-DD
    date_to: str | None = None     # YYYY-MM-DD
    subject: str | None = None
    max_articles: int = 10
    download_pdfs: bool = False
    extract_metadata: bool = True
    repository: str | None = None
    persist_to_firestore: bool = False

    def effective_date_range(self, default_days: int = 30) -> tuple[str, str]:
        today = datetime.now(timezone.utc).date()
        end = self.date_to or today.isoformat()
        start = self.date_from or (today - timedelta(days=default_days)).isoformat()
        return start, end


def canonicalize_repository_url(url: str | None) -> str | None:
    """Normalize URL by stripping fragments, tracking query params, and trailing slashes."""
    if not url:
        return None
    raw = url.strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return raw
    kept_q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False) if k.lower() not in TRACKING_PARAMS]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", urlencode(sorted(kept_q)), ""))


def build_ncbi_pmc_query(q: RepositoryQuery) -> str:
    """Build an NCBI E-utilities PMC search query with OA, subject, and date filters."""
    parts = [f"({q.keyword.strip()})"]
    if q.subject:
        parts.append(f"({q.subject.strip()})")
    parts.append("open access[filter]")
    if q.date_from or q.date_to:
        start = (q.date_from or "1900-01-01").replace("-", "/")
        end = (q.date_to or "3000-12-31").replace("-", "/")
        parts.append(f'("{start}"[PDAT] : "{end}"[PDAT])')
    return " AND ".join(parts)


def build_europe_pmc_query(
    q: RepositoryQuery,
    extra_filter: str | None = None,
    open_access_only: bool = True,
) -> str:
    """Build a Europe PMC REST search query."""
    parts: list[str] = []
    if extra_filter:
        parts.append(extra_filter)
    kw = (q.keyword or "").strip()
    if kw:
        parts.append(f"({kw})")
    if q.subject:
        parts.append(f"({q.subject.strip()})")
    if open_access_only:
        parts.append("OPEN_ACCESS:y")
    if q.date_from or q.date_to:
        start = q.date_from or "1900-01-01"
        end = q.date_to or "3000-12-31"
        parts.append(f"(FIRST_PDATE:[{start} TO {end}])")
    return " AND ".join(parts)


def matches_keyword_and_filters(record: dict[str, Any], q: RepositoryQuery) -> bool:
    """Post-filter API records (e.g. bioRxiv/medRxiv date API) against keyword & subject."""
    hay = " ".join([
        str(record.get("title") or ""),
        str(record.get("abstract") or ""),
        " ".join(record.get("keywords") or []),
        " ".join(record.get("subject_categories") or []),
        str(record.get("publication_type") or ""),
    ]).casefold()
    kw = (q.keyword or "").strip().casefold()
    if kw and not all(tok in hay for tok in re.split(r"\s+", kw) if len(tok) >= 2):
        return False
    subj = (q.subject or "").strip().casefold()
    if subj and subj not in hay:
        return False
    pub_date = str(record.get("publication_date") or "")[:10]
    if q.date_from and pub_date and pub_date < q.date_from:
        return False
    if q.date_to and pub_date and pub_date > q.date_to:
        return False
    return True


def paginate_limit(current_count: int, max_articles: int, page_size: int) -> int:
    """Return remaining count to fetch without overshooting ``max_articles``."""
    remaining = max(0, int(max_articles) - int(current_count))
    return min(remaining, max(1, int(page_size)))
