"""Dedicated deep extraction adapter for Preprints.org (Stages 2–7).

Combines all legitimately accessible public sources in strict provenance order:
  1. Official Preprints.org public subject browse HTML (``/subject/browse/{slug}``)
  2. Official Preprints.org RSS 2.0 newest feed (``/rss/newest.xml`` — fetched once)
  3. Official Europe PMC PPR API (``SRC:PPR AND PUBLISHER:"Preprints.org"`` — versionList & ORCIDs)
  4. Official Crossref REST API (``prefix:10.20944`` + cached ``/works/{doi}`` — license, dates,
     version, ``relation.is-preprint-of``)
  5. Official OpenAlex API (``api.openalex.org/works/doi:{doi}`` — institutional affiliations
     and separately labeled ``published_version_pdf_url``)

Strictly respects ``robots.txt`` (never scrapes ``/search*``) and Akamai Bot Manager gates
(never bypasses or retries Akamai-protected detail/download pages).
"""
from __future__ import annotations

import gzip
import re
from typing import Any

import httpx

from app.repository_adapters import BaseRepositoryAdapter
from app.repository_discovery import (
    RepositoryQuery,
    build_europe_pmc_query,
    matches_keyword_and_filters,
)
from app.repository_metadata import (
    clean_text,
    extract_version_info,
    normalize_doi,
    set_field,
)
from app.repository_parser import (
    merge_repository_metadata,
    parse_crossref_item,
    parse_europe_pmc_item,
    parse_preprints_org_rss_xml,
    parse_preprints_org_subject_html,
)
from app.repository_profiles import RepositoryPlatformSpec
from app.repository_public_sources import (
    _request_with_retry,
    crossref_work_by_doi,
    crossref_works_search,
    europe_pmc_search,
    fetch_public_html,
    preprints_org_rss_feed,
    preprints_org_subject_page,
)

OPENALEX_WORKS_BASE = "https://api.openalex.org/works"
PREPRINTS_ORG_SUBJECT_SLUGS: dict[str, str] = {
    "medicine": "medicine-and-pharmacology",
    "pharmacology": "medicine-and-pharmacology",
    "neurology": "medicine-and-pharmacology",
    "psychology": "psychology",
    "mental health": "psychology",
    "biology": "biology-and-life-sciences",
    "life sciences": "biology-and-life-sciences",
    "neuroscience": "biology-and-life-sciences",
    "chemistry": "chemistry-and-materials-science",
}


def resolve_subject_slug(subject: str | None = None, keyword: str | None = None) -> str:
    probe = f"{subject or ''} {keyword or ''}".casefold()
    for token, slug in PREPRINTS_ORG_SUBJECT_SLUGS.items():
        if token in probe:
            return slug
    return "medicine-and-pharmacology"


def manuscript_url_to_doi(url: str | None) -> str | None:
    """Convert ``https://www.preprints.org/manuscript/202512.1733/v1`` to its canonical DOI."""
    if not url:
        return None
    m = re.search(r"/manuscript/(\d+\.\d+)(?:/(v\d+))?", url, re.I)
    if not m:
        return None
    ver = m.group(2) or "v1"
    return normalize_doi(f"10.20944/preprints{m.group(1)}.{ver}")


