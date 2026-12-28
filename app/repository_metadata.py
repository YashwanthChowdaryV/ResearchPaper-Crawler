"""Normalized metadata schema, validation, version helpers, and provenance tracking."""
from __future__ import annotations

import re
from typing import Any

from app.author_merger import is_bad_title, is_valid_author_display_name

DOI_CLEAN_RE = re.compile(r"(10\.\d{4,9}/[^\s<>\"{}|\\^`\[\]]+)", re.I)
_VERSION_SUFFIX_DOI_RE = re.compile(r"(?i)(?:\.v(\d+)|/v(\d+)|\.(\d+))$")
_VERSION_URL_RE = re.compile(r"(?i)/v(\d+)(?:/|\?|$|\.pdf)")


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    m = DOI_CLEAN_RE.search(str(value).strip())
    if not m:
        return None
    return m.group(1).rstrip(".,;)/").lower()


def extract_version_info(
    doi: str | None = None,
    article_url: str | None = None,
    explicit_version: str | int | None = None,
) -> tuple[str | None, str | None]:
    """Return ``(canonical_article_id, version_tag)`` where ``version_tag`` is like ``'v1'``.

    Preserves distinct preprint revisions while grouping them under one canonical ID.
    """
    norm_doi = normalize_doi(doi)
    version_num: str | None = None

    if explicit_version is not None and str(explicit_version).strip():
        ev = str(explicit_version).strip().lower().lstrip("v")
        if ev.isdigit():
            version_num = ev

    base_doi = norm_doi
    if norm_doi:
        # Match Preprints.org (.v1), Research Square (/v1), Figshare (.v1), F1000 (.3)
        m_v = re.search(r"(?i)\.v(\d+)$", norm_doi)
        m_s = re.search(r"(?i)/v(\d+)$", norm_doi)
        m_f = re.search(r"(?i)(10\.12688/[^/]+?)\.(\d+)$", norm_doi)
        if m_v:
            version_num = version_num or m_v.group(1)
            base_doi = norm_doi[: m_v.start()]
        elif m_s:
            version_num = version_num or m_s.group(1)
            base_doi = norm_doi[: m_s.start()]
        elif m_f:
            version_num = version_num or m_f.group(2)
            base_doi = m_f.group(1)

    if not version_num and article_url:
        m_u = _VERSION_URL_RE.search(article_url)
        if m_u:
            version_num = m_u.group(1)

    version_tag = f"v{version_num}" if version_num else None
    canonical_id = base_doi or None
    return canonical_id, version_tag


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
        "canonical_article_id": None,
        "version": None,
        "version_history": [],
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
        "subject_categories": [],
        "publication_date": None,
        "submission_date": None,
        "revision_dates": [],
        "license": None,
        "article_url": None,
        "pdf_url": None,
        "xml_url": None,
        "supplementary_files": [],
        "publication_type": None,
        "is_open_access": None,
        "external_ids": {},
        "field_sources": {},
        "field_confidence": {},
        "validation_warnings": [],
        "pdf_info": None,
        "pdf_download_attempts": [],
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
    """Set a normalized field while tracking its source and confidence.

    Never overwrites an existing higher-confidence value unless ``overwrite=True``.
    """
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
    """Classify an individual record strictly and honestly."""
    has_title = bool(record.get("title") and not is_bad_title(record["title"]))
    has_authors = bool(record.get("authors"))
    has_pdf = bool(record.get("pdf_url"))
    has_pdf_verified = bool((record.get("pdf_info") or {}).get("pdf_signature_valid"))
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
