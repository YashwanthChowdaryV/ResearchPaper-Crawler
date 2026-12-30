"""Public AJAX/Fetch JSON endpoint inspection and structured record extraction.

Prefers verified structured JSON payloads captured during normal browsing over
brittle DOM scraping whenever a public JSON endpoint contains usable paper records.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from app.author_merger import clean_display_text, is_bad_title
from app.repository_metadata import normalize_doi

_ARTICLE_URL_HINT = re.compile(
    r"(?:api|search|article|works|preprint|issue|journal|publication|paper|content|graphql)",
    re.I,
)
_NOISE_URL_HINT = re.compile(
    r"(?:analytics|telemetry|sentry|beacon|tracking|ads|cookie|consent|metrics|font|translate|"
    r"manifest|show_journal_website|header|footer|timeline|collaboration|editorinchief|custom_pages)",
    re.I,
)


def is_candidate_json_endpoint(url: str, content_type: str = "") -> bool:
    """Return True if a network response looks like a public article/search JSON feed."""
    if not url or _NOISE_URL_HINT.search(url):
        return False
    ct = (content_type or "").lower()
    if "json" not in ct and "graphql" not in url.lower():
        return False
    return bool(_ARTICLE_URL_HINT.search(url))


def _find_record_lists(obj: Any, depth: int = 0) -> list[list[dict[str, Any]]]:
    """Recursively locate candidate arrays of article-like dicts inside a JSON payload."""
    if depth > 4:
        return []
    found: list[list[dict[str, Any]]] = []
    if isinstance(obj, list):
        dict_items = [x for x in obj if isinstance(x, dict)]
        if len(dict_items) >= 1 and sum(
            1 for x in dict_items
            if any(k in x for k in ("title", "display_name", "headline", "article_title", "name"))
        ) >= max(1, len(dict_items) // 2):
            found.append(dict_items)
        return found
    if isinstance(obj, dict):
        for val in obj.values():
            found.extend(_find_record_lists(val, depth + 1))
    return found


def _extract_authors(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = (
        item.get("authors")
        or item.get("authorships")
        or item.get("creators")
        or item.get("author")
        or []
    )
    out: list[dict[str, Any]] = []
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"\s*[,;]\s*", raw) if p.strip()]
        for i, nm in enumerate(parts, 1):
            out.append({"name": nm, "author_order": i, "source": "JS_JSON_API"})
        return out
    if not isinstance(raw, list):
        return out
    for entry in raw:
        nm = None
        em = None
        if isinstance(entry, str):
            nm = clean_display_text(entry)
        elif isinstance(entry, dict):
            author_sub = entry.get("author") if isinstance(entry.get("author"), dict) else entry
            nm = clean_display_text(
                author_sub.get("display_name")
                or author_sub.get("name")
                or author_sub.get("full_name")
                or " ".join(filter(None, [author_sub.get("given") or author_sub.get("first_name"), author_sub.get("family") or author_sub.get("last_name")]))
            )
            em = author_sub.get("email") or None
        if nm:
            rec: dict[str, Any] = {"name": nm, "author_order": len(out) + 1, "source": "JS_JSON_API"}
            if em and "@" in str(em):
                rec["email"] = str(em).strip().lower()
                rec["email_match_source"] = "JS_JSON_API"
                rec["email_match_confidence"] = 0.95
            out.append(rec)
    return out


def extract_records_from_json_payload(
    payload: Any,
    source_url: str,
    base_url: str = "",
    max_records: int = 20,
) -> list[dict[str, Any]]:
    """Extract normalized article records from a public JSON/AJAX response payload."""
    if not isinstance(payload, (dict, list)):
        return []
    candidate_lists = _find_record_lists(payload)
    if not candidate_lists:
        return []
    # Pick the richest list (most items carrying title + authors/doi/pdf).
    def _score_list(lst: list[dict[str, Any]]) -> tuple[int, int]:
        rich = sum(
            1 for x in lst
            if (x.get("title") or x.get("display_name") or x.get("headline"))
            and (x.get("authors") or x.get("authorships") or x.get("creators") or x.get("author") or x.get("doi") or x.get("DOI"))
        )
        return (rich, len(lst))

    best = max(candidate_lists, key=_score_list)
    if _score_list(best)[0] == 0:
        return []

    records: list[dict[str, Any]] = []
    for item in best:
        if len(records) >= max_records:
            break
        raw_title = item.get("title") or item.get("display_name") or item.get("headline") or item.get("article_title")
        if isinstance(raw_title, list):
            raw_title = raw_title[0] if raw_title else None
        title = clean_display_text(raw_title) if isinstance(raw_title, str) else None
        if not title or is_bad_title(title):
            continue
        doi = normalize_doi(item.get("doi") or item.get("DOI"))
        raw_url = (
            item.get("url")
            or item.get("article_url")
            or item.get("html_url")
            or item.get("landing_page_url")
            or item.get("id")
        )
        art_url = None
        if isinstance(raw_url, str) and raw_url.strip():
            if raw_url.startswith(("http://", "https://")):
                art_url = raw_url.strip()
            elif base_url and raw_url.startswith("/"):
                art_url = urljoin(base_url, raw_url.strip())
        if not art_url and doi:
            art_url = f"https://doi.org/{doi}"
        if not art_url:
            continue

        pdf_url = None
        for pk in ("pdf_url", "pdfUrl", "download_url"):
            pv = item.get(pk)
            if isinstance(pv, str) and pv.startswith(("http://", "https://", "/")):
                pdf_url = urljoin(base_url, pv) if pv.startswith("/") and base_url else pv
                break
        if not pdf_url and isinstance(item.get("best_oa_location"), dict):
            pu = item["best_oa_location"].get("pdf_url")
            if isinstance(pu, str) and pu.startswith(("http://", "https://")):
                pdf_url = pu

        authors = _extract_authors(item)
        emails = [a["email"] for a in authors if a.get("email")]
        records.append({
            "article_url": art_url,
            "title": title,
            "title_source": "JS_JSON_API",
            "authors": authors,
            "author_source": "JS_JSON_API" if authors else None,
            "doi": doi,
            "pdf_url": pdf_url,
            "emails": list(dict.fromkeys(emails)),
            "unassigned_emails": [],
            "editorial_emails": [],
            "abstract": clean_display_text(item.get("abstract") or item.get("summary") or "") or None,
            "source_api_url": source_url,
        })
    return records
