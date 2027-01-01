"""Permitted public scholarly endpoints (OAI-PMH, PLOS API, Europe PMC, Crossref).

Strictly additive and zero-bypass: uses only officially documented public APIs
and standard OAI-PMH / JATS XML feeds. Reuses ``app.publisher_metadata.parse_jats_xml``
and ``app.crossref_client`` directly without duplicating parsing logic.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from app.crossref_client import normalize_doi
from app.publisher_metadata import clean_display_text, is_bad_title, parse_jats_xml

PUBLIC_API_HEADERS = {
    "User-Agent": "AcademicPDFResearchCrawler/0.2 (permitted public API; mailto:contact@example.com)",
    "Accept": "application/json,application/xml,text/xml;q=0.9,*/*;q=0.8",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


# ---------------------------------------------------------------------
# 1. OAI-PMH (oai_dc) — Via Medica & standard OJS/repository feeds
# ---------------------------------------------------------------------

def parse_oai_dc_xml(xml_text: str, max_records: int = 20) -> list[dict[str, Any]]:
    """Parse OAI-PMH ``ListRecords`` (``oai_dc``) XML into structured records."""
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return []

    records: list[dict[str, Any]] = []
    for rec_el in root.iter():
        if _local(rec_el.tag) != "record":
            continue
        header = next((c for c in rec_el if _local(c.tag) == "header"), None)
        if header is not None and (header.attrib.get("status") or "").lower() == "deleted":
            continue

        titles, creators, dates, descs, subjects, identifiers = [], [], [], [], [], []
        for el in rec_el.iter():
            tag = _local(el.tag).lower()
            txt = clean_display_text("".join(el.itertext()))
            if not txt:
                continue
            if tag == "title":
                titles.append(txt)
            elif tag == "creator":
                creators.append(txt)
            elif tag == "date":
                dates.append(txt)
            elif tag == "description":
                descs.append(txt)
            elif tag == "subject":
                subjects.append(txt)
            elif tag == "identifier":
                identifiers.append(txt)

        title = next((t for t in titles if not is_bad_title(t)), None)
        if not title:
            continue
        doi = next((normalize_doi(i) for i in identifiers if normalize_doi(i)), None)
        article_url = next((i for i in identifiers if i.startswith(("http://", "https://")) and "doi.org" not in i.lower()), None)
        pub_date = dates[0] if dates else None
        year_m = re.search(r"\b(19|20)\d{2}\b", pub_date or "")
        year = int(year_m.group(0)) if year_m else None

        parsed_authors: list[dict[str, Any]] = []
        for idx, raw_creator in enumerate(creators):
            # OAI-PMH Dublin Core (e.g. Via Medica) often packs "Surname, Name; Department..., Hospital..."
            if ";" in raw_creator:
                name_part, aff_part = raw_creator.split(";", 1)
                name_clean = clean_display_text(name_part)
                aff_clean = clean_display_text(aff_part)
            else:
                name_clean = clean_display_text(raw_creator)
                aff_clean = None
            if not name_clean:
                continue
            au_rec: dict[str, Any] = {
                "name": name_clean,
                "author_order": len(parsed_authors) + 1,
                "source": "OAI_PMH_DC",
            }
            if aff_clean:
                au_rec["affiliations"] = [aff_clean]
            parsed_authors.append(au_rec)

        records.append({
            "platform": "publisher",
            "source_strategy": "OAI_PMH_DC",
            "article_url": article_url,
            "title": title,
            "title_source": "OAI_PMH_DC",
            "authors": parsed_authors,
            "author_source": "OAI_PMH_DC" if parsed_authors else None,
            "doi": doi,
            "abstract": descs[0] if descs else None,
            "keywords": subjects,
            "publication_date": pub_date,
            "publication_year": year,
        })
        if len(records) >= max_records:
            break
    return records


def fetch_oai_pmh_records(
    oai_base_url: str,
    max_records: int = 5,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Fetch public OAI-PMH ListRecords (oai_dc) without bypassing any gate."""
    with httpx.Client(headers=PUBLIC_API_HEADERS, follow_redirects=True, timeout=timeout) as client:
        resp = client.get(oai_base_url, params={"verb": "ListRecords", "metadataPrefix": "oai_dc"})
        if resp.status_code != 200:
            return {"status": resp.status_code, "records": [], "error": f"HTTP {resp.status_code}"}
        recs = parse_oai_dc_xml(resp.text, max_records=max_records)
        return {"status": resp.status_code, "records": recs, "count": len(recs)}


