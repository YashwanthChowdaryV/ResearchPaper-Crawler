"""Regression tests for Phase 2–4 fixes uncovered by the 99-site validation campaign."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.bulk_validation.extraction_validator import classify_site_status, detect_extraction_method
from app.custom_archive_crawler import CustomArchiveCrawler
from app.js_crawler import JsRenderedCrawler
from app.publisher_crawler import PublisherCrawler
from app.publisher_public_sources import parse_oai_dc_xml
from export_clean_csv import CSV_COLUMNS


def _mock_resp(url: str, text: str = "", status_code: int = 200, content: bytes | None = None):
    r = MagicMock()
    r.url = url
    r.status_code = status_code
    r.text = text
    r.content = content if content is not None else text.encode("utf-8")
    r.headers = {"content-type": "text/html; charset=utf-8"}
    return r


class TestPatternOptimizationFixes(unittest.TestCase):
    def test_01_oai_dc_strips_affiliation_from_author_name(self):
        xml = """<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"
            xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"
            xmlns:dc="http://purl.org/dc/elements/1.1/">
          <ListRecords><record><header><identifier>oai:1</identifier></header>
            <metadata><oai_dc:dc>
              <dc:title>Epilepsy Outcomes in Children</dc:title>
              <dc:creator>Frączek-Szczepkowska, Anna; Clinical Department of Child Neurology, Rzeszow, Poland</dc:creator>
              <dc:creator>Steinborn, Barbara</dc:creator>
              <dc:identifier>https://journals.viamedica.pl/child_neurology/article/view/999</dc:identifier>
            </oai_dc:dc></metadata>
          </record></ListRecords>
        </OAI-PMH>"""
        recs = parse_oai_dc_xml(xml, max_records=5)
        self.assertEqual(len(recs), 1)
        authors = recs[0]["authors"]
        self.assertEqual(authors[0]["name"], "Frączek-Szczepkowska, Anna")
        self.assertEqual(authors[0]["affiliations"], ["Clinical Department of Child Neurology, Rzeszow, Poland"])
        self.assertEqual(authors[1]["name"], "Steinborn, Barbara")
        self.assertEqual(authors[1]["author_order"], 2)

    def test_02_publisher_crawler_enforces_pdf_download_cap_and_prefilter(self):
        archive_html = "<html><body>" + "".join(
            f'<a href="/article/{i}">Paper {i}</a>' for i in range(1, 10)
        ) + "</body></html>"

        def _art_html(i: int) -> str:
            return (
                f'<html><head><meta name="citation_title" content="Cardiology study number {i}">'
                f'<meta name="citation_abstract" content="This paper studies heart stent outcomes exclusively without any unrelated topics.">'
                f'<meta name="citation_pdf_url" content="https://examplepub.org/pdf/{i}.pdf"></head>'
                f'<body><a href="https://examplepub.org/pdf/{i}.pdf">PDF</a></body></html>'
            )

        download_calls: list[str] = []

        async def _fake_get(url: str):
            if url.endswith("/archive"):
                return _mock_resp(url, archive_html)
            for i in range(1, 10):
                if url.endswith(f"/article/{i}"):
                    return _mock_resp(url, _art_html(i))
            return _mock_resp(url, "", status_code=404)

        async def _fake_dl(pdf_url: str, out_dir: Path):
            download_calls.append(pdf_url)
            return {"path": out_dir / "x.pdf", "sha256": "abc", "final_url": pdf_url, "size_bytes": 100}

        async def _run():
            async with PublisherCrawler() as crawler:
                with patch.object(crawler, "_get", side_effect=_fake_get), \
                     patch.object(crawler, "_download_pdf", side_effect=_fake_dl):
                    return await crawler.crawl(
                        start_url="https://examplepub.org/archive",
                        keyword="mental health",
                        max_pages=1,
                        max_pdfs=2,
                        persist_to_firestore=False,
                        download_pdfs=True,
                        enable_public_api_fallback=False,
                    )

        res = asyncio.run(_run())
        self.assertEqual(len(download_calls), 0)  # pre-filtered by HTML metadata before any download!
        self.assertEqual(res["diagnostics"]["pdf_downloaded"], 0)
        self.assertGreater(res["diagnostics"]["pdfs_checked_no_keyword_match"], 0)

    def test_03_custom_archive_enforces_hard_pdf_cap_and_deduplicates(self):
        # Mode A direct-PDF archive (tqmp.org-like) with 10 PDFs and max_pdfs=3.
        home_html = "<html><body><table>" + "".join(
            f'<tr><td><a href="/Content/{i}/PDF/paper{i}.pdf">Unrelated Topic {i}</a></td></tr>'
            for i in range(1, 11)
        ) + '<tr><td><a href="/Content/1/PDF/paper1.pdf">Duplicate Link</a></td></tr></table></body></html>'

        download_calls: list[str] = []

        async def _fake_get(url: str):
            return _mock_resp(url, home_html)

        async def _fake_dl(pdf_url: str, out_dir: Path):
            download_calls.append(pdf_url)
            p = out_dir / f"{len(download_calls)}.pdf"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"%PDF-1.4")
            return {"path": p, "sha256": f"h{len(download_calls)}", "final_url": pdf_url, "size_bytes": 8}

        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                with patch("app.custom_archive_crawler.settings.local_data_dir", tmp), \
                     patch("app.custom_archive_crawler.extract_pdf_metadata", return_value={
                         "title": "Unrelated study",
                         "authors": ["Alice Smith"],
                         "emails": [],
                         "page_texts": ["Unrelated chemistry body text."],
                     }):
                    async with CustomArchiveCrawler() as crawler:
                        with patch.object(crawler, "_get", side_effect=_fake_get), \
                             patch.object(crawler, "_download_pdf", side_effect=_fake_dl):
                            return await crawler.crawl(
                                start_url="https://czasopisma.pan.pl/ppb/test",
                                keyword="mental health",
                                max_pages=1,
                                max_pdfs=3,
                                persist_to_firestore=False,
                                download_pdfs=True,
                            )

        res = asyncio.run(_run())
        self.assertEqual(len(download_calls), 3)  # HARD CAP strictly enforced!
        self.assertEqual(res["diagnostics"]["pdf_downloaded"], 3)
        self.assertEqual(res["diagnostics"]["pdfs_checked_no_keyword_match"], 3)
        self.assertEqual(len(res["results"]), 0)

    def test_04_custom_archive_mode_a_matches_keyword_in_pdf_body(self):
        home_html = '<html><body><table><tr><td><a href="/Content/1/PDF/p1.pdf">Polish Study</a></td></tr></table></body></html>'

        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "p1.pdf"
                p.write_bytes(b"%PDF-1.4")
                with patch("app.custom_archive_crawler.settings.local_data_dir", tmp), \
                     patch("app.custom_archive_crawler.extract_pdf_metadata", return_value={
                         "title": "Coping Patterns Among Polish Students",
                         "authors": ["Jan Kowalski"],
                         "authors_detailed": [{"name": "Jan Kowalski", "author_order": 1, "email": "jan@uw.edu.pl", "email_match_confidence": 0.9}],
                         "emails": ["jan@uw.edu.pl"],
                         "page_texts": ["This study examines mental health resilience in young adults."],
                     }):
                    async with CustomArchiveCrawler() as crawler:
                        with patch.object(crawler, "_get", return_value=_mock_resp("https://czasopisma.pan.pl/ppb/1", home_html)), \
                             patch.object(crawler, "_download_pdf", return_value={"path": p, "sha256": "s1", "final_url": "https://czasopisma.pan.pl/Content/1/PDF/p1.pdf", "size_bytes": 8}):
                            return await crawler.crawl(
                                start_url="https://czasopisma.pan.pl/ppb/1",
                                keyword="mental health",
                                max_pages=1,
                                max_pdfs=5,
                                persist_to_firestore=False,
                                download_pdfs=True,
                            )

        res = asyncio.run(_run())
        self.assertEqual(len(res["results"]), 1)
        self.assertTrue(res["results"][0]["pdf_downloaded"])
        self.assertEqual(res["results"][0]["authors"][0]["email"], "jan@uw.edu.pl")

    def test_05_scholastica_api_filters_out_cross_journal_articles(self):
        fake_api_payload = {
            "articles": [
                {
                    "id": 1,
                    "slug": "other-journal",
                    "title": "Mental health in another journal",
                    "url": "https://houstonhealthlaw.scholasticahq.com/article/1-other-journal",
                    "authors": [{"full_name": "Wrong Journal Author"}],
                },
                {
                    "id": 2,
                    "slug": "nzjp-paper",
                    "title": "Mental health in NZJP",
                    "url": "https://nzjp.scholasticahq.com/article/2-nzjp-paper",
                    "authors": [{"full_name": "Right Journal Author"}],
                },
            ]
        }
        api_resp = _mock_resp("https://nzjp.scholasticahq.com/api/v1/articles", "")
        api_resp.json = lambda: fake_api_payload

        async def _run():
            async with JsRenderedCrawler() as crawler:
                with patch.object(crawler.client, "get", new=AsyncMock(return_value=api_resp)):
                    return await crawler.crawl(
                        start_url="https://nzjp.scholasticahq.com/issues",
                        keyword="mental health",
                        max_pages=1,
                        max_articles=5,
                        download_pdfs=False,
                        persist_to_firestore=False,
                    )

        res = asyncio.run(_run())
        self.assertEqual(len(res["records"]), 1)
        self.assertIn("nzjp.scholasticahq.com", res["records"][0]["article_url"])
        self.assertEqual(res["diagnostics"]["platform_wide_filtered_out"], 1)
        self.assertEqual(res["records"][0]["extraction_mode"], "SCHOLASTICA_PUBLIC_API")

    def test_06_honest_extraction_method_and_status_rules(self):
        self.assertEqual(
            detect_extraction_method("javascript", title_source="JS_JSON_API", raw_method="SCHOLASTICA_PUBLIC_API", pdf_downloaded=False),
            "SCHOLASTICA_PUBLIC_API",
        )
        self.assertEqual(
            detect_extraction_method("javascript", title_source="JS_HTML_METADATA", raw_method="STATIC_HTTP_HTML", pdf_downloaded=False),
            "DIRECT_HTML",
        )
        self.assertEqual(
            detect_extraction_method("ojs", title_source="HTML_CITATION", pdf_downloaded=True),
            "DIRECT_PDF",
        )
        self.assertEqual(
            detect_extraction_method("publisher", title_source="OAI_PMH_DC", fallback_used="OAI_PMH_DC", pdf_downloaded=False),
            "OAI_PMH_DC",
        )
        self.assertEqual(
            detect_extraction_method("publisher", title_source="CROSSREF_METADATA", fallback_used="CROSSREF_METADATA", pdf_downloaded=False),
            "CROSSREF_FALLBACK",
        )
        # Timed-out partial save must be PARTIAL_EXTRACTION, never FULL_EXTRACTION.
        self.assertEqual(
            classify_site_status(
                engine="ojs",
                paper_statuses=["FULL_EXTRACTION", "FULL_EXTRACTION"],
                discovered_articles=3,
                direct_access_status="HTTP_200",
                fallback_used="NONE",
                failure_reason="SITE_TIMEOUT_PARTIAL_SAVED (3 papers)",
                pdfs_downloaded=3,
            ),
            "PARTIAL_EXTRACTION",
        )
        # Downloaded PDFs that fail processing must be FAILED, not NO_MATCHING_PAPERS.
        self.assertEqual(
            classify_site_status(
                engine="custom_archive",
                paper_statuses=[],
                discovered_articles=5,
                direct_access_status="ACCESSIBLE",
                fallback_used="NONE",
                failure_reason="PDF_DOWNLOADED_PROCESSING_FAILED",
                pdfs_downloaded=5,
            ),
            "FAILED",
        )
        # Exact 11-column CSV schema unchanged.
        self.assertEqual(
            list(CSV_COLUMNS),
            [
                "article_url", "title", "title_source", "author_order", "author_name",
                "author_source", "author_email", "email_match_confidence",
                "article_emails", "unassigned_emails", "keyword",
            ],
        )


if __name__ == "__main__":
    unittest.main()
