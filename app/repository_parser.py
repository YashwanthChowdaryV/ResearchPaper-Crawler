"""Unified metadata parsers converting official repository API & JATS XML payloads
into normalized ``RepositoryArticle`` dictionaries with provenance & confidence.

Reuses ``app.publisher_metadata.parse_jats_xml`` and ``app.author_email_extractor``.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.author_email_extractor import build_author_email_records, is_editorial_email
from app.publisher_metadata import extract_publisher_html_metadata, parse_jats_xml
from app.repository_metadata import (
    clean_text,
    extract_version_info,
    make_empty_repository_record,
    normalize_doi,
    set_field,
    validate_repository_record,
)
from app.repository_pdf_handler import is_supplementary_file_url


def _split_author_string(raw: str) -> list[str]:
    txt = clean_text(raw) or ""
    if not txt:
        return []
    if ";" in txt:
        return [p.strip() for p in txt.split(";") if p.strip()]
    return [p.strip() for p in txt.split(",") if p.strip()]


def _format_authors_list(names: list[str], source: str, affiliations_per_author: dict[int, list[str]] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    aff_map = affiliations_per_author or {}
    for idx, raw_name in enumerate(names, 1):
        nm = clean_text(raw_name)
        if not nm:
            continue
        entry: dict[str, Any] = {
            "name": nm,
            "author_order": len(out) + 1,
            "source": source,
            "email": None,
            "email_match_source": None,
            "email_match_confidence": None,
            "affiliations": list(aff_map.get(idx - 1) or []),
        }
        out.append(entry)
    return out


def parse_jats_article_set(xml_text: str) -> list[str]:
    """Split a multi-article NCBI E-utilities ``<pmc-articleset>`` XML into individual ``<article>`` strings."""
    if not xml_text or "<article" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return [xml_text]
    tag = root.tag.rsplit("}", 1)[-1].lower()
    if tag == "article":
        return [xml_text]
    articles: list[str] = []
    for el in root.findall(".//{*}article"):
        articles.append(ET.tostring(el, encoding="unicode"))
    if not articles:
        for el in root.findall(".//article"):
            articles.append(ET.tostring(el, encoding="unicode"))
    return articles or [xml_text]


def parse_jats_to_repository_record(
    xml_text: str,
    repository_id: str,
    repository_name: str,
    source_strategy: str = "JATS_XML",
    article_url: str | None = None,
    pdf_url: str | None = None,
    external_ids: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reuse ``app.publisher_metadata.parse_jats_xml`` to populate a normalized record."""
    rec = make_empty_repository_record(repository_id, repository_name, source_strategy)
    jm = parse_jats_xml(xml_text, page_url=article_url or "")

    set_field(rec, "title", clean_text(jm.get("title")), "JATS_XML", 0.99)
    set_field(rec, "doi", normalize_doi(jm.get("doi")), "JATS_XML", 0.99)
    set_field(rec, "abstract", clean_text(jm.get("abstract")), "JATS_XML", 0.98)
    set_field(rec, "publication_date", jm.get("publication_date"), "JATS_XML", 0.98)
    set_field(rec, "keywords", list(jm.get("keywords") or []), "JATS_XML", 0.95)
    set_field(rec, "affiliations", list(jm.get("affiliations") or []), "JATS_XML", 0.97)
    set_field(rec, "corresponding_author", jm.get("corresponding_author"), "JATS_XML", 0.97)
    set_field(rec, "corresponding_email", jm.get("corresponding_email"), "JATS_XML", 0.97)
    set_field(rec, "article_url", article_url, "REPOSITORY_API", 0.95)
    set_field(rec, "pdf_url", pdf_url, "REPOSITORY_API", 0.95)
    set_field(rec, "is_open_access", True, "JATS_XML", 0.95)

    # Preserve authors with matched emails & affiliations from JATS XML.
    author_recs = list(jm.get("author_records") or [])
    if author_recs:
        for idx, a in enumerate(author_recs, 1):
            a.setdefault("author_order", idx)
            a.setdefault("source", "JATS_XML")
        set_field(rec, "authors", author_recs, "JATS_XML", 0.99)

    emails = [e for e in (jm.get("emails") or []) if not is_editorial_email(e)]
    editorial = list(jm.get("editorial_emails") or [])
    for e in (jm.get("emails") or []):
        if is_editorial_email(e) and e not in editorial:
            editorial.append(e)
    assigned = {a.get("email") for a in author_recs if a.get("email")}
    rec["emails"] = emails
    rec["editorial_emails"] = editorial
    rec["unassigned_emails"] = [e for e in emails if e not in assigned]

    ext = dict(external_ids or {})
    rec["external_ids"] = ext
    if ext.get("pmcid"):
        pmcid = str(ext["pmcid"]).upper()
        if not pmcid.startswith("PMC"):
            pmcid = f"PMC{pmcid}"
        ext["pmcid"] = pmcid
        if not rec.get("article_url"):
            set_field(rec, "article_url", f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/", "DERIVED_FROM_PMCID", 0.95)
        if not rec.get("pdf_url"):
            set_field(rec, "pdf_url", f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/", "DERIVED_FROM_PMCID", 0.80)
        rec["xml_url"] = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
    rec["extraction_status"] = "FULL_JATS_XML" if rec.get("title") and rec.get("authors") else "PARTIAL_JATS_XML"
    validate_repository_record(rec)
    return rec


def parse_europe_pmc_item(
    item: dict[str, Any],
    repository_id: str = "europepmc",
    repository_name: str = "Europe PMC",
    source_strategy: str = "EUROPE_PMC_REST",
) -> dict[str, Any]:
    """Normalize a Europe PMC REST ``resultType=core`` JSON object."""
    rec = make_empty_repository_record(repository_id, repository_name, source_strategy)
    set_field(rec, "title", clean_text(item.get("title")), "EUROPE_PMC_REST", 0.95)
    set_field(rec, "doi", normalize_doi(item.get("doi")), "EUROPE_PMC_REST", 0.98)
    set_field(rec, "abstract", clean_text(item.get("abstractText")), "EUROPE_PMC_REST", 0.95)
    set_field(rec, "publication_date", item.get("firstPublicationDate") or item.get("pubYear"), "EUROPE_PMC_REST", 0.94)
    set_field(rec, "publication_type", ", ".join((item.get("pubTypeList") or {}).get("pubType") or []) or item.get("source"), "EUROPE_PMC_REST", 0.90)
    set_field(rec, "is_open_access", (str(item.get("isOpenAccess") or "").upper() == "Y"), "EUROPE_PMC_REST", 0.95)

    # Authors & affiliations from authorList when present (core resultType).
    author_list = ((item.get("authorList") or {}).get("author") or [])
    authors: list[dict[str, Any]] = []
    affiliations: list[str] = []
    for idx, a in enumerate(author_list, 1):
        nm = clean_text(a.get("fullName") or f"{a.get('firstName', '')} {a.get('lastName', '')}")
        if not nm:
            continue
        aff_objs = ((a.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or [])
        a_affs = [clean_text(x.get("affiliation")) for x in aff_objs if clean_text(x.get("affiliation"))]
        for af in a_affs:
            if af not in affiliations:
                affiliations.append(af)
        authors.append({
            "name": nm,
            "author_order": len(authors) + 1,
            "source": "EUROPE_PMC_REST",
            "email": None,
            "email_match_source": None,
            "email_match_confidence": None,
            "affiliations": a_affs,
        })
    if not authors and item.get("authorString"):
        authors = _format_authors_list(_split_author_string(item["authorString"]), "EUROPE_PMC_REST")
    set_field(rec, "authors", authors, "EUROPE_PMC_REST", 0.94)
    set_field(rec, "affiliations", affiliations, "EUROPE_PMC_REST", 0.92)

    kw_list = ((item.get("keywordList") or {}).get("keyword") or [])
    set_field(rec, "keywords", [clean_text(k) for k in kw_list if clean_text(k)], "EUROPE_PMC_REST", 0.92)

    ext: dict[str, Any] = {}
    if item.get("pmid"):
        ext["pmid"] = str(item["pmid"])
    if item.get("pmcid"):
        ext["pmcid"] = str(item["pmcid"]).upper()
    if item.get("id"):
        ext["repository_record_id"] = str(item["id"])
    rec["external_ids"] = ext

    # Official PDF & landing-page URLs.
    pdf_url = None
    landing_url = None
    ft_urls = ((item.get("fullTextUrlList") or {}).get("fullTextUrl") or [])
    for ft in ft_urls:
        style = str(ft.get("documentStyle") or "").lower()
        avail = str(ft.get("availabilityCode") or "").upper()
        u = ft.get("url")
        if not u:
            continue
        if style == "pdf" and (avail in {"OA", "F"} or not pdf_url):
            pdf_url = u
        elif style in {"html", "doi"} and not landing_url:
            landing_url = u
    if not landing_url:
        if ext.get("pmcid"):
            landing_url = f"https://europepmc.org/article/PMC/{ext['pmcid']}"
        elif item.get("source") == "PPR" and item.get("id"):
            landing_url = f"https://europepmc.org/article/PPR/{item['id']}"
        elif rec.get("doi"):
            landing_url = f"https://doi.org/{rec['doi']}"
    set_field(rec, "article_url", landing_url, "EUROPE_PMC_REST", 0.95)
    set_field(rec, "pdf_url", pdf_url, "EUROPE_PMC_REST", 0.90)
    if ext.get("pmcid"):
        rec["xml_url"] = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{ext['pmcid']}/fullTextXML"
    rec["extraction_status"] = "API_METADATA"
    validate_repository_record(rec)
    return rec


def parse_biorxiv_item(
    item: dict[str, Any],
    server: str = "medrxiv",
) -> dict[str, Any]:
    """Normalize a bioRxiv/medRxiv Content API record."""
    srv = "medrxiv" if "medrxiv" in server.lower() else "biorxiv"
    disp = "medRxiv" if srv == "medrxiv" else "bioRxiv"
    rec = make_empty_repository_record(srv, disp, "BIORXIV_CONTENT_API")
    doi = normalize_doi(item.get("doi"))
    version = str(item.get("version") or "1")
    set_field(rec, "title", clean_text(item.get("title")), "BIORXIV_CONTENT_API", 0.98)
    set_field(rec, "doi", doi, "BIORXIV_CONTENT_API", 0.99)
    set_field(rec, "abstract", clean_text(item.get("abstract")), "BIORXIV_CONTENT_API", 0.98)
    set_field(rec, "publication_date", item.get("date"), "BIORXIV_CONTENT_API", 0.98)
    set_field(rec, "publication_type", "preprint", "BIORXIV_CONTENT_API", 0.99)
    set_field(rec, "is_open_access", True, "BIORXIV_CONTENT_API", 0.99)
    if item.get("category"):
        set_field(rec, "keywords", [clean_text(item["category"])], "BIORXIV_CONTENT_API", 0.85)
    if item.get("author_corresponding"):
        set_field(rec, "corresponding_author", clean_text(item["author_corresponding"]), "BIORXIV_CONTENT_API", 0.96)
    if item.get("author_corresponding_institution"):
        set_field(rec, "affiliations", [clean_text(item["author_corresponding_institution"])], "BIORXIV_CONTENT_API", 0.94)
    authors = _format_authors_list(_split_author_string(item.get("authors") or ""), "BIORXIV_CONTENT_API")
    set_field(rec, "authors", authors, "BIORXIV_CONTENT_API", 0.96)
    if doi:
        set_field(rec, "article_url", f"https://www.{srv}.org/content/{doi}v{version}", "BIORXIV_CONTENT_API", 0.98)
        set_field(rec, "pdf_url", f"https://www.{srv}.org/content/{doi}v{version}.full.pdf", "BIORXIV_CONTENT_API", 0.95)
        rec["external_ids"] = {"repository_record_id": f"{doi}v{version}"}
    if item.get("jatsxml"):
        rec["xml_url"] = item["jatsxml"]
    rec["extraction_status"] = "API_METADATA"
    validate_repository_record(rec)
    return rec


def parse_crossref_item(
    item: dict[str, Any],
    repository_id: str,
    repository_name: str,
    source_strategy: str = "CROSSREF_API",
) -> dict[str, Any]:
    """Normalize a Crossref REST API ``works`` item."""
    rec = make_empty_repository_record(repository_id, repository_name, source_strategy)
    titles = item.get("title") or []
    set_field(rec, "title", clean_text(titles[0] if titles else None), "CROSSREF_API", 0.92)
    doi = normalize_doi(item.get("DOI"))
    set_field(rec, "doi", doi, "CROSSREF_API", 0.99)
    set_field(rec, "abstract", clean_text(item.get("abstract")), "CROSSREF_API", 0.88)
    set_field(rec, "publication_type", item.get("type"), "CROSSREF_API", 0.92)
    set_field(rec, "article_url", item.get("URL") or (f"https://doi.org/{doi}" if doi else None), "CROSSREF_API", 0.95)

    for dk in ("published-online", "published-print", "posted", "issued", "created"):
        dp = [x for x in (((item.get(dk) or {}).get("date-parts") or [[]])[0]) if x is not None]
        if dp:
            date_str = "-".join(f"{int(x):02d}" if i > 0 else f"{int(x):04d}" for i, x in enumerate(dp[:3]))
            set_field(rec, "publication_date", date_str, "CROSSREF_API", 0.92)
            break

    # Submission / revision dates, license, version & canonical article identity.
    for sub_k in ("accepted", "submitted", "created"):
        dp = [x for x in (((item.get(sub_k) or {}).get("date-parts") or [[]])[0]) if x is not None]
        if dp:
            d_str = "-".join(f"{int(x):02d}" if i > 0 else f"{int(x):04d}" for i, x in enumerate(dp[:3]))
            if sub_k == "created" and not rec.get("submission_date"):
                set_field(rec, "submission_date", d_str, "CROSSREF_API", 0.85)
            elif d_str not in rec["revision_dates"]:
                rec["revision_dates"].append(d_str)
    licenses = item.get("license") or []
    if isinstance(licenses, list) and licenses and isinstance(licenses[0], dict) and licenses[0].get("URL"):
        set_field(rec, "license", licenses[0]["URL"], "CROSSREF_API", 0.90)

    primary_url = ((item.get("resource") or {}).get("primary") or {}).get("URL")
    if primary_url:
        set_field(rec, "article_url", primary_url, "CROSSREF_API", 0.96, overwrite=True)

    canon_id, vtag = extract_version_info(doi=doi, article_url=rec.get("article_url"))
    rec["canonical_article_id"] = canon_id
    rec["version"] = vtag

    # Link published peer-reviewed version DOI when Crossref declares relation.is-preprint-of.
    ext: dict[str, Any] = {"repository_record_id": doi} if doi else {}
    rel_preprint_of = ((item.get("relation") or {}).get("is-preprint-of") or [])
    if rel_preprint_of and isinstance(rel_preprint_of[0], dict) and rel_preprint_of[0].get("id"):
        ext["published_version_doi"] = normalize_doi(rel_preprint_of[0]["id"]) or rel_preprint_of[0]["id"]
    if item.get("group-title"):
        rec["subject_categories"] = [clean_text(item["group-title"])] if clean_text(item["group-title"]) else []

    raw_authors = item.get("author") or []
    authors: list[dict[str, Any]] = []
    affiliations: list[str] = []
    for a in raw_authors:
        nm = clean_text(f"{a.get('given', '')} {a.get('family', '')}") or clean_text(a.get("name"))
        if not nm:
            continue
        a_affs = [clean_text(x.get("name")) for x in (a.get("affiliation") or []) if clean_text(x.get("name"))]
        for af in a_affs:
            if af not in affiliations:
                affiliations.append(af)
        authors.append({
            "name": nm,
            "author_order": len(authors) + 1,
            "source": "CROSSREF_API",
            "email": None,
            "email_match_source": None,
            "email_match_confidence": None,
            "affiliations": a_affs,
        })
    set_field(rec, "authors", authors, "CROSSREF_API", 0.92)
    set_field(rec, "affiliations", affiliations, "CROSSREF_API", 0.88)
    set_field(rec, "keywords", [clean_text(s) for s in (item.get("subject") or []) if clean_text(s)], "CROSSREF_API", 0.82)

    for lnk in (item.get("link") or []):
        ct = str(lnk.get("content-type") or "").lower()
        u = str(lnk.get("URL") or "").strip()
        if u and ("pdf" in ct or u.lower().split("?", 1)[0].endswith(".pdf")):
            if not is_supplementary_file_url(u):
                set_field(rec, "pdf_url", u, "CROSSREF_API", 0.88)
                break

    rec["external_ids"] = ext
    rec["extraction_status"] = "API_METADATA"
    validate_repository_record(rec)
    return rec


def parse_zenodo_hit(hit: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Zenodo REST API record hit."""
    rec = make_empty_repository_record("zenodo", "Zenodo", "ZENODO_REST_API")
    meta = hit.get("metadata") or {}
    set_field(rec, "title", clean_text(meta.get("title")), "ZENODO_REST_API", 0.96)
    set_field(rec, "doi", normalize_doi(meta.get("doi") or hit.get("doi")), "ZENODO_REST_API", 0.99)
    set_field(rec, "abstract", clean_text(meta.get("description")), "ZENODO_REST_API", 0.94)
    set_field(rec, "publication_date", meta.get("publication_date"), "ZENODO_REST_API", 0.96)
    set_field(rec, "publication_type", (meta.get("resource_type") or {}).get("type"), "ZENODO_REST_API", 0.95)
    set_field(rec, "is_open_access", (meta.get("access_right") == "open"), "ZENODO_REST_API", 0.98)
    set_field(rec, "keywords", [clean_text(k) for k in (meta.get("keywords") or []) if clean_text(k)], "ZENODO_REST_API", 0.92)
    set_field(rec, "article_url", (hit.get("links") or {}).get("self_html") or (hit.get("links") or {}).get("html"), "ZENODO_REST_API", 0.98)

    authors: list[dict[str, Any]] = []
    affiliations: list[str] = []
    for c in (meta.get("creators") or []):
        nm = clean_text(c.get("name"))
        if not nm:
            continue
        # Convert "Surname, Given" -> "Given Surname" gently while preserving order.
        if nm.count(",") == 1:
            last, first = [p.strip() for p in nm.split(",", 1)]
            if first and last:
                nm = f"{first} {last}"
        af = clean_text(c.get("affiliation"))
        a_affs = [af] if af else []
        if af and af not in affiliations:
            affiliations.append(af)
        authors.append({
            "name": nm,
            "author_order": len(authors) + 1,
            "source": "ZENODO_REST_API",
            "email": None,
            "email_match_source": None,
            "email_match_confidence": None,
            "affiliations": a_affs,
        })
    set_field(rec, "authors", authors, "ZENODO_REST_API", 0.96)
    set_field(rec, "affiliations", affiliations, "ZENODO_REST_API", 0.94)

    for f in (hit.get("files") or []):
        key = str(f.get("key") or f.get("name") or "").lower()
        ft = str(f.get("type") or "").lower()
        dl = (f.get("links") or {}).get("self")
        if dl and (key.endswith(".pdf") or ft == "pdf"):
            set_field(rec, "pdf_url", dl, "ZENODO_REST_API", 0.96)
            break

    if hit.get("id") is not None:
        rec["external_ids"] = {"repository_record_id": str(hit["id"])}
    rec["extraction_status"] = "API_METADATA"
    validate_repository_record(rec)
    return rec


def parse_figshare_article(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Figshare REST API v2 article (search summary or full detail)."""
    rec = make_empty_repository_record("figshare", "Figshare", "FIGSHARE_REST_API")
    set_field(rec, "title", clean_text(item.get("title")), "FIGSHARE_REST_API", 0.95)
    set_field(rec, "doi", normalize_doi(item.get("doi")), "FIGSHARE_REST_API", 0.99)
    set_field(rec, "abstract", clean_text(item.get("description")), "FIGSHARE_REST_API", 0.92)
    set_field(rec, "publication_date", str(item.get("published_date") or "")[:10] or None, "FIGSHARE_REST_API", 0.94)
    set_field(rec, "publication_type", item.get("defined_type_name") or item.get("defined_type"), "FIGSHARE_REST_API", 0.90)
    set_field(rec, "is_open_access", True, "FIGSHARE_REST_API", 0.90)
    set_field(rec, "article_url", item.get("url_public_html") or item.get("url"), "FIGSHARE_REST_API", 0.96)
    set_field(rec, "keywords", [clean_text(t) for t in (item.get("tags") or []) if clean_text(t)], "FIGSHARE_REST_API", 0.90)

    authors: list[dict[str, Any]] = []
    for a in (item.get("authors") or []):
        nm = clean_text(a.get("full_name") or a.get("name"))
        if nm:
            authors.append({
                "name": nm,
                "author_order": len(authors) + 1,
                "source": "FIGSHARE_REST_API",
                "email": None,
                "email_match_source": None,
                "email_match_confidence": None,
                "affiliations": [],
            })
    set_field(rec, "authors", authors, "FIGSHARE_REST_API", 0.94)

    for f in (item.get("files") or []):
        name = str(f.get("name") or "").lower()
        dl = f.get("download_url")
        if dl and (name.endswith(".pdf") or str(f.get("mimetype") or "").lower() == "application/pdf"):
            set_field(rec, "pdf_url", dl, "FIGSHARE_REST_API", 0.95)
            break

    if item.get("id") is not None:
        rec["external_ids"] = {"repository_record_id": str(item["id"])}
    rec["extraction_status"] = "API_METADATA"
    validate_repository_record(rec)
    return rec


def parse_osf_preprint(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize an OSF v2 ``/preprints/`` JSON:API item."""
    rec = make_empty_repository_record("osf_preprints", "OSF Preprints", "OSF_V2_API")
    attrs = item.get("attributes") or {}
    links = item.get("links") or {}
    set_field(rec, "title", clean_text(attrs.get("title")), "OSF_V2_API", 0.95)
    set_field(rec, "doi", normalize_doi(attrs.get("doi") or links.get("preprint_doi")), "OSF_V2_API", 0.98)
    set_field(rec, "abstract", clean_text(attrs.get("description")), "OSF_V2_API", 0.92)
    set_field(rec, "publication_date", str(attrs.get("date_published") or attrs.get("date_created") or "")[:10] or None, "OSF_V2_API", 0.92)
    set_field(rec, "submission_date", str(attrs.get("date_created") or "")[:10] or None, "OSF_V2_API", 0.92)
    set_field(rec, "publication_type", "preprint", "OSF_V2_API", 0.98)
    set_field(rec, "is_open_access", True, "OSF_V2_API", 0.95)
    set_field(rec, "article_url", links.get("html"), "OSF_V2_API", 0.96)
    set_field(rec, "keywords", [clean_text(t) for t in (attrs.get("tags") or []) if clean_text(t)], "OSF_V2_API", 0.90)
    if item.get("id"):
        rec["external_ids"] = {"repository_record_id": str(item["id"])}
    rec["extraction_status"] = "API_METADATA"
    validate_repository_record(rec)
    return rec


def parse_scielo_articlemeta_item(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a SciELO ArticleMeta API JSON object."""
    rec = make_empty_repository_record("scielo", "SciELO", "SCIELO_ARTICLEMETA_API")
    art = item.get("article") or item
    title = None
    for k in ("v12", "original_title"):
        val = art.get(k)
        if isinstance(val, list) and val:
            first = val[0]
            title = clean_text(first.get("_") if isinstance(first, dict) else first)
            break
    if not title and isinstance(item.get("title"), str):
        title = clean_text(item["title"])
    set_field(rec, "title", title, "SCIELO_ARTICLEMETA_API", 0.90)

    doi = None
    if isinstance(art.get("v237"), list) and art["v237"]:
        v = art["v237"][0]
        doi = normalize_doi(v.get("_") if isinstance(v, dict) else v)
    set_field(rec, "doi", doi or normalize_doi(item.get("doi")), "SCIELO_ARTICLEMETA_API", 0.96)

    authors: list[dict[str, Any]] = []
    for a in (art.get("v10") or []):
        if isinstance(a, dict):
            nm = clean_text(f"{a.get('n', '')} {a.get('s', '')}")
            if nm:
                authors.append({
                    "name": nm,
                    "author_order": len(authors) + 1,
                    "source": "SCIELO_ARTICLEMETA_API",
                    "email": None,
                    "email_match_source": None,
                    "email_match_confidence": None,
                    "affiliations": [],
                })
    set_field(rec, "authors", authors, "SCIELO_ARTICLEMETA_API", 0.90)
    code = item.get("code") or art.get("code")
    if code:
        rec["external_ids"] = {"repository_record_id": str(code)}
        set_field(rec, "article_url", f"https://www.scielo.br/scielo.php?script=sci_arttext&pid={code}", "SCIELO_ARTICLEMETA_API", 0.85)
    rec["extraction_status"] = "API_METADATA"
    validate_repository_record(rec)
    return rec


def parse_preprints_org_subject_html(html_text: str, base_url: str = "https://www.preprints.org/") -> list[dict[str, Any]]:
    """Parse server-rendered Preprints.org ``/subject/browse/...`` listing cards.

    Extracts title, ordered authors, abstract, categories, publication type, DOI,
    version, canonical ID, and article URL without touching Akamai-gated endpoints.
    """
    if not html_text:
        return []
    soup = BeautifulSoup(html_text, "lxml")
    records: list[dict[str, Any]] = []
    seen_dois: set[str] = set()

    for a in soup.select('a[href*="/manuscript/"]'):
        href = (a.get("href") or "").strip()
        if not re.search(r"/manuscript/\d+\.\d+/v\d+", href):
            continue
        full_url = urljoin(base_url, href)
        doi_m = re.search(r"/manuscript/(\d+\.\d+)/(v\d+)", href)
        doi = f"10.20944/preprints{doi_m.group(1)}.{doi_m.group(2)}" if doi_m else None
        if doi and doi in seen_dois:
            continue
        if doi:
            seen_dois.add(doi)

        # Locate enclosing preprint card block.
        card = a.find_parent(["div", "article", "li"])
        for _ in range(4):
            if card and card.parent and len(card.get_text(" ", strip=True)) < 260:
                card = card.parent
        if card is None:
            continue

        rec = make_empty_repository_record("preprints_org", "Preprints.org", "PREPRINTS_ORG_SUBJECT_HTML")
        set_field(rec, "article_url", full_url, "PREPRINTS_ORG_SUBJECT_HTML", 0.96)
        set_field(rec, "doi", normalize_doi(doi), "PREPRINTS_ORG_SUBJECT_HTML", 0.98)
        set_field(rec, "is_open_access", True, "PREPRINTS_ORG_SUBJECT_HTML", 0.95)
        canon_id, vtag = extract_version_info(doi=doi, article_url=full_url)
        rec["canonical_article_id"] = canon_id
        rec["version"] = vtag
        rec["external_ids"] = {"repository_record_id": doi_m.group(1) if doi_m else None}

        # Category/type tags inside card.
        tags = [clean_text(t.get_text(" ", strip=True)) for t in card.select(".m-tag")]
        tags = [t for t in tags if t]
        if tags:
            set_field(rec, "publication_type", tags[0], "PREPRINTS_ORG_SUBJECT_HTML", 0.88)
            rec["subject_categories"] = tags[1:]

        # Title from heading link pointing to manuscript without /vN or strongest heading.
        title_el = card.select_one('a[href*="/manuscript/"]:not([href*="/v"]), h2, h3, h4')
        title_txt = clean_text(title_el.get_text(" ", strip=True)) if title_el else None
        if title_txt and not title_txt.startswith("http"):
            set_field(rec, "title", title_txt, "PREPRINTS_ORG_SUBJECT_HTML", 0.95)

        card_txt = clean_text(card.get_text(" ", strip=True)) or ""
        abs_m = re.search(r"Abstract:\s*(.+?)(?:\s+doi\.org/|\s+https://doi\.org/|\s+Posted:|$)", card_txt, re.I)
        if abs_m:
            set_field(rec, "abstract", clean_text(abs_m.group(1)), "PREPRINTS_ORG_SUBJECT_HTML", 0.92)
        date_m = re.search(r"Posted:\s*(\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{4}-\d{2}-\d{2})", card_txt)
        if date_m:
            set_field(rec, "publication_date", date_m.group(1), "PREPRINTS_ORG_SUBJECT_HTML", 0.88)

        # Authors typically appear between title and "Abstract:".
        if title_txt and abs_m:
            start_idx = card_txt.find(title_txt)
            end_idx = card_txt.find("Abstract:")
            if start_idx >= 0 and end_idx > start_idx + len(title_txt):
                raw_auth_seg = card_txt[start_idx + len(title_txt): end_idx].strip(" ,;·•")
                if 3 <= len(raw_auth_seg) <= 500:
                    set_field(rec, "authors", _format_authors_list(_split_author_string(raw_auth_seg), "PREPRINTS_ORG_SUBJECT_HTML"), "PREPRINTS_ORG_SUBJECT_HTML", 0.88)

        rec["extraction_status"] = "HTML_LISTING_METADATA"
        validate_repository_record(rec)
        if rec.get("title"):
            records.append(rec)
    return records


def parse_preprints_org_rss_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse official Preprints.org RSS 2.0 feed items."""
    if not xml_text or "<item" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return []
    out: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        link = clean_text(item.findtext("link"))
        title = clean_text(item.findtext("title"))
        desc = clean_text(item.findtext("description"))
        pub_raw = clean_text(item.findtext("pubDate"))
        cats = [clean_text(c.text) for c in item.findall("category") if clean_text(c.text)]
        if not title or not link:
            continue
        pub_date = None
        if pub_raw:
            try:
                pub_date = parsedate_to_datetime(pub_raw).date().isoformat()
            except Exception:
                pub_date = pub_raw
        rec = make_empty_repository_record("preprints_org", "Preprints.org", "PREPRINTS_ORG_RSS")
        set_field(rec, "title", title, "PREPRINTS_ORG_RSS", 0.94)
        set_field(rec, "article_url", link, "PREPRINTS_ORG_RSS", 0.95)
        set_field(rec, "abstract", desc, "PREPRINTS_ORG_RSS", 0.92)
        set_field(rec, "publication_date", pub_date, "PREPRINTS_ORG_RSS", 0.94)
        set_field(rec, "keywords", cats, "PREPRINTS_ORG_RSS", 0.88)
        set_field(rec, "is_open_access", True, "PREPRINTS_ORG_RSS", 0.95)
        set_field(rec, "publication_type", "preprint", "PREPRINTS_ORG_RSS", 0.95)
        rec["subject_categories"] = cats
        m_id = re.search(r"/manuscript/(\d+\.\d+)(?:/(v\d+))?", link)
        if m_id:
            v = m_id.group(2) or "v1"
            doi = f"10.20944/preprints{m_id.group(1)}.{v}"
            set_field(rec, "doi", normalize_doi(doi), "PREPRINTS_ORG_RSS", 0.90)
            rec["canonical_article_id"], rec["version"] = extract_version_info(doi=doi, article_url=link)
            rec["external_ids"] = {"repository_record_id": m_id.group(1)}
        rec["extraction_status"] = "RSS_METADATA"
        validate_repository_record(rec)
        out.append(rec)
    return out


def parse_article_html_enrichment(html_text: str, article_url: str) -> dict[str, Any]:
    """Extract citation_*, dc.*, JSON-LD, direct PDF URL, XML URL, and supplementary files."""
    if not html_text:
        return {}
    meta = extract_publisher_html_metadata(html_text, article_url)
    soup = BeautifulSoup(html_text, "lxml")

    pdf_url = None
    xml_url = None
    supp_files: list[str] = []
    version_num = None
    related_dois: list[str] = []

    m_pdf = soup.select_one('meta[name="citation_pdf_url"]')
    if m_pdf and m_pdf.get("content"):
        pdf_url = urljoin(article_url, m_pdf["content"].strip())
    m_xml = soup.select_one('meta[name="citation_xml_url"]')
    if m_xml and m_xml.get("content"):
        xml_url = urljoin(article_url, m_xml["content"].strip())
    m_ver = soup.select_one('meta[name="citation_version_number"]')
    if m_ver and m_ver.get("content"):
        version_num = m_ver["content"].strip()
    for m_rel in soup.select('meta[name="dc.relation"]'):
        val = (m_rel.get("content") or "").strip()
        if val:
            related_dois.append(val)

    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(article_url, raw)
        txt = clean_text(a.get_text(" ", strip=True)) or ""
        if is_supplementary_file_url(full, txt):
            if full not in supp_files:
                supp_files.append(full)
        elif not pdf_url and (".pdf" in full.lower().split("?", 1)[0] or "download pdf" in txt.lower()):
            pdf_url = full

    meta["pdf_url"] = pdf_url
    meta["xml_url"] = xml_url
    meta["supplementary_files"] = supp_files
    meta["version_number"] = version_num
    meta["related_dois"] = related_dois
    return meta


def merge_repository_metadata(primary: dict[str, Any], secondary: dict[str, Any]) -> dict[str, Any]:
    """Enrich ``primary`` with missing fields from ``secondary`` without overwriting stronger data."""
    for fld in (
        "title", "doi", "canonical_article_id", "version", "abstract", "publication_date",
        "submission_date", "license", "article_url", "pdf_url", "xml_url", "publication_type",
        "corresponding_author", "corresponding_email",
    ):
        if not primary.get(fld) and secondary.get(fld):
            primary[fld] = secondary[fld]
            if (secondary.get("field_sources") or {}).get(fld):
                primary.setdefault("field_sources", {})[fld] = secondary["field_sources"][fld]
            if (secondary.get("field_confidence") or {}).get(fld) is not None:
                primary.setdefault("field_confidence", {})[fld] = secondary["field_confidence"][fld]
    if not primary.get("authors") and secondary.get("authors"):
        primary["authors"] = list(secondary["authors"])
        primary["field_sources"]["authors"] = (secondary.get("field_sources") or {}).get("authors", "SECONDARY")
    for lf in ("affiliations", "keywords", "subject_categories", "revision_dates", "supplementary_files", "emails", "unassigned_emails", "editorial_emails"):
        primary[lf] = list(dict.fromkeys(list(primary.get(lf) or []) + list(secondary.get(lf) or [])))
    ext = dict(primary.get("external_ids") or {})
    for k, v in (secondary.get("external_ids") or {}).items():
        if v and not ext.get(k):
            ext[k] = v
    primary["external_ids"] = ext
    return primary


def enrich_record_with_pdf_metadata(record: dict[str, Any], pdf_info: dict[str, Any]) -> dict[str, Any]:
    """Attach validated PDF info and fill missing metadata WITHOUT overwriting HTML/JATS."""
    record["pdf_info"] = {k: v for k, v in pdf_info.items() if k != "pdf_metadata"}
    pm = pdf_info.get("pdf_metadata") or {}
    if not pm:
        return record
    pm_sources = pm.get("metadata_sources") or {}
    pdf_title_src = pm_sources.get("title") or ("PDF_OCR" if pm.get("ocr_pages") else "PDF_LAYOUT")
    pdf_author_src = pm_sources.get("authors") or ("PDF_OCR" if pm.get("ocr_pages") else "PDF_LAYOUT")
    pdf_title_conf = 0.72 if pdf_title_src == "PDF_OCR" else 0.82
    pdf_author_conf = 0.65 if pdf_author_src == "PDF_OCR" else 0.85

    api_title = (record.get("title") or "").strip()
    pdf_title = (pm.get("title") or "").strip()
    title_match: bool | None = None
    if api_title and pdf_title:
        ta = set(re.findall(r"[a-z0-9]{3,}", api_title.lower()))
        tp = set(re.findall(r"[a-z0-9]{3,}", pdf_title.lower()))
        title_match = bool(ta and tp and (len(ta & tp) / max(1, min(len(ta), len(tp)))) >= 0.6)
    record["pdf_verification"] = {
        "pdf_type": pm.get("pdf_type") or "UNKNOWN",
        "ocr_pages": list(pm.get("ocr_pages") or []),
        "pdf_title_source": pdf_title_src if pdf_title else None,
        "pdf_author_source": pdf_author_src if pm.get("authors") else None,
        "pdf_title_matches_api": title_match,
    }

    if not record.get("title") and pm.get("title"):
        set_field(record, "title", pm["title"], pdf_title_src, pdf_title_conf)
    if not record.get("doi") and pm.get("doi"):
        set_field(record, "doi", normalize_doi(pm["doi"]), pdf_title_src if pdf_title_src == "PDF_OCR" else "PDF_LAYOUT", 0.92)
    if not record.get("authors") and pm.get("authors"):
        set_field(record, "authors", _format_authors_list(pm["authors"], pdf_author_src), pdf_author_src, pdf_author_conf)
    if pm.get("emails"):
        built = build_author_email_records(
            author_values=[a["name"] for a in (record.get("authors") or [])],
            email_values=list(pm["emails"]),
            email_evidence=pm.get("email_evidence") or [],
            corresponding_author=pm.get("corresponding_author") or record.get("corresponding_author"),
            corresponding_email=pm.get("corresponding_email") or record.get("corresponding_email"),
            source="PDF_OCR" if pm.get("ocr_pages") else "PDF_CONTEXT",
        )
        # Merge matched non-editorial emails back onto existing ordered authors without losing affiliations.
        editorial_set = {e.lower() for e in (built.get("editorial_emails") or [])}
        em_by_name = {a["name"]: a for a in (built.get("authors") or []) if a.get("email") and a["email"].lower() not in editorial_set}
        for a in (record.get("authors") or []):
            if not a.get("email"):
                hit = em_by_name.get(a["name"])
                if hit:
                    a["email"] = hit["email"]
                    a["email_match_source"] = hit.get("email_match_source")
                    a["email_match_confidence"] = hit.get("email_match_confidence")
        clean_emails = [e for e in (built.get("emails") or []) if e.lower() not in editorial_set]
        record["emails"] = list(dict.fromkeys(list(record.get("emails") or []) + clean_emails))
        record["unassigned_emails"] = list(dict.fromkeys(list(record.get("unassigned_emails") or []) + [e for e in (built.get("unassigned_emails") or []) if e.lower() not in editorial_set]))
        record["editorial_emails"] = list(dict.fromkeys(list(record.get("editorial_emails") or []) + list(built.get("editorial_emails") or [])))
    validate_repository_record(record)
    return record
