"""Cross-pattern integration tests verifying all 5 ResearchReach crawler patterns
coexist cleanly on ``integration/all-four-engines`` without interfering with one another.

Zero live network calls. Zero Firestore writes.
"""
from __future__ import annotations

import asyncio
import csv
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import export_clean_csv
from app.api_index_adapters import API_ADAPTER_REGISTRY, get_api_index_adapter
from app.api_index_crawler import ApiIndexCrawler
from app.api_index_profiles import resolve_api_index_spec
from app.api_metadata_normalizer import (
    deduplicate_api_records,
    make_api_record,
    write_11col_csv,
)
from app.custom_archive_adapters import CUSTOM_ADAPTER_REGISTRY
from app.custom_archive_crawler import CustomArchiveCrawler
from app.main import app as main_app
from app.ojs import OJSCrawler
from app.publisher_adapters import ADAPTER_REGISTRY as PUBLISHER_ADAPTER_REGISTRY
from app.publisher_crawler import PublisherCrawler
from app.repository_adapters import REPOSITORY_ADAPTER_REGISTRY
from app.repository_crawler import MedicalRepositoryCrawler
from app.repository_parser import parse_crossref_item
from app.repository_profiles import resolve_repository_spec


def test_01_all_five_engines_import_and_registries_isolated():
    # All 5 engine classes coexist in the same Python process.
    assert OJSCrawler is not None
    assert PublisherCrawler is not None
    assert CustomArchiveCrawler is not None
    assert MedicalRepositoryCrawler is not None
    assert ApiIndexCrawler is not None

    # Adapter registries are distinct dicts (mutating/loading one never overwrites another).
    regs = [
        PUBLISHER_ADAPTER_REGISTRY,
        CUSTOM_ADAPTER_REGISTRY,
        REPOSITORY_ADAPTER_REGISTRY,
        API_ADAPTER_REGISTRY,
    ]
    assert len({id(r) for r in regs}) == 4
    assert len(REPOSITORY_ADAPTER_REGISTRY) == 12
    assert len(API_ADAPTER_REGISTRY) == 12
    assert get_api_index_adapter("dspace7") is not None


def test_02_existing_routes_and_exact_11col_csv_preserved():
    routes = {r.path for r in main_app.routes}
    for expected in (
        "/health",
        "/api/v1/crawl/ojs",
        "/api/v1/crawl/publisher",
        "/api/v1/crawl/custom-archive",
        "/api/v1/crawl/repository",
        "/api/v1/crawl/api-index",
        "/api/v1/jobs/{job_id}",
    ):
        assert expected in routes, f"Missing route: {expected}"

    assert export_clean_csv.CSV_COLUMNS == [
        "article_url", "title", "title_source", "author_order", "author_name",
        "author_source", "author_email", "email_match_confidence",
        "article_emails", "unassigned_emails", "keyword",
    ]


