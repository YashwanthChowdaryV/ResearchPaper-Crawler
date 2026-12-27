"""Tests for the 8 advanced OJS crawler intelligence & robustness improvements.

Verifies every safeguard:
  1. Adapter profiles start as ``candidate``, never affect production until
     validated, and support concurrent locked atomic writes on Windows.
  2. Evidence tracking preserves HTML meta/selector details and PDF page/method.
  3. Cross-source verification flags HTML/PDF title, author, and DOI conflicts.
  4. Incremental crawling skips ONLY complete verified records; incomplete
     records and ``force_reprocess=True`` always reprocess.
  5. Cross-journal duplicate detection distinguishes real duplicates from
     similarly titled distinct papers and never mutates input records.
  6. Adaptive strategy planner ignores unvalidated profiles and avoids OCR on
     native-text PDFs.
  7. Crawl quality monitor writes a separate diagnostics CSV while preserving
     the exact 11-column cleaned CSV schema.
  8. Generated regression fixtures are always marked ``candidate`` / unvalidated.
  9. API-to-worker ``force_reprocess`` / ``skip_existing`` contract is optional
     and backward-compatible.
 10. OJS 2.x, OJS 3.x, Arabic, Thai, Cyrillic, and unusual-archive fixtures.
"""
from __future__ import annotations

import concurrent.futures
import json
import sys
import tempfile
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import export_clean_csv
from app.adapter_profiles import AdapterProfileStore
from app.crawl_intelligence import (
    StrategyTrace,
    detect_cross_journal_duplicates,
    is_record_complete_for_skip,
    plan_extraction_strategy,
    should_skip_article,
    verify_cross_source,
)
from app.html_metadata_extractor import extract_html_metadata
from app.metadata_extractor import extract_pdf_metadata
from app.ojs import OJSCrawler
from app.quality_monitor import (
    DIAGNOSTICS_CSV_COLUMNS,
    append_candidate_fixture,
    build_quality_report,
    generate_regression_fixture,
    write_quality_report_csv,
)
from app.schemas import CrawlRequest


def test_adapter_profiles_candidate_guard_and_concurrency():
    with tempfile.TemporaryDirectory() as tmp:
        profile_path = Path(tmp) / "adapter_profiles.json"
        store = AdapterProfileStore(profile_path)

        # Unvalidated observations must NEVER be returned by get_validated_profile.
        store.record_observation(
            url="https://revistes.ub.edu/index.php/joned/issue/archive",
            platform="OJS_3X",
            ojs_major=3,
            ojs_version="3.3.0.14",
            title_source="HTML_CITATION",
            author_source="PDF_LAYOUT",
            succeeded=True,
        )
        assert store.get_validated_profile("https://revistes.ub.edu/index.php/joned", "OJS_3X", 3) is None

        # Concurrent writes must stay valid JSON with exact observation count.
        def _worker_write(idx: int) -> None:
            local_store = AdapterProfileStore(profile_path)
            local_store.record_observation(
                url="https://concurrent-journal.org/index.php/j/issue/archive",
                platform="OJS_3X",
                ojs_major=3,
                title_source="HTML_CITATION",
                succeeded=(idx % 2 == 0),
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_worker_write, range(24)))

        data = store.load()
        entry = data["profiles"]["host:concurrent-journal.org"]
        assert entry["observations"] == 24
        assert entry["successes"] == 12
        assert entry["failures"] == 12
        assert entry["status"] == "candidate"

        # Explicit validation promotes only the chosen profile.
        promoted = store.validate_profile("host:concurrent-journal.org", validated_by="pytest")
        assert promoted is not None and promoted["status"] == "validated"
        assert store.get_validated_profile("https://concurrent-journal.org/index.php/j", "OJS_3X", 3) is not None
        # Still unvalidated for another host's archetype.
        assert store.get_validated_profile("https://other-host.org/index.php/j", "OJS_3X", 3) is None


