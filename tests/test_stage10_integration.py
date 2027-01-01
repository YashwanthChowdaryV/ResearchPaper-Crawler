"""Stage 10 integration tests for PublisherCrawler public-API fallback dispatch."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.publisher_crawler import PublisherCrawler


def test_plos_403_falls_back_to_plos_api_jats():
    async def run():
        async def fake_get(self, url, **kw):
            return httpx.Response(403, text="Forbidden", request=httpx.Request("GET", url))

        fake_plos = {
            "status": 200,
            "hit_count": 42,
            "records": [{
                "platform": "publisher",
                "source_strategy": "PLOS_API_JATS_XML",
                "title": "PLOS Depression Trial",
                "title_source": "JATS_XML",
                "authors": [{"name": "Jane Doe", "email": "j.doe@example.edu"}],
                "emails": ["j.doe@example.edu"],
                "doi": "10.1371/journal.pone.0300001",
            }],
        }
        with patch.object(PublisherCrawler, "_get", fake_get), patch(
            "app.publisher_crawler.fetch_plos_articles", return_value=fake_plos
        ):
            async with PublisherCrawler(delay_seconds=0.0) as crawler:
                res = await crawler.crawl("https://plos.org/", keyword="depression", max_pdfs=1, persist_to_firestore=False)
                assert res["support_status"] == "FULL_EXTRACTION"
                assert res["source_strategy"] == "PLOS_API_JATS_XML"
                assert res["discovered_article_count"] == 42
                assert res["results"][0]["title"] == "PLOS Depression Trial"

                # When disabled, must remain strictly empty/blocked.
                res_off = await crawler.crawl(
                    "https://plos.org/",
                    keyword="depression",
                    max_pdfs=1,
                    persist_to_firestore=False,
                    enable_public_api_fallback=False,
                )
                assert res_off["results"] == []
                assert res_off["diagnostics"]["failure_category"] == "HTTP_403_BLOCKED"

    asyncio.run(run())


def test_viamedica_bc_php_falls_back_to_oai_pmh():
    async def run():
        async def fake_get(self, url, **kw):
            if "issue/archive" in url:
                html = '<a href="/child_neurology/article/view/110351">Art</a>'
                return httpx.Response(200, text=html, request=httpx.Request("GET", url))
            return httpx.Response(
                200,
                text="<html><title>Browser verification</title></html>",
                request=httpx.Request("GET", "https://journals.viamedica.pl/bc.php?target=1"),
            )

        fake_oai = {
            "status": 200,
            "count": 1,
            "records": [{
                "platform": "publisher",
                "source_strategy": "OAI_PMH_DC",
                "title": "Pediatric Neurology Cohort",
                "title_source": "OAI_PMH_DC",
                "authors": [{"name": "Anna Kowalska", "author_order": 1}],
                "doi": "10.5603/cnne.110351",
            }],
        }
        with patch.object(PublisherCrawler, "_get", fake_get), patch(
            "app.publisher_crawler.fetch_oai_pmh_records", return_value=fake_oai
        ):
            async with PublisherCrawler(delay_seconds=0.0) as crawler:
                res = await crawler.crawl(
                    "https://journals.viamedica.pl/child_neurology/issue/archive",
                    max_pages=1,
                    max_pdfs=1,
                    persist_to_firestore=False,
                    download_pdfs=False,
                )
                assert res["support_status"] == "PARTIAL_EXTRACTION"
                assert res["source_strategy"] == "OAI_PMH_DC"
                assert res["results"][0]["doi"] == "10.5603/cnne.110351"

    asyncio.run(run())


def test_cureus_and_hogrefe_public_fallbacks():
    async def run():
        async def fake_cf(self, url, **kw):
            return httpx.Response(403, text="<html><title>Just a moment...</title></html>", request=httpx.Request("GET", url))

        fake_epmc = {
            "status": 200,
            "hit_count": 1000,
            "records": [{
                "source_strategy": "EUROPE_PMC_METADATA",
                "title": "Cureus Clinical Case",
                "authors": [{"name": "John Smith"}],
                "doi": "10.7759/cureus.1",
            }],
        }
        fake_cr = {
            "status": 200,
            "total_results": 1302,
            "records": [{
                "source_strategy": "CROSSREF_METADATA",
                "title": "European Psychology Review",
                "authors": [{"name": "Maria Weber"}],
                "doi": "10.1027/1016-9040/a000359",
            }],
        }
        with patch.object(PublisherCrawler, "_get", fake_cf), patch(
            "app.publisher_crawler.fetch_europe_pmc_articles", return_value=fake_epmc
        ), patch(
            "app.publisher_crawler.fetch_crossref_journal_works", return_value=fake_cr
        ), patch(
            "app.js_api_discovery.fetch_public_journal_api_fallback",
            return_value={"records": [], "mode": None},
        ):
            async with PublisherCrawler(delay_seconds=0.0) as crawler:
                cur = await crawler.crawl("https://www.cureus.com/", max_pdfs=1, persist_to_firestore=False)
                assert cur["support_status"] == "METADATA_ONLY"
                assert cur["source_strategy"] == "EUROPE_PMC_METADATA"

                hog = await crawler.crawl("https://econtent.hogrefe.com/loi/epo", max_pdfs=1, persist_to_firestore=False)
                assert hog["support_status"] == "METADATA_ONLY"
                assert hog["source_strategy"] == "CROSSREF_METADATA"

    asyncio.run(run())


def main():
    for fn in (
        test_plos_403_falls_back_to_plos_api_jats,
        test_viamedica_bc_php_falls_back_to_oai_pmh,
        test_cureus_and_hogrefe_public_fallbacks,
    ):
        fn()
        print(f"PASS: {fn.__name__}")
    print("\nALL 3/3 STAGE 10 INTEGRATION TESTS PASSED")


if __name__ == "__main__":
    main()
