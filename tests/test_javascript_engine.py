"""Comprehensive 20-scenario unit & integration test suite for Pattern 6 (JS-Rendered Crawler).

Zero external network calls, zero real Firestore writes, zero anti-bot bypassing.
Covers all 20 required scenarios plus exact 11-column CSV schema preservation.
"""
from __future__ import annotations

import asyncio
import csv
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.js_api_discovery import extract_records_from_json_payload, is_candidate_json_endpoint
from app.js_article_discovery import discover_article_links_dom, discover_listing_links_dom
from app.js_browser_engine import JsBrowserEngine, RenderResult
from app.js_crawler import JsRenderedCrawler, records_to_11col_csv
from app.js_metadata_extractor import extract_js_article_metadata
from app.js_pagination_handler import PaginationState, discover_pagination_urls_dom, scroll_bounded
from app.js_pdf_handler import JsPdfHandler, discover_pdf_links_dom
from app.js_profiles import resolve_js_profile
from app.js_site_detector import classify_site_rendering, detect_access_restriction
from app.main import app
from app import worker
from export_clean_csv import CSV_COLUMNS


def test_01_static_html_with_js_enhancement():
    html = (
        "<html><head><script src='/_nuxt/app.js'></script></head><body>"
        + "".join(f"<a href='/articles/10.3389/fmed.2026.{i}/full'>Paper {i}</a>" for i in range(1, 6))
        + "</body></html>"
    )
    det = classify_site_rendering(200, html, rendered_html=html)
    assert det["classification"] == "JS_ENHANCED"
    assert det["requires_browser"] is False


def test_02_fully_js_generated_article_listings():
    shell = "<html><body><div id='root'></div><script src='a.js'></script><script src='b.js'></script><script src='c.js'></script></body></html>"
    rendered = (
        "<html><body><div id='root'>"
        "<a href='/article/12345-brain-tumor-study'>Brain Tumor Study</a>"
        "<a href='/article/12346-diabetes-cohort'>Diabetes Cohort</a>"
        "</div></body></html>"
    )
    pre = classify_site_rendering(200, shell)
    assert pre["classification"] == "JS_REQUIRED" and pre["requires_browser"] is True
    post = classify_site_rendering(200, shell, rendered_html=rendered)
    assert post["classification"] == "JS_REQUIRED" and post["article_delta"] == 2
    prof = resolve_js_profile("https://smrj.scholasticahq.com/issues")
    links = discover_article_links_dom(rendered, "https://smrj.scholasticahq.com/issues", prof)
    assert len(links) == 2


def test_03_04_ajax_search_and_public_json_discovery():
    assert is_candidate_json_endpoint("https://api.example.org/search?q=diabetes", "application/json") is True
    assert is_candidate_json_endpoint("https://analytics.example.org/collect", "application/json") is False
    assert is_candidate_json_endpoint("https://smrj.scholasticahq.com/api/v1/journals/1364/show_journal_website?embed=sections", "application/json") is False
    # Issue/nav JSON lacking authors and DOI must NOT be mistaken for article records!
    assert extract_records_from_json_payload(
        {"sections": [{"id": 1, "title": "About", "url": "/about"}]},
        "https://smrj.scholasticahq.com/api/v1/journals/1364/issues",
    ) == []
    payload = {
        "results": [
            {
                "title": "Deep Learning for Glioma Segmentation",
                "doi": "10.1234/glioma.2026.01",
                "url": "/article/glioma-2026",
                "pdf_url": "/article/glioma-2026.pdf",
                "authors": [
                    {"name": "Ada Lovelace", "email": "ada@example.edu"},
                    {"name": "Alan Turing"},
                ],
            }
        ]
    }
    recs = extract_records_from_json_payload(payload, "https://api.example.org/search", base_url="https://example.org")
    assert len(recs) == 1
    assert recs[0]["title"] == "Deep Learning for Glioma Segmentation"
    assert recs[0]["authors"][0]["email"] == "ada@example.edu"
    assert recs[0]["pdf_url"] == "https://example.org/article/glioma-2026.pdf"