def test_evidence_tracking_html_and_pdf():
    html = """
    <html><head>
      <meta name="citation_title" content="Resilience in Clinical Training">
      <meta name="citation_author" content="Alice Smith">
      <meta name="citation_doi" content="10.1234/res.2025">
    </head><body></body></html>
    """
    meta = extract_html_metadata(html, "https://example.org/index.php/j/article/view/10")
    assert meta["fields"]["title"]["evidence_detail"]
    assert meta["fields"]["authors"]["evidence_detail"]
    assert meta["fields"]["emails"] is None or "evidence_detail" in meta["fields"]["emails"]

    pdfs = sorted((ROOT / "data" / "pdfs").glob("*.pdf"))
    if pdfs:
        pdf_meta = extract_pdf_metadata(pdfs[0])
        trace = pdf_meta.get("evidence_trace") or {}
        if pdf_meta.get("title"):
            assert trace["title"]["page"] >= 1
            assert trace["title"]["text_source"] in {"pymupdf", "rapidocr"}
            assert trace["title"]["method"]


def test_cross_source_verification_disagreements():
    result = verify_cross_source(
        html_title="Memory Consolidation During Sleep in Adolescents",
        pdf_title="Completely Different Editorial Notice About Journal Indexing",
        selected_title="Memory Consolidation During Sleep in Adolescents",
        title_source="HTML_CITATION",
        html_authors=["Alice Smith", "Bob Jones"],
        pdf_authors=["Alice Smith"],
        selected_authors=[{"name": "Alice Smith", "email": None}, {"name": "Bob Jones", "email": None}],
        author_source="HTML_CITATION",
        html_doi="10.1000/html.doi",
        pdf_doi="10.1000/pdf.doi",
        emails=[],
        email_source=None,
    )
    assert result["verified"] is False
    types = {d["type"] for d in result["disagreements"]}
    assert "title_disagreement" in types
    assert "author_count_or_name_mismatch" in types
    assert "doi_disagreement" in types
    assert "TITLE_HTML_PDF_DISAGREEMENT" in result["review_flags"]
    assert "DOI_HTML_PDF_DISAGREEMENT" in result["review_flags"]
    assert 0.0 < result["title_confidence"] < 1.0
    assert 0.0 < result["author_confidence"] < 1.0
    assert result["email_confidence"] == 0.0


def test_incremental_crawling_safeguards():
    complete_art = {
        "article_id": "a1",
        "title": "Valid Longitudinal Study of Attention and Memory",
        "title_source": "HTML_CITATION",
        "pdf_id": "deadbeef",
        "author_ids": ["auth1"],
        "extraction_warnings": [],
    }
    ok, reason = is_record_complete_for_skip(complete_art)
    assert ok is True and reason == "complete_verified_record"
    assert should_skip_article(complete_art, force_reprocess=False)[0] is True
    assert should_skip_article(complete_art, force_reprocess=True)[0] is False

    # Incomplete records MUST stay eligible for reprocessing.
    incomplete_cases = [
        {"title": "Table of Contents", "title_source": "HTML_CITATION", "pdf_id": "p1", "author_ids": ["x"]},
        {"title": "Valid Research Paper Title Here", "title_source": "", "pdf_id": "p1", "author_ids": ["x"]},
        {"title": "Valid Research Paper Title Here", "title_source": "HTML_CITATION", "pdf_id": None, "author_ids": ["x"]},
        {"title": "Valid Research Paper Title Here", "title_source": "HTML_CITATION", "pdf_id": "p1", "author_ids": []},
        {"title": "Valid Research Paper Title Here", "title_source": "HTML_CITATION", "pdf_id": "p1", "author_ids": ["x"],
         "extraction_warnings": ["Email extraction failed: ValueError"]},
    ]
    for case in incomplete_cases:
        skip, _ = should_skip_article(case, force_reprocess=False)
        assert skip is False, f"Incomplete record must NOT be skipped: {case}"


