
from __future__ import annotations

import html as html_lib
import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from app.author_email_extractor import is_editorial_email, is_suspicious_email


DOI_RE = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?"
    r"(10\.\d{4,9}/[^\s<>\"{}|\\^`\[\]]+)",
    re.IGNORECASE,
)

ORCID_RE = re.compile(
    r"(?:https?://orcid\.org/)?"
    r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
    re.IGNORECASE,
)

WHITESPACE_RE = re.compile(r"\s+")


# ---------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------

def clean_text(value: Any) -> str:
    if value is None:
        return ""

    if not isinstance(value, str):
        value = str(value)

    value = html_lib.unescape(value)
    value = value.replace("\u00a0", " ")
    value = value.replace("\u200b", "")
    value = value.replace("\ufeff", "")

    return WHITESPACE_RE.sub(" ", value).strip()


def _split_html_author_string(value: str) -> list[str]:
    """Split semicolon/conjunction/pipe-delimited HTML author strings safely
    without breaking single 'Last, First' values or Unicode names."""
    cleaned = clean_text(value)
    if not cleaned:
        return []
    # Explicit multi-author separators: semicolon, vertical bar, bullet, newline
    if re.search(r"[;|•·\n]", cleaned):
        parts = [clean_text(p) for p in re.split(r"[;|•·\n]+", cleaned)]
        return [p for p in parts if p]
    # Conjunction between two multi-token names (e.g., "Alice Smith and Bob Jones")
    if re.search(r"\s+(?:and|&|و)\s+", cleaned, re.IGNORECASE):
        parts = [clean_text(p) for p in re.split(r"\s+(?:and|&|و)\s+", cleaned, flags=re.IGNORECASE)]
        if len(parts) >= 2 and all(len(p.split()) >= 2 for p in parts):
            return parts
    # Multiple comma-separated full names (3+ chunks, each 2+ words)
    comma_parts = [clean_text(p) for p in cleaned.split(",") if clean_text(p)]
    if len(comma_parts) >= 3 and all(len(p.split()) >= 2 for p in comma_parts):
        return comma_parts
    # Single "Last, First" or single full name — preserve as-is.
    return [cleaned]


