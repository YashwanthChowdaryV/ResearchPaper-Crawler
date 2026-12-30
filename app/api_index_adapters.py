"""Reusable API adapters for verified unauthenticated literature-index endpoints.

12 adapters cover all 19 verified live targets (including 8 DSpace 7+ repositories
via one shared ``DSpace7Adapter``). Reuses existing project parsers wherever possible.
"""
from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote, urljoin

import httpx

from app.api_index_profiles import ApiIndexSpec
from app.api_metadata_normalizer import make_api_record, normalize_authors
from app.author_email_extractor import extract_emails_from_text, is_editorial_email
from app.preprints_org_adapter import _is_preprints_org_url, reconstruct_openalex_abstract
from app.repository_metadata import clean_text, normalize_doi
from app.repository_parser import (
    parse_crossref_item,
    parse_europe_pmc_item,
    parse_figshare_article,
    parse_jats_article_set,
    parse_jats_to_repository_record,
    parse_zenodo_hit,
)

DEFAULT_API_HEADERS = {
    "User-Agent": "ResearchReachBot/1.0 (+https://github.com/YashwanthChowdaryV/ResearchPaper-Crawler)",
    "Accept": "application/json, application/xml, text/xml, application/atom+xml;q=0.9, */*;q=0.5",
}


def _safe_json(resp: httpx.Response) -> Any:
    """Decode JSON safely so malformed/HTML HTTP 200 responses never raise uncaught errors."""
    try:
        return resp.json()
    except Exception:
        return None


def _parse_retry_after(raw: str | None, default_wait: float) -> float:
    txt = (raw or "").strip()
    if txt.isdigit():
        return min(12.0, max(0.5, float(txt)))
    if txt:
        try:
            from datetime import datetime, timezone
            dt = parsedate_to_datetime(txt)
            secs = (dt - datetime.now(timezone.utc)).total_seconds()
            if secs > 0:
                return min(12.0, secs)
        except Exception:
            pass
    return min(12.0, max(0.5, default_wait))


async def api_request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    delay: float = 0.4,
    retries: int = 2,
    **kwargs: Any,
) -> httpx.Response:
    """HTTP request with polite delay, exponential backoff, and capped ``Retry-After`` support."""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            if delay > 0:
                await asyncio.sleep(delay if attempt == 0 else min(12.0, delay * (2 ** attempt)))
            resp = await client.request(method, url, **kwargs)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                wait_s = _parse_retry_after(resp.headers.get("retry-after"), 1.5 * (2 ** attempt))
                await asyncio.sleep(wait_s)
                continue
            return resp
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
            if attempt >= retries:
                raise
            await asyncio.sleep(min(10.0, 1.5 * (2 ** attempt)))
    raise RuntimeError(f"API request failed after retries: {url} ({last_exc})")


def _from_repo_record(repo_rec: dict[str, Any], source_name: str, keyword: str, rec_id: str | None = None) -> dict[str, Any]:
    """Adapt an existing ``app.repository_parser`` normalized dict to the unified API record."""
    rec = make_api_record(source_name, rec_id or (repo_rec.get("external_ids") or {}).get("repository_record_id"), keyword)
    rec["article_url"] = repo_rec.get("article_url")
    rec["title"] = repo_rec.get("title")
    rec["title_source"] = (repo_rec.get("field_sources") or {}).get("title") or source_name
    rec["authors"] = normalize_authors(repo_rec.get("authors") or [], (repo_rec.get("field_sources") or {}).get("authors") or source_name)
    rec["author_source"] = (repo_rec.get("field_sources") or {}).get("authors") or source_name
    rec["affiliations"] = list(repo_rec.get("affiliations") or [])
    rec["doi"] = normalize_doi(repo_rec.get("doi"))
    rec["abstract"] = repo_rec.get("abstract")
    rec["publication_date"] = repo_rec.get("publication_date")
    rec["pdf_url"] = repo_rec.get("pdf_url")
    rec["fulltext_url"] = repo_rec.get("article_url")
    rec["xml_url"] = repo_rec.get("xml_url")
    rec["emails"] = list(repo_rec.get("emails") or [])
    rec["unassigned_emails"] = list(repo_rec.get("unassigned_emails") or [])
    rec["editorial_emails"] = list(repo_rec.get("editorial_emails") or [])
    rec["metadata_provenance"] = dict(repo_rec.get("field_sources") or {})
    return rec


