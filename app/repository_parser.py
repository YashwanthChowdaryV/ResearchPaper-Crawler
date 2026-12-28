"""Unified metadata parsers converting official repository API & JATS XML payloads
into normalized ``RepositoryArticle`` dictionaries with provenance & confidence.

Reuses ``app.publisher_metadata.parse_jats_xml`` and ``app.author_email_extractor``.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from app.author_email_extractor import build_author_email_records, is_editorial_email
from app.publisher_metadata import parse_jats_xml
from app.repository_metadata import (
    clean_text,
    make_empty_repository_record,
    normalize_doi,
    set_field,
    validate_repository_record,
)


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

    for dk in ("published-online", "published-print", "issued", "created"):
        dp = ((item.get(dk) or {}).get("date-parts") or [[]])[0]
        if dp:
            date_str = "-".join(f"{int(x):02d}" if i > 0 else f"{int(x):04d}" for i, x in enumerate(dp[:3]))
            set_field(rec, "publication_date", date_str, "CROSSREF_API", 0.92)
            break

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
        u = lnk.get("URL")
        if u and "pdf" in ct:
            set_field(rec, "pdf_url", u, "CROSSREF_API", 0.85)
            break

    if doi:
        rec["external_ids"] = {"repository_record_id": doi}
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


def enrich_record_with_pdf_metadata(record: dict[str, Any], pdf_info: dict[str, Any]) -> dict[str, Any]:
    """Attach validated PDF info and fill missing authors/DOI/emails from PDF metadata."""
    record["pdf_info"] = {k: v for k, v in pdf_info.items() if k != "pdf_metadata"}
    pm = pdf_info.get("pdf_metadata") or {}
    if not pm:
        return record
    if not record.get("title") and pm.get("title"):
        set_field(record, "title", pm["title"], "PDF_LAYOUT", 0.82)
    if not record.get("doi") and pm.get("doi"):
        set_field(record, "doi", normalize_doi(pm["doi"]), "PDF_LAYOUT", 0.92)
    if not record.get("authors") and pm.get("authors"):
        set_field(record, "authors", _format_authors_list(pm["authors"], "PDF_LAYOUT"), "PDF_LAYOUT", 0.85)
    if pm.get("emails"):
        built = build_author_email_records(
            author_values=[a["name"] for a in (record.get("authors") or [])],
            email_values=list(pm["emails"]),
            email_evidence=pm.get("email_evidence") or [],
            corresponding_author=pm.get("corresponding_author") or record.get("corresponding_author"),
            corresponding_email=pm.get("corresponding_email") or record.get("corresponding_email"),
            source="PDF_CONTEXT",
        )
        if built.get("authors") and not any(a.get("email") for a in (record.get("authors") or [])):
            # Merge matched emails back onto existing ordered authors without losing affiliations.
            em_by_name = {a["name"]: a for a in built["authors"] if a.get("email")}
            for a in (record.get("authors") or []):
                hit = em_by_name.get(a["name"])
                if hit:
                    a["email"] = hit["email"]
                    a["email_match_source"] = hit.get("email_match_source")
                    a["email_match_confidence"] = hit.get("email_match_confidence")
        record["emails"] = list(dict.fromkeys(list(record.get("emails") or []) + list(built.get("emails") or [])))
        record["unassigned_emails"] = list(dict.fromkeys(list(record.get("unassigned_emails") or []) + list(built.get("unassigned_emails") or [])))
        record["editorial_emails"] = list(dict.fromkeys(list(record.get("editorial_emails") or []) + list(built.get("editorial_emails") or [])))
    validate_repository_record(record)
    return record
