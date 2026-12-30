"""Independent unit & mocked integration tests for the Custom HTML/PHP Archive Engine.

Zero Firestore writes; zero external network calls.
"""
from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import export_clean_csv
from app import worker
from app.custom_archive_adapters import (
    CUSTOM_ADAPTER_REGISTRY,
    get_custom_adapter,
    identify_custom_archive,
)
from app.custom_archive_discovery import (
    discover_direct_pdf_entries,
    discover_pagination_links,
    extract_inline_article_cards,
    is_full_issue_pdf,
    parse_rss_article_links,
    resolve_page_base_url,
)
from app.author_email_extractor import is_editorial_email
from app.custom_archive_crawler import (
    _authors_likely_same_person,
    _clean_author_records,
    _extract_pretitle_authors_fallback,
    _is_false_positive_author_phrase,
    _split_glued_conjunction_name,
)
from app.pdf_affiliation_extractor import extract_pdf_affiliations
from app.publisher_parser import parse_publisher_article
from app.custom_archive_profiles import AdapterProfileStore
from app.main import app


def test_technology_detection_and_adapter_selection():
    cases = [
        ("https://czasopisma.pan.pl/ppb/150350", "", {}, "DLIBRA_ARCHIVE", "direct_pdf_table"),
        ("https://www.tqmp.org/RegularArticles.html", "", {}, "STATIC_HTML_TABLE", "direct_pdf_table"),
        ("https://www.ojafr.ir/main/", "Joomla! 1.5", {}, "JOOMLA_PHP_TABLE", "direct_pdf_table"),
        ("https://ajns.paans.org/archives/", "", {}, "WORDPRESS", "wordpress_journal"),
        ("https://mppt.hu/en/journal/", "", {}, "WORDPRESS", "wordpress_journal"),
        ("https://foodchemistryjournal.com/open-access/", "", {}, "WORDPRESS", "wordpress_journal"),
        ("https://www.reesme.com/archivo/", "", {}, "WORDPRESS", "wordpress_journal"),
        ("https://japsonline.com/past-issue.php", "", {}, "PHP_ARCHIVE", "php_query_archive"),
        ("https://www.southsudanmedicaljournal.com/archive/", "", {}, "PHP_ARCHIVE", "php_query_archive"),
        ("https://www.pediatriconcall.com/pediatric-journal/all-issues", "", {}, "ASPNET_TABLE", "php_query_archive"),
        ("https://aucpp.ro/archive/", "", {}, "CUSTOM_CMS", "custom_card_archive"),
        ("https://insights.eaipp.org/en/arhiva/", "", {}, "CUSTOM_CMS", "custom_card_archive"),
        ("https://journal.psyntegra.com/2026/4/", "", {}, "CUSTOM_CMS", "custom_card_archive"),
        ("https://www.jelsciences.com/archive", "", {}, "CUSTOM_CMS", "custom_card_archive"),
        ("https://www.neuralpress.org/issues/jmn", "", {}, "CUSTOM_CMS", "custom_card_archive"),
        ("https://www.reseaprojournals.com/journals/nutraceuticals-health/archive/probiotic-tablet", "", {"x-powered-by": "Next.js"}, "NEXTJS_SSR", "nextjs_direct_article"),
        ("https://najp.us/issues", "", {}, "SCHOLASTICA_ANGULAR_SPA", "spa_scholastica_reuse"),
        ("https://www.sciencexcel.com/x", "", {"server": "Sucuri/Cloudproxy"}, "SUCURI_PROTECTED", "generic_custom"),
        ("https://unknown-site.example/", "<html></html>", {}, "UNKNOWN", "generic_custom"),
    ]
    for url, html, hdrs, exp_tech, exp_adapter in cases:
        ident = identify_custom_archive(url, html, hdrs, BeautifulSoup(html, "lxml"))
        assert ident["technology"] == exp_tech, f"{url}: got {ident['technology']}"
        assert ident["adapter"] == exp_adapter, f"{url}: got {ident['adapter']}"
        adapter = get_custom_adapter(ident)
        assert adapter.name == exp_adapter
        assert adapter.name in CUSTOM_ADAPTER_REGISTRY


