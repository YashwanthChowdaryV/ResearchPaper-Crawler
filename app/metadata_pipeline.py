
from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup


DOI_RE = re.compile(
    r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.I
)

EMAIL_RE = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I
)

ORCID_RE = re.compile(
    r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dX]\b", re.I
)


def clean(value: Any) -> str | None:
    if value is None:
        return None
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value or None


def unique(values: list[str]) -> list[str]:
    result = []
    seen = set()

    for value in values:
        value = clean(value)
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            result.append(value)

    return result


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None

    value = re.sub(
        r"^(https?://(dx\.)?doi\.org/|doi:\s*)",
        "",
        value.strip(),
        flags=re.I,
    )

    match = DOI_RE.search(value)
    return match.group(0).rstrip(".,;:)") if match else None


def _meta_values(soup: BeautifulSoup, names: list[str]) -> list[str]:
    values = []

    for name in names:
        for tag in soup.find_all(
            "meta",
            attrs={"name": re.compile(rf"^{re.escape(name)}$", re.I)}
        ):
            value = clean(tag.get("content"))
            if value:
                values.append(value)

        for tag in soup.find_all(
            "meta",
            attrs={"property": re.compile(rf"^{re.escape(name)}$", re.I)}
        ):
            value = clean(tag.get("content"))
            if value:
                values.append(value)

    return values


def _jsonld_objects(soup: BeautifulSoup) -> list[dict]:
    objects = []

    def visit(value):
        if isinstance(value, dict):
            objects.append(value)

            graph = value.get("@graph")
            if isinstance(graph, list):
                for item in graph:
                    visit(item)

        elif isinstance(value, list):
            for item in value:
                visit(item)

    for script in soup.select('script[type="application/ld+json"]'):
        try:
            visit(json.loads(script.string or script.get_text()))
        except (ValueError, TypeError):
            continue

    return objects


def extract_html_metadata(soup: BeautifulSoup) -> dict:
    """Extract structured metadata without relying on a specific publisher."""

    fields = {}

    def put(field, value, source, confidence, evidence=None):
        if value is None or value == []:
            return

        fields[field] = {
            "value": value,
            "source": source,
            "confidence": confidence,
            "evidence": evidence,
        }

    # Highwire Press / common scholarly metadata.
    title_values = _meta_values(soup, [
        "citation_title", "DC.title", "dcterms.title"
    ])

    author_values = _meta_values(soup, [
        "citation_author", "DC.creator", "dc.creator"
    ])

    doi_values = _meta_values(soup, [
        "citation_doi", "DC.identifier", "dc.identifier",
        "prism.doi"
    ])

    abstract_values = _meta_values(soup, [
        "citation_abstract", "DC.description", "description"
    ])

    date_values = _meta_values(soup, [
        "citation_publication_date", "citation_date",
        "DC.date", "dcterms.date"
    ])

    journal_values = _meta_values(soup, [
        "citation_journal_title", "prism.publicationName",
        "DC.source"
    ])

    publisher_values = _meta_values(soup, [
        "citation_publisher", "DC.publisher"
    ])

    keywords = _meta_values(soup, [
        "citation_keywords", "keywords"
    ])

    if title_values:
        put("title", title_values[0], "html_highwire", 0.98)

    if author_values:
        put("authors", unique(author_values), "html_highwire", 0.97)

    doi = next(
        (normalize_doi(value) for value in doi_values
         if normalize_doi(value)),
        None,
    )

    if doi:
        put("doi", doi, "html_metadata", 0.99)

    if abstract_values:
        put("abstract", abstract_values[0], "html_metadata", 0.95)

    if date_values:
        put("publication_date", date_values[0], "html_metadata", 0.90)

    if journal_values:
        put("journal", journal_values[0], "html_metadata", 0.95)

    if publisher_values:
        put("publisher", publisher_values[0], "html_metadata", 0.95)

    if keywords:
        put("keywords", unique(keywords), "html_metadata", 0.90)

    # JSON-LD / Schema.org fallback.
    for item in _jsonld_objects(soup):
        item_type = item.get("@type", "")
        types = item_type if isinstance(item_type, list) else [item_type]

        if not any(
            str(value).casefold() in {
                "scholarlyarticle", "article", "creativework"
            }
            for value in types
        ):
            continue

        if "title" not in fields:
            value = clean(item.get("headline") or item.get("name"))
            if value:
                put("title", value, "html_jsonld", 0.90)

        if "doi" not in fields:
            value = normalize_doi(
                str(item.get("identifier", ""))
            )
            if value:
                put("doi", value, "html_jsonld", 0.95)

        if "authors" not in fields:
            raw = item.get("author", [])
            raw = raw if isinstance(raw, list) else [raw]

            names = [
                clean(a.get("name")) if isinstance(a, dict)
                else clean(a)
                for a in raw
            ]

            names = unique([name for name in names if name])
            if names:
                put("authors", names, "html_jsonld", 0.90)

        if "abstract" not in fields:
            value = clean(item.get("description"))
            if value:
                put("abstract", value, "html_jsonld", 0.85)

    # Canonical URL.
    canonical = soup.find("link", rel="canonical")
    if canonical and canonical.get("href"):
        put("canonical_url", canonical["href"], "html_link", 0.95)

    # DOI and email can also appear in visible article text.
    page_text = soup.get_text(" ", strip=True)

    if "doi" not in fields:
        match = DOI_RE.search(page_text)
        if match:
            put("doi", normalize_doi(match.group(0)), "html_visible_text", 0.85)

    emails = unique(EMAIL_RE.findall(page_text))
    if emails:
        put("emails", emails, "html_visible_text", 0.80)

    orcids = unique(ORCID_RE.findall(page_text))
    if orcids:
        put("orcid_ids", orcids, "html_visible_text", 0.85)

    return {
        "fields": fields,
        **{
            key: item["value"]
            for key, item in fields.items()
        },
    }