def parse_pubmed_efetch_xml(xml_text: str, keyword: str = "") -> list[dict[str, Any]]:
    """Parse NCBI ``PubmedArticleSet`` XML including affiliations and embedded author emails."""
    if not xml_text or "<PubmedArticle" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return []
    out: list[dict[str, Any]] = []
    for art in root.findall(".//PubmedArticle"):
        pmid = clean_text(art.findtext(".//MedlineCitation/PMID"))
        title_el = art.find(".//Article/ArticleTitle")
        title = clean_text("".join(title_el.itertext())) if title_el is not None else None
        if not title:
            continue
        rec = make_api_record("pubmed", pmid, keyword)
        rec["title"] = title
        rec["title_source"] = "PUBMED_EFETCH_XML"
        rec["article_url"] = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else None
        rec["fulltext_url"] = rec["article_url"]

        # Abstract
        abs_parts = [clean_text("".join(el.itertext())) for el in art.findall(".//Article/Abstract/AbstractText")]
        rec["abstract"] = " ".join(p for p in abs_parts if p) or None

        # Dates
        yr = clean_text(art.findtext(".//Journal/JournalIssue/PubDate/Year"))
        mo = clean_text(art.findtext(".//Journal/JournalIssue/PubDate/Month"))
        rec["publication_date"] = f"{yr}-{mo}" if (yr and mo) else yr

        # DOI & PMCID
        pmcid = None
        for aid in art.findall(".//PubmedData/ArticleIdList/ArticleId"):
            id_type = (aid.attrib.get("IdType") or "").lower()
            val = clean_text(aid.text)
            if id_type == "doi" and val:
                rec["doi"] = normalize_doi(val)
            elif id_type == "pmc" and val:
                pmcid = val.upper()
                rec["xml_url"] = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
                rec["pdf_url"] = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/"

        # Ordered authors + affiliations + emails embedded inside <Affiliation>.
        authors: list[dict[str, Any]] = []
        all_affs: list[str] = []
        all_emails: list[str] = []
        editorial_emails: list[str] = []
        for idx, au in enumerate(art.findall(".//Article/AuthorList/Author"), 1):
            fore = clean_text(au.findtext("ForeName")) or ""
            last = clean_text(au.findtext("LastName")) or ""
            coll = clean_text(au.findtext("CollectiveName")) or ""
            nm = clean_text(f"{fore} {last}") or coll
            if not nm:
                continue
            au_affs = [clean_text(x.text) for x in au.findall("./AffiliationInfo/Affiliation") if clean_text(x.text)]
            for af in au_affs:
                if af not in all_affs:
                    all_affs.append(af)
            au_emails: list[str] = []
            for af in au_affs:
                for em in extract_emails_from_text(af):
                    if is_editorial_email(em):
                        if em not in editorial_emails:
                            editorial_emails.append(em)
                    else:
                        if em not in au_emails:
                            au_emails.append(em)
                        if em not in all_emails:
                            all_emails.append(em)
            authors.append({
                "name": nm,
                "author_order": len(authors) + 1,
                "source": "PUBMED_EFETCH_XML",
                "affiliations": au_affs,
                "email": au_emails[0] if au_emails else None,
                "email_match_source": "pubmed_author_affiliation" if au_emails else None,
                "email_match_confidence": 0.96 if au_emails else None,
            })
        rec["authors"] = authors
        rec["author_source"] = "PUBMED_EFETCH_XML" if authors else None
        rec["affiliations"] = all_affs
        rec["emails"] = all_emails
        rec["editorial_emails"] = editorial_emails
        assigned = {a["email"] for a in authors if a.get("email")}
        rec["unassigned_emails"] = [e for e in all_emails if e not in assigned]
        rec["metadata_provenance"] = {"title": "PUBMED_EFETCH_XML", "authors": "PUBMED_EFETCH_XML"}
        out.append(rec)
    return out