async def fetch_openalex_work_by_doi(
    client: httpx.AsyncClient,
    doi: str,
    delay: float = 0.3,
) -> dict[str, Any] | None:
    """Fetch public OpenAlex scholarly metadata for a DOI (no API key required)."""
    norm = normalize_doi(doi)
    if not norm:
        return None
    try:
        r = await _request_with_retry(
            client,
            "GET",
            f"{OPENALEX_WORKS_BASE}/doi:{norm}",
            delay=delay,
            retries=1,
            params={"mailto": "researchreach@example.org"},
        )
        if r.status_code != 200:
            return None
        data = r.json()
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def enrich_record_with_openalex(record: dict[str, Any], oa_work: dict[str, Any]) -> dict[str, Any]:
    """Enrich missing affiliations, ORCIDs, OA status, and separate published-version PDF URL.

    Never overwrites stronger primary title, authors, abstract, or preprint DOI.
    """
    if not oa_work:
        return record

    # Enrich author affiliations & ORCIDs conservatively.
    oa_authorships = oa_work.get("authorships") or []
    existing_authors = record.get("authors") or []
    oa_affs_all: list[str] = []
    for oa_a in oa_authorships:
        insts = [clean_text(i.get("display_name")) for i in (oa_a.get("institutions") or []) if clean_text(i.get("display_name"))]
        for inst in insts:
            if inst not in oa_affs_all:
                oa_affs_all.append(inst)

    if oa_affs_all and not record.get("affiliations"):
        set_field(record, "affiliations", oa_affs_all, "OPENALEX_API", 0.90)

    # Match affiliations/ORCIDs onto existing ordered authors by exact surname/name fold.
    if existing_authors and oa_authorships:
        by_last: dict[str, dict[str, Any]] = {}
        for oa_a in oa_authorships:
            dn = clean_text((oa_a.get("author") or {}).get("display_name")) or ""
            if dn:
                last = dn.split()[-1].casefold()
                by_last.setdefault(last, oa_a)
        for idx, au in enumerate(existing_authors):
            oa_match = oa_authorships[idx] if idx < len(oa_authorships) else None
            nm_parts = (au.get("name") or "").split()
            if nm_parts and nm_parts[-1].casefold() in by_last:
                oa_match = by_last[nm_parts[-1].casefold()]
            if not oa_match:
                continue
            insts = [clean_text(i.get("display_name")) for i in (oa_match.get("institutions") or []) if clean_text(i.get("display_name"))]
            if insts and not au.get("affiliations"):
                au["affiliations"] = insts
                au["affiliation_source"] = "OPENALEX_API"
            orcid = (oa_match.get("author") or {}).get("orcid")
            if orcid and not au.get("orcid"):
                au["orcid"] = orcid

    # Preserve linked published-version OA PDF strictly SEPARATE from preprint PDF!
    best_oa = oa_work.get("best_oa_location") or {}
    pub_doi = normalize_doi(best_oa.get("doi") or oa_work.get("doi"))
    pub_pdf = best_oa.get("pdf_url")
    loc_ver = best_oa.get("version") or ""
    if pub_pdf:
        is_pub_ver = bool(loc_ver == "publishedVersion" or (pub_doi and pub_doi != normalize_doi(record.get("doi"))))
        if is_pub_ver:
            record["published_version_pdf_url"] = pub_pdf
            record.setdefault("field_sources", {})["published_version_pdf_url"] = "OPENALEX_API"
            if pub_doi and not (record.get("external_ids") or {}).get("published_version_doi"):
                record.setdefault("external_ids", {})["published_version_doi"] = pub_doi
        elif not record.get("pdf_url"):
            set_field(record, "pdf_url", pub_pdf, "OPENALEX_API", 0.88)

    if record.get("is_open_access") is None and (oa_work.get("open_access") or {}).get("is_oa") is not None:
        set_field(record, "is_open_access", bool(oa_work["open_access"]["is_oa"]), "OPENALEX_API", 0.92)

    return record


def attach_europe_pmc_versions(record: dict[str, Any], epmc_item: dict[str, Any]) -> None:
    """Extract ``versionList`` dates & ORCIDs from Europe PMC PPR payloads."""
    record.setdefault("field_sources", {})
    record.setdefault("field_confidence", {})
    vlist = ((epmc_item.get("versionList") or {}).get("version") or [])
    if vlist:
        hist = []
        rev_dates = list(record.get("revision_dates") or [])
        for v in vlist:
            vn = v.get("versionNumber")
            vdate = v.get("firstPublishDate")
            hist.append({"version": f"v{vn}" if vn else None, "id": v.get("id"), "date": vdate})
            if vn == 1 and vdate and not record.get("submission_date"):
                set_field(record, "submission_date", vdate, "EUROPE_PMC_PPR", 0.96)
            elif vdate and vdate not in rev_dates:
                rev_dates.append(vdate)
        record["version_history"] = hist
        record["revision_dates"] = rev_dates
    vnum = epmc_item.get("versionNumber")
    if vnum and not record.get("version"):
        record["version"] = f"v{vnum}"