def test_direct_pdf_table_discovery():
    html = """
    <table>
      <tr>
        <td>Cognitive Control in Bilingual Adults</td>
        <td><a href="/RegularArticles/vol22-3/p119/p119.pdf">PDF</a></td>
      </tr>
      <tr>
        <td>GDPR Privacy Notice</td>
        <td><a href="/docs/gdpr-policy.pdf">PDF</a></td>
      </tr>
      <tr>
        <td>Polish Psychological Bulletin Paper</td>
        <td><a href="/Content/131658/PDF/2024-PPB-01.pdf?handler=pdf">Download</a></td>
      </tr>
    </table>
    """
    entries = discover_direct_pdf_entries(BeautifulSoup(html, "lxml"), "https://www.tqmp.org/RegularArticles.html")
    urls = [e["pdf_url"] for e in entries]
    assert "https://www.tqmp.org/RegularArticles/vol22-3/p119/p119.pdf" in urls
    assert "https://www.tqmp.org/Content/131658/PDF/2024-PPB-01.pdf?handler=pdf" in urls
    assert not any("gdpr-policy" in u for u in urls)
    assert "Cognitive Control in Bilingual Adults" in entries[0]["title_hint"]


def test_wordpress_php_card_nextjs_scholastica_adapters():
    # WordPress (REESME: /issues/34.html is a listing, /articles/215.html is an article)
    wp = get_custom_adapter("wordpress_journal")
    wp_soup = BeautifulSoup(
        '<a href="/archivo/numero/3">No 3</a>'
        '<a href="/ARCHIVO_REESME/issues/34.html">Issue 34</a>'
        '<a href="/ARCHIVO_REESME/articles/215.html">Article 215</a>'
        '<a href="/about/">About</a>',
        "lxml",
    )
    seeded_wp = wp.seed_listing_urls("https://www.reesme.com/archivo/", wp_soup)
    assert any(u.endswith("/archivo/numero/3") for u in seeded_wp)
    assert any(u.endswith("/ARCHIVO_REESME/issues/34.html") for u in seeded_wp)
    assert wp.discover_articles(wp_soup, "https://www.reesme.com/ARCHIVO_REESME/issues/34.html") == [
        "https://www.reesme.com/ARCHIVO_REESME/articles/215.html"
    ]

    # PHP query archive (JAPS)
    php = get_custom_adapter("php_query_archive")
    php_soup = BeautifulSoup(
        '<a href="/past-articles.php?issueid=204">Issue 204</a>'
        '<a href="/abstract.php?articleid=9001">Paper</a>',
        "lxml",
    )
    assert php.seed_listing_urls("https://japsonline.com/past-issue.php", php_soup)[0].endswith("issueid=204")
    assert php.discover_articles(php_soup, "https://japsonline.com/past-articles.php?issueid=204") == [
        "https://japsonline.com/abstract.php?articleid=9001"
    ]

    # Next.js direct article (ReseaPro)
    nx = get_custom_adapter("nextjs_direct_article")
    art_url = "https://www.reseaprojournals.com/journals/nutraceuticals-health/archive/probiotic-effervescent-tablet-for-gut-health"
    assert nx.is_article_url(art_url) is True
    nx_soup = BeautifulSoup(f'<a href="{art_url}/fulltext.pdf">PDF</a>', "lxml")
    assert nx.discover_pdfs(nx_soup, art_url) == [f"{art_url}/fulltext.pdf"]

    # Scholastica SPA reuse (NAJP)
    najp = get_custom_adapter("spa_scholastica_reuse")
    assert najp.requires_js_rendering is True
    assert najp.discover_articles(
        BeautifulSoup('<a href="/article/999-test-article">Test</a>', "lxml"),
        "https://najp.us/issue/12-vol-28",
    ) == ["https://najp.us/article/999-test-article"]

    # RSS parsing & pagination
    rss = '<rss><channel><item><link>https://mppt.hu/2026/05/sample-study/</link></item><item><link>https://evil.org/x</link></item></channel></rss>'
    assert parse_rss_article_links(rss, "https://mppt.hu/") == ["https://mppt.hu/2026/05/sample-study"]
    assert discover_pagination_links(BeautifulSoup('<a rel="next" href="?page=2">Next</a>', "lxml"), "https://example.org/?page=1") == ["https://example.org/?page=2"]


def test_profile_store_concurrency():
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "custom_profiles.json"

        def _write(i: int):
            AdapterProfileStore(p).record_observation(
                url="https://japsonline.com/past-issue.php",
                platform="PHP_ARCHIVE",
                succeeded=(i % 2 == 0),
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_write, range(12)))

        st = AdapterProfileStore(p)
        assert st.load()["profiles"]["host:japsonline.com"]["observations"] == 12
        assert st.get_validated_profile("https://japsonline.com/") is None


