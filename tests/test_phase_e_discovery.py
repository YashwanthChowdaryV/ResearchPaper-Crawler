"""Phase E regression tests for Pattern 3 and Pattern 6 discovery quality improvements."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.custom_archive_adapters import get_custom_adapter, identify_custom_archive
from app.custom_archive_crawler import _select_direct_pdf_candidates
from app.custom_archive_discovery import (
    discover_archive_links,
    discover_direct_pdf_entries,
    is_full_issue_pdf,
)
from app.js_article_discovery import discover_article_links_dom
from app.js_crawler import _is_non_research_js_page


class PhaseEDiscoveryTests(unittest.TestCase):
    def test_01_site_071_mixed_archive_traverses_html_issues_and_skips_full_issue_pdf(self):
        # Mixed archive index: 2 giant archive PDFs + 4 HTML year-issue links.
        html = """
        <html><body>
          <table>
            <tr>
              <td><a href="/media/316/cms_65574285f05c4.pdf">PDF</a></td>
              <td><a href="/2026-1.65787.html">1|2026</a></td>
              <td><a href="/2026-2.65810.html">2|2026</a></td>
              <td><a href="/2025-1.65747.html">1|2025</a></td>
              <td><a href="/abstract-2025-4.65769.html">4|2025</a></td>
            </tr>
            <tr>
              <td><a href="/media/316/cms_69e4ea4a5f3af.pdf">PDF2</a></td>
            </tr>
          </table>
        </body></html>
        """
        soup = BeautifulSoup(html, "lxml")
        ident = identify_custom_archive("https://www.hippocampus.de/Archiv.12256.html", html, soup=soup)
        self.assertEqual(ident["technology"], "MIXED_HTML_ISSUE_ARCHIVE")
        self.assertEqual(ident["adapter"], "generic_custom")
        self.assertFalse(get_custom_adapter(ident).direct_pdf_mode)

        # Concrete non-abstract issue pages must be discovered cleanly; abstract-only pages excluded.
        adapter = get_custom_adapter(ident)
        seeded = adapter.seed_listing_urls("https://www.hippocampus.de/Archiv.12256.html", soup)
        self.assertEqual(len(seeded), 3)
        self.assertTrue(seeded[0].endswith("/2026-1.65787.html"))
        self.assertFalse(any("abstract-" in u for u in seeded))

        # German full-issue PDF inside an issue page must be excluded.
        self.assertTrue(is_full_issue_pdf("https://www.hippocampus.de/media/316/cms_x.pdf", "Download der gesamten Ausgabe >>"))
        issue_html = """
        <html><body>
          <p>Schlaganfall Rehabilitation Studie <a href="/media/316/art1.pdf">[Volltext (pdf)]</a></p>
          <p><a href="/media/316/full.pdf">Download der gesamten Ausgabe &gt;&gt;</a></p>
        </body></html>
        """
        entries = discover_direct_pdf_entries(BeautifulSoup(issue_html, "lxml"), "https://www.hippocampus.de/2026-1.65787.html")
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["pdf_url"].endswith("/art1.pdf"))
        self.assertIn("Schlaganfall", entries[0]["title_hint"])

    def test_02_site_052_bounded_container_hint_and_keyword_prefilter(self):
        html = """
        <html><body><ul>
          <li>Conducting a Spearman Correlation in R <a href="/RegularArticles/vol22-3/p119/index.html">Full information</a> <a href="/RegularArticles/vol22-3/p119/p119.pdf">Full text PDF</a> Elmawazini, Noura</li>
          <li>Clinical Trials Methodology in Applied Statistics <a href="/RegularArticles/vol22-3/p128/index.html">Full information</a> <a href="/RegularArticles/vol22-3/p128/p128.pdf">Full text PDF</a> Smith, Jane</li>
          <li>Reproducible Workflows for Psychology Experiments <a href="/RegularArticles/vol22-3/p149/index.html">Full information</a> <a href="/RegularArticles/vol22-3/p149/p149.pdf">Full text PDF</a> Doe, John</li>
        </ul></body></html>
        """
        entries = discover_direct_pdf_entries(BeautifulSoup(html, "lxml"), "https://www.tqmp.org/RegularArticles.html")
        self.assertEqual(len(entries), 3)
        # Each title_hint must stay scoped to its OWN <li> (never bleed neighboring articles).
        self.assertNotIn("Clinical Trials", entries[0]["title_hint"])
        self.assertNotIn("Full information", entries[0]["title_hint"])
        self.assertNotIn("Full text PDF", entries[0]["title_hint"])

        # 'mental health' -> rich listing mismatch skips blind downloads cleanly!
        cands_mh, unmatched_mh, rich_no_match = _select_direct_pdf_candidates(entries, "mental health")
        self.assertEqual(cands_mh, [])
        self.assertEqual(unmatched_mh, 3)
        self.assertTrue(rich_no_match)

        # 'clinical' -> selects ONLY the matching PDF.
        cands_cl, _, rich_cl = _select_direct_pdf_candidates(entries, "clinical")
        self.assertFalse(rich_cl)
        self.assertEqual([c["pdf_url"].split("/")[-1] for c in cands_cl], ["p128.pdf"])

        # 'psychology' -> selects ONLY the matching PDF.
        cands_ps, _, rich_ps = _select_direct_pdf_candidates(entries, "psychology")
        self.assertFalse(rich_ps)
        self.assertEqual([c["pdf_url"].split("/")[-1] for c in cands_ps], ["p149.pdf"])

    def test_03_site_034_base_href_resolution_and_html_body_prefilter(self):
        issue_html = """
        <html><head><base href="https://www.southsudanmedicaljournal.com/"/></head>
        <body>
          <a href="archive/november-2026/cancer-registry.html">Cancer registry in South Sudan</a>
        </body></html>
        """
        soup = BeautifulSoup(issue_html, "lxml")
        from app.custom_archive_discovery import resolve_page_base_url
        from urllib.parse import urljoin
        resolved = urljoin(resolve_page_base_url(soup, "https://www.southsudanmedicaljournal.com/archive/november-2026/"), "archive/november-2026/cancer-registry.html")
        self.assertEqual(resolved, "https://www.southsudanmedicaljournal.com/archive/november-2026/cancer-registry.html")
        self.assertNotIn("/archive/november-2026/archive/", resolved)

        # Verify rich listing pre-filter allows empty-hint PDFs to pass when hints are missing.
        sparse_entries = [
            {"pdf_url": "https://example.org/1.pdf", "title_hint": "PDF", "row_context": ""},
            {"pdf_url": "https://example.org/2.pdf", "title_hint": "PDF", "row_context": ""},
        ]
        cands, _, rich_no = _select_direct_pdf_candidates(sparse_entries, "mental health")
        self.assertFalse(rich_no)
        self.assertEqual(len(cands), 2)

    def test_04_site_047_filters_category_hubs_self_links_and_utility_guides(self):
        page_url = "https://www.therapyroute.com/article/understanding-chronic-illness-by-therapedia"
        html = """
        <html><body>
          <a href="/articles/addiction">Addiction</a>
          <a href="/articles/mental-health">Mental Health (410)</a>
          <a href="/articles/glossary">glossary (221)</a>
          <a href="/article/understanding-chronic-illness-by-therapedia#ref">Reference</a>
          <a href="/article/ambulance-emergency-numbers-worldwide-list-by-therapyroute">local emergency service</a>
          <a href="/article/helplines-suicide-hotlines-and-crisis-lines-from-around-the-world">local helpline</a>
          <a href="/article/mental-health-licensing-regulation-in-australia-2025-guide-by-therapyroute">Licensing</a>
          <a href="/article/cognitive-behavioral-therapy-for-mental-health-by-dr-jane-smith">CBT for Mental Health</a>
          <a href="/article/art-therapy-for-children-with-cancer-by-clinic">Art therapy</a>
        </body></html>
        """
        urls = discover_article_links_dom(html, page_url, keyword="mental health")
        joined = "\n".join(urls)
        self.assertNotIn("/articles/addiction", joined)
        self.assertNotIn("/articles/mental-health", joined)
        self.assertNotIn("/articles/glossary", joined)
        self.assertNotIn("ambulance-emergency-numbers", joined)
        self.assertNotIn("suicide-hotlines", joined)
        self.assertNotIn("licensing-regulation", joined)
        self.assertNotIn("understanding-chronic-illness-by-therapedia", joined)
        # Keyword-matching genuine article ranks FIRST!
        self.assertTrue(urls[0].endswith("/cognitive-behavioral-therapy-for-mental-health-by-dr-jane-smith"))
        self.assertEqual(len(urls), 2)

        # Unauthored non-research record guard skips directory pages without dropping authored/PDF records.
        self.assertTrue(_is_non_research_js_page({"title": "Articles about Addiction | TherapyRoute", "authors": [], "pdf_verified": False}))
        self.assertTrue(_is_non_research_js_page({"title": "Ambulance & Emergency Numbers – Worldwide List", "authors": [], "pdf_verified": False}))
        self.assertFalse(_is_non_research_js_page({"title": "CBT for Mental Health", "authors": [{"name": "Jane Smith"}], "pdf_verified": False}))
        self.assertFalse(_is_non_research_js_page({"title": "Articles about Addiction", "authors": [], "pdf_verified": True}))


if __name__ == "__main__":
    unittest.main()
