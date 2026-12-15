from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Optional
from urllib.parse import quote

import requests


BASE_URL = "https://api.crossref.org/works"
HEADERS = {
    "User-Agent": (
        "OJSAcademicCrawler/2.0 "
        "(academic metadata extraction; mailto:contact@example.com)"
    )
}
TIMEOUT = 15


def normalize_doi(value: Optional[str]) -> Optional[str]:
    if not value:
        return None

    value = str(value).strip()
    value = re.sub(
        r"^(https?://(dx\.)?doi\.org/|doi:\s*)",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = value.strip().rstrip(".,;:)]}")

    match = re.search(r"10\.\d{4,9}/\S+", value, re.IGNORECASE)
    return match.group(0).lower() if match else None


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(
        char for char in value
        if not unicodedata.combining(char)
    )
    value = value.casefold()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def title_similarity(first: str, second: str) -> float:
    return SequenceMatcher(
        None,
        normalize_text(first),
        normalize_text(second),
    ).ratio()


def _clean(value: Any) -> Optional[str]:
    if isinstance(value, list):
        value = value[0] if value else None

    if not isinstance(value, str):
        return None

    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def _authors(items: Any) -> list[str]:
    result: list[str] = []

    if not isinstance(items, list):
        return result

    for item in items:
        if not isinstance(item, dict):
            continue

        given = _clean(item.get("given"))
        family = _clean(item.get("family"))
        literal = _clean(item.get("name"))

        if given and family:
            name = f"{given} {family}"
        else:
            name = family or literal or given

        if name and name not in result:
            result.append(name)

    return result


def _year(item: dict[str, Any]) -> Optional[int]:
    for key in ("published-print", "published-online", "issued"):
        date_info = item.get(key, {})
        parts = date_info.get("date-parts", [])

        if parts and parts[0]:
            try:
                return int(parts[0][0])
            except (TypeError, ValueError, IndexError):
                continue

    return None


def _format_record(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": _clean(item.get("title")),
        "doi": normalize_doi(item.get("DOI")),
        "authors": _authors(item.get("author")),
        "type": _clean(item.get("type")),
        "publisher": _clean(item.get("publisher")),
        "journal": _clean(item.get("container-title")),
        "year": _year(item),
        "url": _clean(item.get("URL")),
        "source": "crossref",
    }


def lookup_by_doi(doi: str) -> Optional[dict[str, Any]]:
    """
    Retrieve a single Crossref work by its DOI.

    Uses /works/{doi}, not /works?filter=doi. The latter returns
    a list wrapper and must be parsed differently.
    """
    normalized = normalize_doi(doi)
    if not normalized:
        return None

    encoded_doi = quote(normalized, safe="/")
    url = f"{BASE_URL}/{encoded_doi}"

    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=TIMEOUT,
        )

        if response.status_code == 404:
            return None

        response.raise_for_status()
        payload = response.json()
        item = payload.get("message", {})

        if not isinstance(item, dict):
            return None

        record = _format_record(item)

        if record["doi"] != normalized:
            return None

        record["match_method"] = "exact_doi"
        record["match_score"] = 1.0
        return record

    except (requests.RequestException, ValueError):
        return None


def search_by_title(
    title: str,
    minimum_score: float = 0.94,
) -> Optional[dict[str, Any]]:
    if not title or not title.strip():
        return None

    params = {
        "query.title": title.strip(),
        "rows": 5,
        "select": (
            "DOI,title,author,type,publisher,container-title,"
            "published-print,published-online,issued,URL"
        ),
    }

    try:
        response = requests.get(
            BASE_URL,
            params=params,
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        items = payload.get("message", {}).get("items", [])

    except (requests.RequestException, ValueError):
        return None

    best_item = None
    best_score = 0.0

    for item in items:
        candidate_title = _clean(item.get("title"))

        if not candidate_title:
            continue

        score = title_similarity(title, candidate_title)

        if score > best_score:
            best_score = score
            best_item = item

    if not best_item or best_score < minimum_score:
        return None

    record = _format_record(best_item)
    record["match_method"] = "title_search"
    record["match_score"] = round(best_score, 4)
    return record


def lookup_metadata(
    doi: Optional[str] = None,
    title: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Try exact DOI first, then a conservative title search."""
    if doi:
        result = lookup_by_doi(doi)
        if result:
            return result

    if title:
        return search_by_title(title)

    return None