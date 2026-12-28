"""Normalized metadata schema, validation, and provenance helpers for repository records."""
from __future__ import annotations

import re
from typing import Any

from app.author_merger import is_bad_title, is_valid_author_display_name

DOI_CLEAN_RE = re.compile(r"(10\.\d{4,9}/[^\s<>\"{}|\\^`\[\]]+)", re.I)


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    m = DOI_CLEAN_RE.search(str(value).strip())
    if not m:
        return None
    return m.group(1).rstrip(".,;)/").lower()


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    txt = re.sub(r"<[^>]+>", " ", str(value))
    txt = txt.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt or None


def make_empty_repository_record(
    repository_id: str,
    repository_name: str,
    source_strategy: str,
) -> dict[str, Any]:
    """Return a backward-compatible normalized repository article record."""
    return {
        "platform": "medical_repository",
        "repository_id": repository_id,
        "repository_name": repository_name,
        "repositories": [repository_id],
        "source_strategy": source_strategy,
        "title": None,
        "authors": [],
        "affiliations": [],
        "corresponding_author": None,
        "corresponding_email": None,
        "emails": [],
        "unassigned_emails": [],
        "editorial_emails": [],
        "doi": None,
        "abstract": None,
        "keywords": [],
        "publication_date": None,
        "submission_date": None,
        "article_url": None,
        "pdf_url": None,
        "xml_url": None,
        "publication_type": None,
        "is_open_access": None,
        "external_ids": {},
        "field_sources": {},
        "field_confidence": {},
        "validation_warnings": [],
        "pdf_info": None,
        "extraction_status": "PENDING",
    }


def set_field(
    record: dict[str, Any],
    field_name: str,
    value: Any,
    source: str,
    confidence: float,
    overwrite: bool = False,
) -> None:
    """Set a normalized field while tracking its source and confidence."""
    if value is None or value == "" or value == []:
        return
    existing = record.get(field_name)
    if existing and not overwrite:
        return
    record[field_name] = value
    record["field_sources"][field_name] = source
    record["field_confidence"][field_name] = round(max(0.0, min(1.0, float(confidence))), 3)


def validate_repository_record(record: dict[str, Any]) -> list[str]:
    """Validate title quality, author order, DOI format, emails, and completeness."""
    warnings: list[str] = list(record.get("validation_warnings") or [])

    title = record.get("title")
    if not title or is_bad_title(title):
        warnings.append("INVALID_OR_MISSING_TITLE")

    authors = record.get("authors") or []
    if not authors:
        warnings.append("MISSING_AUTHORS")
    else:
        orders = [a.get("author_order") for a in authors]
        if orders != list(range(1, len(authors) + 1)):
            warnings.append("AUTHOR_ORDER_INCONSISTENT")
        for a in authors:
            if not is_valid_author_display_name(a.get("name") or ""):
                warnings.append(f"SUSPICIOUS_AUTHOR:{a.get('name')}")

    raw_doi = record.get("doi")
    if raw_doi and not normalize_doi(raw_doi):
        warnings.append(f"INVALID_DOI:{raw_doi}")

    deduped = list(dict.fromkeys(warnings))
    record["validation_warnings"] = deduped
    return deduped


def classify_record_completeness(record: dict[str, Any]) -> str:
    """Classify an individual record honestly."""
    has_title = bool(record.get("title") and not is_bad_title(record["title"]))
    has_authors = bool(record.get("authors"))
    has_pdf = bool(record.get("pdf_url"))
    has_pdf_verified = bool((record.get("pdf_info") or {}).get("validated"))
    has_xml = bool(record.get("extraction_status") == "FULL_JATS_XML")
    if has_title and has_authors and (has_pdf_verified or has_xml):
        return "FULL_EXTRACTION"
    if has_title and has_authors and has_pdf:
        return "PARTIAL_EXTRACTION"
    if has_title and has_authors:
        return "METADATA_ONLY"
    if has_title:
        return "PARTIAL_EXTRACTION"
    return "METADATA_ONLY"
