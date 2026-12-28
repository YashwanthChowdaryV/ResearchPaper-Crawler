"""Reusable adapters for all 15 medical repositories and preprint servers.

Consolidates the 15 target platforms into 10 clean, reusable adapters:
  1. NcbiPmcAdapter                 (pmc.ncbi.nlm.nih.gov & www.ncbi.nlm.nih.gov/pmc/)
  2. EuropePmcAdapter               (europepmc.org)
  3. ColdSpringHarborPreprintAdapter(medrxiv.org & biorxiv.org)
  4. PreprintsOrgAdapter            (preprints.org)
  5. ResearchSquareAdapter          (researchsquare.com)
  6. OsfPreprintsAdapter            (osf.io/preprints/)
  7. JmirPreprintsAdapter           (jmir.org/preprints/)
  8. ScieloAdapter                  (scielo.org/en/)
  9. F1000PlatformAdapter           (f1000research.com & wellcomeopenresearch.org)
 10. SsrnAdapter                    (ssrn.com/index.cfm/en/health/)
 11. ZenodoAdapter                  (zenodo.org)
 12. FigshareAdapter                (figshare.com)
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from app.repository_discovery import (
    RepositoryQuery,
    build_europe_pmc_query,
    build_ncbi_pmc_query,
    matches_keyword_and_filters,
    paginate_limit,
)
from app.repository_metadata import extract_version_info, normalize_doi, set_field
from app.repository_parser import (
    merge_repository_metadata,
    parse_article_html_enrichment,
    parse_biorxiv_item,
    parse_crossref_item,
    parse_europe_pmc_item,
    parse_figshare_article,
    parse_jats_article_set,
    parse_jats_to_repository_record,
    parse_osf_preprint,
    parse_preprints_org_rss_xml,
    parse_preprints_org_subject_html,
    parse_scielo_articlemeta_item,
    parse_zenodo_hit,
)
from app.repository_profiles import RepositoryPlatformSpec, resolve_repository_spec
from app.repository_public_sources import (
    biorxiv_details_search,
    crossref_work_by_doi,
    crossref_works_search,
    europe_pmc_fulltext_xml,
    europe_pmc_search,
    fetch_public_html,
    figshare_article_detail,
    figshare_articles_search,
    ncbi_pmc_efetch_xml,
    ncbi_pmc_esearch,
    osf_preprints_search,
    preprints_org_rss_feed,
    preprints_org_subject_page,
    scielo_articlemeta_detail,
    scielo_articlemeta_identifiers,
    zenodo_records_search,
)


class BaseRepositoryAdapter:
    name: str = "base_repository"

    async def search(
        self,
        client: httpx.AsyncClient,
        spec: RepositoryPlatformSpec,
        query: RepositoryQuery,
    ) -> dict[str, Any]:
        raise NotImplementedError


class NcbiPmcAdapter(BaseRepositoryAdapter):
    """Canonical adapter shared by both ``pmc.ncbi.nlm.nih.gov`` and ``ncbi.nlm.nih.gov/pmc/``."""

    name = "ncbi_pmc"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        term = build_ncbi_pmc_query(query)
        es = await ncbi_pmc_esearch(client, term, retmax=query.max_articles, delay=spec.rate_limit_seconds)
        if es["status_code"] != 200 or not es["ids"]:
            # Fallback cleanly to Europe PMC OA query when E-utilities fails or returns empty.
            ep_q = build_europe_pmc_query(query, open_access_only=True)
            ep = await europe_pmc_search(client, ep_q, page_size=query.max_articles, delay=spec.rate_limit_seconds)
            recs = [parse_europe_pmc_item(it, repository_id="pmc", repository_name=spec.display_name, source_strategy="EUROPE_PMC_FALLBACK") for it in ep["results"][:query.max_articles]]
            return {"strategy_used": "EUROPE_PMC_FALLBACK", "total_available": ep["hit_count"], "records": recs, "status_code": ep["status_code"]}

        xml_bundle = await ncbi_pmc_efetch_xml(client, es["ids"][:query.max_articles], delay=spec.rate_limit_seconds)
        records: list[dict[str, Any]] = []
        if xml_bundle:
            articles_xml = parse_jats_article_set(xml_bundle)
            for idx, art_xml in enumerate(articles_xml[:query.max_articles]):
                raw_id = es["ids"][idx] if idx < len(es["ids"]) else None
                ext = {"pmcid": f"PMC{raw_id}"} if raw_id else {}
                rec = parse_jats_to_repository_record(
                    art_xml,
                    repository_id="pmc",
                    repository_name=spec.display_name,
                    source_strategy="NCBI_EUTILS_JATS_XML",
                    external_ids=ext,
                )
                records.append(rec)
        return {"strategy_used": "NCBI_EUTILS_JATS_XML", "total_available": es["count"], "records": records, "status_code": es["status_code"]}


class EuropePmcAdapter(BaseRepositoryAdapter):
    name = "europe_pmc"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        ep_q = build_europe_pmc_query(query, open_access_only=True)
        records: list[dict[str, Any]] = []
        cursor = "*"
        total = 0
        status_code = 200
        while len(records) < query.max_articles:
            batch_sz = paginate_limit(len(records), query.max_articles, 25)
            ep = await europe_pmc_search(client, ep_q, page_size=batch_sz, cursor_mark=cursor, delay=spec.rate_limit_seconds)
            status_code = ep["status_code"]
            total = ep["hit_count"]
            if status_code != 200 or not ep["results"]:
                break
            for item in ep["results"]:
                if len(records) >= query.max_articles:
                    break
                rec = parse_europe_pmc_item(item, repository_id="europepmc", repository_name=spec.display_name)
                # Enrich with full JATS XML when PMCID is available (preserves author emails & affiliations).
                pmcid = (rec.get("external_ids") or {}).get("pmcid")
                if pmcid and query.extract_metadata:
                    xml_text = await europe_pmc_fulltext_xml(client, pmcid, delay=spec.rate_limit_seconds)
                    if xml_text:
                        xml_rec = parse_jats_to_repository_record(
                            xml_text,
                            repository_id="europepmc",
                            repository_name=spec.display_name,
                            source_strategy="EUROPE_PMC_JATS_XML",
                            article_url=rec.get("article_url"),
                            pdf_url=rec.get("pdf_url"),
                            external_ids=rec.get("external_ids"),
                        )
                        if xml_rec.get("title") and xml_rec.get("authors"):
                            rec = xml_rec
                records.append(rec)
            nxt = ep.get("next_cursor")
            if not nxt or nxt == cursor:
                break
            cursor = nxt
        return {"strategy_used": "EUROPE_PMC_REST_JATS_XML", "total_available": total, "records": records, "status_code": status_code}


class ColdSpringHarborPreprintAdapter(BaseRepositoryAdapter):
    """Shared adapter for medRxiv and bioRxiv (keyword search via Europe PMC PPR + official Content API)."""

    name = "csh_preprint"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        server = (spec.extra or {}).get("server") or spec.repository_id
        pub_label = "medRxiv" if server == "medrxiv" else "bioRxiv"
        ep_q = build_europe_pmc_query(query, extra_filter=f'SRC:PPR AND PUBLISHER:"{pub_label}"', open_access_only=False)
        ep = await europe_pmc_search(client, ep_q, page_size=query.max_articles, delay=spec.rate_limit_seconds)
        if ep["status_code"] == 200 and ep["results"]:
            recs = []
            for item in ep["results"][:query.max_articles]:
                rec = parse_europe_pmc_item(item, repository_id=server, repository_name=pub_label, source_strategy="EUROPE_PMC_PPR")
                rec["is_open_access"] = True
                rec["publication_type"] = "preprint"
                if rec.get("doi") and not rec.get("pdf_url"):
                    rec["pdf_url"] = f"https://www.{server}.org/content/{rec['doi']}v1.full.pdf"
                recs.append(rec)
            return {"strategy_used": "EUROPE_PMC_PPR", "total_available": ep["hit_count"], "records": recs, "status_code": 200}

        # Fallback: official Cold Spring Harbor date-range API with keyword post-filtering.
        d_from, d_to = query.effective_date_range(default_days=14)
        api_res = await biorxiv_details_search(client, server, d_from, d_to, cursor=0, delay=spec.rate_limit_seconds)
        recs = []
        for item in api_res["collection"]:
            rec = parse_biorxiv_item(item, server=server)
            if matches_keyword_and_filters(rec, query):
                recs.append(rec)
                if len(recs) >= query.max_articles:
                    break
        return {"strategy_used": "BIORXIV_CONTENT_API", "total_available": api_res["total"], "records": recs, "status_code": api_res["status_code"]}


class PreprintsOrgAdapter(BaseRepositoryAdapter):
    """Multi-source Preprints.org adapter (respects robots.txt Disallow: /search* & Akamai gates).

    Sources combined cleanly with field-level provenance:
      1. Direct DOI lookup (``10.20944/...``) or manuscript URL input (``/manuscript/YYYYMM.NNNN/vN``)
      2. Official server-rendered subject browse HTML (``/subject/browse/medicine-and-pharmacology``)
      3. Official RSS 2.0 feeds (``/rss/medicine-and-pharmacology.xml`` & ``/rss/newest.xml``)
      4. Crossref REST API (``prefix:10.20944``) for keyword search & enrichment (never overwrites better HTML/RSS fields)
      5. Europe PMC PPR fallback if all else is empty
    """

    name = "preprints_org"

    async def lookup_by_doi(self, client: httpx.AsyncClient, doi: str, spec: RepositoryPlatformSpec) -> dict[str, Any] | None:
        norm = normalize_doi(doi)
        if not norm:
            return None
        cr_item = await crossref_work_by_doi(client, norm, delay=spec.rate_limit_seconds)
        if not cr_item:
            return None
        rec = parse_crossref_item(cr_item, spec.repository_id, spec.display_name, "PREPRINTS_ORG_CROSSREF_DOI")
        rec["publication_type"] = rec.get("publication_type") or "preprint"
        rec["is_open_access"] = True
        art_url = rec.get("article_url")
        if art_url:
            html_res = await fetch_public_html(client, art_url, delay=spec.rate_limit_seconds)
            if html_res["html"]:
                hm = parse_article_html_enrichment(html_res["html"], html_res["final_url"])
                if hm.get("pdf_url"):
                    set_field(rec, "pdf_url", hm["pdf_url"], "PREPRINTS_ORG_HTML", 0.96, overwrite=True)
                if hm.get("supplementary_files"):
                    rec["supplementary_files"] = hm["supplementary_files"]
            elif html_res["gated"]:
                rec["validation_warnings"].append("ARTICLE_PAGE_AKAMAI_GATED")
                # Record candidate official download URL without bypassing Akamai; PDF handler will validate honestly.
                if not rec.get("pdf_url"):
                    set_field(rec, "pdf_url", f"{art_url.rstrip('/')}/download", "PREPRINTS_ORG_OFFICIAL_LINK", 0.50)
        return rec

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        # 1. Direct DOI lookup when keyword itself is a Preprints.org DOI.
        doi_in_kw = normalize_doi(query.keyword)
        if doi_in_kw and doi_in_kw.startswith("10.20944/"):
            single = await self.lookup_by_doi(client, doi_in_kw, spec)
            if single:
                return {"strategy_used": "PREPRINTS_ORG_DOI_LOOKUP", "total_available": 1, "records": [single], "status_code": 200}

        collected: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        sources_used: list[str] = []

        def _add_if_relevant(rec: dict[str, Any], require_kw: bool = True) -> None:
            if require_kw and not matches_keyword_and_filters(rec, query):
                return
            key = rec.get("doi") or rec.get("article_url") or rec.get("title") or ""
            if key in seen_keys:
                # Enrich existing record without overwriting stronger fields.
                for existing in collected:
                    if (existing.get("doi") or existing.get("article_url") or existing.get("title")) == key:
                        merge_repository_metadata(existing, rec)
                        break
                return
            seen_keys.add(key)
            collected.append(rec)

        # 2. Official server-rendered subject browse HTML (medicine-and-pharmacology).
        subj_slug = "medicine-and-pharmacology"
        if query.subject:
            s_low = query.subject.strip().lower()
            if "bio" in s_low or "life" in s_low or "neuro" in s_low:
                subj_slug = "biology-and-life-sciences"
        sub_res = await preprints_org_subject_page(client, subject_slug=subj_slug, page=1, delay=spec.rate_limit_seconds)
        if sub_res["status_code"] == 200 and sub_res["html"]:
            sources_used.append("SUBJECT_HTML")
            for rec in parse_preprints_org_subject_html(sub_res["html"], sub_res["url"]):
                _add_if_relevant(rec, require_kw=True)

        # 3. Official RSS 2.0 feed (newest / subject-specific).
        rss_res = await preprints_org_rss_feed(client, subject_slug=subj_slug, delay=spec.rate_limit_seconds)
        if rss_res["status_code"] == 200 and rss_res["xml"]:
            sources_used.append("RSS")
            for rec in parse_preprints_org_rss_xml(rss_res["xml"]):
                _add_if_relevant(rec, require_kw=True)

        # 4. Crossref prefix:10.20944 keyword search (reliable historical coverage & DOI/version/relation metadata).
        cr = await crossref_works_search(
            client,
            query.keyword,
            prefix=spec.doi_prefix or "10.20944",
            date_from=query.date_from,
            date_to=query.date_to,
            rows=max(query.max_articles, 5),
            delay=spec.rate_limit_seconds,
        )
        total_avail = cr.get("total", 0)
        if cr["status_code"] == 200 and cr["items"]:
            sources_used.append("CROSSREF_10.20944")
            for it in cr["items"]:
                rec = parse_crossref_item(it, spec.repository_id, spec.display_name, "PREPRINTS_ORG_MULTISOURCE")
                rec["publication_type"] = rec.get("publication_type") or "preprint"
                rec["is_open_access"] = True
                # Only accept records that genuinely match the keyword in title/abstract/keywords.
                _add_if_relevant(rec, require_kw=True)

        # Enrich top matches with official HTML when accessible (never bypassing Akamai!).
        for rec in collected[:query.max_articles]:
            art_url = rec.get("article_url")
            if art_url and "/manuscript/" in art_url:
                html_res = await fetch_public_html(client, art_url, delay=spec.rate_limit_seconds)
                if html_res["html"]:
                    hm = parse_article_html_enrichment(html_res["html"], html_res["final_url"])
                    if hm.get("pdf_url"):
                        set_field(rec, "pdf_url", hm["pdf_url"], "PREPRINTS_ORG_HTML", 0.96, overwrite=True)
                    if hm.get("supplementary_files"):
                        rec["supplementary_files"] = hm["supplementary_files"]
                elif html_res["gated"]:
                    if "ARTICLE_PAGE_AKAMAI_GATED" not in rec["validation_warnings"]:
                        rec["validation_warnings"].append("ARTICLE_PAGE_AKAMAI_GATED")
                    if not rec.get("pdf_url"):
                        # Expose official /download URL so PDF handler records exact Akamai block honestly.
                        m_ver = re.search(r"/manuscript/\d+\.\d+/v\d+", art_url)
                        if m_ver:
                            set_field(rec, "pdf_url", f"{art_url.rstrip('/')}/download", "PREPRINTS_ORG_OFFICIAL_LINK", 0.50)

        if collected:
            strat = "+".join(sources_used) if sources_used else "PREPRINTS_ORG_MULTISOURCE"
            return {"strategy_used": strat, "total_available": max(total_avail, len(collected)), "records": collected[:query.max_articles], "status_code": 200}

        # 5. Europe PMC PPR fallback.
        ep_q = build_europe_pmc_query(query, extra_filter='SRC:PPR AND PUBLISHER:"Preprints.org"', open_access_only=False)
        ep = await europe_pmc_search(client, ep_q, page_size=query.max_articles, delay=spec.rate_limit_seconds)
        recs = [parse_europe_pmc_item(it, spec.repository_id, spec.display_name, "EUROPE_PMC_PPR") for it in ep["results"][:query.max_articles]]
        return {"strategy_used": "EUROPE_PMC_PPR", "total_available": ep["hit_count"], "records": recs, "status_code": ep["status_code"]}


class ResearchSquareAdapter(BaseRepositoryAdapter):
    name = "research_square"

    async def _enrich_html(self, client: httpx.AsyncClient, rec: dict[str, Any], spec: RepositoryPlatformSpec) -> None:
        doi = rec.get("doi")
        art_url = rec.get("article_url")
        if not art_url and doi and "rs." in doi:
            m = re.search(r"rs-(\d+)(?:/(v\d+))?", doi, re.I)
            if m:
                art_url = f"https://www.researchsquare.com/article/rs-{m.group(1)}/{m.group(2) or 'v1'}"
        elif doi and "10.21203/" in doi:
            m = re.search(r"(rs-\d+)/(v\d+)", doi, re.I)
            if m:
                art_url = f"https://www.researchsquare.com/article/{m.group(1)}/{m.group(2)}"
        if not art_url or "researchsquare.com" not in art_url:
            return
        html_res = await fetch_public_html(client, art_url, delay=spec.rate_limit_seconds)
        if not html_res["html"]:
            return
        hm = parse_article_html_enrichment(html_res["html"], html_res["final_url"])
        set_field(rec, "article_url", html_res["final_url"], "RESEARCH_SQUARE_HTML", 0.96, overwrite=True)
        if hm.get("pdf_url"):
            set_field(rec, "pdf_url", hm["pdf_url"], "RESEARCH_SQUARE_HTML", 0.96, overwrite=True)
        if hm.get("supplementary_files"):
            rec["supplementary_files"] = list(dict.fromkeys(list(rec.get("supplementary_files") or []) + hm["supplementary_files"]))
        if hm.get("title") and not rec.get("title"):
            set_field(rec, "title", hm["title"], "HTML_CITATION", 0.95)
        if hm.get("authors") and not rec.get("authors"):
            set_field(rec, "authors", [{"name": nm, "author_order": i + 1, "source": "HTML_CITATION", "affiliations": []} for i, nm in enumerate(hm["authors"])], "HTML_CITATION", 0.94)
        canon_id, vtag = extract_version_info(doi=rec.get("doi"), article_url=rec.get("article_url"))
        rec["canonical_article_id"] = canon_id or rec.get("canonical_article_id")
        rec["version"] = vtag or rec.get("version")

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        ep_q = build_europe_pmc_query(query, extra_filter='SRC:PPR AND PUBLISHER:"Research Square"', open_access_only=False)
        ep = await europe_pmc_search(client, ep_q, page_size=query.max_articles, delay=spec.rate_limit_seconds)
        if ep["status_code"] == 200 and ep["results"]:
            recs = [parse_europe_pmc_item(it, spec.repository_id, spec.display_name, "EUROPE_PMC_PPR+HTML") for it in ep["results"][:query.max_articles]]
            for r in recs:
                r["publication_type"] = "preprint"
                r["is_open_access"] = True
                await self._enrich_html(client, r, spec)
            return {"strategy_used": "EUROPE_PMC_PPR+HTML", "total_available": ep["hit_count"], "records": recs, "status_code": 200}

        cr = await crossref_works_search(client, query.keyword, prefix=spec.doi_prefix or "10.21203", rows=query.max_articles, delay=spec.rate_limit_seconds)
        recs = [parse_crossref_item(it, spec.repository_id, spec.display_name, "CROSSREF_PREFIX_API+HTML") for it in cr["items"][:query.max_articles]]
        for r in recs:
            await self._enrich_html(client, r, spec)
        return {"strategy_used": "CROSSREF_PREFIX_API+HTML", "total_available": cr["total"], "records": recs, "status_code": cr["status_code"]}


class OsfPreprintsAdapter(BaseRepositoryAdapter):
    name = "osf_preprints"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        osf = await osf_preprints_search(client, page_size=min(25, max(query.max_articles, 10)), delay=spec.rate_limit_seconds)
        if osf["status_code"] == 200 and osf["data"]:
            recs = []
            for item in osf["data"]:
                rec = parse_osf_preprint(item)
                if matches_keyword_and_filters(rec, query):
                    recs.append(rec)
                    if len(recs) >= query.max_articles:
                        break
            if recs:
                return {"strategy_used": "OSF_V2_API", "total_available": len(recs), "records": recs, "status_code": 200}

        # Fallback when OSF v2 returns HTTP 500 or has no matching items on page 1.
        cr = await crossref_works_search(client, query.keyword, prefix=spec.doi_prefix or "10.31234", rows=query.max_articles, delay=spec.rate_limit_seconds)
        recs = [parse_crossref_item(it, spec.repository_id, spec.display_name, "CROSSREF_PREFIX_API") for it in cr["items"][:query.max_articles]]
        for r in recs:
            r["publication_type"] = r.get("publication_type") or "preprint"
            r["is_open_access"] = True
        return {"strategy_used": "CROSSREF_PREFIX_API", "total_available": cr["total"], "records": recs, "status_code": cr["status_code"]}


class JmirPreprintsAdapter(BaseRepositoryAdapter):
    name = "jmir_preprints"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        # preprints.jmir.org returns HTTP 202 challenge; use official Crossref posted-content API.
        cr = await crossref_works_search(
            client,
            query.keyword,
            prefix=spec.doi_prefix or "10.2196",
            work_type="posted-content",
            date_from=query.date_from,
            date_to=query.date_to,
            rows=query.max_articles,
            delay=spec.rate_limit_seconds,
        )
        recs = [parse_crossref_item(it, spec.repository_id, spec.display_name, "CROSSREF_PREFIX_POSTED_CONTENT") for it in cr["items"][:query.max_articles]]
        for r in recs:
            r["is_open_access"] = True
        return {"strategy_used": "CROSSREF_PREFIX_POSTED_CONTENT", "total_available": cr["total"], "records": recs, "status_code": cr["status_code"]}


class ScieloAdapter(BaseRepositoryAdapter):
    name = "scielo"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        # search.scielo.org returns HTTP 403; use keyword-filtered Crossref prefix 10.1590
        # (FapUNIFESP/SciELO) — never return unrelated ArticleMeta records as keyword matches.
        cr = await crossref_works_search(
            client,
            query.keyword,
            prefix="10.1590",
            date_from=query.date_from,
            date_to=query.date_to,
            rows=max(query.max_articles, 5),
            delay=spec.rate_limit_seconds,
        )
        if cr["status_code"] == 200 and cr["items"]:
            recs: list[dict[str, Any]] = []
            for it in cr["items"]:
                rec = parse_crossref_item(it, spec.repository_id, spec.display_name, "CROSSREF_SCIELO_10.1590")
                if matches_keyword_and_filters(rec, query):
                    recs.append(rec)
                    if len(recs) >= query.max_articles:
                        break
            if recs:
                return {"strategy_used": "CROSSREF_SCIELO_10.1590", "total_available": cr["total"], "records": recs, "status_code": 200}

        # Fallback: Europe PMC OA filter, strictly keyword-checked.
        ep_q = build_europe_pmc_query(query, extra_filter='IN_EPMC:y AND JOURNAL:"SciELO"', open_access_only=True)
        ep = await europe_pmc_search(client, ep_q, page_size=query.max_articles, delay=spec.rate_limit_seconds)
        if ep["status_code"] == 200 and ep["results"]:
            recs = [parse_europe_pmc_item(it, spec.repository_id, spec.display_name, "EUROPE_PMC_FALLBACK") for it in ep["results"][:query.max_articles]]
            return {"strategy_used": "EUROPE_PMC_FALLBACK", "total_available": ep["hit_count"], "records": recs, "status_code": 200}

        # ArticleMeta lacks keyword search — only return items when they genuinely match the keyword.
        ids_res = await scielo_articlemeta_identifiers(client, limit=min(10, query.max_articles), delay=spec.rate_limit_seconds)
        matched_recs = []
        for obj in ids_res["objects"][:query.max_articles]:
            code = obj.get("code")
            coll = obj.get("collection") or "scl"
            if not code:
                continue
            detail = await scielo_articlemeta_detail(client, code, collection=coll, delay=spec.rate_limit_seconds)
            if detail:
                rec = parse_scielo_articlemeta_item(detail)
                if matches_keyword_and_filters(rec, query):
                    matched_recs.append(rec)
        return {"strategy_used": "SCIELO_ARTICLEMETA_FILTERED", "total_available": len(matched_recs), "records": matched_recs, "status_code": ids_res["status_code"]}


class F1000PlatformAdapter(BaseRepositoryAdapter):
    """Shared adapter for F1000Research and Wellcome Open Research via Europe PMC JATS XML + publisher PDF."""

    name = "f1000_platform"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        journal_q = (spec.extra or {}).get("epmc_journal") or spec.display_name
        ep_q = build_europe_pmc_query(query, extra_filter=f'JOURNAL:"{journal_q}"', open_access_only=True)
        ep = await europe_pmc_search(client, ep_q, page_size=query.max_articles, delay=spec.rate_limit_seconds)
        records: list[dict[str, Any]] = []
        for item in ep["results"][:query.max_articles]:
            rec = parse_europe_pmc_item(item, repository_id=spec.repository_id, repository_name=spec.display_name, source_strategy="EUROPE_PMC_REST")
            pmcid = (rec.get("external_ids") or {}).get("pmcid")
            if pmcid and query.extract_metadata:
                xml_text = await europe_pmc_fulltext_xml(client, pmcid, delay=spec.rate_limit_seconds)
                if xml_text:
                    xml_rec = parse_jats_to_repository_record(
                        xml_text,
                        repository_id=spec.repository_id,
                        repository_name=spec.display_name,
                        source_strategy="EUROPE_PMC_JATS_XML",
                        article_url=rec.get("article_url"),
                        pdf_url=rec.get("pdf_url"),
                        external_ids=rec.get("external_ids"),
                    )
                    if xml_rec.get("title") and xml_rec.get("authors"):
                        rec = xml_rec
            # Resolve publisher DOI page to capture verified direct PDF link (instead of 403 EPMC ?pdf=render).
            if rec.get("doi"):
                html_res = await fetch_public_html(client, f"https://doi.org/{rec['doi']}", delay=spec.rate_limit_seconds)
                if html_res["html"]:
                    hm = parse_article_html_enrichment(html_res["html"], html_res["final_url"])
                    if hm.get("pdf_url"):
                        set_field(rec, "pdf_url", hm["pdf_url"], "PUBLISHER_HTML_CITATION", 0.96, overwrite=True)
                    if hm.get("xml_url") and not rec.get("xml_url"):
                        rec["xml_url"] = hm["xml_url"]
                    if hm.get("version_number"):
                        rec["version"] = f"v{str(hm['version_number']).lstrip('v')}"
                    if hm.get("related_dois"):
                        rec["external_ids"]["related_dois"] = hm["related_dois"]
                    canon_id, vtag = extract_version_info(doi=rec.get("doi"), article_url=html_res["final_url"], explicit_version=rec.get("version"))
                    rec["canonical_article_id"] = canon_id or rec.get("canonical_article_id")
                    rec["version"] = vtag or rec.get("version")
            records.append(rec)
        return {"strategy_used": "EUROPE_PMC_REST_JATS_XML+HTML", "total_available": ep["hit_count"], "records": records, "status_code": ep["status_code"]}


class SsrnAdapter(BaseRepositoryAdapter):
    name = "ssrn"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        # ssrn.com returns HTTP 403; use Crossref prefix 10.2139 (metadata-only, no restricted PDF download).
        cr = await crossref_works_search(
            client,
            query.keyword,
            prefix=spec.doi_prefix or "10.2139",
            date_from=query.date_from,
            date_to=query.date_to,
            rows=query.max_articles,
            delay=spec.rate_limit_seconds,
        )
        recs = [parse_crossref_item(it, spec.repository_id, spec.display_name, "CROSSREF_METADATA_ONLY") for it in cr["items"][:query.max_articles]]
        return {"strategy_used": "CROSSREF_METADATA_ONLY", "total_available": cr["total"], "records": recs, "status_code": cr["status_code"]}


class ZenodoAdapter(BaseRepositoryAdapter):
    name = "zenodo"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        term = f"{query.keyword} {query.subject}".strip() if query.subject else query.keyword
        zn = await zenodo_records_search(client, term, size=query.max_articles, page=1, delay=spec.rate_limit_seconds)
        recs = [parse_zenodo_hit(hit) for hit in zn["hits"][:query.max_articles]]
        return {"strategy_used": "ZENODO_REST_API", "total_available": zn["total"], "records": recs, "status_code": zn["status_code"]}


class FigshareAdapter(BaseRepositoryAdapter):
    name = "figshare"

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        term = f"{query.keyword} {query.subject}".strip() if query.subject else query.keyword
        # Prefer preprints (item_type=12) over figure supplements / datasets.
        fs = await figshare_articles_search(client, term, page_size=query.max_articles, page=1, item_type=12, delay=spec.rate_limit_seconds)
        if not fs["items"]:
            fs = await figshare_articles_search(client, term, page_size=query.max_articles, page=1, delay=spec.rate_limit_seconds)
        records: list[dict[str, Any]] = []
        for item in fs["items"][:query.max_articles]:
            detail = await figshare_article_detail(client, item["id"], delay=spec.rate_limit_seconds) if item.get("id") else None
            records.append(parse_figshare_article(detail or item))
        return {"strategy_used": "FIGSHARE_REST_API_PREPRINT", "total_available": len(fs["items"]), "records": records, "status_code": fs["status_code"]}


REPOSITORY_ADAPTER_REGISTRY: dict[str, BaseRepositoryAdapter] = {
    "ncbi_pmc": NcbiPmcAdapter(),
    "europe_pmc": EuropePmcAdapter(),
    "csh_preprint": ColdSpringHarborPreprintAdapter(),
    "preprints_org": PreprintsOrgAdapter(),
    "research_square": ResearchSquareAdapter(),
    "osf_preprints": OsfPreprintsAdapter(),
    "jmir_preprints": JmirPreprintsAdapter(),
    "scielo": ScieloAdapter(),
    "f1000_platform": F1000PlatformAdapter(),
    "ssrn": SsrnAdapter(),
    "zenodo": ZenodoAdapter(),
    "figshare": FigshareAdapter(),
}


def get_repository_adapter(spec_or_key: RepositoryPlatformSpec | str) -> BaseRepositoryAdapter:
    key = spec_or_key.adapter_key if isinstance(spec_or_key, RepositoryPlatformSpec) else str(spec_or_key)
    if key == "preprints_org":
        # Dedicated Stage 3 deep adapter (lazy import avoids circular reference).
        from app.preprints_org_adapter import PreprintsOrgDeepAdapter
        if not isinstance(REPOSITORY_ADAPTER_REGISTRY.get("preprints_org"), PreprintsOrgDeepAdapter):
            REPOSITORY_ADAPTER_REGISTRY["preprints_org"] = PreprintsOrgDeepAdapter()
        return REPOSITORY_ADAPTER_REGISTRY["preprints_org"]
    if key not in REPOSITORY_ADAPTER_REGISTRY:
        spec = resolve_repository_spec(key)
        if spec:
            return get_repository_adapter(spec.adapter_key)
        raise ValueError(f"Unsupported repository adapter: {key}")
    return REPOSITORY_ADAPTER_REGISTRY[key]
