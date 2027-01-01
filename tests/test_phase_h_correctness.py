"""Phase H regression tests: Crossref fallback identity, Publisher JsBrowserEngine
reuse, HTTP redirect-gate classification, requests pin, and Firestore Emulator routing.

Zero external network calls and zero real Firestore writes.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app.config
import app.firebase_store
from app.bulk_validation.extraction_validator import classify_site_status
from app.custom_archive_crawler import CustomArchiveCrawler
from app.firebase_store import FirebaseStore, resolve_firestore_emulator_base_url
from app.js_browser_engine import RenderResult
from app.publisher_crawler import (
    PublisherCrawler,
    extract_journal_identity_from_html,
    resolve_journal_fallback_spec,
)
from app.publisher_public_sources import (
    fetch_crossref_journal_works,
    record_matches_journal_identity,
)


class TestPhaseHCrossrefFallbackCorrectness(unittest.TestCase):
    def test_01_platform_family_siblings_do_not_share_journal_fallback(self):
        # Known Hogrefe/Atypon journal resolves to its own ISSN
        epo = resolve_journal_fallback_spec("https://econtent.hogrefe.com/loi/epo")
        self.assertIsNotNone(epo)
        self.assertEqual(epo["issn"], "1016-9040")

        # Second blocked Hogrefe/Atypon journal MUST NOT inherit 1016-9040!
        other_hogrefe = resolve_journal_fallback_spec("https://econtent.hogrefe.com/loi/cri")
        self.assertIsNone(other_hogrefe)

        # Ingenta: NAPICU JPIC resolves; sibling journal does NOT
        jpic = resolve_journal_fallback_spec("https://www.ingentaconnect.com/content/napicu/jpic")
        self.assertIsNotNone(jpic)
        self.assertEqual(jpic["issn"], "1742-6464")
        self.assertIsNone(resolve_journal_fallback_spec("https://www.ingentaconnect.com/content/other/xyz"))

        # Silverchair: AMHCA JMHC resolves; sibling journal does NOT
        jmhc = resolve_journal_fallback_spec("https://scholarlypublishingcollective.org/amhca/jmhc/article-abstract/47/2/169/401427/Title")
        self.assertIsNotNone(jmhc)
        self.assertEqual(jmhc["prefix"], "10.17744")
        self.assertIsNone(resolve_journal_fallback_spec("https://scholarlypublishingcollective.org/duke/other/article/1"))

        # Neurology.org main journal resolves; sibling subdomain/subjournal does NOT
        wnl = resolve_journal_fallback_spec("https://www.neurology.org/")
        self.assertIsNotNone(wnl)
        self.assertEqual(wnl["issn"], "0028-3878")
        self.assertIsNone(resolve_journal_fallback_spec("https://cp.neurology.org/"))
        self.assertIsNone(resolve_journal_fallback_spec("https://www.neurology.org/neuroimmunology"))

    def test_02_html_meta_issn_resolves_distinct_journal_identity(self):
        html = (
            "<html><head>"
            '<meta name="citation_issn" content="2190-5991">'
            '<meta name="citation_journal_title" content="Journal of Crisis Research">'
            "</head><body>ok</body></html>"
        )
        spec = resolve_journal_fallback_spec("https://econtent.hogrefe.com/loi/cri", html_text=html)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["issn"], "2190-5991")
        self.assertEqual(spec["expected_container_title"], "Journal of Crisis Research")
        self.assertEqual(spec["source"], "html_meta_issn")

        # Anti-bot challenge page HTML must not be trusted for ISSN extraction
        cf_html = "<html><title>Just a moment...</title><meta name='citation_issn' content='1016-9040'></html>"
        self.assertEqual(extract_journal_identity_from_html(cf_html), {})

    def test_03_crossref_rejects_mismatched_journal_records(self):
        payload = {
            "message": {
                "total-results": 2,
                "items": [
                    {
                        "DOI": "10.23880/act-160001",
                        "title": ["Valid ACT Article"],
                        "container-title": ["Advances in Clinical Toxicology"],
                        "ISSN": ["2577-4328"],
                        "author": [{"given": "Ada", "family": "Lovelace"}],
                        "issued": {"date-parts": [[2026]]},
                    },
                    {
                        "DOI": "10.23880/oajmb-160099",
                        "title": ["Wrong Medwin Microbiology Article"],
                        "container-title": ["Open Access Journal of Microbiology"],
                        "ISSN": ["2474-7564"],
                        "author": [{"given": "Wrong", "family": "Author"}],
                        "issued": {"date-parts": [[2026]]},
                    },
                ],
            }
        }
        with patch.object(httpx.Client, "get", return_value=httpx.Response(200, json=payload)):
            res = fetch_crossref_journal_works(
                prefix="10.23880",
                max_results=5,
                expected_doi_prefix="10.23880/act",
            )
        self.assertEqual(res["rejected_count"], 1)
        self.assertEqual(len(res["records"]), 1)
        self.assertEqual(res["records"][0]["doi"], "10.23880/act-160001")

        # Container-title broad query rejects fuzzy mismatch
        self.assertFalse(
            record_matches_journal_identity(
                {"container_title": "Journal of Neurosurgery", "doi": "10.3171/2026.1.jns"},
                expected_container_title="Journal of Neurosurgery: Case Lessons",
                require_positive_match=True,
            )
        )
        self.assertTrue(
            record_matches_journal_identity(
                {"container_title": "Journal of Neurosurgery: Case Lessons", "doi": "10.3171/case2601"},
                expected_container_title="Journal of Neurosurgery: Case Lessons",
                require_positive_match=True,
            )
        )

    def test_04_blocked_sibling_journal_never_receives_other_journals_metadata(self):
        async def _run():
            blocked = httpx.Response(
                403,
                text="<html><title>Just a moment...</title></html>",
                request=httpx.Request("GET", "https://econtent.hogrefe.com/loi/cri"),
            )
            crawler = PublisherCrawler(timeout_seconds=5.0, delay_seconds=0.0)
            with (
                patch.object(crawler, "_get", AsyncMock(return_value=blocked)),
                patch("app.publisher_crawler.fetch_crossref_journal_works") as mock_cr,
            ):
                res = await crawler.crawl(
                    start_url="https://econtent.hogrefe.com/loi/cri",
                    keyword="mental health",
                    max_pages=1,
                    max_pdfs=2,
                    download_pdfs=False,
                    persist_to_firestore=False,
                    enable_public_api_fallback=True,
                )
            mock_cr.assert_not_called()
            self.assertEqual(res["results"], [])
            cats = [e.get("failure_category") for e in res["diagnostics"]["errors"]]
            self.assertIn("FALLBACK_IDENTITY_UNKNOWN", cats)

        asyncio.run(_run())


class TestPhaseHPublisherJsRendering(unittest.TestCase):
    def test_05_js_render_success_timeout_target_closed_empty_and_cleanup(self):
        async def _run():
            fake_engine = MagicMock()
            fake_engine.close = AsyncMock()
            fake_engine.render_page = AsyncMock(side_effect=[
                RenderResult(url="https://www.sciltp.com/j", final_url="https://www.sciltp.com/j", status=200, html="<html><body><a href='/journals/ijctm/articles/1'>Art</a></body></html>"),
                RenderResult(url="https://www.sciltp.com/t", final_url="https://www.sciltp.com/t", error="TimeoutError: exceeded 30000ms", error_type="TIMEOUT"),
                RenderResult(url="https://www.sciltp.com/c", final_url="https://www.sciltp.com/c", error="TargetClosedError: browser closed", error_type="TARGET_CLOSED"),
                RenderResult(url="https://www.sciltp.com/e", final_url="https://www.sciltp.com/e", status=200, html="   "),
            ])

            diag: dict = {"errors": []}
            async with PublisherCrawler(timeout_seconds=10.0, delay_seconds=0.0) as crawler:
                crawler._js_engine = fake_engine

                # 1. Success
                ok_html = await crawler._render_js_page("https://www.sciltp.com/j", wait_selector="a[href*='/articles/']", diagnostics=diag)
                self.assertIn("Art", ok_html or "")
                # 2. Navigation timeout
                self.assertIsNone(await crawler._render_js_page("https://www.sciltp.com/t", diagnostics=diag))
                # 3. TargetClosedError
                self.assertIsNone(await crawler._render_js_page("https://www.sciltp.com/c", diagnostics=diag))
                # 4. Empty content
                self.assertIsNone(await crawler._render_js_page("https://www.sciltp.com/e", diagnostics=diag))

                # Reused single engine across all 4 calls
                self.assertEqual(fake_engine.render_page.await_count, 4)

            # __aexit__ closed the JS engine cleanly
            fake_engine.close.assert_awaited_once()

            cats = [e["failure_category"] for e in diag["errors"]]
            self.assertEqual(cats, ["TIMEOUT", "TARGET_CLOSED", "EMPTY_RENDERED_CONTENT"])
            self.assertEqual(diag["js_render_failures"], 3)

        asyncio.run(_run())


class TestPhaseHRedirectGateClassification(unittest.TestCase):
    def test_06_redirect_gate_classified_blocked_not_keyword_mismatch(self):
        status = classify_site_status(
            engine="custom_archive",
            paper_statuses=[],
            discovered_articles=0,
            direct_access_status="ACCESSIBLE",
            fallback_used="NONE",
            failure_reason="HTTP_307_REDIRECT_GATE",
            pdfs_downloaded=0,
        )
        self.assertEqual(status, "BLOCKED_OR_RESTRICTED")
        self.assertNotEqual(status, "NO_MATCHING_PAPERS")

        status2 = classify_site_status(
            engine="custom_archive",
            paper_statuses=[],
            discovered_articles=0,
            direct_access_status="ACCESSIBLE",
            fallback_used="NONE",
            failure_reason="HTTP_REDIRECT_GATE",
            pdfs_downloaded=0,
        )
        self.assertEqual(status2, "BLOCKED_OR_RESTRICTED")

        status3 = classify_site_status(
            engine="custom_archive",
            paper_statuses=[],
            discovered_articles=0,
            direct_access_status="HTTP_307_REDIRECT_GATE",
            fallback_used="NONE",
            failure_reason="",
            pdfs_downloaded=0,
        )
        self.assertEqual(status3, "BLOCKED_OR_RESTRICTED")

    def test_07_custom_archive_preserves_307_status_and_location(self):
        async def _run():
            resp = httpx.Response(
                307,
                headers={"server": "Sucuri/Cloudproxy", "location": "https://www.sciencexcel.com/challenge"},
                text="",
                request=httpx.Request("GET", "https://www.sciencexcel.com/archives-of-microbiology-and-infectious-diseases"),
            )
            crawler = CustomArchiveCrawler(timeout_seconds=5.0, delay_seconds=0.0)
            with patch.object(crawler, "_get", AsyncMock(return_value=resp)):
                res = await crawler.crawl(
                    start_url="https://www.sciencexcel.com/archives-of-microbiology-and-infectious-diseases",
                    keyword="infection",
                    max_pages=1,
                    max_pdfs=1,
                    persist_to_firestore=False,
                    download_pdfs=False,
                )
            diag = res["diagnostics"]
            self.assertEqual(diag["failure_category"], "HTTP_307_REDIRECT_GATE")
            self.assertEqual(diag["http_status"], 307)
            self.assertEqual(diag["redirect_location"], "https://www.sciencexcel.com/challenge")
            self.assertEqual(diag["errors"][0]["status_code"], 307)
            self.assertEqual(diag["errors"][0]["redirect_location"], "https://www.sciencexcel.com/challenge")

        asyncio.run(_run())


class TestPhaseHFirestoreEmulatorAndDeps(unittest.TestCase):
    def test_08_emulator_url_validation_and_mode_switching(self):
        # Absent -> None (production untouched)
        self.assertIsNone(resolve_firestore_emulator_base_url(None, "demo-proj"))
        self.assertIsNone(resolve_firestore_emulator_base_url("", "demo-proj"))

        # Valid loopback hosts accepted
        for raw, expected in [
            ("127.0.0.1:8080", "http://127.0.0.1:8080/v1/projects/demo-proj/databases/(default)/documents"),
            ("localhost:9090", "http://localhost:9090/v1/projects/demo-proj/databases/(default)/documents"),
            ("[::1]:8080", "http://[::1]:8080/v1/projects/demo-proj/databases/(default)/documents"),
            ("http://127.0.0.1:8080", "http://127.0.0.1:8080/v1/projects/demo-proj/databases/(default)/documents"),
        ]:
            self.assertEqual(resolve_firestore_emulator_base_url(raw, "demo-proj"), expected)

        # Invalid or non-loopback hosts rejected strictly
        for bad in [
            "firestore.googleapis.com:443",
            "example.com:8080",
            "10.0.0.5:8080",
            "https://127.0.0.1:8080",
            "user:pass@127.0.0.1:8080",
            "127.0.0.1",
            "127.0.0.1:99999",
            "127.0.0.1:8080/extra",
        ]:
            with self.assertRaises(ValueError, msg=f"Should reject {bad}"):
                resolve_firestore_emulator_base_url(bad, "demo-proj")

    def test_09_emulator_initialize_skips_creds_and_omits_auth_header(self):
        fs = FirebaseStore()
        orig_proj = app.config.settings.firebase_project_id
        app.config.settings.firebase_project_id = "demo-researchreach"
        try:
            with (
                patch.dict(os.environ, {"FIRESTORE_EMULATOR_HOST": "127.0.0.1:8080"}, clear=False),
                patch("app.firebase_store.firebase_admin.initialize_app") as mock_init,
            ):
                fs.initialize()
                mock_init.assert_not_called()
                self.assertTrue(fs.emulator_mode)
                self.assertEqual(
                    fs.base_url,
                    "http://127.0.0.1:8080/v1/projects/demo-researchreach/databases/(default)/documents",
                )
                self.assertNotIn("Authorization", fs._headers())

                # Mocked round-trip write sends zero Authorization header
                fake_resp = MagicMock()
                fake_resp.status_code = 200
                fake_resp.json.return_value = {"name": "projects/demo-researchreach/databases/(default)/documents/crawl_jobs/j1"}
                fake_resp.raise_for_status.return_value = None
                with patch.object(fs.session, "patch", return_value=fake_resp) as mock_patch:
                    fs.save_job({"job_id": "j1", "status": "QUEUED"})
                    sent_headers = mock_patch.call_args.kwargs["headers"]
                    self.assertNotIn("Authorization", sent_headers)
                    self.assertTrue(mock_patch.call_args.args[0].startswith("http://127.0.0.1:8080/"))
        finally:
            app.config.settings.firebase_project_id = orig_proj

    def test_10_all_six_engines_share_firebase_store_singleton(self):
        import app.api_index_crawler
        import app.custom_archive_crawler
        import app.js_crawler
        import app.ojs
        import app.publisher_crawler
        import app.repository_crawler

        shared = app.firebase_store.store
        for mod in (
            app.ojs,
            app.publisher_crawler,
            app.custom_archive_crawler,
            app.repository_crawler,
            app.api_index_crawler,
            app.js_crawler,
        ):
            self.assertIs(mod.store, shared)

    def test_11_requirements_pins_requests_explicitly(self):
        req_text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        lines = [ln.strip() for ln in req_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self.assertTrue(any(ln.startswith("requests==") for ln in lines), "requests must be explicitly pinned")


if __name__ == "__main__":
    unittest.main()