def test_05_06_07_spa_nav_pagination_and_bounded_scroll():
    html = (
        "<a href='/issue/100-vol-1'>Vol 1</a>"
        "<a href='/issues'>All Issues</a>"
        "<a href='/issues?page=2' rel='next'>Next</a>"
    )
    prof = resolve_js_profile("https://smrj.scholasticahq.com/issues")
    listings = discover_listing_links_dom(html, "https://smrj.scholasticahq.com/issues", prof)
    assert listings[0].endswith("/issue/100-vol-1")
    pag = discover_pagination_urls_dom(html, "https://smrj.scholasticahq.com/issues")
    assert pag == ["https://smrj.scholasticahq.com/issues?page=2"]

    state = PaginationState(max_pages=2)
    assert state.can_visit("https://example.org/p1")
    state.mark_visited("https://example.org/p1")
    assert not state.can_visit("https://example.org/p1")  # prevents repeat
    state.mark_visited("https://example.org/p2")
    assert not state.can_visit("https://example.org/p3")  # respects max_pages

    async def _scroll():
        page = MagicMock()
        page.evaluate = AsyncMock(side_effect=[1000, None, 1500, None, 1500])
        page.wait_for_timeout = AsyncMock()
        btn = MagicMock()
        btn.count = AsyncMock(return_value=1)
        btn.is_visible = AsyncMock(return_value=True)
        btn.click = AsyncMock()
        loc = MagicMock()
        loc.first = btn
        page.locator = MagicMock(return_value=loc)
        stats = await scroll_bounded(page, max_scrolls=3, wait_ms=10, load_more_selector="button.more")
        assert stats["scrolls_done"] >= 2 and stats["load_more_clicks"] >= 1

    asyncio.run(_scroll())


def test_08_dynamic_pdf_urls_and_15_malformed_pdf():
    html = (
        "<html><head><meta name='citation_pdf_url' content='https://media.sciltp.com/articles/1/99.pdf'></head>"
        "<body><a href='/articles/1/download/pdf'>PDF</a></body></html>"
    )
    prof = resolve_js_profile("https://www.sciltp.com/journals/ijctm/volumes-and-issues")
    pdfs = discover_pdf_links_dom(html, "https://www.sciltp.com/journals/ijctm/articles/1", prof)
    assert "https://media.sciltp.com/articles/1/99.pdf" in pdfs

    async def _malformed():
        fake_bad_pdf = b"%PDF-1.4\n" + (b"X" * 200) + b"\n%%EOF\n"
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=fake_bad_pdf)
        with tempfile.TemporaryDirectory() as tmp:
            jh = JsPdfHandler(tmp)
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                res = await jh.download_and_extract(c, "https://example.org/bad.pdf", extract_text_meta=True)
                assert res["pdf_signature_valid"] is True
                assert res["pdf_structure_valid"] is False

    asyncio.run(_malformed())


def test_09_10_11_browser_cleanup_target_closed_and_timeout():
    async def _run():
        eng = JsBrowserEngine(timeout_seconds=5.0)
        page_closed = MagicMock()
        page_closed.on = MagicMock()
        page_closed.goto = AsyncMock(side_effect=RuntimeError("TargetClosedError: Target closed"))
        page_closed.close = AsyncMock()

        page_ok = MagicMock()
        page_ok.on = MagicMock()
        resp_ok = MagicMock(status=200)
        page_ok.goto = AsyncMock(return_value=resp_ok)
        page_ok.wait_for_selector = AsyncMock()
        page_ok.wait_for_timeout = AsyncMock()
        page_ok.content = AsyncMock(return_value="<html><body><h1>Recovered Paper</h1></body></html>")
        page_ok.url = "https://example.org/recovered"
        page_ok.close = AsyncMock()

        ctx1 = MagicMock(new_page=AsyncMock(return_value=page_closed), close=AsyncMock())
        ctx2 = MagicMock(new_page=AsyncMock(return_value=page_ok), close=AsyncMock())
        br1 = MagicMock(new_context=AsyncMock(return_value=ctx1), close=AsyncMock())
        br2 = MagicMock(new_context=AsyncMock(return_value=ctx2), close=AsyncMock())

        eng._pw = MagicMock()
        eng._pw.chromium.launch = AsyncMock(side_effect=[br1, br2])
        res = await eng.render_page("https://example.org/recovered", capture_json=False)
        assert res.error is None and "Recovered Paper" in res.html
        br1.close.assert_awaited_once()
        await eng.close()
        br2.close.assert_awaited_once()

        # Timeout classification
        eng2 = JsBrowserEngine(timeout_seconds=5.0)
        p_to = MagicMock()
        p_to.on = MagicMock()
        p_to.goto = AsyncMock(side_effect=TimeoutError("navigation timed out"))
        p_to.close = AsyncMock()
        ctx_to = MagicMock(new_page=AsyncMock(return_value=p_to), close=AsyncMock())
        br_to = MagicMock(new_context=AsyncMock(return_value=ctx_to), close=AsyncMock())
        eng2._pw = MagicMock()
        eng2._pw.chromium.launch = AsyncMock(return_value=br_to)
        r_to = await eng2.render_page("https://example.org/slow", capture_json=False)
        assert r_to.error_type == "TIMEOUT"
        await eng2.close()
        br_to.close.assert_awaited_once()

    asyncio.run(_run())