def assess_preprints_completeness(record: dict[str, Any]) -> dict[str, Any]:
    """Explainable completeness breakdown keeping metadata separate from PDF availability."""
    meta_checks = {
        "title": bool(record.get("title")),
        "authors": bool(record.get("authors")),
        "affiliations": bool(record.get("affiliations")),
        "abstract": bool(record.get("abstract")),
        "doi": bool(record.get("doi")),
        "keywords": bool(record.get("keywords") or record.get("subject_categories")),
        "dates": bool(record.get("publication_date") or record.get("submission_date")),
        "version": bool(record.get("version")),
        "license": bool(record.get("license")),
    }
    meta_score = round(sum(1 for v in meta_checks.values() if v) / len(meta_checks), 3)
    preprint_pdf_ok = bool((record.get("pdf_info") or {}).get("pdf_signature_valid"))
    pub_pdf_url = record.get("published_version_pdf_url")
    result = {
        "metadata_fields": meta_checks,
        "metadata_completeness_score": meta_score,
        "preprint_pdf_available": preprint_pdf_ok,
        "published_version_pdf_url": pub_pdf_url,
        "has_published_version_doi": bool((record.get("external_ids") or {}).get("published_version_doi")),
    }
    record["completeness_assessment"] = result
    return result


async def fetch_sitemap_manuscript_urls(
    client: httpx.AsyncClient,
    subject_slug: str = "medicine_and_pharmacology",
    limit: int = 50,
    delay: float = 0.6,
) -> list[str]:
    """Parse official gzipped Preprints.org subject sitemap for historical discovery."""
    slug = (subject_slug or "medicine_and_pharmacology").replace("-", "_")
    url = f"https://www.preprints.org/sitemap/{slug}.xml.gz"
    r = await _request_with_retry(client, "GET", url, delay=delay, retries=1)
    if r.status_code != 200 or (r.content or b"")[:2] != b"\x1f\x8b":
        return []
    xml_txt = gzip.decompress(r.content).decode("utf-8", errors="ignore")
    locs = re.findall(r"<loc>(https://www\.preprints\.org/manuscript/[^<]+)</loc>", xml_txt)
    return locs[: max(1, int(limit))]


