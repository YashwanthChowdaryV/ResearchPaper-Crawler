"""End-to-end engine tests for MedicalRepositoryCrawler with mocked adapter & persistence."""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_crawler import MedicalRepositoryCrawler, create_repository_router


async def _test_crawler_dry_run_and_mocked_firestore():
    mock_search = {
        "strategy_used": "EUROPE_PMC_REST_JATS_XML",
        "total_available": 1,
        "status_code": 200,
        "records": [{
            "platform": "medical_repository",
            "repository_id": "europepmc",
            "repository_name": "Europe PMC",
            "repositories": ["europepmc"],
            "source_strategy": "EUROPE_PMC_JATS_XML",
            "title": "Mental Health Outcomes",
            "authors": [{"name": "Jane Doe", "author_order": 1}],
            "affiliations": ["Hospital X"],
            "doi": "10.1000/mh.1",
            "external_ids": {"pmcid": "PMC1"},
            "extraction_status": "FULL_JATS_XML",
        }],
    }
    fake_adapter = type("_A", (), {"name": "europe_pmc", "search": AsyncMock(return_value=mock_search)})()
    saved_calls = []

    class _FakeStore:
        def save_pdf_and_records(self, *args, **kwargs):
            saved_calls.append((args, kwargs))

    with tempfile.TemporaryDirectory() as tmp, \
         patch("app.repository_crawler.get_repository_adapter", return_value=fake_adapter), \
         patch("app.repository_crawler.store", _FakeStore()):
        async with MedicalRepositoryCrawler(pdf_dir=tmp) as crawler:
            # Dry-run MUST NOT call store.
            res_dry = await crawler.crawl("https://europepmc.org/", "mental health", persist_to_firestore=False)
            assert res_dry["support_status"] == "FULL_EXTRACTION"
            assert res_dry["diagnostics"]["firebase_saved"] == 0
            assert len(saved_calls) == 0

            # Explicit persist=True calls mocked store.
            res_save = await crawler.crawl("https://europepmc.org/", "mental health", persist_to_firestore=True)
            assert res_save["diagnostics"]["firebase_saved"] == 1
            assert len(saved_calls) == 1

            # Unsupported URL returns NOT_IMPLEMENTED.
            res_bad = await crawler.crawl("https://unknown-repo.example/", "neurology")
            assert res_bad["support_status"] == "NOT_IMPLEMENTED"

            # Adapter exception returns BLOCKED cleanly.
            boom_adapter = type("_B", (), {"name": "europe_pmc", "search": AsyncMock(side_effect=TimeoutError("boom"))})()
            with patch("app.repository_crawler.get_repository_adapter", return_value=boom_adapter):
                res_err = await crawler.crawl("https://europepmc.org/", "neurology")
                assert res_err["support_status"] == "BLOCKED"
                assert res_err["diagnostics"]["failure_category"] is not None


def test_standalone_router():
    app = FastAPI()
    app.include_router(create_repository_router())
    client = TestClient(app)
    r = client.get("/api/v1/crawl/repositories")
    assert r.status_code == 200
    ids = {x["repository_id"] for x in r.json()}
    assert {"pmc", "europepmc", "medrxiv", "biorxiv", "zenodo", "figshare", "ssrn_health"}.issubset(ids)
    r_bad = client.post("/api/v1/crawl/repository", json={"repository_url": "https://nope.invalid/", "keyword": "cancer"})
    assert r_bad.status_code == 400


def main():
    asyncio.run(_test_crawler_dry_run_and_mocked_firestore())
    print("PASS: test_crawler_dry_run_and_mocked_firestore")
    test_standalone_router()
    print("PASS: test_standalone_router")
    print("\nALL 2/2 REPOSITORY ENGINE TESTS PASSED")


if __name__ == "__main__":
    main()