def test_worker_api_and_csv_compatibility():
    # Mocked in-memory job store
    class _Mem:
        def __init__(self):
            self.jobs = {}
            self.transitions = {}

        def save_job(self, job):
            jid = job["job_id"]
            self.jobs[jid] = dict(job)
            self.transitions.setdefault(jid, []).append(job["status"])

        def get_job(self, jid):
            return dict(self.jobs[jid]) if jid in self.jobs else None

    mem = _Mem()
    mem.save_job({"job_id": "ca-1", "status": "QUEUED", "engine": "custom_archive"})

    class _FakeCrawler:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def crawl(self, **kwargs):
            assert kwargs["persist_to_firestore"] is False
            return {
                "platform": "custom_archive",
                "adapter_used": "nextjs_direct_article",
                "support_status": "FULL_EXTRACTION",
                "journal": {"platform_detection": {"technology": "NEXTJS_SSR", "archive_pattern": "NEXTJS_SSR_ARCHIVE"}},
                "discovered_article_count": 1,
                "matching_pdf_count": 1,
                "diagnostics": {"pdf_downloaded": 0, "valid_titles": 1, "valid_authors": 3, "emails_found": 1, "emails_matched": 1, "firebase_saved": 0, "failure_category": None, "errors": []},
            }

    args = argparse.Namespace(
        job_id="ca-1",
        journal_url="https://www.reseaprojournals.com/journals/nutraceuticals-health/archive/x",
        keyword="",
        max_pages=2,
        max_pdfs=1,
        engine="custom_archive",
        no_download_pdfs=True,
        dry_run=True,
    )
    with patch.object(worker, "store", mem), patch("app.custom_archive_crawler.CustomArchiveCrawler", _FakeCrawler):
        asyncio.run(worker.run_job(args))

    assert mem.transitions["ca-1"] == ["QUEUED", "RUNNING", "COMPLETED"]
    assert mem.get_job("ca-1")["platform"] == "custom_archive"
    assert mem.get_job("ca-1")["adapter_used"] == "nextjs_direct_article"

    # API route dispatch test
    client = TestClient(app)
    cmds = []

    class _Proc:
        pid = 5555

    with patch("app.main.store", mem), patch("app.main.subprocess.Popen", side_effect=lambda c, **kw: (cmds.append(list(c)), _Proc())[1]):
        r = client.post("/api/v1/crawl/custom-archive", json={
            "journal_url": "https://japsonline.com/past-issue.php",
            "persist_to_firestore": False,
            "download_pdfs": False,
        })
    assert r.status_code == 200
    assert r.json()["platform"] == "custom_archive"
    assert "--engine" in cmds[0] and "custom_archive" in cmds[0]
    assert "--dry-run" in cmds[0]

    # Exact 11-column CSV schema untouched
    assert export_clean_csv.CSV_COLUMNS == [
        "article_url", "title", "title_source", "author_order", "author_name",
        "author_source", "author_email", "email_match_confidence",
        "article_emails", "unassigned_emails", "keyword",
    ]


def test_base_href_resolution_prevents_doubled_segments():
    # SSMJ regression: <base href="https://www.southsudanmedicaljournal.com/">
    html = (
        '<html><head><base href="https://www.southsudanmedicaljournal.com/"/></head>'
        '<body><a href="archive/november-2026/">Vol 19 Issue 4</a></body></html>'
    )
    soup = BeautifulSoup(html, "lxml")
    assert resolve_page_base_url(soup, "https://www.southsudanmedicaljournal.com/archive/") == "https://www.southsudanmedicaljournal.com/"
    php = get_custom_adapter("php_query_archive")
    seeded = php.seed_listing_urls("https://www.southsudanmedicaljournal.com/archive/", soup)
    assert "https://www.southsudanmedicaljournal.com/archive/november-2026" in seeded
    assert not any("/archive/archive/" in u for u in seeded)

    issue_html = (
        '<html><head><base href="https://www.southsudanmedicaljournal.com/"/></head>'
        '<body><main><a href="archive/november-2026/liver-abscess-in-a-child-a-case-report.html">Case</a></main></body></html>'
    )
    arts = php.discover_articles(BeautifulSoup(issue_html, "lxml"), "https://www.southsudanmedicaljournal.com/archive/november-2026/")
    assert arts == ["https://www.southsudanmedicaljournal.com/archive/november-2026/liver-abscess-in-a-child-a-case-report.html"]