def reconcile_metadata(
    html_metadata: dict | None,
    pdf_metadata: dict | None,
    grobid_metadata: dict | None = None,
) -> dict:
    """
    Reconcile metadata field by field.

    Priority:
      1. Structured article-page metadata
      2. GROBID scholarly header extraction
      3. PDF extraction
      4. Crossref enrichment already returned by the PDF extractor

    Conflicts are preserved for review.
    """

    html_metadata = html_metadata or {}
    pdf_metadata = pdf_metadata or {}
    grobid_metadata = grobid_metadata or {}

    sources = [
        ("html", html_metadata, 1),
        ("grobid", grobid_metadata, 2),
        ("pdf", pdf_metadata, 3),
    ]

    # Normalize the source-specific output names.
    aliases = {
        "authors": ("authors", "author_candidates"),
        "orcid_ids": ("orcid_ids", "orcids"),
        "publication_year": ("publication_year", "year"),
    }

    result = {}
    provenance = {}
    conflicts = []

    fields = [
        "title", "doi", "authors", "abstract",
        "publication_date", "publication_year",
        "journal", "publisher", "keywords",
        "emails", "orcid_ids",
        "corresponding_author", "corresponding_email",
        "canonical_url",
    ]

    for field in fields:
        candidates = []

        for source_name, data, priority in sources:
            value = None

            for key in aliases.get(field, (field,)):
                value = data.get(key)
                if value:
                    break

            # PDF extractor may have filled values from Crossref.
            if not value and source_name == "pdf":
                crossref = data.get("crossref_match") or {}
                value = crossref.get(field)

            if value:
                candidates.append({
                    "value": value,
                    "source": source_name,
                    "priority": priority,
                })

        if not candidates:
            result[field] = [] if field in {
                "authors", "keywords", "emails", "orcid_ids"
            } else None
            provenance[field] = None
            continue

        selected = candidates[0]

        result[field] = selected["value"]
        provenance[field] = selected["source"]

        for candidate in candidates[1:]:
            if candidate["value"] != selected["value"]:
                conflicts.append({
                    "field": field,
                    "selected_value": selected["value"],
                    "selected_source": selected["source"],
                    "other_value": candidate["value"],
                    "other_source": candidate["source"],
                })

    warnings = []

    if conflicts:
        warnings.append(
            "Metadata sources disagree on one or more fields."
        )

    if not result.get("title"):
        warnings.append("No reliable article title was identified.")

    if not result.get("authors"):
        warnings.append("No reliable author list was identified.")

    result["metadata_provenance"] = provenance
    result["metadata_conflicts"] = conflicts
    result["metadata_warnings"] = warnings

    result["metadata_status"] = (
        "needs_review" if warnings else "extracted"
    )

    return result
