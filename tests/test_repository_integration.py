"""Integration tests verifying cross-repository crawl dedup and isolation from OJS/Publisher."""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import export_clean_csv
from app.main import app as main_app
from app.repository_crawler import MedicalRepositoryCrawler


async def _test_cross_repository_crawl_dedup():
    shared_rec = {
        "platform": "medical_repository",
        "title": "Immunology Biomarkers in Early Alzheimer Disease",
        "doi": "10.1000/alz.2026.7",
        "authors": [{"name": "Clara Gomez", "author_order": 1}],
        "external_ids": {"pmcid": "PMC555555"},
        "extraction_status": "FULL_JATS_XML",
    }

    def _adapter_for(spec):
        rid = spec.repository_id
        rec = dict(shared_rec, repository_id=rid, repositories=[rid])
        return type("_A", (), {"name": spec.adapter_key, "search": AsyncMock(return_value={"strategy_used": spec.primary_strategy, "total_available": 1, "status_code": 200, "records": [rec]})})()

    with tempfile.TemporaryDirectory() as tmp, \
         patch("app.repository_crawler.get_repository_adapter", side_effect=_adapter_for):
        async with MedicalRepositoryCrawler(pdf_dir=tmp) as crawler:
            res = await crawler.crawl_multiple(
                ["https://pmc.ncbi.nlm.nih.gov/", "https://www.ncbi.nlm.nih.gov/pmc/", "https://europepmc.org/"],
                keyword="immunology",
                max_articles_per_repo=1,
                persist_to_firestore=False,
            )
    assert res["repositories_checked"] == 3
    assert res["cross_repository_dedup"]["unique_count"] == 1
    assert res["cross_repository_dedup"]["duplicates_merged"] == 2
    assert set(res["unique_records"][0]["repositories"]) == {"pmc", "europepmc"}


def test_existing_main_app_and_csv_untouched():
    routes = {r.path for r in main_app.routes}
    assert "/api/v1/crawl/ojs" in routes
    assert "/api/v1/crawl/publisher" in routes
    assert "/api/v1/crawl/custom-archive" in routes
    # Unified 4-engine integration branch mounts the repository engine route.
    assert "/api/v1/crawl/repository" in routes
    assert export_clean_csv.CSV_COLUMNS == [
        "article_url", "title", "title_source", "author_order", "author_name",
        "author_source", "author_email", "email_match_confidence",
        "article_emails", "unassigned_emails", "keyword",
    ]


def main():
    asyncio.run(_test_cross_repository_crawl_dedup())
    print("PASS: test_cross_repository_crawl_dedup")
    test_existing_main_app_and_csv_untouched()
    print("PASS: test_existing_main_app_and_csv_untouched")
    print("\nALL 2/2 REPOSITORY INTEGRATION TESTS PASSED")


if __name__ == "__main__":
    main()