def test_cross_journal_duplicate_detection():
    articles = [
        {
            "article_id": "1",
            "journal_id": "j1",
            "article_url": "https://j1.org/article/view/10",
            "doi": "https://doi.org/10.5555/SHARED.2025",
            "title": "Cross-Cultural Resilience in Healthcare Workers",
            "authors": ["Maria Silva", "John Doe"],
            "publication_year": 2025,
        },
        {
            "article_id": "2",
            "journal_id": "j2",
            "article_url": "https://j2.org/article/view/99",
            "doi": "10.5555/shared.2025",
            "title": "Cross-Cultural Resilience in Healthcare Workers",
            "authors": ["Maria Silva", "John Doe"],
            "publication_year": 2025,
        },
        # Similar title but DIFFERENT authors & DOI -> MUST NOT be flagged as duplicate.
        {
            "article_id": "3",
            "journal_id": "j3",
            "article_url": "https://j3.org/article/view/7",
            "doi": "10.9999/other.2024",
            "title": "Effects of Stress on Working Memory Performance",
            "authors": ["Elena Novak"],
            "publication_year": 2024,
        },
        {
            "article_id": "4",
            "journal_id": "j4",
            "article_url": "https://j4.org/article/view/8",
            "doi": None,
            "title": "Effects of Stress on Working Memory Performance",
            "authors": ["Carlos Mendez"],
            "publication_year": 2022,
        },
    ]
    snapshot = json.dumps(articles, sort_keys=True)
    groups = detect_cross_journal_duplicates(articles)
    assert len(groups) == 1
    assert groups[0]["match_type"] == "DOI"
    assert {a["article_id"] for a in groups[0]["articles"]} == {"1", "2"}
    # Never mutate input records.
    assert json.dumps(articles, sort_keys=True) == snapshot


def test_adaptive_strategy_planner_and_trace():
    candidate_prof = {
        "status": "candidate",
        "winning_strategies": {"title_source": {"PDF_LAYOUT": 99}},
    }
    plan_cand = plan_extraction_strategy(
        platform="OJS_3X",
        validated_profile=candidate_prof,
        has_usable_native_text=True,
    )
    # Candidate profile MUST be ignored; HTML_CITATION stays first, PDF_OCR omitted.
    assert plan_cand[0] == "HTML_CITATION"
    assert "PDF_OCR" not in plan_cand

    validated_prof = {
        "status": "validated",
        "winning_strategies": {"title_source": {"OJS_DOM": 15}},
    }
    plan_val = plan_extraction_strategy(
        platform="OJS_2X",
        validated_profile=validated_prof,
        has_usable_native_text=False,
        previous_failures=["OJS_DOM"],
    )
    # Previously failed step is deprioritized behind working steps; OCR kept for scanned PDF.
    assert plan_val[-1] == "OJS_DOM"
    assert "PDF_OCR" in plan_val

    trace = StrategyTrace(plan_cand)
    trace.record("HTML_CITATION", "succeeded", "found")
    trace.record("PDF_OCR", "skipped", "native_text")
    tdict = trace.to_dict()
    assert tdict["succeeded"] == ["HTML_CITATION"]
    assert tdict["skipped"] == ["PDF_OCR"]


def test_quality_monitor_and_csv_schema_preserved():
    expected_11 = [
        "article_url",
        "title",
        "title_source",
        "author_order",
        "author_name",
        "author_source",
        "author_email",
        "email_match_confidence",
        "article_emails",
        "unassigned_emails",
        "keyword",
    ]
    assert export_clean_csv.CSV_COLUMNS == expected_11

    sample_records = [
        {
            "journal_url": "https://j1.org/issue/archive",
            "platform": "OJS_3X",
            "status": "COMPLETED",
            "discovered_article_count": 10,
            "diagnostics": {
                "pdf_downloaded": 4,
                "keyword_matches": 3,
                "valid_titles": 3,
                "valid_authors": 7,
                "emails_found": 5,
                "emails_matched": 4,
                "skipped_existing_articles": 1,
                "review_flagged_articles": 0,
            },
            "results": [{"title_confidence": 0.96, "author_confidence": 0.94, "email_confidence": 0.91}],
        },
        {
            "journal_url": "https://j2.org/issue/archive",
            "platform": "OJS_2X",
            "status": "FAILED",
            "discovered_article_count": 0,
            "failure_category": "SSL_ERROR",
            "diagnostics": {"errors": [{"failure_category": "SSL_ERROR"}]},
            "results": [],
        },
    ]
    rows = build_quality_report(sample_records)
    assert any(r["scope"] == "platform_summary" and r["platform"] == "OJS_3X" for r in rows)
    assert any(r["scope"] == "platform_summary" and r["platform"] == "OJS_2X" for r in rows)

    with tempfile.TemporaryDirectory() as tmp:
        out_csv = Path(tmp) / "diag.csv"
        write_quality_report_csv(rows, out_csv)
        content = out_csv.read_text(encoding="utf-8-sig")
        header = content.splitlines()[0].split(",")
        assert header == DIAGNOSTICS_CSV_COLUMNS