# ---------------------------------------------------------------------
# 2. Official PLOS Search API + Open JATS XML
# ---------------------------------------------------------------------

def fetch_plos_articles(
    query: str = "title:depression",
    max_results: int = 3,
    fetch_jats: bool = True,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Query the official PLOS Search API and optionally parse full JATS XML."""
    with httpx.Client(headers=PUBLIC_API_HEADERS, follow_redirects=True, timeout=timeout) as client:
        resp = client.get(
            "https://api.plos.org/search",
            params={
                "q": query,
                "rows": max_results,
                "wt": "json",
                "fl": "id,title_display,author_display,publication_date,journal,abstract",
            },
        )
        if resp.status_code != 200:
            return {"status": resp.status_code, "records": [], "hit_count": 0}
        body = (resp.json() or {}).get("response") or {}
        hit_count = int(body.get("numFound") or 0)
        docs = body.get("docs") or []

        records: list[dict[str, Any]] = []
        for doc in docs:
            doi = normalize_doi(doc.get("id"))
            if not doi:
                continue
            art_url = f"https://journals.plos.org/plosone/article?id={doi}"
            pdf_url = f"https://journals.plos.org/plosone/article/file?id={doi}&type=printable"
            parsed_rec: dict[str, Any] | None = None
            if fetch_jats:
                try:
                    xml_resp = client.get(
                        "https://journals.plos.org/plosone/article/file",
                        params={"id": doi, "type": "manuscript"},
                    )
                except httpx.HTTPError:
                    xml_resp = None
                if xml_resp is not None and xml_resp.status_code == 200 and "<article" in (xml_resp.text or "")[:1000]:
                    jats = parse_jats_xml(xml_resp.text, page_url=art_url)
                    if jats.get("title"):
                        parsed_rec = {
                            "platform": "publisher",
                            "source_strategy": "PLOS_API_JATS_XML",
                            "article_url": art_url,
                            "pdf_url": pdf_url,
                            "title": jats["title"],
                            "title_source": "JATS_XML",
                            "authors": jats["author_records"],
                            "author_source": "JATS_XML",
                            "affiliations": jats["affiliations"],
                            "emails": jats["emails"],
                            "doi": jats["doi"] or doi,
                            "abstract": jats["abstract"],
                            "keywords": jats["keywords"],
                            "publication_date": jats["publication_date"],
                            "publication_year": jats["publication_year"],
                        }
            if parsed_rec is None:
                authors_raw = doc.get("author_display") or []
                parsed_rec = {
                    "platform": "publisher",
                    "source_strategy": "PLOS_SEARCH_API",
                    "article_url": art_url,
                    "pdf_url": pdf_url,
                    "title": clean_display_text(doc.get("title_display")),
                    "title_source": "PLOS_API",
                    "authors": [{"name": a, "author_order": i + 1, "source": "PLOS_API"} for i, a in enumerate(authors_raw)],
                    "author_source": "PLOS_API" if authors_raw else None,
                    "affiliations": [],
                    "emails": [],
                    "doi": doi,
                    "abstract": clean_display_text((doc.get("abstract") or [""])[0]) if isinstance(doc.get("abstract"), list) else None,
                    "keywords": [],
                    "publication_date": doc.get("publication_date"),
                    "publication_year": int(str(doc.get("publication_date") or "")[:4]) if str(doc.get("publication_date") or "")[:4].isdigit() else None,
                }
            records.append(parsed_rec)
        return {"status": 200, "hit_count": hit_count, "records": records}


# ---------------------------------------------------------------------
# 3. Official Europe PMC REST API + OA JATS XML (Cureus, BMC, PLOS, JNS OA)
# ---------------------------------------------------------------------

def fetch_europe_pmc_articles(
    query: str,
    max_results: int = 3,
    fetch_jats: bool = True,
    timeout: float = 15.0,
    xml_timeout: float = 12.0,
) -> dict[str, Any]:
    """Query Europe PMC open REST API and parse fullTextXML for OA PMCIDs."""
    with httpx.Client(headers=PUBLIC_API_HEADERS, follow_redirects=True, timeout=timeout) as client:
        resp = None
        for attempt in range(2):
            try:
                resp = client.get(
                    "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                    params={"query": query, "format": "json", "pageSize": max_results, "resultType": "core"},
                )
                break
            except httpx.HTTPError as exc:
                if attempt == 1:
                    return {"status": None, "hit_count": 0, "records": [], "error": f"{type(exc).__name__}: {exc}"}
        if resp is None or resp.status_code != 200:
            return {"status": resp.status_code if resp else None, "hit_count": 0, "records": []}
        payload = resp.json() or {}
        hit_count = int(payload.get("hitCount") or 0)
        items = (payload.get("resultList") or {}).get("result") or []

        records: list[dict[str, Any]] = []
        for item in items:
            pmcid = item.get("pmcid")
            doi = normalize_doi(item.get("doi"))
            is_oa = str(item.get("isOpenAccess") or "").upper() == "Y"
            art_url = f"https://europepmc.org/article/PMC/{pmcid.removeprefix('PMC')}" if pmcid else (f"https://doi.org/{doi}" if doi else None)
            pdf_url = f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf" if (pmcid and is_oa) else None

            parsed_rec: dict[str, Any] | None = None
            if fetch_jats and pmcid and is_oa:
                try:
                    xr = client.get(
                        f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML",
                        timeout=xml_timeout,
                    )
                except httpx.HTTPError:
                    xr = None
                if xr is not None and xr.status_code == 200 and "<article" in (xr.text or "")[:1000]:
                    jats = parse_jats_xml(xr.text, page_url=art_url or "")
                    if jats.get("title"):
                        parsed_rec = {
                            "platform": "publisher",
                            "source_strategy": "EUROPE_PMC_JATS_XML",
                            "article_url": art_url,
                            "pdf_url": pdf_url,
                            "pmcid": pmcid,
                            "is_open_access": True,
                            "title": jats["title"],
                            "title_source": "JATS_XML",
                            "authors": jats["author_records"],
                            "author_source": "JATS_XML",
                            "affiliations": jats["affiliations"],
                            "emails": jats["emails"],
                            "doi": jats["doi"] or doi,
                            "abstract": jats["abstract"],
                            "keywords": jats["keywords"],
                            "publication_date": jats["publication_date"],
                            "publication_year": jats["publication_year"],
                        }

            if parsed_rec is None:
                author_str = item.get("authorString") or ""
                author_names = [a.strip() for a in author_str.rstrip(".").split(",") if a.strip()]
                parsed_rec = {
                    "platform": "publisher",
                    "source_strategy": "EUROPE_PMC_METADATA",
                    "article_url": art_url,
                    "pdf_url": pdf_url,
                    "pmcid": pmcid,
                    "is_open_access": is_oa,
                    "title": clean_display_text(item.get("title")),
                    "title_source": "EUROPE_PMC_API",
                    "authors": [{"name": a, "author_order": i + 1, "source": "EUROPE_PMC_API"} for i, a in enumerate(author_names)],
                    "author_source": "EUROPE_PMC_API" if author_names else None,
                    "affiliations": [],
                    "emails": [],
                    "doi": doi,
                    "abstract": clean_display_text(item.get("abstractText")) or None,
                    "keywords": [],
                    "publication_date": item.get("firstPublicationDate"),
                    "publication_year": int(item["pubYear"]) if str(item.get("pubYear") or "").isdigit() else None,
                }
            records.append(parsed_rec)
        return {"status": 200, "hit_count": hit_count, "records": records}


# ---------------------------------------------------------------------
# 4. Official Crossref Works API — metadata-only fallback for gated sites
# ---------------------------------------------------------------------

_FRONT_MATTER_TITLE_RE = re.compile(
    r"(?i)(?:^\s*(?:meeting\s+calendar|front\s*matter|back\s*matter|issue\s+information|"
    r"masthead|table\s+of\s+contents|editorial\s+board|index\s+to\s+volume|forthcoming\s+events)\b|"
    r"\bcover\s+and\s+(?:front|back)\s+matter\b)"
)


def _is_front_matter_title(title: str | None) -> bool:
    if not title:
        return True
    return bool(is_bad_title(title) or _FRONT_MATTER_TITLE_RE.search(title))


def _norm_issn(value: str | None) -> str:
    return re.sub(r"[^0-9Xx]", "", str(value or "")).upper()


def _norm_journal_title(value: str | None) -> str:
    text = clean_display_text(value).casefold()
    text = re.sub(r"^the\s+", "", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def record_matches_journal_identity(
    record: dict[str, Any],
    *,
    expected_issn: str | None = None,
    expected_doi_prefix: str | None = None,
    expected_container_title: str | None = None,
    require_positive_match: bool = False,
) -> bool:
    """Validate that a Crossref/public-API record belongs to the requested journal.

    Rejects mismatches conservatively so a blocked journal can never silently
    inherit metadata from a different journal sharing the same publisher family.
    """
    exp_issn = _norm_issn(expected_issn)
    exp_doi_prefix = (expected_doi_prefix or "").strip().lower()
    exp_title = _norm_journal_title(expected_container_title)

    if not exp_issn and not exp_doi_prefix and not exp_title:
        return True

    rec_issns = {_norm_issn(x) for x in (record.get("issns") or ([record["issn"]] if record.get("issn") else [])) if _norm_issn(x)}
    rec_doi = str(record.get("doi") or "").strip().lower()
    rec_titles_raw = record.get("container_titles") or ([record["container_title"]] if record.get("container_title") else [])
    rec_titles = [_norm_journal_title(t) for t in rec_titles_raw if _norm_journal_title(t)]

    matched_any = False

    if exp_issn:
        if rec_issns:
            if exp_issn not in rec_issns:
                return False
            matched_any = True
        elif require_positive_match and not (exp_doi_prefix or exp_title):
            return False

    if exp_doi_prefix:
        if rec_doi:
            if not rec_doi.startswith(exp_doi_prefix):
                return False
            matched_any = True
        elif require_positive_match:
            return False

    if exp_title:
        if rec_titles:
            if not any(rt == exp_title for rt in rec_titles):
                return False
            matched_any = True
        elif require_positive_match and not matched_any:
            return False

    return matched_any if require_positive_match else True


def fetch_crossref_journal_works(
    issn: str | None = None,
    prefix: str | None = None,
    query_title: str | None = None,
    max_results: int = 3,
    timeout: float = 25.0,
    expected_issn: str | None = None,
    expected_doi_prefix: str | None = None,
    expected_container_title: str | None = None,
) -> dict[str, Any]:
    """Query Crossref Works API for honest ``METADATA_ONLY`` discovery/metadata."""
    used_broad_query = bool((prefix or query_title) and not issn)
    fetch_rows = max(max_results, max_results + (10 if used_broad_query else 5))
    used_broad_query = False
    if issn:
        url = f"https://api.crossref.org/journals/{issn}/works"
        params: dict[str, Any] = {"rows": fetch_rows}
    elif prefix:
        url = "https://api.crossref.org/works"
        params = {"filter": f"prefix:{prefix},type:journal-article", "rows": fetch_rows}
        used_broad_query = True
    elif query_title:
        url = "https://api.crossref.org/works"
        params = {"query.container-title": query_title, "rows": fetch_rows}
        used_broad_query = True
    else:
        return {"status": None, "total_results": 0, "records": [], "rejected_count": 0}

    eff_exp_issn = expected_issn or issn
    require_pos = bool(used_broad_query and (eff_exp_issn or expected_doi_prefix or expected_container_title))

    with httpx.Client(headers=PUBLIC_API_HEADERS, follow_redirects=True, timeout=timeout) as client:
        try:
            resp = client.get(url, params=params)
        except httpx.HTTPError as exc:
            return {"status": None, "total_results": 0, "records": [], "rejected_count": 0, "error": f"{type(exc).__name__}: {exc}"}
        if resp.status_code != 200:
            return {"status": resp.status_code, "total_results": 0, "records": [], "rejected_count": 0}
        msg = (resp.json() or {}).get("message") or {}
        total = int(msg.get("total-results") or 0)
        items = msg.get("items") or []

        all_records: list[dict[str, Any]] = []
        filtered_records: list[dict[str, Any]] = []
        rejected_count = 0
        for item in items:
            raw_title = item.get("title") or []
            title = clean_display_text(raw_title[0] if isinstance(raw_title, list) and raw_title else raw_title)
            doi = normalize_doi(item.get("DOI"))
            raw_issns = item.get("ISSN") or []
            issns = [clean_display_text(x) for x in raw_issns if clean_display_text(x)] if isinstance(raw_issns, list) else ([clean_display_text(raw_issns)] if clean_display_text(raw_issns) else [])
            raw_containers = item.get("container-title") or []
            container_titles = [clean_display_text(x) for x in raw_containers if clean_display_text(x)] if isinstance(raw_containers, list) else ([clean_display_text(raw_containers)] if clean_display_text(raw_containers) else [])

            authors_out = []
            for idx, a in enumerate(item.get("author") or []):
                if not isinstance(a, dict):
                    continue
                given = clean_display_text(a.get("given"))
                family = clean_display_text(a.get("family"))
                nm = f"{given} {family}".strip() or clean_display_text(a.get("name"))
                if nm:
                    authors_out.append({"name": nm, "author_order": idx + 1, "source": "CROSSREF_API"})
            year = None
            for dk in ("published-online", "published-print", "issued"):
                dp = (item.get(dk) or {}).get("date-parts") or []
                if dp and dp[0]:
                    try:
                        year = int(dp[0][0])
                        break
                    except (TypeError, ValueError):
                        pass
            rec = {
                "platform": "publisher",
                "source_strategy": "CROSSREF_METADATA",
                "article_url": item.get("URL") or (f"https://doi.org/{doi}" if doi else None),
                "title": title or None,
                "title_source": "CROSSREF_API" if title else None,
                "authors": authors_out,
                "author_source": "CROSSREF_API" if authors_out else None,
                "affiliations": [],
                "emails": [],
                "doi": doi,
                "issn": issns[0] if issns else None,
                "issns": issns,
                "container_title": container_titles[0] if container_titles else None,
                "container_titles": container_titles,
                "publication_year": year,
            }
            if not record_matches_journal_identity(
                rec,
                expected_issn=eff_exp_issn,
                expected_doi_prefix=expected_doi_prefix,
                expected_container_title=expected_container_title,
                require_positive_match=require_pos,
            ):
                rejected_count += 1
                continue
            all_records.append(rec)
            if not _is_front_matter_title(title):
                filtered_records.append(rec)
        chosen = (filtered_records or all_records)[:max_results]
        return {"status": 200, "total_results": total, "records": chosen, "rejected_count": rejected_count}