def test_inline_article_cards_and_full_issue_pdf_skip():
    # AUCPP regression: rich <article> cards linking directly to individual PDFs.
    html = """
    <section>
      <header><a href="/wp-content/uploads/2026/06/AUC_PP_2026_volume_no_48_issue_1.pdf">Download complete Volume 48, issue 1</a></header>
      <article class="article-entry">
        <h3 class="article-entry__title">
          <a href="/wp-content/uploads/2026/06/1.FEHINTOLA_AUC_PP_pp_9-21.pdf">PREVALENCE OF DEMEANING BEHAVIORS <span class="visually-hidden">(PDF)</span></a>
        </h3>
        <ul class="author-list">
          <li><strong>Victor Ayodeji FEHINTOLA</strong></li>
          <li><strong>Habeeb Omoponle ADEWUYI</strong></li>
        </ul>
        <dl><dt>Keywords</dt><dd>Police officers; Ethical leadership</dd>
            <dt>DOI</dt><dd><a href="https://doi.org/10.5281/zenodo.21058547">10.5281/zenodo.21058547</a></dd></dl>
        <section class="article-entry__abstract"><h4>Abstract</h4><p>Cross-sectional survey of 100 officers.</p></section>
      </article>
    </section>
    """
    assert is_full_issue_pdf("https://aucpp.ro/wp-content/uploads/2026/06/AUC_PP_2026_volume_no_48_issue_1.pdf") is True
    cards = extract_inline_article_cards(BeautifulSoup(html, "lxml"), "https://aucpp.ro/archive/volume-48-issue-1/")
    assert len(cards) == 1
    c = cards[0]
    assert c["title"] == "PREVALENCE OF DEMEANING BEHAVIORS"
    assert [a["name"] for a in c["authors"]] == ["Victor Ayodeji FEHINTOLA", "Habeeb Omoponle ADEWUYI"]
    assert [a["author_order"] for a in c["authors"]] == [1, 2]
    assert c["doi"] == "10.5281/zenodo.21058547"
    assert c["keywords"] == ["Police officers", "Ethical leadership"]
    assert "Cross-sectional survey" in c["abstract"]


def test_stage2_site_patterns_eaipp_japs_foodchem_neuralpress():
    # EAIPP localized issue -> article hierarchy
    card = get_custom_adapter("custom_card_archive")
    ea_soup = BeautifulSoup(
        '<main><a href="/en/arhiva/3-2026">Issue 3 (2026)</a>'
        '<a href="/en/arhiva/3-2026/1">Article 1</a></main>',
        "lxml",
    )
    assert card.seed_listing_urls("https://insights.eaipp.org/en/arhiva/", ea_soup)[0].endswith("/en/arhiva/3-2026")
    assert card.discover_articles(ea_soup, "https://insights.eaipp.org/en/arhiva/3-2026") == [
        "https://insights.eaipp.org/en/arhiva/3-2026/1"
    ]

    # JAPS article_id query param (with underscore + extra sts param)
    php = get_custom_adapter("php_query_archive")
    japs_soup = BeautifulSoup('<a href="/abstract.php?article_id=4710&amp;sts=2">Abstract</a>', "lxml")
    assert php.discover_articles(japs_soup, "https://japsonline.com/past-articles.php?issueid=204") == [
        "https://japsonline.com/abstract.php?article_id=4710&sts=2"
    ]

    # FoodChemistry WordPress Day-and-Name permalink + /v12n3/ + Simple Download Monitor PDF
    wp = get_custom_adapter("wordpress_journal")
    fc_soup = BeautifulSoup(
        '<a href="/archive/">Archive</a><a href="/v12n3/">Vol 12 No 3</a>'
        '<article><a href="/2026/12/08/evaluating-green-and-conventional-extraction-methods/">Read More</a></article>',
        "lxml",
    )
    assert any(u.endswith("/v12n3") for u in wp.seed_listing_urls("https://foodchemistryjournal.com/open-access/", fc_soup))
    assert wp.seed_listing_urls("https://foodchemistryjournal.com/open-access/", fc_soup)[0].endswith("/v12n3")
    assert wp.discover_articles(fc_soup, "https://foodchemistryjournal.com/v12n3/") == [
        "https://foodchemistryjournal.com/2026/12/08/evaluating-green-and-conventional-extraction-methods"
    ]
    fc_art = BeautifulSoup('<a href="/?sdm_process_download=1&amp;download_id=4203">PDF</a>', "lxml")
    assert wp.discover_pdfs(fc_art, "https://foodchemistryjournal.com/2026/12/08/x/") == [
        "https://foodchemistryjournal.com/?sdm_process_download=1&download_id=4203"
    ]

    # NeuralPress multi-segment /articles/jmn/5/4/<slug>
    np_soup = BeautifulSoup('<main><a href="/articles/jmn/5/4/reason-formalizable">Button</a></main>', "lxml")
    assert card.discover_articles(np_soup, "https://www.neuralpress.org/issues/jmn/5/4") == [
        "https://www.neuralpress.org/articles/jmn/5/4/reason-formalizable"
    ]