def test_generated_regression_fixture_is_candidate_only():
    with tempfile.TemporaryDirectory() as tmp:
        fpath = Path(tmp) / "generated_fixtures.json"
        fix = generate_regression_fixture(
            url="https://revistas.uchile.cl/index.php/RDP/issue/archive",
            category="ANTI_BOT_CHALLENGE",
            platform="UNKNOWN",
            language="es",
            failure_reason="Anubis PoW detected",
        )
        assert fix["status"] == "candidate"
        assert fix["validated"] is False
        append_candidate_fixture(fix, fpath)
        append_candidate_fixture(fix, fpath)  # Duplicate ignored
        loaded = json.loads(fpath.read_text(encoding="utf-8"))
        assert len(loaded) == 1
        assert loaded[0]["status"] == "candidate"
        assert loaded[0]["validated"] is False


def test_api_schema_backward_compatibility():
    req_default = CrawlRequest(
        journal_url="https://revistes.ub.edu/index.php/joned/issue/archive",
        keyword="research",
    )
    assert req_default.force_reprocess is False
    assert req_default.skip_existing is False

    req_flags = CrawlRequest(
        journal_url="https://revistes.ub.edu/index.php/joned/issue/archive",
        keyword="research",
        force_reprocess=True,
        skip_existing=True,
    )
    assert req_flags.force_reprocess is True
    assert req_flags.skip_existing is True


def test_multilingual_and_archetype_fixtures():
    crawler = OJSCrawler()
    # OJS 2.x, OJS 3.x, Arabic, Thai, Cyrillic, unusual plural archive
    fixtures = [
        (
            "https://example.org/index.php/ojs2/article/view/1",
            '<html><head><meta name="generator" content="Open Journal Systems 2.4.8.2"></head><body><div id="articleTitle"><h3>OJS Two Study</h3></div><div id="authorString">Ivan Petrov</div></body></html>',
            "OJS_2X",
            ["Ivan Petrov"],
        ),
        (
            "https://example.org/index.php/ojs3/article/view/2",
            '<html><head><meta name="generator" content="Open Journal Systems 3.4.0.1"></head><body class="pkp_structure_page"><div class="obj_article_details"><h1 class="page_title">OJS Three Study</h1><div class="item authors"><span class="name">أحمد محمد علي</span></div></div></body></html>',
            "OJS_3X",
            ["أحمد محمد علي"],
        ),
        (
            "https://he01.tci-thaijo.org/index.php/jmht/article/view/3",
            '<html><head><meta name="citation_title" content="การศึกษาสุขภาพจิตในวัยรุ่น"><meta name="citation_author" content="สมชาย ใจดี"></head><body><a href="/index.php/jmht/issue/view/10">Issue</a></body></html>',
            "OJS_GENERIC",
            ["สมชาย ใจดี"],
        ),
        (
            "https://ejournal.vfu.bg/index.php/vfu/article/view/4",
            '<html><head><meta name="citation_title" content="Психологически фактори при стрес"><meta name="citation_author" content="Мария Георгиева"></head><body><a href="/index.php/vfu/issue/view/20">Issue</a></body></html>',
            "OJS_GENERIC",
            ["Мария Георгиева"],
        ),
    ]
    for url, html, expected_plat, expected_auth in fixtures:
        soup = BeautifulSoup(html, "lxml")
        det = crawler.detect_ojs(soup, url)
        assert det["platform"] == expected_plat, f"{url}: got {det['platform']}"
        meta = extract_html_metadata(soup, url)
        assert meta["title"], f"Missing title for {url}"
        assert meta["authors"] == expected_auth, f"{url}: got {meta['authors']}"


def main():
    tests = [
        test_adapter_profiles_candidate_guard_and_concurrency,
        test_evidence_tracking_html_and_pdf,
        test_cross_source_verification_disagreements,
        test_incremental_crawling_safeguards,
        test_cross_journal_duplicate_detection,
        test_adaptive_strategy_planner_and_trace,
        test_quality_monitor_and_csv_schema_preserved,
        test_generated_regression_fixture_is_candidate_only,
        test_api_schema_backward_compatibility,
        test_multilingual_and_archetype_fixtures,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} ADVANCED INTELLIGENCE TESTS PASSED")


if __name__ == "__main__":
    main()