class PreprintsOrgDeepAdapter(BaseRepositoryAdapter):
    """Deep, cached, robots-compliant multi-source adapter for Preprints.org."""

    name = "preprints_org"

    def __init__(self) -> None:
        self._crossref_cache: dict[str, dict[str, Any]] = {}
        self._openalex_cache: dict[str, dict[str, Any]] = {}
        self._seen_listing_pages: dict[str, str] = {}
        self._rss_cache: str | None = None
        self._gated_urls: set[str] = set()

    def clear_caches(self) -> None:
        self._crossref_cache.clear()
        self._openalex_cache.clear()
        self._seen_listing_pages.clear()
        self._rss_cache = None
        self._gated_urls.clear()

    async def _cached_crossref_doi(self, client: httpx.AsyncClient, doi: str, delay: float) -> dict[str, Any] | None:
        norm = normalize_doi(doi)
        if not norm:
            return None
        if norm in self._crossref_cache:
            return self._crossref_cache[norm]
        item = await crossref_work_by_doi(client, norm, delay=delay)
        if item:
            self._crossref_cache[norm] = item
        return item

    async def _cached_openalex_doi(self, client: httpx.AsyncClient, doi: str, delay: float) -> dict[str, Any] | None:
        norm = normalize_doi(doi)
        if not norm:
            return None
        if norm in self._openalex_cache:
            return self._openalex_cache[norm]
        work = await fetch_openalex_work_by_doi(client, norm, delay=delay)
        if work:
            self._openalex_cache[norm] = work
        return work

    async def _enrich_record(self, client: httpx.AsyncClient, rec: dict[str, Any], spec: RepositoryPlatformSpec) -> None:
        doi = normalize_doi(rec.get("doi"))
        if doi:
            # 1. Crossref DOI enrichment (fills license, dates, abstract, relation.is-preprint-of without overwriting primary).
            cr_item = await self._cached_crossref_doi(client, doi, spec.rate_limit_seconds)
            if cr_item:
                cr_rec = parse_crossref_item(cr_item, spec.repository_id, spec.display_name, "CROSSREF_ENRICHMENT")
                merge_repository_metadata(rec, cr_rec)

            # 2. OpenAlex enrichment (institutional affiliations, ORCIDs, separate published-version PDF URL).
            oa_work = await self._cached_openalex_doi(client, doi, 0.3)
            if oa_work:
                enrich_record_with_openalex(rec, oa_work)

        # 3. Ensure version & canonical ID are always populated.
        canon_id, vtag = extract_version_info(doi=rec.get("doi"), article_url=rec.get("article_url"), explicit_version=rec.get("version"))
        rec["canonical_article_id"] = rec.get("canonical_article_id") or canon_id
        rec["version"] = rec.get("version") or vtag

        # 4. Single non-retrying check on official manuscript URL if not already known Akamai-gated.
        art_url = rec.get("article_url")
        if art_url and "/manuscript/" in art_url:
            if art_url in self._gated_urls:
                if "ARTICLE_PAGE_AKAMAI_GATED" not in rec["validation_warnings"]:
                    rec["validation_warnings"].append("ARTICLE_PAGE_AKAMAI_GATED")
            elif not rec.get("pdf_url"):
                m_ver = re.search(r"/manuscript/\d+\.\d+/v\d+", art_url)
                if m_ver:
                    set_field(rec, "pdf_url", f"{art_url.rstrip('/')}/download", "PREPRINTS_ORG_OFFICIAL_LINK", 0.50)

        assess_preprints_completeness(rec)

    async def lookup_by_doi(self, client: httpx.AsyncClient, doi: str, spec: RepositoryPlatformSpec) -> dict[str, Any] | None:
        norm = normalize_doi(doi)
        if not norm:
            return None
        cr_item = await self._cached_crossref_doi(client, norm, spec.rate_limit_seconds)
        if not cr_item:
            return None
        rec = parse_crossref_item(cr_item, spec.repository_id, spec.display_name, "PREPRINTS_ORG_DOI_LOOKUP")
        rec["publication_type"] = rec.get("publication_type") or "preprint"
        rec["is_open_access"] = True

        # Single check on article landing page (never bypass/retry Akamai!).
        art_url = rec.get("article_url")
        if art_url and art_url not in self._gated_urls:
            html_res = await fetch_public_html(client, art_url, delay=spec.rate_limit_seconds)
            if html_res["gated"] or html_res["status_code"] in (403, 404):
                self._gated_urls.add(art_url)
                rec["validation_warnings"].append("ARTICLE_PAGE_AKAMAI_GATED" if html_res["gated"] else f"ARTICLE_PAGE_HTTP_{html_res['status_code']}")

        await self._enrich_record(client, rec, spec)
        return rec

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        # 0. Direct manuscript URL or DOI input!
        kw_stripped = (query.keyword or "").strip()
        doi_in_kw = normalize_doi(kw_stripped) or (manuscript_url_to_doi(kw_stripped) if "preprints.org/manuscript/" in kw_stripped.lower() else None)
        if doi_in_kw and doi_in_kw.startswith("10.20944/"):
            single = await self.lookup_by_doi(client, doi_in_kw, spec)
            if single:
                return {"strategy_used": "PREPRINTS_ORG_DOI_LOOKUP", "total_available": 1, "records": [single], "status_code": 200}

        collected: list[dict[str, Any]] = []
        seen_by_ver: dict[str, dict[str, Any]] = {}
        sources_used: list[str] = []
        total_avail = 0

        def _register(rec: dict[str, Any], require_kw: bool = True) -> None:
            if require_kw and not matches_keyword_and_filters(rec, query):
                return
            # Preserve distinct versions separately (key includes version DOI!).
            ver_key = (normalize_doi(rec.get("doi")) or rec.get("article_url") or rec.get("title") or "").lower()
            if not ver_key:
                return
            if ver_key in seen_by_ver:
                merge_repository_metadata(seen_by_ver[ver_key], rec)
                return
            seen_by_ver[ver_key] = rec
            collected.append(rec)

        slug = resolve_subject_slug(query.subject, query.keyword)

        # 1. Official Preprints.org subject browse HTML (with visited-page safeguard; stops if ?page=2 repeats!).
        prev_keys: set[str] = set()
        for page_num in (1, 2):
            cache_key = f"{slug}:p{page_num}"
            if cache_key in self._seen_listing_pages:
                html_txt = self._seen_listing_pages[cache_key]
                sub_url = f"https://www.preprints.org/subject/browse/{slug}"
                sub_ok = bool(html_txt)
            else:
                sub_res = await preprints_org_subject_page(client, subject_slug=slug, page=page_num, delay=spec.rate_limit_seconds)
                sub_ok = (sub_res["status_code"] == 200 and bool(sub_res["html"]))
                html_txt = sub_res["html"] if sub_ok else ""
                sub_url = sub_res["url"]
                if sub_ok:
                    self._seen_listing_pages[cache_key] = html_txt
            if not sub_ok:
                break
            parsed_page = parse_preprints_org_subject_html(html_txt, sub_url)
            page_keys = {r.get("doi") or r.get("article_url") or "" for r in parsed_page}
            if page_num > 1 and page_keys and page_keys.issubset(prev_keys):
                # Server ignores ?page=2 (observed live); stop cleanly without re-processing.
                break
            prev_keys |= page_keys
            if page_num == 1 and "SUBJECT_HTML" not in sources_used:
                sources_used.append("SUBJECT_HTML")
            for rec in parsed_page:
                _register(rec, require_kw=True)

        # 2. Official newest RSS 2.0 feed (fetched once — subject RSS aliases to newest.xml!).
        if self._rss_cache is None:
            rss_res = await preprints_org_rss_feed(client, subject_slug="newest", delay=spec.rate_limit_seconds)
            if rss_res["status_code"] == 200 and rss_res["xml"]:
                self._rss_cache = rss_res["xml"]
        if self._rss_cache:
            sources_used.append("RSS_NEWEST")
            for rec in parse_preprints_org_rss_xml(self._rss_cache):
                _register(rec, require_kw=True)

        # 3. Official Europe PMC PPR API (149 neurology hits vs Crossref's 16; includes versionList & ORCIDs!).
        ep_q = build_europe_pmc_query(query, extra_filter='SRC:PPR AND PUBLISHER:"Preprints.org"', open_access_only=False)
        ep = await europe_pmc_search(client, ep_q, page_size=max(query.max_articles, 5), delay=spec.rate_limit_seconds)
        if ep["status_code"] == 200 and ep["results"]:
            sources_used.append("EUROPE_PMC_PPR")
            total_avail = max(total_avail, ep["hit_count"])
            for item in ep["results"]:
                rec = parse_europe_pmc_item(item, spec.repository_id, spec.display_name, "EUROPE_PMC_PPR")
                rec["is_open_access"] = True
                rec["publication_type"] = "preprint"
                attach_europe_pmc_versions(rec, item)
                rec["canonical_article_id"], rec["version"] = extract_version_info(doi=rec.get("doi"), article_url=rec.get("article_url"), explicit_version=rec.get("version"))
                _register(rec, require_kw=True)

        # 4. Official Crossref prefix:10.20944 keyword search (license, dates, published-version links).
        cr = await crossref_works_search(
            client,
            query.keyword,
            prefix=spec.doi_prefix or "10.20944",
            date_from=query.date_from,
            date_to=query.date_to,
            rows=max(query.max_articles, 5),
            delay=spec.rate_limit_seconds,
        )
        if cr["status_code"] == 200 and cr["items"]:
            sources_used.append("CROSSREF_10.20944")
            total_avail = max(total_avail, cr["total"])
            for it in cr["items"]:
                norm_doi = normalize_doi(it.get("DOI"))
                if norm_doi:
                    self._crossref_cache[norm_doi] = it
                rec = parse_crossref_item(it, spec.repository_id, spec.display_name, "CROSSREF_10.20944")
                rec["publication_type"] = rec.get("publication_type") or "preprint"
                rec["is_open_access"] = True
                _register(rec, require_kw=True)

        # Enrich top matching records via cached Crossref + OpenAlex (adds affiliations + published_version_pdf_url!).
        selected = collected[: query.max_articles]
        for rec in selected:
            await self._enrich_record(client, rec, spec)

        strat = "+".join(sources_used) if sources_used else "PREPRINTS_ORG_EMPTY"
        return {
            "strategy_used": strat,
            "total_available": max(total_avail, len(collected)),
            "records": selected,
            "status_code": 200 if selected else (cr.get("status_code") or 200),
        }