def test_pretitle_author_fallback_ppb_layout():
    pdf_meta = {
        "page_texts": [
            {
                "page": 1,
                "text": (
                    "Magdalena Mosanya1 , Patrycja Uram2 , Dagna Kocur3\n"
                    "1Middlesex University Dubai, Dubai, United Arab Emirates\n"
                    "CORRESPONDING AUTHOR – Magdalena Mosanya, m.mosanya@mdx.ac.ae\n"
                    "Social media: Does it always hurt?\n"
                    "Abstract: Extensive social media usage..."
                ),
                "text_source": "native",
            }
        ]
    }
    authors, corr_author, corr_email = _extract_pretitle_authors_fallback(pdf_meta, "Social media: Does it always hurt?")
    assert authors == ["Magdalena Mosanya", "Patrycja Uram", "Dagna Kocur"]
    assert corr_author == "Magdalena Mosanya"
    assert corr_email == "m.mosanya@mdx.ac.ae"


def test_pdf_affiliation_extraction_and_false_positive_guards():
    # Simulated frontmatter text with numbered superscript affiliations (PPB pattern).
    tmp_path = None
    import fitz
    with tempfile.TemporaryDirectory() as tmp:
        pdf_p = Path(tmp) / "ppb_sample.pdf"
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((50, 60), "Magdalena Mosanya1 , Patrycja Uram2 , Dagna Kocur3")
        page.insert_text((50, 80), "1Middlesex University Dubai, Dubai, United Arab Emirates")
        page.insert_text((50, 95), "2Instytut Psychologii PAN, Warsaw, Poland")
        page.insert_text((50, 110), "3Department of Psychology, Silesian University, Katowice, Poland")
        page.insert_text((50, 130), "CORRESPONDING AUTHOR - Magdalena Mosanya, m.mosanya@mdx.ac.ae")
        page.insert_text((50, 150), "Social media: Does it always hurt?")
        page.insert_text((50, 170), "London, United Kingdom")
        page.insert_text((50, 190), "Abstract: Extensive social media usage causes dependence.")
        doc.save(pdf_p)
        doc.close()

        res = extract_pdf_affiliations(
            pdf_p,
            authors=["Magdalena Mosanya", "Patrycja Uram", "Dagna Kocur"],
            title="Social media: Does it always hurt?",
        )
        assert len(res["affiliations"]) == 3
        assert res["author_affiliations"]["Magdalena Mosanya"]["affiliations"] == ["Middlesex University Dubai, Dubai, United Arab Emirates"]
        assert res["author_affiliations"]["Patrycja Uram"]["affiliations"] == ["Instytut Psychologii PAN, Warsaw, Poland"]
        assert res["author_affiliations"]["Dagna Kocur"]["affiliations"] == ["Department of Psychology, Silesian University, Katowice, Poland"]
        # Bare city/country must NOT pollute affiliations.
        assert all("London, United Kingdom" not in a for a in res["affiliations"])

    # Prose sentences / journal names must NOT be extracted as affiliations.
    with tempfile.TemporaryDirectory() as tmp:
        pdf_e = Path(tmp) / "editorial_sample.pdf"
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((50, 60), "Annals of the University of Craiova, the Psychology-Pedagogy series")
        page.insert_text((50, 80), "With support from the Ministry of Health, the Faculty of Medicine was established in 2009.")
        page.insert_text((50, 100), "Abstract: Summary text.")
        doc.save(pdf_e)
        doc.close()
        res_e = extract_pdf_affiliations(pdf_e, authors=["Jane Doe"])
        assert res_e["affiliations"] == []