def parse_arxiv_atom_xml(xml_text: str, keyword: str = "") -> list[dict[str, Any]]:
    """Parse arXiv Atom XML entries into normalized API records."""
    if not xml_text or "<entry" not in xml_text:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return []
    out: list[dict[str, Any]] = []
    for entry in root.findall("a:entry", ns):
        raw_id = clean_text(entry.findtext("a:id", "", ns)) or ""
        title = clean_text(entry.findtext("a:title", "", ns))
        if not title:
            continue
        rec = make_api_record("arxiv", raw_id.rsplit("/", 1)[-1] if raw_id else None, keyword)
        rec["title"] = title
        rec["title_source"] = "ARXIV_ATOM"
        rec["abstract"] = clean_text(entry.findtext("a:summary", "", ns))
        rec["publication_date"] = (clean_text(entry.findtext("a:published", "", ns)) or "")[:10] or None
        rec["article_url"] = raw_id or None
        rec["fulltext_url"] = raw_id or None
        for lnk in entry.findall("a:link", ns):
            if (lnk.attrib.get("title") or "").lower() == "pdf" or "pdf" in (lnk.attrib.get("type") or "").lower():
                rec["pdf_url"] = lnk.attrib.get("href")
                break
        if not rec["pdf_url"] and raw_id and "/abs/" in raw_id:
            rec["pdf_url"] = raw_id.replace("/abs/", "/pdf/")
        raw_aus = [clean_text(au.findtext("a:name", "", ns)) for au in entry.findall("a:author", ns)]
        rec["authors"] = normalize_authors([a for a in raw_aus if a], "ARXIV_ATOM")
        rec["author_source"] = "ARXIV_ATOM" if rec["authors"] else None
        rec["metadata_provenance"] = {"title": "ARXIV_ATOM", "authors": "ARXIV_ATOM"}
        out.append(rec)
    return out


class BaseApiIndexAdapter:
    name = "base"

    async def search(
        self,
        client: httpx.AsyncClient,
        spec: ApiIndexSpec,
        keyword: str,
        max_results: int = 10,
    ) -> dict[str, Any]:
        raise NotImplementedError