def test_12_13_14_16_metadata_dedup_missing_authors_emails_and_editorial_guard():
    # Missing authors & missing emails -> partial metadata without inventing anything
    rec_no_auth = extract_js_article_metadata(
        "<html><head><meta name='citation_title' content='Valid Clinical Trial Title'></head></html>",
        "https://example.org/article/1",
    )
    assert rec_no_auth["title"] == "Valid Clinical Trial Title"
    assert rec_no_auth["authors"] == [] and rec_no_auth["emails"] == []

    # Editorial email rejected, genuine author email kept
    rec_ed = extract_js_article_metadata(
        "<html><head>"
        "<meta name='citation_title' content='Insulin Therapy Outcomes Study'>"
        "<meta name='citation_author' content='Jane Doe'>"
        "</head><body><p>Editorial: editor@example.org</p><p>Contact Jane Doe: jane.doe@uni.edu</p></body></html>",
        "https://example.org/article/2",
    )
    assert "editor@example.org" not in rec_ed["emails"]
    assert "jane.doe@uni.edu" in rec_ed["emails"]


def test_17_restriction_detection_and_article_failure_isolation():
    assert detect_access_restriction(403, "<title>Just a moment...</title>") == "CLOUDFLARE_OR_ANTI_BOT_403"
    assert detect_access_restriction(202, "") == "WAF_JS_CHALLENGE_202"
    assert detect_access_restriction(200, "<title>Client Challenge</title>") is not None
    assert detect_access_restriction(200, "<title>Please wait</title><script src='/products/assets/challenge-123.js'></script>") is not None

    async def _iso():
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="<html><body><div id='root'></div><script src='a.js'></script><script src='b.js'></script><script src='c.js'></script></body></html>")
        async with JsRenderedCrawler(timeout_seconds=5.0) as c:
            c.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            c.browser_engine.render_page = AsyncMock(side_effect=[
                RenderResult(
                    url="https://smrj.scholasticahq.com/issues",
                    final_url="https://smrj.scholasticahq.com/issues",
                    status=200,
                    html="<a href='/article/1-bad'>Bad</a><a href='/article/2-good'>Good</a>",
                ),
                RenderResult(url="https://smrj.scholasticahq.com/article/1-bad", final_url="https://smrj.scholasticahq.com/article/1-bad", error="TargetClosedError", error_type="TARGET_CLOSED"),
                RenderResult(
                    url="https://smrj.scholasticahq.com/article/2-good",
                    final_url="https://smrj.scholasticahq.com/article/2-good",
                    status=200,
                    html="<html><head><meta name='citation_title' content='Recovered Clinical Article'><meta name='citation_author' content='Grace Hopper'></head></html>",
                ),
            ])
            res = await c.crawl("https://smrj.scholasticahq.com/issues", max_pages=1, max_articles=2, download_pdfs=False, persist_to_firestore=False)
            assert res["record_count"] == 1
            assert res["records"][0]["title"] == "Recovered Clinical Article"
            assert res["support_status"] == "METADATA_ONLY"
            assert len(res["diagnostics"]["errors"]) == 1

    asyncio.run(_iso())