def test_email_classification_editorial_separation():
    # Live editorial addresses discovered in Stage 4 / Priority 3.
    assert is_editorial_email("journal.integrative.psy@gmail.com") is True
    assert is_editorial_email("chief.editor@neuralpress.org", journal_domain="neuralpress.org") is True
    assert is_editorial_email("southsudanmedicaljournal@gmail.com", journal_domain="southsudanmedicaljournal.com") is True
    assert is_editorial_email("reesme@reesme.com", journal_domain="reesme.com") is True
    assert is_editorial_email("mppt@mppt.hu", journal_domain="mppt.hu") is True
    # Legitimate author emails must NEVER be flagged as editorial.
    assert is_editorial_email("catherine.reason64@btinternet.com", journal_domain="neuralpress.org") is False
    assert is_editorial_email("a.wielgopolan2@uw.edu.pl", journal_domain="czasopisma.pan.pl") is False
    assert is_editorial_email("mppt_researcher@university.hu", journal_domain="mppt.hu") is False

    # insights.eaipp.org regression: publisher_parser must NOT leak editorial email back into emails[].
    html = (
        '<html><head>'
        '<meta name="citation_title" content="When Interpretation Is Not Enough">'
        '<meta name="citation_author" content="Đorđe Civrić">'
        '<meta name="citation_doi" content="10.67978/INSIGHTS.2026.3.1">'
        '</head><body><a href="mailto:journal.integrative.psy@gmail.com">Contact</a></body></html>'
    )
    parsed = parse_publisher_article(article_url="https://insights.eaipp.org/en/arhiva/3-2026/1", html_text=html)
    assert "journal.integrative.psy@gmail.com" in parsed["editorial_emails"]
    assert "journal.integrative.psy@gmail.com" not in parsed["emails"]
    assert "journal.integrative.psy@gmail.com" not in parsed["unassigned_emails"]
    assert parsed["email_classifications"]["journal.integrative.psy@gmail.com"] == "editorial"


def test_partial_sites_adapter_refinements():
    # AJNS: /journals/... issue page must NOT be treated as an article slug.
    wp = get_custom_adapter("wordpress_journal")
    ajns_html = (
        '<main>'
        '<a href="/journals/ajns-2026-vol-45-n1/">Vol 45 N1</a>'
        '<a href="/myasthenie-et-sarcoidose-a-propos-dun-cas-et-revue-de-la-litterature/">Case Report</a>'
        '</main>'
    )
    ajns_arts = wp.discover_articles(BeautifulSoup(ajns_html, "lxml"), "https://ajns.paans.org/journals/ajns-2026-vol-45-n1/")
    assert "https://ajns.paans.org/myasthenie-et-sarcoidose-a-propos-dun-cas-et-revue-de-la-litterature" in ajns_arts
    assert not any("/journals/" in u for u in ajns_arts)

    # Pediatric Oncall: /pediatric-journal/articles-pdf/1700 discovered without .pdf extension.
    php = get_custom_adapter("php_query_archive")
    po_soup = BeautifulSoup('<a href="/pediatric-journal/articles-pdf/1700">PDF</a>', "lxml")
    assert php.discover_pdfs(po_soup, "https://www.pediatriconcall.com/pediatric-journal/view-article/1700") == [
        "https://www.pediatriconcall.com/pediatric-journal/articles-pdf/1700"
    ]

    # MPPT: Hungarian editorial letter & GDPR PDFs excluded from direct PDF discovery.
    mppt_soup = BeautifulSoup(
        '<a href="/magazin/pdf/vol28issue3/NPH_2026_szeptember_p139-141_SzerkesztoiLevel.pdf">Letter</a>'
        '<a href="/wp-content/uploads/2019/05/adatkezelesi-tajekoztato-gdpr-mppt.pdf">GDPR</a>'
        '<a href="/magazin/pdf/vol28issue3/v28i3p142.pdf">Research Article Title Here</a>',
        "lxml",
    )
    pdfs = [e["pdf_url"] for e in discover_direct_pdf_entries(mppt_soup, "https://mppt.hu/en/project/volume-28-number-3-september-2026/")]
    assert pdfs == ["https://mppt.hu/magazin/pdf/vol28issue3/v28i3p142.pdf"]