class PubMedEutilsAdapter(BaseApiIndexAdapter):
    name = "pubmed_eutils"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        retstart = 0
        total = 0
        while len(records) < max_results:
            batch = min(max_results - len(records), 50)
            es = await api_request_with_retry(
                client, "GET", f"{spec.api_base_url}esearch.fcgi", delay=spec.rate_limit_seconds,
                params={"db": "pubmed", "term": keyword, "retmode": "json", "retmax": batch, "retstart": retstart},
            )
            if es.status_code != 200:
                return {"records": records, "total_available": total, "status_code": es.status_code}
            payload = _safe_json(es)
            if not isinstance(payload, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            er = payload.get("esearchresult") or {}
            total = int(er.get("count") or 0)
            ids = er.get("idlist") or []
            if not ids:
                break
            ef = await api_request_with_retry(
                client, "GET", f"{spec.api_base_url}efetch.fcgi", delay=spec.rate_limit_seconds,
                params={"db": "pubmed", "id": ",".join(ids), "retmode": "xml"},
            )
            if ef.status_code != 200:
                break
            parsed = parse_pubmed_efetch_xml(ef.text, keyword=keyword)
            records.extend(parsed)
            retstart += len(ids)
            if retstart >= total or len(ids) < batch:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


class PMCEutilsAdapter(BaseApiIndexAdapter):
    name = "pmc_eutils"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        retstart = 0
        total = 0
        while len(records) < max_results:
            batch = min(max_results - len(records), 20)
            es = await api_request_with_retry(
                client, "GET", f"{spec.api_base_url}esearch.fcgi", delay=spec.rate_limit_seconds,
                params={"db": "pmc", "term": keyword, "retmode": "json", "retmax": batch, "retstart": retstart},
            )
            if es.status_code != 200:
                return {"records": records, "total_available": total, "status_code": es.status_code}
            payload = _safe_json(es)
            if not isinstance(payload, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            er = payload.get("esearchresult") or {}
            total = int(er.get("count") or 0)
            ids = er.get("idlist") or []
            if not ids:
                break
            ef = await api_request_with_retry(
                client, "GET", f"{spec.api_base_url}efetch.fcgi", delay=spec.rate_limit_seconds,
                params={"db": "pmc", "id": ",".join(ids), "retmode": "xml"},
            )
            if ef.status_code != 200:
                break
            art_xmls = parse_jats_article_set(ef.text)
            for idx, art_xml in enumerate(art_xmls):
                # Prefer PMCID embedded inside the JATS <article> itself (never misalign if order/count differs!).
                repo_rec = parse_jats_to_repository_record(
                    art_xml, "pmc", "PubMed Central", "NCBI_EUTILS_JATS_XML",
                )
                m_pmc = re.search(r"<article-id[^>]*pub-id-type=['\"]pmcid?['\"][^>]*>\s*(PMC\d+|\d+)\s*</article-id>", art_xml, re.I)
                raw_pmc = m_pmc.group(1).upper() if m_pmc else None
                embedded_pmc = (raw_pmc if raw_pmc.startswith("PMC") else f"PMC{raw_pmc}") if raw_pmc else (repo_rec.get("external_ids") or {}).get("pmcid")
                pmcid = embedded_pmc or (f"PMC{ids[idx]}" if len(art_xmls) == len(ids) and idx < len(ids) else None)
                if pmcid and not embedded_pmc:
                    repo_rec.setdefault("external_ids", {})["pmcid"] = pmcid
                    if not repo_rec.get("article_url"):
                        repo_rec["article_url"] = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
                    if not repo_rec.get("pdf_url"):
                        repo_rec["pdf_url"] = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/"
                records.append(_from_repo_record(repo_rec, "pmc", keyword, pmcid))
            retstart += len(ids)
            if retstart >= total or len(ids) < batch:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


class EuropePMCIndexAdapter(BaseApiIndexAdapter):
    name = "europepmc"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        cursor = "*"
        total = 0
        while len(records) < max_results:
            page_size = min(max_results - len(records), 50)
            r = await api_request_with_retry(
                client, "GET", f"{spec.api_base_url}search", delay=spec.rate_limit_seconds,
                params={"query": keyword, "format": "json", "resultType": "core", "pageSize": page_size, "cursorMark": cursor},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": total, "status_code": r.status_code}
            data = _safe_json(r)
            if not isinstance(data, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            total = int(data.get("hitCount") or 0)
            items = ((data.get("resultList") or {}).get("result") or [])
            if not items:
                break
            for it in items:
                repo_rec = parse_europe_pmc_item(it, "europepmc", "Europe PMC", "EUROPE_PMC_REST")
                rec = _from_repo_record(repo_rec, "europepmc", keyword, str(it.get("id") or ""))
                # If PDF URL points to journal HTML, keep fullTextXML ready for enrichment.
                records.append(rec)
            next_c = data.get("nextCursorMark")
            if not next_c or next_c == cursor:
                break
            cursor = next_c
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


class CrossrefIndexAdapter(BaseApiIndexAdapter):
    name = "crossref"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        offset = 0
        total = 0
        while len(records) < max_results:
            rows = min(max_results - len(records), 50)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"query": keyword, "rows": rows, "offset": offset, "mailto": "researchreach@example.org"},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": total, "status_code": r.status_code}
            cr_data = _safe_json(r)
            if not isinstance(cr_data, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            msg = cr_data.get("message") or {}
            total = int(msg.get("total-results") or 0)
            items = msg.get("items") or []
            if not items:
                break
            for it in items:
                repo_rec = parse_crossref_item(it, "crossref", "Crossref", "CROSSREF_API")
                records.append(_from_repo_record(repo_rec, "crossref", keyword, it.get("DOI")))
            offset += len(items)
            if offset >= total:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


class OpenAIREv2Adapter(BaseApiIndexAdapter):
    name = "openaire_v2"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        page = 1
        total = 0
        while len(records) < max_results:
            ps = min(max_results - len(records), 50)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"search": keyword, "pageSize": ps, "page": page},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": total, "status_code": r.status_code}
            data = _safe_json(r)
            if not isinstance(data, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            total = int((data.get("header") or {}).get("numFound") or 0)
            items = data.get("results") or []
            if not items:
                break
            for it in items:
                title = clean_text(it.get("mainTitle"))
                if not title:
                    continue
                rec = make_api_record("openaire", it.get("id"), keyword)
                rec["title"] = title
                rec["title_source"] = "OPENAIRE_GRAPH_V2"
                descs = it.get("descriptions") or []
                rec["abstract"] = clean_text(descs[0]) if descs else None
                rec["publication_date"] = it.get("publicationDate")
                raw_aus = [a.get("fullName") or a.get("name") for a in (it.get("authors") or []) if isinstance(a, dict)]
                rec["authors"] = normalize_authors([a for a in raw_aus if a], "OPENAIRE_GRAPH_V2")
                rec["author_source"] = "OPENAIRE_GRAPH_V2" if rec["authors"] else None
                for pid in (it.get("pids") or []):
                    if isinstance(pid, dict) and str(pid.get("scheme") or "").lower() == "doi" and pid.get("value"):
                        rec["doi"] = normalize_doi(pid["value"])
                        break
                for inst in (it.get("instances") or []):
                    for u in (inst.get("urls") or []):
                        if not rec["article_url"]:
                            rec["article_url"] = u
                            rec["fulltext_url"] = u
                        if not rec["pdf_url"] and str(u).lower().split("?", 1)[0].endswith(".pdf"):
                            rec["pdf_url"] = u
                if not rec["article_url"] and rec["doi"]:
                    rec["article_url"] = f"https://doi.org/{rec['doi']}"
                rec["metadata_provenance"] = {"title": "OPENAIRE_GRAPH_V2"}
                records.append(rec)
            page += 1
            if len(items) < ps:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


class OpenAlexIndexAdapter(BaseApiIndexAdapter):
    name = "openalex"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        page = 1
        total = 0
        while len(records) < max_results:
            pp = min(max_results - len(records), 50)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"search": keyword, "per-page": pp, "page": page, "mailto": "researchreach@example.org"},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": total, "status_code": r.status_code}
            data = _safe_json(r)
            if not isinstance(data, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            total = int((data.get("meta") or {}).get("count") or 0)
            items = data.get("results") or []
            if not items:
                break
            for it in items:
                title = clean_text(it.get("title") or it.get("display_name"))
                if not title:
                    continue
                rec = make_api_record("openalex", it.get("id"), keyword)
                rec["title"] = title
                rec["title_source"] = "OPENALEX_API"
                rec["doi"] = normalize_doi(it.get("doi"))
                rec["publication_date"] = it.get("publication_date")
                rec["abstract"] = reconstruct_openalex_abstract(it.get("abstract_inverted_index"))
                raw_aus = []
                all_affs: list[str] = []
                for a in (it.get("authorships") or []):
                    nm = clean_text((a.get("author") or {}).get("display_name"))
                    insts = [clean_text(i.get("display_name")) for i in (a.get("institutions") or []) if clean_text(i.get("display_name"))]
                    for inst in insts:
                        if inst not in all_affs:
                            all_affs.append(inst)
                    if nm:
                        raw_aus.append({"name": nm, "affiliations": insts, "source": "OPENALEX_API"})
                rec["authors"] = normalize_authors(raw_aus, "OPENALEX_API")
                rec["author_source"] = "OPENALEX_API" if rec["authors"] else None
                rec["affiliations"] = all_affs
                best_oa = it.get("best_oa_location") or {}
                rec["article_url"] = best_oa.get("landing_page_url") or (f"https://doi.org/{rec['doi']}" if rec["doi"] else it.get("id"))
                rec["fulltext_url"] = rec["article_url"]
                # Prefer direct OA PDF (including preprints.org download_pub!).
                for loc in ([best_oa] + list(it.get("locations") or [])):
                    pu = (loc or {}).get("pdf_url")
                    if pu and (_is_preprints_org_url(pu) and "download_pub" in pu):
                        rec["pdf_url"] = pu
                        break
                    if pu and not rec["pdf_url"]:
                        rec["pdf_url"] = pu
                rec["metadata_provenance"] = {"title": "OPENALEX_API", "authors": "OPENALEX_API"}
                records.append(rec)
            page += 1
            if len(items) < pp:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


class ArXivAtomAdapter(BaseApiIndexAdapter):
    name = "arxiv_atom"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        start = 0
        while len(records) < max_results:
            batch = min(max_results - len(records), 25)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"search_query": f"all:{keyword}", "start": start, "max_results": batch},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": len(records), "status_code": r.status_code}
            parsed = parse_arxiv_atom_xml(r.text, keyword=keyword)
            if not parsed:
                break
            records.extend(parsed)
            start += len(parsed)
            if len(parsed) < batch:
                break
        return {"records": records[:max_results], "total_available": len(records), "status_code": 200}


_ZENODO_TEST_TITLE_RE = re.compile(
    r"(?i)^(?:contributor\s+test|sandbox\s+test|test\s+(?:upload|record|deposit|submission|entry)|dummy\s+test)\b"
)


class ZenodoIndexAdapter(BaseApiIndexAdapter):
    name = "zenodo"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        raw_fallback: list[dict[str, Any]] = []
        page = 1
        total = 0
        while len(records) < max_results and page <= 3:
            sz = min(max(max_results - len(records), max_results + 5), 25)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"q": keyword, "size": sz, "page": page},
            )
            if r.status_code != 200:
                return {"records": records or raw_fallback, "total_available": total, "status_code": r.status_code}
            z_data = _safe_json(r)
            if not isinstance(z_data, dict):
                return {"records": records or raw_fallback, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            hits_obj = z_data.get("hits") or {}
            total = int(hits_obj.get("total") or 0)
            hits = hits_obj.get("hits") or []
            if not hits:
                break
            for h in hits:
                repo_rec = parse_zenodo_hit(h)
                rec = _from_repo_record(repo_rec, "zenodo", keyword, str(h.get("id") or ""))
                raw_fallback.append(rec)
                if not _ZENODO_TEST_TITLE_RE.search(rec.get("title") or ""):
                    records.append(rec)
            page += 1
            if len(hits) < sz:
                break
        final = (records or raw_fallback)[:max_results]
        return {"records": final, "total_available": total, "status_code": 200}


class FigshareIndexAdapter(BaseApiIndexAdapter):
    name = "figshare"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        page = 1
        while len(records) < max_results:
            ps = min(max_results - len(records), 25)
            r = await api_request_with_retry(
                client, "POST", spec.api_base_url, delay=spec.rate_limit_seconds,
                json={"search_for": keyword, "page_size": ps, "page": page},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": len(records), "status_code": r.status_code}
            items = _safe_json(r)
            if not isinstance(items, list) or not items:
                if not isinstance(items, list):
                    return {"records": records, "total_available": len(records), "status_code": 502, "partial_error": "MALFORMED_JSON"}
                break
            for it in items[: max_results - len(records)]:
                detail = it
                if it.get("id"):
                    try:
                        dr = await api_request_with_retry(client, "GET", f"https://api.figshare.com/v2/articles/{it['id']}", delay=spec.rate_limit_seconds, retries=1)
                        if dr.status_code == 200:
                            detail = dr.json() or it
                    except Exception:
                        pass
                repo_rec = parse_figshare_article(detail)
                records.append(_from_repo_record(repo_rec, "figshare", keyword, str(it.get("id") or "")))
            page += 1
            if len(items) < ps:
                break
        return {"records": records[:max_results], "total_available": len(records), "status_code": 200}


class HALIndexAdapter(BaseApiIndexAdapter):
    name = "hal"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        start = 0
        total = 0
        fl = "docid,title_s,authFullName_s,authStructName_s,abstract_s,doiId_s,uri_s,fileMain_s,publicationDate_s"
        while len(records) < max_results:
            rows = min(max_results - len(records), 50)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"q": keyword, "wt": "json", "rows": rows, "start": start, "fl": fl},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": total, "status_code": r.status_code}
            h_data = _safe_json(r)
            if not isinstance(h_data, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            resp = h_data.get("response") or {}
            total = int(resp.get("numFound") or 0)
            docs = resp.get("docs") or []
            if not docs:
                break
            for doc in docs:
                titles = doc.get("title_s") or []
                title = clean_text(titles[0] if isinstance(titles, list) and titles else titles)
                if not title:
                    continue
                rec = make_api_record("hal", str(doc.get("docid") or ""), keyword)
                rec["title"] = title
                rec["title_source"] = "HAL_API"
                abs_v = doc.get("abstract_s") or []
                rec["abstract"] = clean_text(abs_v[0] if isinstance(abs_v, list) and abs_v else abs_v)
                rec["doi"] = normalize_doi(doc.get("doiId_s"))
                rec["article_url"] = doc.get("uri_s")
                rec["fulltext_url"] = doc.get("uri_s")
                rec["pdf_url"] = doc.get("fileMain_s")
                rec["publication_date"] = doc.get("publicationDate_s")
                rec["authors"] = normalize_authors(doc.get("authFullName_s") or [], "HAL_API")
                rec["author_source"] = "HAL_API" if rec["authors"] else None
                rec["affiliations"] = [clean_text(s) for s in (doc.get("authStructName_s") or []) if clean_text(s)]
                rec["metadata_provenance"] = {"title": "HAL_API", "authors": "HAL_API"}
                records.append(rec)
            start += len(docs)
            if start >= total:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


def _dspace_meta_vals(md: dict[str, Any], key: str) -> list[str]:
    vals = md.get(key) or []
    return [clean_text(v.get("value")) for v in vals if isinstance(v, dict) and clean_text(v.get("value"))]


class DSpace7Adapter(BaseApiIndexAdapter):
    """Single reusable adapter for ALL 8 verified DSpace 7+ institutional repositories."""
    name = "dspace7"

    async def _resolve_pdf_bitstream(self, client: httpx.AsyncClient, bundles_url: str, delay: float) -> str | None:
        try:
            br = await api_request_with_retry(client, "GET", bundles_url, delay=delay, retries=1)
            if br.status_code != 200:
                return None
            bundles = ((br.json() or {}).get("_embedded") or {}).get("bundles") or []
            for b in bundles:
                if str(b.get("name") or "").upper() != "ORIGINAL":
                    continue
                bs_href = ((b.get("_links") or {}).get("bitstreams") or {}).get("href")
                if not bs_href:
                    continue
                bsr = await api_request_with_retry(client, "GET", bs_href, delay=delay, retries=1)
                if bsr.status_code != 200:
                    continue
                bitstreams = ((bsr.json() or {}).get("_embedded") or {}).get("bitstreams") or []
                for bs in bitstreams:
                    nm = str(bs.get("name") or "").lower()
                    mt = str(bs.get("mimeType") or "").lower()
                    dl = ((bs.get("_links") or {}).get("content") or {}).get("href")
                    if dl and (nm.endswith(".pdf") or mt == "application/pdf"):
                        return dl
        except Exception:
            return None
        return None

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        page = 0
        total = 0
        while len(records) < max_results:
            size = min(max_results - len(records), 20)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"query": keyword, "size": size, "page": page},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": total, "status_code": r.status_code}
            ds_data = _safe_json(r)
            if not isinstance(ds_data, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            sr = (ds_data.get("_embedded") or {}).get("searchResult") or {}
            total = int((sr.get("page") or {}).get("totalElements") or 0)
            objs = ((sr.get("_embedded") or {}).get("objects") or [])
            if not objs:
                break
            for obj in objs:
                if len(records) >= max_results:
                    break
                item = ((obj.get("_embedded") or {}).get("indexableObject") or {})
                md = item.get("metadata") or {}
                titles = _dspace_meta_vals(md, "dc.title")
                title = titles[0] if titles else clean_text(item.get("name"))
                if not title:
                    continue
                rec = make_api_record(spec.source_id, item.get("uuid") or item.get("id"), keyword)
                rec["title"] = title
                rec["title_source"] = "DSPACE7_API"
                raw_aus = _dspace_meta_vals(md, "dc.contributor.author") + _dspace_meta_vals(md, "dc.creator")
                if not raw_aus:
                    raw_aus = _dspace_meta_vals(md, "dc.contributor")
                rec["authors"] = normalize_authors(list(dict.fromkeys(raw_aus)), "DSPACE7_API")
                rec["author_source"] = "DSPACE7_API" if rec["authors"] else None
                abs_v = _dspace_meta_vals(md, "dc.description.abstract")
                rec["abstract"] = abs_v[0] if abs_v else None
                dois = _dspace_meta_vals(md, "dc.identifier.doi")
                rec["doi"] = normalize_doi(dois[0]) if dois else None
                uris = _dspace_meta_vals(md, "dc.identifier.uri")
                rec["article_url"] = uris[0] if uris else urljoin(spec.website_url, f"handle/{item.get('handle','')}") if item.get("handle") else None
                rec["fulltext_url"] = rec["article_url"]
                dates = _dspace_meta_vals(md, "dc.date.issued")
                rec["publication_date"] = dates[0] if dates else None
                bundles_href = ((item.get("_links") or {}).get("bundles") or {}).get("href")
                if bundles_href:
                    rec["pdf_url"] = await self._resolve_pdf_bitstream(client, bundles_href, spec.rate_limit_seconds)
                rec["metadata_provenance"] = {"title": "DSPACE7_API", "authors": "DSPACE7_API"}
                records.append(rec)
            page += 1
            if len(objs) < size:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


class NVABoraAdapter(BaseApiIndexAdapter):
    """Norway NVA REST search adapter for University of Bergen (BORA)."""
    name = "nva_bora"

    async def search(self, client: httpx.AsyncClient, spec: ApiIndexSpec, keyword: str, max_results: int = 10) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        offset = 0
        total = 0
        while len(records) < max_results:
            sz = min(max_results - len(records), 25)
            r = await api_request_with_retry(
                client, "GET", spec.api_base_url, delay=spec.rate_limit_seconds,
                params={"searchAll": keyword, "size": sz, "from": offset},
            )
            if r.status_code != 200:
                return {"records": records, "total_available": total, "status_code": r.status_code}
            data = _safe_json(r)
            if not isinstance(data, dict):
                return {"records": records, "total_available": total, "status_code": 502, "partial_error": "MALFORMED_JSON"}
            total = int(data.get("totalHits") or 0)
            hits = data.get("hits") or []
            if not hits:
                break
            for h in hits:
                ed = h.get("entityDescription") or {}
                title = clean_text(ed.get("mainTitle"))
                if not title:
                    continue
                rec = make_api_record("bergen_nva", h.get("identifier"), keyword)
                rec["title"] = title
                rec["title_source"] = "NVA_API"
                rec["abstract"] = clean_text(ed.get("abstract"))
                rec["publication_date"] = str(h.get("publishedDate") or "")[:10] or None
                rec["article_url"] = h.get("id") or (f"https://nva.sikt.no/registration/{h['identifier']}" if h.get("identifier") else None)
                rec["fulltext_url"] = rec["article_url"]
                raw_aus = [
                    clean_text((c.get("identity") or {}).get("name"))
                    for c in (ed.get("contributors") or [])
                    if isinstance(c, dict) and clean_text((c.get("identity") or {}).get("name"))
                ]
                rec["authors"] = normalize_authors(raw_aus, "NVA_API")
                rec["author_source"] = "NVA_API" if rec["authors"] else None
                for aid in (h.get("additionalIdentifiers") or []):
                    if isinstance(aid, dict) and "doi" in str(aid.get("source") or "").lower():
                        rec["doi"] = normalize_doi(aid.get("value"))
                        break
                rec["metadata_provenance"] = {"title": "NVA_API", "authors": "NVA_API"}
                records.append(rec)
            offset += len(hits)
            if offset >= total:
                break
        return {"records": records[:max_results], "total_available": total, "status_code": 200}


API_ADAPTER_REGISTRY: dict[str, BaseApiIndexAdapter] = {
    "pubmed_eutils": PubMedEutilsAdapter(),
    "pmc_eutils": PMCEutilsAdapter(),
    "europepmc": EuropePMCIndexAdapter(),
    "crossref": CrossrefIndexAdapter(),
    "openaire_v2": OpenAIREv2Adapter(),
    "openalex": OpenAlexIndexAdapter(),
    "arxiv_atom": ArXivAtomAdapter(),
    "zenodo": ZenodoIndexAdapter(),
    "figshare": FigshareIndexAdapter(),
    "hal": HALIndexAdapter(),
    "dspace7": DSpace7Adapter(),
    "nva_bora": NVABoraAdapter(),
}


def get_api_index_adapter(adapter_key: str) -> BaseApiIndexAdapter:
    if adapter_key not in API_ADAPTER_REGISTRY:
        raise ValueError(f"Unsupported API index adapter: {adapter_key}")
    return API_ADAPTER_REGISTRY[adapter_key]
