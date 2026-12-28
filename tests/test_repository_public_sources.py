"""Unit tests for public repository API HTTP clients using ``httpx.MockTransport``."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_public_sources import (
    biorxiv_details_search,
    crossref_works_search,
    europe_pmc_search,
    figshare_articles_search,
    ncbi_pmc_esearch,
    osf_preprints_search,
    scielo_articlemeta_identifiers,
    zenodo_records_search,
)


async def _run_clients():
    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "esearch.fcgi" in u:
            return httpx.Response(200, json={"esearchresult": {"count": "5", "idlist": ["101", "102"]}})
        if "europepmc/webservices/rest/search" in u:
            return httpx.Response(200, json={"hitCount": 2, "nextCursorMark": "c2", "resultList": {"result": [{"id": "1"}]}})
        if "api.biorxiv.org" in u:
            return httpx.Response(200, json={"messages": [{"total": 3}], "collection": [{"doi": "10.1101/1"}]})
        if "api.crossref.org" in u:
            return httpx.Response(200, json={"message": {"total-results": 4, "items": [{"DOI": "10.2139/1"}]}})
        if "zenodo.org/api/records" in u:
            return httpx.Response(200, json={"hits": {"total": 7, "hits": [{"id": 1}]}})
        if "api.figshare.com" in u:
            return httpx.Response(200, json=[{"id": 9, "title": "FS"}])
        if "api.osf.io" in u:
            return httpx.Response(500, text="Server Error")
        if "articlemeta.scielo.org" in u:
            return httpx.Response(200, json={"objects": [{"code": "S1", "collection": "scl"}]})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        assert (await ncbi_pmc_esearch(c, "neurology", delay=0))["ids"] == ["101", "102"]
        assert (await europe_pmc_search(c, "neurology", delay=0))["hit_count"] == 2
        assert (await biorxiv_details_search(c, "medrxiv", "2026-01-01", "2026-01-02", delay=0))["total"] == 3
        assert (await crossref_works_search(c, "neurology", prefix="10.2139", delay=0))["total"] == 4
        assert (await zenodo_records_search(c, "neurology", delay=0))["total"] == 7
        assert len((await figshare_articles_search(c, "neurology", delay=0))["items"]) == 1
        assert (await osf_preprints_search(c, delay=0))["status_code"] == 500
        assert (await scielo_articlemeta_identifiers(c, delay=0))["objects"][0]["code"] == "S1"


def main():
    asyncio.run(_run_clients())
    print("PASS: all_8_public_source_clients_mocked")
    print("\nALL 1/1 REPOSITORY PUBLIC SOURCE TESTS PASSED")


if __name__ == "__main__":
    main()
