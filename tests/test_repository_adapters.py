"""Unit tests for all repository adapters using deterministic mocked API calls."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_adapters import REPOSITORY_ADAPTER_REGISTRY, get_repository_adapter
from app.repository_discovery import RepositoryQuery
from app.repository_profiles import resolve_repository_spec

MINI_JATS = "<article><front><article-meta><article-id pub-id-type='doi'>10.1/a</article-id><title-group><article-title>Mock JATS Paper on Neurology</article-title></title-group><contrib-group><contrib contrib-type='author'><name><surname>Lee</surname><given-names>Min</given-names></name></contrib></contrib-group></article-meta></front></article>"


async def _run_all():
    q = RepositoryQuery(keyword="neurology", max_articles=2)

    # PMC adapter -> E-utilities JATS
    with patch("app.repository_adapters.ncbi_pmc_esearch", new=AsyncMock(return_value={"status_code": 200, "count": 1, "ids": ["999"]})), \
         patch("app.repository_adapters.ncbi_pmc_efetch_xml", new=AsyncMock(return_value=MINI_JATS)):
        res = await get_repository_adapter("ncbi_pmc").search(None, resolve_repository_spec("pmc"), q)
        assert res["strategy_used"] == "NCBI_EUTILS_JATS_XML" and len(res["records"]) == 1

    # Europe PMC adapter -> REST + JATS enrichment
    ep_hit = {"status_code": 200, "hit_count": 1, "next_cursor": None, "results": [{"id": "PMC888", "pmcid": "PMC888", "title": "Fallback Title", "doi": "10.1/b", "isOpenAccess": "Y", "authorString": "Min Lee"}]}
    with patch("app.repository_adapters.europe_pmc_search", new=AsyncMock(return_value=ep_hit)), \
         patch("app.repository_adapters.europe_pmc_fulltext_xml", new=AsyncMock(return_value=MINI_JATS)):
        res = await get_repository_adapter("europe_pmc").search(None, resolve_repository_spec("europepmc"), q)
        assert res["records"][0]["title"] == "Mock JATS Paper on Neurology"

    # Cold Spring Harbor (medRxiv/bioRxiv) fallback to Content API when EPMC empty
    with patch("app.repository_adapters.europe_pmc_search", new=AsyncMock(return_value={"status_code": 200, "hit_count": 0, "next_cursor": None, "results": []})), \
         patch("app.repository_adapters.biorxiv_details_search", new=AsyncMock(return_value={"status_code": 200, "total": 1, "collection": [{"title": "Neurology Preprint", "doi": "10.1101/2026.1", "authors": "A. One", "date": "2026-01-01"}]})):
        res = await get_repository_adapter("csh_preprint").search(None, resolve_repository_spec("medrxiv"), q)
        assert res["strategy_used"] == "BIORXIV_CONTENT_API" and len(res["records"]) == 1

    # Preprints.org, JMIR, SSRN -> Crossref mocks
    cr_mock = {"status_code": 200, "total": 1, "items": [{"title": ["CR Paper"], "DOI": "10.2196/1", "author": [{"given": "Ada", "family": "Lovelace"}]}]}
    with patch("app.repository_adapters.crossref_works_search", new=AsyncMock(return_value=cr_mock)):
        for repo_id in ("preprints_org", "jmir_preprints", "ssrn_health"):
            spec = resolve_repository_spec(repo_id)
            res = await get_repository_adapter(spec).search(None, spec, q)
            assert len(res["records"]) == 1

    # Research Square -> EPMC PPR
    with patch("app.repository_adapters.europe_pmc_search", new=AsyncMock(return_value=ep_hit)):
        spec = resolve_repository_spec("researchsquare")
        res = await get_repository_adapter(spec).search(None, spec, q)
        assert res["strategy_used"] == "EUROPE_PMC_PPR"

    # OSF -> falls back to Crossref when OSF v2 returns 500
    with patch("app.repository_adapters.osf_preprints_search", new=AsyncMock(return_value={"status_code": 500, "data": []})), \
         patch("app.repository_adapters.crossref_works_search", new=AsyncMock(return_value=cr_mock)):
        spec = resolve_repository_spec("osf_preprints")
        res = await get_repository_adapter(spec).search(None, spec, q)
        assert res["strategy_used"] == "CROSSREF_PREFIX_API"

    # SciELO -> ArticleMeta fallback when EPMC empty
    with patch("app.repository_adapters.europe_pmc_search", new=AsyncMock(return_value={"status_code": 200, "hit_count": 0, "results": []})), \
         patch("app.repository_adapters.scielo_articlemeta_identifiers", new=AsyncMock(return_value={"status_code": 200, "objects": [{"code": "S123", "collection": "scl"}]})), \
         patch("app.repository_adapters.scielo_articlemeta_detail", new=AsyncMock(return_value={"code": "S123", "article": {"v12": [{"_": "SciELO Paper"}], "v10": [{"n": "Ana", "s": "Lima"}]}})):
        spec = resolve_repository_spec("scielo")
        res = await get_repository_adapter(spec).search(None, spec, q)
        assert res["strategy_used"] == "SCIELO_ARTICLEMETA_API" and res["records"][0]["title"] == "SciELO Paper"

    # F1000 / Wellcome -> shared adapter
    with patch("app.repository_adapters.europe_pmc_search", new=AsyncMock(return_value=ep_hit)), \
         patch("app.repository_adapters.europe_pmc_fulltext_xml", new=AsyncMock(return_value=MINI_JATS)):
        for rid in ("f1000research", "wellcome_open_research"):
            spec = resolve_repository_spec(rid)
            res = await get_repository_adapter(spec).search(None, spec, q)
            assert len(res["records"]) == 1

    # Zenodo & Figshare
    with patch("app.repository_adapters.zenodo_records_search", new=AsyncMock(return_value={"status_code": 200, "total": 1, "hits": [{"id": 1, "metadata": {"title": "Z Paper", "access_right": "open", "creators": [{"name": "A, B"}]}}]})):
        res = await get_repository_adapter("zenodo").search(None, resolve_repository_spec("zenodo"), q)
        assert res["records"][0]["title"] == "Z Paper"
    with patch("app.repository_adapters.figshare_articles_search", new=AsyncMock(return_value={"status_code": 200, "items": [{"id": 2, "title": "F Paper"}]})), \
         patch("app.repository_adapters.figshare_article_detail", new=AsyncMock(return_value={"id": 2, "title": "F Paper Full", "authors": [{"full_name": "Kim Park"}]})):
        res = await get_repository_adapter("figshare").search(None, resolve_repository_spec("figshare"), q)
        assert res["records"][0]["title"] == "F Paper Full"

    assert len(REPOSITORY_ADAPTER_REGISTRY) == 12


def main():
    asyncio.run(_run_all())
    print("PASS: all_12_reusable_repository_adapters_mocked")
    print("\nALL 1/1 REPOSITORY ADAPTER TEST SUITES PASSED")


if __name__ == "__main__":
    main()