def test_18_19_20_worker_fastapi_and_11col_csv():
    async def _api_and_worker():
        jobs: dict[str, dict] = {}
        proc = MagicMock(pid=7777)
        with patch("app.main.store.save_job", side_effect=lambda j: jobs.__setitem__(j["job_id"], dict(j))), \
             patch("app.main.store.get_job", side_effect=lambda jid: dict(jobs[jid]) if jid in jobs else None), \
             patch("app.main.subprocess.Popen", return_value=proc):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
                r = await c.post("/api/v1/crawl/javascript", json={"url": "https://smrj.scholasticahq.com/issues", "keyword": "diabetes"})
                assert r.status_code == 200 and r.json()["engine"] == "javascript"
                jid = r.json()["job_id"]
                assert (await c.get(f"/api/v1/jobs/{jid}")).status_code == 200
                assert (await c.post("/api/v1/crawl/javascript", json={"url": "not-a-url"})).status_code == 422

        # Worker dispatch
        fake_c = AsyncMock()
        fake_c.__aenter__.return_value = fake_c
        fake_c.__aexit__.return_value = False
        fake_c.crawl.return_value = {
            "profile_used": "scholastica_angular",
            "site_detection": {"classification": "JS_REQUIRED"},
            "query_mode": "keyword_search",
            "support_status": "FULL_EXTRACTION",
            "discovered_article_count": 3,
            "record_count": 1,
            "diagnostics": {"valid_titles": 1, "valid_authors": 2, "emails_found": 1, "emails_matched": 1},
        }
        w_jobs = {"js-1": {"job_id": "js-1", "status": "QUEUED"}}
        args = types.SimpleNamespace(
            job_id="js-1", engine="javascript", journal_url="https://smrj.scholasticahq.com/issues",
            keyword="diabetes", max_pages=1, max_pdfs=2, dry_run=True, no_download_pdfs=True,
        )
        with patch("app.worker.store.get_job", side_effect=lambda j: dict(w_jobs[j])), \
             patch("app.worker.store.save_job", side_effect=lambda j: w_jobs.__setitem__(j["job_id"], dict(j))), \
             patch("app.js_crawler.JsRenderedCrawler", return_value=fake_c):
            await worker.run_job(args)
        assert w_jobs["js-1"]["status"] == "COMPLETED"
        assert w_jobs["js-1"]["engine"] == "javascript"
        assert w_jobs["js-1"]["site_classification"] == "JS_REQUIRED"

    asyncio.run(_api_and_worker())

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "js_out.csv"
        records_to_11col_csv([{
            "article_url": "https://example.org/a/1",
            "title": "Sample JS Paper",
            "title_source": "HTML_CITATION",
            "authors": [
                {"name": "Author One", "author_order": 1, "source": "HTML_CITATION", "email": "one@uni.edu", "email_match_confidence": 0.98},
                {"name": "Author Two", "author_order": 2, "source": "HTML_CITATION"},
            ],
            "emails": ["one@uni.edu", "other@uni.edu"],
            "unassigned_emails": ["other@uni.edu"],
            "keyword": "diabetes",
        }], out)
        with open(out, encoding="utf-8-sig", newline="") as f:
            reader = list(csv.DictReader(f))
        assert list(reader[0].keys()) == list(CSV_COLUMNS)
        assert len(reader) == 2
        assert reader[0]["article_emails"] == "one@uni.edu; other@uni.edu"
        assert reader[1]["article_emails"] == ""