def test_four_remaining_quality_fixes():
    # 1. MPPT direct-PDF fallback skips editorial letters and GDPR, recovers all 5 genuine PDFs.
    mppt_issue = BeautifulSoup(
        '<a href="/magazin/pdf/vol28issue3/NPH_2026_szeptember_p139-141_SzerkesztoiLevel.pdf">Editorial</a>'
        '<a href="/wp-content/uploads/2019/05/adatkezelesi-tajekoztato-gdpr-mppt.pdf">GDPR</a>'
        '<a href="/magazin/pdf/vol28issue3/v28i3p142.pdf">Article 1</a>'
        '<a href="/magazin/pdf/vol28issue3/v28i3p162.pdf">Article 2</a>'
        '<a href="/magazin/pdf/vol28issue3/v28i3p176.pdf">Article 3</a>'
        '<a href="/magazin/pdf/vol28issue3/v28i3p187.pdf">Article 4</a>'
        '<a href="/magazin/pdf/vol28issue3/v28i3p199.pdf">Article 5</a>',
        "lxml",
    )
    entries = discover_direct_pdf_entries(mppt_issue, "https://mppt.hu/en/project/volume-28-number-3-september-2026/")
    assert len(entries) == 5
    assert all("SzerkesztoiLevel" not in e["pdf_url"] and "gdpr" not in e["pdf_url"].lower() for e in entries)

    # 2. REESME excludes informacion-para-autores-as / bibliotecarios and prioritizes /issues/34.html.
    wp = get_custom_adapter("wordpress_journal")
    reesme_soup = BeautifulSoup(
        '<main>'
        '<a href="/ARCHIVO_REESME/index">Inicio</a>'
        '<a href="/archivo/numero/3">No 3</a>'
        '<a href="/ARCHIVO_REESME/issues/34.html">Num 21</a>'
        '<a href="/informacion-para-autores-as">Para autores/as</a>'
        '<a href="/informacion-para-bibliotecarios-as">Para bibliotecarios/as</a>'
        '</main>',
        "lxml",
    )
    seeded = wp.seed_listing_urls("https://www.reesme.com/archivo/", reesme_soup)
    assert seeded[0].endswith("/ARCHIVO_REESME/issues/34.html")
    arts = wp.discover_articles(reesme_soup, "https://www.reesme.com/archivo/")
    assert not any("informacion-para-autores" in u or "informacion-para-bibliotecarios" in u for u in arts)

    # 3. Prepositional / editorial phrase false-positive author guard.
    for bad in ("In Sudan", "Since Then", "The Ministry", "With Support"):
        assert _is_false_positive_author_phrase(bad) is True, bad
    for good in ("Jan van Dijk", "Marie de la Cruz", "Mariana Vieira da Silva", "Carlos del Toro", "Adrianna Wielgopolan"):
        assert _is_false_positive_author_phrase(good) is False, good

    # 4. Glued PDF conjunction splitter (conservative, preserves real -and names and clears right email).
    assert _split_glued_conjunction_name("Abenet Beleteand Michael Akwasi Antwi") == [
        "Abenet Belete",
        "Michael Akwasi Antwi",
    ]
    for safe in (
        "Jean Roland",
        "Ferdinand Smith",
        "Marie Bertrand Smith",
        "Suresh Anand Kumar",
        "Pierre Marchand",
        "Raj Anand Michael Smith",
    ):
        assert _split_glued_conjunction_name(safe) == [safe], safe

    cleaned = _clean_author_records([
        {"name": "In Sudan", "author_order": 1},
        {"name": "Abdi Yousuf Muhumed", "author_order": 2, "email": "20992793@mylife.unisa.ac.za"},
        {"name": "Abenet Beleteand Michael Akwasi Antwi", "author_order": 3, "email": "left@example.edu"},
    ])
    assert [c["name"] for c in cleaned] == ["Abdi Yousuf Muhumed", "Abenet Belete", "Michael Akwasi Antwi"]
    assert [c["author_order"] for c in cleaned] == [1, 2, 3]
    assert cleaned[1]["email"] == "left@example.edu"
    assert cleaned[2]["email"] is None