def test_03_cross_pattern_dedup_and_shared_crossref_fix():
    # Shared Crossref [[None]] fix works for Pattern 4 & Pattern 5.
    cr = parse_crossref_item(
        {"DOI": "10.62830/mmj1-4-9", "title": ["Shared Crossref Test"], "issued": {"date-parts": [[None]]}, "created": {"date-parts": [[2025, 1, 10]]}},
        "crossref", "Crossref",
    )
    assert cr["publication_date"] == "2025-01-10"

    # Cross-pattern duplicate merge: PubMed + Europe PMC + Publisher share DOI; distinct DOI stays separate.
    pm = make_api_record("pubmed", "PM1", "brain tumor")
    pm["doi"] = "10.1000/shared.2026"
    pm["title"] = "Shared Brain Tumor Study"
    pm["publication_date"] = "2026-03-01"
    pm["authors"] = [
        {"name": "Alice Smith", "author_order": 1, "source": "PUBMED_EFETCH_XML", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
        {"name": "Bob Jones", "author_order": 2, "source": "PUBMED_EFETCH_XML", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
    ]
    pm["emails"] = ["bob@hospital.org"]
    pm["unassigned_emails"] = ["bob@hospital.org"]

    ep = make_api_record("europepmc", "EP1", "brain tumor")
    ep["doi"] = "10.1000/shared.2026"
    ep["title"] = "Shared Brain Tumor Study"
    ep["authors"] = [
        {"name": "Jones B", "author_order": 1, "source": "JATS_XML", "affiliations": ["Hospital A"], "email": "bob@hospital.org", "email_match_confidence": 0.99, "email_match_source": "JATS_XML"},
        {"name": "Smith A", "author_order": 2, "source": "JATS_XML", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
    ]

    distinct = make_api_record("frontiers", "F1", "brain tumor")
    distinct["doi"] = "10.1000/different.2026"
    distinct["title"] = "Shared Brain Tumor Study"
    distinct["publication_date"] = "2026-03-01"
    distinct["authors"] = [{"name": "Carol Kim", "author_order": 1, "source": "JATS_XML", "affiliations": [], "email": "carol@uni.edu", "email_match_confidence": 0.99, "email_match_source": "JATS_XML"}]
    distinct["emails"] = ["carol@uni.edu"]

    uniq, stats = deduplicate_api_records([pm, ep, distinct])
    assert stats["unique_count"] == 2 and stats["duplicates_merged"] == 1
    merged = next(r for r in uniq if r["doi"] == "10.1000/shared.2026")
    assert merged["authors"][0]["email"] is None  # Alice did NOT get Bob's email!
    assert merged["authors"][1]["email"] == "bob@hospital.org"
    assert merged["unassigned_emails"] == []

    # Exact 11-column CSV export across merged cross-pattern pool.
    with tempfile.TemporaryDirectory() as tmp:
        out = write_11col_csv(uniq, Path(tmp) / "five_pat.csv")
        with open(out, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            assert reader.fieldnames == export_clean_csv.CSV_COLUMNS
            rows = list(reader)
        assert len(rows) == 3


def test_04_unsupported_and_platform_routing_boundaries():
    # Pattern 4 & Pattern 5 resolve their respective domains cleanly without swallowing unrelated sites.
    assert resolve_repository_spec("https://www.medrxiv.org/").repository_id == "medrxiv"
    assert resolve_api_index_spec("https://europepmc.org/").source_id == "europepmc"
    assert resolve_api_index_spec("https://www.biomedcentral.com/") is None  # Auth-required API excluded
    assert resolve_api_index_spec("https://nonexistent-journal-site.invalid/") is None


def test_05_fastapi_api_index_endpoint_and_validation():
    from unittest.mock import MagicMock, patch
    from fastapi import HTTPException
    from pydantic import ValidationError
    from app.main import crawl_api_index
    from app.schemas import ApiIndexCrawlRequest

    jobs: dict[str, dict] = {}
    mock_proc = MagicMock(pid=4242)

    with patch("app.main.store.save_job", side_effect=lambda j: jobs.__setitem__(j["job_id"], dict(j))), \
         patch("app.main.store.get_job", side_effect=lambda jid: dict(jobs[jid]) if jid in jobs else None), \
         patch("app.main.subprocess.Popen", return_value=mock_proc) as popen_mock:
        # 1. Valid request launches --engine api_index with --dry-run (default persist_to_firestore=False).
        data = crawl_api_index(ApiIndexCrawlRequest(
            url="https://europepmc.org/",
            keyword="brain tumor",
            max_results=3,
        ))
        assert data["engine"] == "api_index"
        assert data["source_id"] == "europepmc"
        assert data["status"] == "QUEUED"
        assert data["worker_pid"] == 4242
        assert data["persist_to_firestore"] is False
        cmd = popen_mock.call_args.args[0]
        assert "--engine" in cmd and "api_index" in cmd
        assert "--dry-run" in cmd
        assert "brain tumor" in cmd

        # 2. Invalid URL -> ValidationError (FastAPI returns 422)
        try:
            ApiIndexCrawlRequest(url="not-a-url", keyword="cancer")
            assert False, "Expected ValidationError"
        except ValidationError:
            pass

        # 3. Empty keyword -> HTTP 422
        try:
            crawl_api_index(ApiIndexCrawlRequest(url="https://europepmc.org/", keyword="   "))
            assert False, "Expected HTTPException 422"
        except HTTPException as exc:
            assert exc.status_code == 422

        # 4. Excluded auth-required domain -> HTTP 400
        try:
            crawl_api_index(ApiIndexCrawlRequest(url="https://www.biomedcentral.com/", keyword="cancer"))
            assert False, "Expected HTTPException 400"
        except HTTPException as exc:
            assert exc.status_code == 400

        # 5. Unsupported domain -> HTTP 400
        try:
            crawl_api_index(ApiIndexCrawlRequest(url="https://unknown-invalid-host.example/", keyword="cancer"))
            assert False, "Expected HTTPException 400"
        except HTTPException as exc:
            assert exc.status_code == 400


def test_06_worker_api_index_dispatch_and_failure_handling():
    import argparse
    from unittest.mock import AsyncMock, MagicMock, patch
    from app import worker

    jobs: dict[str, dict] = {"api-job-1": {"job_id": "api-job-1", "status": "QUEUED"}}
    fake_result = {
        "platform": "api_literature_index",
        "source_id": "europepmc",
        "display_name": "Europe PMC",
        "support_class": "FULL",
        "adapter_used": "europepmc",
        "status": "OK",
        "error": None,
        "total_available": 100,
        "record_count": 2,
        "dedup_stats": {"unique_count": 2, "duplicates_merged": 0},
        "diagnostics": {
            "valid_titles": 2,
            "valid_authors": 2,
            "emails_found": 2,
            "emails_matched": 2,
            "ocr_records": 0,
            "firebase_saved": 0,
            "errors": [],
        },
    }
    mock_crawler = MagicMock()
    mock_crawler.__aenter__ = AsyncMock(return_value=mock_crawler)
    mock_crawler.__aexit__ = AsyncMock(return_value=False)
    mock_crawler.crawl = AsyncMock(return_value=fake_result)

    args = argparse.Namespace(
        job_id="api-job-1",
        journal_url="https://europepmc.org/",
        keyword="brain tumor",
        max_pages=1,
        max_pdfs=2,
        engine="api_index",
        dry_run=True,
        no_download_pdfs=False,
    )
    with patch("app.worker.store.get_job", side_effect=lambda jid: dict(jobs[jid]) if jid in jobs else None), \
         patch("app.worker.store.save_job", side_effect=lambda j: jobs.__setitem__(j["job_id"], dict(j))), \
         patch("app.api_index_crawler.ApiIndexCrawler", return_value=mock_crawler):
        asyncio.run(worker.run_job(args))

    mock_crawler.crawl.assert_awaited_once()
    call_kw = mock_crawler.crawl.call_args.kwargs
    assert call_kw["website_url"] == "https://europepmc.org/"
    assert call_kw["keyword"] == "brain tumor"
    assert call_kw["max_results"] == 2
    assert call_kw["persist_to_firestore"] is False
    assert jobs["api-job-1"]["status"] == "COMPLETED"
    assert jobs["api-job-1"]["engine"] == "api_index"
    assert jobs["api-job-1"]["emails_matched_count"] == 2

    # Failure handling marks job FAILED cleanly.
    jobs["api-fail"] = {"job_id": "api-fail", "status": "QUEUED"}
    mock_crawler.crawl = AsyncMock(side_effect=RuntimeError("mock api outage"))
    fail_args = argparse.Namespace(**{**vars(args), "job_id": "api-fail"})
    with patch("app.worker.store.get_job", side_effect=lambda jid: dict(jobs[jid]) if jid in jobs else None), \
         patch("app.worker.store.save_job", side_effect=lambda j: jobs.__setitem__(j["job_id"], dict(j))), \
         patch("app.api_index_crawler.ApiIndexCrawler", return_value=mock_crawler):
        try:
            asyncio.run(worker.run_job(fail_args))
            assert False, "Expected RuntimeError"
        except RuntimeError:
            pass
    assert jobs["api-fail"]["status"] == "FAILED"
    assert jobs["api-fail"]["engine"] == "api_index"


def main():
    tests = [
        test_01_all_five_engines_import_and_registries_isolated,
        test_02_existing_routes_and_exact_11col_csv_preserved,
        test_03_cross_pattern_dedup_and_shared_crossref_fix,
        test_04_unsupported_and_platform_routing_boundaries,
        test_05_fastapi_api_index_endpoint_and_validation,
        test_06_worker_api_index_dispatch_and_failure_handling,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} FIVE-PATTERN INTEGRATION TESTS PASSED")


if __name__ == "__main__":
    main()