def _normalize_html_author_list(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values:
        out.extend(_split_html_author_string(v))
    return unique(out)


def _extract_dom_metadata(soup: BeautifulSoup) -> dict[str, Any]:
    """Extract OJS 3.x and OJS 2.x DOM fallbacks when meta tags are absent."""
    dom: dict[str, Any] = {
        "title": None,
        "title_source": None,
        "authors": [],
        "authors_source": None,
        "affiliations": [],
        "orcids": [],
        "doi": None,
        "doi_source": None,
        "publication_date": None,
        "abstract": None,
    }

    # --- Title: OJS 3.x then OJS 2.x ---
    for selector, src in (
        (".obj_article_details h1.page_title", "OJS3_DOM"),
        ("h1.page_title", "OJS3_DOM"),
        ("#articleTitle h3", "OJS2_DOM"),
        ("#articleTitle h2", "OJS2_DOM"),
        ("#articleTitle h1", "OJS2_DOM"),
        ("#articleTitle", "OJS2_DOM"),
    ):
        el = soup.select_one(selector)
        if el:
            txt = clean_text(el.get_text(" ", strip=True))
            if txt and len(txt) >= 5:
                dom["title"] = txt
                dom["title_source"] = src
                break

    # --- Authors: OJS 3.x (.item.authors) then OJS 2.x (#authorString) ---
    ojs3_author_nodes = soup.select(".obj_article_details .item.authors li, .item.authors ul.authors li")
    if not ojs3_author_nodes:
        ojs3_names = soup.select(".item.authors .name")
        if ojs3_names:
            dom["authors"] = unique([clean_text(n.get_text(" ", strip=True)) for n in ojs3_names])
            dom["authors_source"] = "OJS3_DOM"
    else:
        names = []
        affs = []
        orcids = []
        for li in ojs3_author_nodes:
            name_el = li.select_one(".name")
            if name_el:
                names.append(clean_text(name_el.get_text(" ", strip=True)))
            aff_el = li.select_one(".affiliation")
            if aff_el:
                affs.append(clean_text(aff_el.get_text(" ", strip=True)))
            orcid_el = li.select_one(".orcid a[href], a[href*='orcid.org']")
            if orcid_el:
                orcid_val = normalize_orcid(orcid_el.get("href") or orcid_el.get_text())
                if orcid_val:
                    orcids.append(orcid_val)
        dom["authors"] = unique(names)
        dom["affiliations"] = unique(affs)
        dom["orcids"] = unique(orcids)
        if dom["authors"]:
            dom["authors_source"] = "OJS3_DOM"

    if not dom["authors"]:
        author_str_el = soup.select_one("#authorString")
        if author_str_el:
            raw_authors = clean_text(author_str_el.get_text(" ", strip=True))
            dom["authors"] = _split_html_author_string(raw_authors)
            if dom["authors"]:
                dom["authors_source"] = "OJS2_DOM"

    # --- DOI: OJS 3.x then OJS 2.x ---
    for selector, src in (
        (".item.doi a[href], .item.doi .value", "OJS3_DOM"),
        ("#articleDOI a, #articleDOI", "OJS2_DOM"),
        ('a[id*="doi"]', "OJS2_DOM"),
    ):
        el = soup.select_one(selector)
        if el:
            cand = el.get("href") or el.get_text(" ", strip=True)
            doi = normalize_doi(cand)
            if doi:
                dom["doi"] = doi
                dom["doi_source"] = src
                break

    # --- Publication date: OJS 3.x ---
    pub_el = soup.select_one(".item.published .value")
    if pub_el:
        txt = clean_text(pub_el.get_text(" ", strip=True))
        if _extract_year(txt):
            dom["publication_date"] = txt

    # --- Abstract: OJS 3.x then OJS 2.x ---
    for selector in (".item.abstract", "#articleAbstract div", "#articleAbstract"):
        el = soup.select_one(selector)
        if el:
            txt = clean_text(el.get_text(" ", strip=True))
            txt = re.sub(r"(?i)^abstract\s*:?\s*", "", txt).strip()
            if len(txt) >= 40:
                dom["abstract"] = txt
                break

    return dom


def normalize_doi(value: Any) -> str | None:
    if not value:
        return None

    match = DOI_RE.search(clean_text(value))

    if not match:
        return None

    doi = match.group(1).rstrip(".,;:)]}")

    return doi.lower() if doi else None


def normalize_orcid(value: Any) -> str | None:
    if not value:
        return None

    match = ORCID_RE.search(clean_text(value))

    if not match:
        return None

    orcid = match.group(1).upper()

    # ISO 7064 MOD 11-2 checksum validation.
    digits = orcid.replace("-", "")
    total = 0

    for digit in digits[:15]:
        total = (total + int(digit)) * 2

    remainder = total % 11
    result = (12 - remainder) % 11
    check_digit = "X" if result == 10 else str(result)

    if digits[-1] != check_digit:
        return None

    return orcid


def unique(values: list[str]) -> list[str]:
    result = []
    seen = set()

    for value in values:
        value = clean_text(value)

        if not value:
            continue

        key = value.casefold()

        if key not in seen:
            seen.add(key)
            result.append(value)

    return result


# ---------------------------------------------------------------------
# HTML metadata collection
# ---------------------------------------------------------------------

def _meta_key(tag: Tag) -> str:
    return clean_text(
        tag.get("name")
        or tag.get("property")
        or tag.get("itemprop")
        or ""
    ).casefold()


def _meta_value(tag: Tag) -> str:
    return clean_text(
        tag.get("content")
        or tag.get("value")
        or ""
    )


def collect_meta_tags(soup: BeautifulSoup) -> dict[str, list[str]]:
    """
    Collect all meta tag values without discarding repeated tags.

    Repeated citation_author and citation_keyword tags are common
    in scholarly publishing pages.
    """
    collected: dict[str, list[str]] = {}

    for tag in soup.find_all("meta"):
        key = _meta_key(tag)
        value = _meta_value(tag)

        if not key or not value:
            continue

        collected.setdefault(key, []).append(value)

    return collected


def _get_values(
    metadata: dict[str, list[str]],
    *keys: str,
) -> list[str]:
    values = []

    for key in keys:
        values.extend(metadata.get(key.casefold(), []))

    return unique(values)


# ---------------------------------------------------------------------
# JSON-LD extraction
# ---------------------------------------------------------------------

def _walk_json(value: Any):
    """
    Recursively yield dictionaries from JSON-LD objects,
    including objects nested inside @graph and arrays.
    """
    if isinstance(value, dict):
        yield value

        for nested in value.values():
            yield from _walk_json(nested)

    elif isinstance(value, list):
        for item in value:
            yield from _walk_json(item)


def extract_json_ld(soup: BeautifulSoup) -> list[dict[str, Any]]:
    objects = []

    for script in soup.select(
        'script[type="application/ld+json"]'
    ):
        raw = script.string or script.get_text()

        if not raw:
            continue

        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue

        for item in _walk_json(parsed):
            objects.append(item)

    return objects


def _json_types(item: dict[str, Any]) -> set[str]:
    value = item.get("@type", [])

    if isinstance(value, str):
        return {value.casefold()}

    if isinstance(value, list):
        return {
            clean_text(x).casefold()
            for x in value
            if x
        }

    return set()


def _is_scholarly_json(item: dict[str, Any]) -> bool:
    types = _json_types(item)

    scholarly_types = {
        "scholarlyarticle",
        "article",
        "medicalscholarlyarticle",
        "creativework",
        "report",
    }

    return bool(types.intersection(scholarly_types))


def _json_text(value: Any) -> str | None:
    if isinstance(value, str):
        return clean_text(value) or None

    if isinstance(value, dict):
        for key in ("name", "headline", "text", "@value"):
            result = _json_text(value.get(key))
            if result:
                return result

    return None


def _json_authors(value: Any) -> list[str]:
    if not value:
        return []

    if isinstance(value, (str, dict)):
        value = [value]

    if not isinstance(value, list):
        return []

    authors = []

    for item in value:
        if isinstance(item, str):
            name = clean_text(item)

        elif isinstance(item, dict):
            name = clean_text(
                item.get("name")
                or " ".join(
                    part for part in [
                        clean_text(item.get("givenName")),
                        clean_text(item.get("familyName")),
                    ]
                    if part
                )
            )

        else:
            name = ""

        if name:
            authors.append(name)

    return unique(authors)


def _json_affiliations(value: Any) -> list[str]:
    if not value:
        return []

    if isinstance(value, (str, dict)):
        value = [value]

    if not isinstance(value, list):
        return []

    affiliations = []

    for item in value:
        if isinstance(item, str):
            name = clean_text(item)

        elif isinstance(item, dict):
            name = clean_text(item.get("name"))

        else:
            name = ""

        if name:
            affiliations.append(name)

    return unique(affiliations)


# ---------------------------------------------------------------------
# Field evidence
# ---------------------------------------------------------------------

def _field(
    value: Any,
    source: str,
    confidence: float,
    evidence: Any = None,
    evidence_detail: str | None = None,
) -> dict[str, Any] | None:
    if value is None or value == "" or value == []:
        return None

    record: dict[str, Any] = {
        "value": value,
        "source": source,
        "confidence": round(confidence, 3),
        "evidence": evidence if evidence is not None else value,
    }
    if evidence_detail:
        record["evidence_detail"] = evidence_detail
    return record


def _first_field(
    candidates: list[tuple[Any, ...]],
) -> dict[str, Any] | None:
    for item in candidates:
        if len(item) == 5:
            value, source, confidence, evidence, detail = item
        else:
            value, source, confidence, evidence = item
            detail = None
        if value is None or value == "" or value == []:
            continue

        return _field(value, source, confidence, evidence, evidence_detail=detail)

    return None


def _extract_year(value: Any) -> int | None:
    if not value:
        return None

    match = re.search(r"\b(18|19|20|21)\d{2}\b", str(value))

    if not match:
        return None

    try:
        return int(match.group(0))
    except ValueError:
        return None


# ---------------------------------------------------------------------
# Author and affiliation extraction
# ---------------------------------------------------------------------

def _extract_author_objects(
    json_objects: list[dict[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    authors = []
    affiliations = []
    orcids = []

    for item in json_objects:
        if not _is_scholarly_json(item):
            continue

        authors.extend(_json_authors(item.get("author")))

        for author in item.get("author", []) if isinstance(
            item.get("author"), list
        ) else [item.get("author")]:
            if not isinstance(author, dict):
                continue

            affiliations.extend(
                _json_affiliations(author.get("affiliation"))
            )

            identifier = author.get("identifier")

            if isinstance(identifier, dict):
                identifier = identifier.get("value")

            if identifier:
                orcid = normalize_orcid(identifier)
                if orcid:
                    orcids.append(orcid)

            same_as = author.get("sameAs")

            if isinstance(same_as, str):
                orcid = normalize_orcid(same_as)
                if orcid:
                    orcids.append(orcid)

    return (
        unique(authors),
        unique(affiliations),
        unique(orcids),
    )


# ---------------------------------------------------------------------
# Main HTML metadata extractor
# ---------------------------------------------------------------------

def extract_html_metadata(
    html: str | BeautifulSoup,
    page_url: str,
) -> dict[str, Any]:
    """
    Extract scholarly article metadata from an HTML page.

    Supported metadata sources:
      - Highwire Press citation_* tags
      - Dublin Core metadata
      - Open Graph metadata
      - Schema.org JSON-LD
      - Generic article metadata

    The function does not use PDF or Crossref data.

    Every extracted field includes:
      - value
      - source
      - confidence
      - evidence

    Missing values remain None or empty lists.
    """

    soup = (
        html
        if isinstance(html, BeautifulSoup)
        else BeautifulSoup(html or "", "lxml")
    )

    metadata = collect_meta_tags(soup)
    json_objects = extract_json_ld(soup)
    dom_meta = _extract_dom_metadata(soup)

    fields: dict[str, Any] = {}

    # -------------------------------------------------------------
    # Title
    # -------------------------------------------------------------

    title_candidates = []

    citation_titles = _get_values(
        metadata,
        "citation_title",
        "bepress_citation_title",
    )

    dc_titles = _get_values(
        metadata,
        "dc.title",
        "dcterms.title",
        "eprints.title",
        "prism.title",
    )

    og_titles = _get_values(
        metadata,
        "og:title",
    )

    for item in json_objects:
        if not _is_scholarly_json(item):
            continue

        value = (
            _json_text(item.get("headline"))
            or _json_text(item.get("name"))
        )

        if value:
            title_candidates.append(
                (value, "JSON_LD", 0.92, item.get("headline") or item.get("name"))
            )

    title_candidates.extend([
        (
            citation_titles[0],
            "HTML_CITATION",
            0.99,
            citation_titles[0],
            "meta[name=citation_title|bepress_citation_title]",
        ) if citation_titles else (None, "", 0, None, None),

        (
            dc_titles[0],
            "HTML_DUBLIN_CORE",
            0.95,
            dc_titles[0],
            "meta[name=dc.title|dcterms.title|eprints.title|prism.title]",
        ) if dc_titles else (None, "", 0, None, None),

        (
            dom_meta["title"],
            dom_meta["title_source"] or "OJS_DOM",
            0.91,
            dom_meta["title"],
            "dom:h1.page_title|#articleTitle",
        ) if dom_meta.get("title") else (None, "", 0, None, None),

        (
            og_titles[0],
            "HTML_OPEN_GRAPH",
            0.88,
            og_titles[0],
            "meta[property=og:title]",
        ) if og_titles else (None, "", 0, None, None),
    ])

    # Generic title is deliberately last. It may carry a leading journal
    # prefix / WordPress breadcrumb (e.g., "Journal Name | » Article Title").
    if soup.title:
        raw_html_title = clean_text(soup.title.get_text(" ", strip=True))
        if raw_html_title and "»" in raw_html_title:
            after_crumb = re.split(r"(?:\s*[|–—-]\s*)?»\s*", raw_html_title, maxsplit=1)[-1].strip()
            if len(after_crumb) >= 8:
                raw_html_title = after_crumb
        title_candidates.append((
            raw_html_title,
            "HTML_TITLE_TAG",
            0.60,
            str(soup.title),
        ))

    fields["title"] = _first_field(title_candidates)

    # -------------------------------------------------------------
    # DOI
    # -------------------------------------------------------------

    doi_candidates = []

    for value in _get_values(
        metadata,
        "citation_doi",
        "bepress_citation_doi",
        "dc.identifier",
        "dcterms.identifier",
        "eprints.id_number",
        "prism.doi",
    ):
        doi = normalize_doi(value)

        if doi:
            doi_candidates.append((
                doi,
                "HTML_META",
                0.99,
                value,
            ))

    if dom_meta.get("doi"):
        doi_candidates.append((
            dom_meta["doi"],
            dom_meta["doi_source"] or "OJS_DOM",
            0.93,
            dom_meta["doi"],
        ))

    for item in json_objects:
        if not _is_scholarly_json(item):
            continue

        for key in ("identifier", "sameAs"):
            raw = item.get(key)

            values = raw if isinstance(raw, list) else [raw]

            for value in values:
                if isinstance(value, dict):
                    value = value.get("value") or value.get("@id")

                doi = normalize_doi(value)

                if doi:
                    doi_candidates.append((
                        doi,
                        "JSON_LD",
                        0.95,
                        raw,
                    ))

    fields["doi"] = _first_field(doi_candidates)

    # -------------------------------------------------------------
    # Authors
    # -------------------------------------------------------------

    citation_authors = _normalize_html_author_list(_get_values(
        metadata,
        "citation_author",
        "bepress_citation_author",
    ))

    dc_authors = _normalize_html_author_list(_get_values(
        metadata,
        "dc.creator",
        "dcterms.creator",
        "eprints.creators_name",
    ))

    json_authors, json_affiliations, json_orcids = (
        _extract_author_objects(json_objects)
    )

    author_candidates = []

    if citation_authors:
        author_candidates.append((
            citation_authors,
            "HTML_CITATION",
            0.99,
            citation_authors,
            "meta[name=citation_author|bepress_citation_author]",
        ))

    if dc_authors:
        author_candidates.append((
            dc_authors,
            "HTML_DUBLIN_CORE",
            0.93,
            dc_authors,
            "meta[name=dc.creator|dcterms.creator|eprints.creators_name]",
        ))

    if json_authors:
        author_candidates.append((
            json_authors,
            "JSON_LD",
            0.92,
            json_authors,
            "script[type=application/ld+json]",
        ))

    if dom_meta.get("authors"):
        author_candidates.append((
            dom_meta["authors"],
            dom_meta["authors_source"] or "OJS_DOM",
            0.90,
            dom_meta["authors"],
            "dom:.item.authors|#authorString",
        ))

    fields["authors"] = _first_field(author_candidates)

    # -------------------------------------------------------------
    # Abstract
    # -------------------------------------------------------------

    abstract_candidates = []

    for value in _get_values(
        metadata,
        "citation_abstract",
        "dc.description",
        "dcterms.abstract",
        "og:description",
        "description",
    ):
        if len(value) >= 40:
            source = (
                "HTML_CITATION"
                if "citation_abstract" in metadata
                and value in metadata["citation_abstract"]
                else "HTML_META"
            )

            abstract_candidates.append((
                value,
                source,
                0.92,
                value,
            ))

    for item in json_objects:
        if not _is_scholarly_json(item):
            continue

        value = _json_text(item.get("description"))

        if value and len(value) >= 40:
            abstract_candidates.append((
                value,
                "JSON_LD",
                0.90,
                value,
            ))

    if dom_meta.get("abstract"):
        abstract_candidates.append((
            dom_meta["abstract"],
            "OJS_DOM",
            0.88,
            dom_meta["abstract"],
        ))

    fields["abstract"] = _first_field(abstract_candidates)

    # -------------------------------------------------------------
    # Publication date
    # -------------------------------------------------------------

    date_candidates = []

    for key in (
        "citation_publication_date",
        "citation_date",
        "dc.date",
        "dcterms.issued",
        "article:published_time",
        "prism.publicationdate",
    ):
        for value in metadata.get(key, []):
            year = _extract_year(value)

            if year:
                date_candidates.append((
                    value,
                    "HTML_META",
                    0.95,
                    value,
                ))

    for item in json_objects:
        if not _is_scholarly_json(item):
            continue

        value = (
            item.get("datePublished")
            or item.get("dateCreated")
            or item.get("dateModified")
        )

        if value and _extract_year(value):
            date_candidates.append((
                clean_text(value),
                "JSON_LD",
                0.92,
                value,
            ))

    if dom_meta.get("publication_date"):
        date_candidates.append((
            dom_meta["publication_date"],
            "OJS_DOM",
            0.88,
            dom_meta["publication_date"],
        ))

    fields["publication_date"] = _first_field(date_candidates)

    publication_date = (
        fields["publication_date"]["value"]
        if fields["publication_date"]
        else None
    )

    fields["publication_year"] = _field(
        _extract_year(publication_date),
        fields["publication_date"]["source"]
        if fields["publication_date"] else "",
        fields["publication_date"]["confidence"]
        if fields["publication_date"] else 0,
        publication_date,
    )

    # -------------------------------------------------------------
    # Keywords
    # -------------------------------------------------------------

    keywords = []

    for value in _get_values(
        metadata,
        "citation_keywords",
        "citation_keyword",
        "dc.subject",
        "dcterms.subject",
        "keywords",
    ):
        # Citation keywords are sometimes comma-separated.
        keywords.extend(
            clean_text(part)
            for part in re.split(r"[;,]", value)
            if clean_text(part)
        )

    for item in json_objects:
        if not _is_scholarly_json(item):
            continue

        value = item.get("keywords")

        if isinstance(value, str):
            keywords.extend(
                clean_text(part)
                for part in re.split(r"[;,]", value)
                if clean_text(part)
            )

        elif isinstance(value, list):
            keywords.extend(
                clean_text(part)
                for part in value
                if clean_text(part)
            )

    keywords = unique(keywords)

    fields["keywords"] = _field(
        keywords,
        "HTML_META",
        0.90,
        keywords,
    )

    # -------------------------------------------------------------
    # Journal and publication details
    # -------------------------------------------------------------

    journal_candidates = _get_values(
        metadata,
        "citation_journal_title",
        "prism.publicationname",
        "dc.source",
    )

    fields["journal"] = _first_field([
        (
            journal_candidates[0],
            "HTML_META",
            0.96,
            journal_candidates[0],
        ) if journal_candidates else (None, "", 0, None)
    ])

    simple_fields = {
        "publisher": (
            ("citation_publisher", "dc.publisher", "dcterms.publisher"),
            0.93,
        ),
        "volume": (
            ("citation_volume", "prism.volume"),
            0.96,
        ),
        "issue": (
            ("citation_issue", "prism.number"),
            0.96,
        ),
        "first_page": (
            ("citation_firstpage", "prism.startingpage"),
            0.95,
        ),
        "last_page": (
            ("citation_lastpage", "prism.endingpage"),
            0.95,
        ),
        "issn": (
            ("citation_issn", "prism.issn"),
            0.96,
        ),
    }

    for field_name, (keys, confidence) in simple_fields.items():
        values = _get_values(metadata, *keys)

        fields[field_name] = _first_field([
            (
                values[0],
                "HTML_META",
                confidence,
                values[0],
            ) if values else (None, "", 0, None)
        ])

    # -------------------------------------------------------------
    # Affiliations
    # -------------------------------------------------------------

    affiliations = list(json_affiliations) + list(dom_meta.get("affiliations") or [])

    affiliations.extend(_get_values(
        metadata,
        "citation_author_institution",
        "bepress_citation_author_institution",
        "dc.contributor.affiliation",
    ))

    affiliations = unique(affiliations)

    fields["affiliations"] = _field(
        affiliations,
        "HTML_META_OR_JSON_LD",
        0.90,
        affiliations,
    )

    # -------------------------------------------------------------
    # ORCID
    # -------------------------------------------------------------

    orcids = list(json_orcids) + list(dom_meta.get("orcids") or [])

    for value in _get_values(
        metadata,
        "citation_author_orcid",
        "dc.identifier.orcid",
    ):
        orcid = normalize_orcid(value)

        if orcid:
            orcids.append(orcid)

    # Search links and explicit ORCID references.
    for anchor in soup.select('a[href*="orcid.org"]'):
        href = urljoin(page_url, anchor.get("href", ""))
        orcid = normalize_orcid(href)

        if orcid:
            orcids.append(orcid)

    orcids = unique(orcids)

    fields["orcid_ids"] = _field(
        orcids,
        "HTML_META_OR_JSON_LD",
        0.96,
        orcids,
    )

    # -------------------------------------------------------------
    # Emails
    # -------------------------------------------------------------

    emails = []

    for value in _get_values(
        metadata,
        "citation_author_email",
        "dc.creator.email",
    ):
        emails.extend(EMAIL_RE.findall(value))

    # mailto links are useful, but may include editorial contacts.
    for anchor in soup.select('a[href^="mailto:"]'):
        href = anchor.get("href", "")
        emails.extend(EMAIL_RE.findall(href))

    # Only collect visible text emails as a lower-confidence fallback,
    # filtering editorial/publisher/suspicious addresses.
    page_text = soup.get_text(" ", strip=True)
    journal_domain = urlparse(page_url).netloc

    if not emails:
        fallback_emails = [
            em for em in EMAIL_RE.findall(page_text)
            if not is_editorial_email(em, journal_domain=journal_domain)
            and not is_suspicious_email(em)
        ]
        emails.extend(fallback_emails)

    emails = unique(emails)

    fields["emails"] = _field(
        emails,
        "HTML_META_OR_MAILTO",
        0.88,
        emails,
        evidence_detail="meta[citation_author_email|dc.creator.email]|a[href^=mailto:]|filtered_text",
    )

    # -------------------------------------------------------------
    # Article URL
    # -------------------------------------------------------------

    canonical = soup.find(
        "link",
        rel=lambda value: value and "canonical" in value,
    )

    canonical_url = None

    if canonical and canonical.get("href"):
        canonical_url = urljoin(
            page_url,
            canonical.get("href"),
        )

    fields["article_url"] = _field(
        canonical_url or page_url,
        "HTML_CANONICAL" if canonical_url else "PAGE_URL",
        0.99 if canonical_url else 0.80,
        canonical_url or page_url,
    )

    # -------------------------------------------------------------
    # Document classification
    # -------------------------------------------------------------

    document_type = None

    for item in json_objects:
        if _is_scholarly_json(item):
            types = _json_types(item)

            if "scholarlyarticle" in types:
                document_type = "journal_article"
                break

            if "article" in types:
                document_type = "article"
                break

    fields["document_type"] = _field(
        document_type,
        "JSON_LD",
        0.90,
        document_type,
    )

    # -------------------------------------------------------------
    # Output
    # -------------------------------------------------------------

    extracted_values = {
        key: item["value"] if item else None
        for key, item in fields.items()
    }

    return {
        "article_url": extracted_values["article_url"],
        "title": extracted_values["title"],
        "doi": extracted_values["doi"],
        "authors": extracted_values["authors"] or [],
        "abstract": extracted_values["abstract"],
        "publication_date": extracted_values["publication_date"],
        "publication_year": extracted_values["publication_year"],
        "keywords": extracted_values["keywords"] or [],
        "journal": extracted_values["journal"],
        "publisher": extracted_values["publisher"],
        "volume": extracted_values["volume"],
        "issue": extracted_values["issue"],
        "first_page": extracted_values["first_page"],
        "last_page": extracted_values["last_page"],
        "issn": extracted_values["issn"],
        "affiliations": extracted_values["affiliations"] or [],
        "orcid_ids": extracted_values["orcid_ids"] or [],
        "emails": extracted_values["emails"] or [],
        "document_type": extracted_values["document_type"],
        "fields": fields,
        "extraction_source": "HTML",
        "warnings": [],
    }