def test_reesme_duplicate_author_merge_preserves_credentials_and_order():
    # High-confidence match: identical folded surname + matching middle name + initial.
    assert _authors_likely_same_person("María Teresa Moreno-Casbas", "M. Teresa Moreno-Casbas RN") >= 0.90
    # Negative controls: MUST NOT merge distinct people or low-confidence single-initial matches.
    assert _authors_likely_same_person("María Teresa García", "M. Teresa Moreno-Casbas RN") == 0.0
    assert _authors_likely_same_person("Juan Carlos Pérez", "José Carlos Pérez") == 0.0
    assert _authors_likely_same_person("J. Smith", "John Smith") == 0.0
    assert _authors_likely_same_person("Anna Do", "Anna Doe") == 0.0

    # End-to-end record merge preserving author order, richer accented display name, credentials, email & affiliation.
    merged = _clean_author_records([
        {"name": "First Coauthor", "author_order": 1, "source": "OJS3_DOM"},
        {"name": "María Teresa Moreno-Casbas", "author_order": 2, "source": "OJS3_DOM", "affiliations": ["ISCIII"]},
        {"name": "M. Teresa Moreno-Casbas RN", "author_order": 3, "source": "PDF_LAYOUT", "email": "mt@isciii.es"},
        {"name": "Last Coauthor", "author_order": 4, "source": "OJS3_DOM"},
    ])
    assert [m["name"] for m in merged] == ["First Coauthor", "María Teresa Moreno-Casbas", "Last Coauthor"]
    assert [m["author_order"] for m in merged] == [1, 2, 3]
    assert merged[1]["credentials"] == ["RN"]
    assert merged[1]["email"] == "mt@isciii.es"
    assert merged[1]["affiliations"] == ["ISCIII"]
    assert merged[1]["merged_identity_confidence"] == 0.92


def test_hardening_html_title_prefix_issue_heading_and_js_render():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock, patch
    from bs4 import BeautifulSoup
    from app.author_merger import is_bad_title
    from app.custom_archive_crawler import CustomArchiveCrawler
    from app.html_metadata_extractor import extract_html_metadata

    # M2: HTML_TITLE_TAG strips leading WordPress "Journal | » " breadcrumb prefix only.
    soup = BeautifulSoup(
        "<html><head><title>AJNS – African Journal of Neurological Sciences | » MYASTHENIE ET SARCOÏDOSE</title></head><body></body></html>",
        "lxml",
    )
    meta = extract_html_metadata(soup, "https://ajns.paans.org/sample")
    assert meta["fields"]["title"]["value"] == "MYASTHENIE ET SARCOÏDOSE"

    # M3: Pure issue headings like "IJSP Number 8, 2026" rejected; real titles kept.
    assert is_bad_title("IJSP Number 8, 2026") is True
    assert is_bad_title("Issue 4 (2024)") is True
    assert is_bad_title("Cognitive Behavioral Therapy Outcomes: Study Number 8, 2026") is False

    # H5: _render_js_page uses domcontentloaded, closes browser, and records diagnostics on error.
    async def _run():
        crawler = CustomArchiveCrawler(timeout_seconds=5.0)
        diag = {"errors": []}
        fake_page = MagicMock()
        fake_page.goto = AsyncMock(side_effect=RuntimeError("TargetClosedError"))
        fake_browser = MagicMock()
        fake_browser.new_page = AsyncMock(return_value=fake_page)
        fake_browser.close = AsyncMock()
        fake_pw = MagicMock()
        fake_pw.chromium.launch = AsyncMock(return_value=fake_browser)
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=fake_pw)
        cm.__aexit__ = AsyncMock(return_value=False)
        with patch("playwright.async_api.async_playwright", return_value=cm):
            out = await crawler._render_js_page("https://najp.us/issues", diagnostics=diag)
        assert out is None
        assert len(diag["errors"]) == 1 and diag["errors"][0]["phase"] == "js_render"
        fake_browser.close.assert_awaited_once()

    asyncio.run(_run())


def main():
    tests = [
        test_technology_detection_and_adapter_selection,
        test_direct_pdf_table_discovery,
        test_wordpress_php_card_nextjs_scholastica_adapters,
        test_profile_store_concurrency,
        test_worker_api_and_csv_compatibility,
        test_base_href_resolution_prevents_doubled_segments,
        test_inline_article_cards_and_full_issue_pdf_skip,
        test_stage2_site_patterns_eaipp_japs_foodchem_neuralpress,
        test_pretitle_author_fallback_ppb_layout,
        test_pdf_affiliation_extraction_and_false_positive_guards,
        test_email_classification_editorial_separation,
        test_partial_sites_adapter_refinements,
        test_four_remaining_quality_fixes,
        test_reesme_duplicate_author_merge_preserves_credentials_and_order,
        test_hardening_html_title_prefix_issue_heading_and_js_render,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} CUSTOM ARCHIVE ENGINE TESTS PASSED")


if __name__ == "__main__":
    main()