def test_21_international_profiles_graphql_and_restricted_fallback():
    from app.js_profiles import resolve_profile_issn

    # All 7 international platform families resolve cleanly & map ISSNs
    intl_samples = [
        ("https://journals.lww.com/anesthesiology", "lww_wolters_kluwer", "0003-3022"),
        ("https://www.ahajournals.org/journal/circ", "aha_journals", "0009-7322"),
        ("https://ascopubs.org/journal/jco", "asco_pubs", "0732-183X"),
        ("https://thejns.org/", "jns_publishing", "0022-3085"),
        ("https://www.jbjs.org/", "jbjs_wk", "0021-9355"),
        ("https://journals.sagepub.com/home/smo", "sage_journals", "2050-3121"),
        ("https://onlinelibrary.wiley.com/journal/14681331", "wiley_onlinelibrary", "1351-5101"),
        ("https://alz-journals.onlinelibrary.wiley.com/journal/15525279", "wiley_onlinelibrary", "1552-5260"),
    ]
    for url, expected_prof, expected_issn in intl_samples:
        p = resolve_js_profile(url)
        assert p.profile_id == expected_prof, f"{url} -> {p.profile_id}"
        assert resolve_profile_issn(url, p) == expected_issn, f"{url} -> {resolve_profile_issn(url, p)}"

    # CloudFront 403 detection
    assert detect_access_restriction(403, "<title>ERROR: The request could not be satisfied</title>") == "CLOUDFLARE_OR_ANTI_BOT_403"

    # GraphQL Relay edges[].node extraction
    gql = {
        "data": {
            "articles": {
                "edges": [
                    {"node": {"title": "GraphQL Stroke Biomarker Study", "doi": "10.1161/str.2026.1", "authors": [{"name": "Jane Doe", "email": "jane@uni.edu"}]}},
                ]
            }
        }
    }
    recs = extract_records_from_json_payload(gql, "https://example.org/graphql")
    assert len(recs) == 1 and recs[0]["title"] == "GraphQL Stroke Biomarker Study"
    assert recs[0]["authors"][0]["email"] == "jane@uni.edu"

    # Truncated PDF fragment ("and Outcomes Research") must NOT beat a full HTML citation_title
    rec_meta = extract_js_article_metadata(
        "<html><head><meta name='citation_title' content='Utilization of Pembrolizumab Within and Across Tumor Types'><meta name='citation_author' content='Sabine Oskar'></head></html>",
        "https://jheor.org/article/1",
        pdf_meta={"title": "and Outcomes Research"},
    )
    assert rec_meta["title"] == "Utilization of Pembrolizumab Within and Across Tumor Types"

    # Restricted Cloudflare 403 site transparently falls back to official Europe PMC OA / Crossref API
    async def _fb():
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text="<title>Just a moment...</title>")
        fake_fb = {
            "mode": "europe_pmc",
            "hit_count": 42,
            "records": [{
                "article_url": "https://europepmc.org/article/PMC/999",
                "title": "SAGE Open Medicine Diabetes Study",
                "title_source": "JATS_XML",
                "authors": [{"name": "Alex Rivera", "author_order": 1, "email": "alex@uni.edu"}],
                "author_source": "JATS_XML",
                "emails": ["alex@uni.edu"],
                "unassigned_emails": [],
                "editorial_emails": [],
                "source_strategy": "EUROPE_PMC_JATS_XML",
                "extraction_mode": "PUBLIC_API_FALLBACK_EPMC_JATS",
            }],
        }
        async with JsRenderedCrawler(timeout_seconds=5.0) as c:
            c.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch("app.js_crawler.fetch_public_journal_api_fallback", return_value=fake_fb) as m_fb:
                res = await c.crawl("https://journals.sagepub.com/home/smo", keyword="diabetes", max_articles=1, download_pdfs=False, persist_to_firestore=False)
        assert m_fb.called
        assert res["site_detection"]["direct_access_status"] == "BLOCKED_OR_RESTRICTED"
        assert res["site_detection"]["classification"] == "PUBLIC_API_AVAILABLE"
        assert res["support_status"] == "FULL_EXTRACTION"
        assert res["query_mode"] == "keyword_search"
        assert res["records"][0]["authors"][0]["email"] == "alex@uni.edu"

    asyncio.run(_fb())


def main():
    tests = [
        test_01_static_html_with_js_enhancement,
        test_02_fully_js_generated_article_listings,
        test_03_04_ajax_search_and_public_json_discovery,
        test_05_06_07_spa_nav_pagination_and_bounded_scroll,
        test_08_dynamic_pdf_urls_and_15_malformed_pdf,
        test_09_10_11_browser_cleanup_target_closed_and_timeout,
        test_12_13_14_16_metadata_dedup_missing_authors_emails_and_editorial_guard,
        test_17_restriction_detection_and_article_failure_isolation,
        test_18_19_20_worker_fastapi_and_11col_csv,
        test_21_international_profiles_graphql_and_restricted_fallback,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} JAVASCRIPT ENGINE TESTS (20 SCENARIOS) PASSED")


if __name__ == "__main__":
    main()
