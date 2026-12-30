"""Regression and robustness tests for the upgraded OJS pattern model.

Covers all 10 improvement areas using realistic fixtures derived from the
81-journal batch (successful and problematic URLs):
  1. Automatic OJS version & page-structure detection (OJS 2.x, 3.x, catalog).
  2. Adaptive HTML metadata & DOM fallbacks (bepress/ePrints/PRISM, OJS 2.x/3.x).
  3. PDF discovery (viewFile, galley-link, obj_galley_link, data-pdf-url, PDF.js).
  4. Multilingual titles & authors (Arabic, Thai, Cyrillic, accented Latin).
  5. Title validation rejecting mastheads/sections/page ranges/ISSN/entities.
  6. Intelligent fallback & avoiding unnecessary OCR when native text exists.
  7. Archive pagination & issue discovery (/issue/archives, alphanumeric slugs,
     /issue/current fallback, multilingual labels).
  8. Retry handling (Retry-After) & meaningful failure classification
     (Anubis anti-bot, SSL, DNS, timeout, 429, 403, invalid PDF).
  9. Independent evidence-based confidence scores & HTML/PDF agreement.
 10. Evidenced shared correspondence & multiple emails per author.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.author_email_extractor import build_author_email_records
from app.author_merger import (
    clean_display_text,
    compute_extraction_confidences,
    deduplicate_author_records,
    is_bad_title,
    is_valid_author_display_name,
    merge_html_and_pdf_authors,
)
from app.html_metadata_extractor import extract_html_metadata
from app.metadata_extractor import _looks_like_person_name, extract_pdf_metadata
from app.ojs import OJSCrawler, _retry_after_seconds, classify_failure, detect_anti_bot_challenge


def test_ojs_version_and_page_detection():
    crawler = OJSCrawler()

    ojs3_html = """
    <html><head><meta name="generator" content="Open Journal Systems 3.3.0.14"></head>
    <body class="pkp_structure_page">
      <div class="obj_article_details">
        <a class="obj_galley_link pdf" href="/index.php/joned/article/view/50324/1234">PDF</a>
      </div>
    </body></html>
    """
    det3 = crawler.detect_ojs(
        BeautifulSoup(ojs3_html, "lxml"),
        "https://revistes.ub.edu/index.php/joned/article/view/50324",
    )
    assert det3["platform"] == "OJS_3X"
    assert det3["ojs_major"] == 3
    assert det3["ojs_version"] == "3.3.0.14"
    assert det3["page_type"] == "article"

    ojs2_html = """
    <html><head><meta name="generator" content="Open Journal Systems 2.4.8.5"></head>
    <body>
      <div id="articleTitle"><h3>Sample OJS2 Title</h3></div>
      <div id="authorString">Jane Doe, John Smith</div>
      <a href="/index.php/test/article/viewFile/101/202">PDF</a>
    </body></html>
    """
    det2 = crawler.detect_ojs(
        BeautifulSoup(ojs2_html, "lxml"),
        "https://example.org/index.php/test/article/view/101",
    )
    assert det2["platform"] == "OJS_2X"
    assert det2["ojs_major"] == 2
    assert det2["ojs_version"] == "2.4.8.5"

    cat_det = crawler.detect_ojs(
        BeautifulSoup('<div class="cmp_monograph_list"></div>', "lxml"),
        "https://ejournal.vfu.bg/index.php/vfu/en/catalog/category/psy/4",
    )
    assert cat_det["platform"] == "OJS_CATALOG"
    assert cat_det["page_type"] == "catalog"

    arch_det = crawler.detect_ojs(
        BeautifulSoup('<a href="/journal/index.php/jfr/issue/view/99">Vol 1</a>', "lxml"),
        "https://www.ccsenet.org/journal/index.php/jfr/issue/archives",
    )
    assert arch_det["page_type"] == "archive"


def test_adaptive_html_meta_and_dom_fallbacks():
    # bepress/ePrints/PRISM meta tags + entity unescaping
    bepress_html = """
    <html><head>
      <meta name="bepress_citation_title" content="Anxiety &amp; Resilience in Students">
      <meta name="bepress_citation_author" content="Alice Smith; Bob Jones">
      <meta name="eprints.id_number" content="10.1234/bepress.2025.01">
      <meta name="citation_author_email" content="alice@univ.edu">
    </head><body></body></html>
    """
    m1 = extract_html_metadata(bepress_html, "https://example.org/index.php/j/article/view/1")
    assert m1["title"] == "Anxiety & Resilience in Students"
    assert m1["authors"] == ["Alice Smith", "Bob Jones"]
    assert m1["doi"] == "10.1234/bepress.2025.01"
    assert "alice@univ.edu" in m1["emails"]

    # OJS 3.x DOM fallback (no meta tags) + editorial email filtering on visible text
    ojs3_dom = """
    <html><body>
      <div class="obj_article_details">
        <h1 class="page_title">Cognitive Flexibility Across Cultures</h1>
        <div class="item authors">
          <ul class="authors">
            <li>
              <span class="name">Maria García-Poveda</span>
              <span class="affiliation">Universidad de Sevilla</span>
              <span class="orcid"><a href="https://orcid.org/0000-0002-1825-0097">ORCID</a></span>
            </li>
            <li>
              <span class="name">Luka Kovačić</span>
              <span class="affiliation">University of Rijeka</span>
            </li>
          </ul>
        </div>
        <div class="item doi"><a href="https://doi.org/10.5555/ojs3.dom">doi</a></div>
        <div class="item published"><span class="value">2025-03-15</span></div>
        <div class="item abstract">
          This study examines cognitive flexibility across two European cohorts with standardized tasks and longitudinal follow-up.
        </div>
      </div>
      <footer>Contact: editorial@example.org or luka.kovacic@uniri.hr</footer>
    </body></html>
    """
    m2 = extract_html_metadata(ojs3_dom, "https://example.org/index.php/j/article/view/2")
    assert m2["title"] == "Cognitive Flexibility Across Cultures"
    assert m2["authors"] == ["Maria García-Poveda", "Luka Kovačić"]
    assert m2["doi"] == "10.5555/ojs3.dom"
    assert m2["publication_year"] == 2025
    assert "0000-0002-1825-0097" in m2["orcid_ids"]
    assert "luka.kovacic@uniri.hr" in m2["emails"]
    assert "editorial@example.org" not in m2["emails"]

    # OJS 2.x DOM fallback preserving single "Last, First" vs conjunction split
    ojs2_dom = """
    <html><body>
      <div id="articleTitle"><h3>Sleep Architecture and Mood Regulation</h3></div>
      <div id="authorString">Elena Petrova and Ivan Dimitrov</div>
      <div id="articleDOI">10.7777/ojs2.test</div>
    </body></html>
    """
    m3 = extract_html_metadata(ojs2_dom, "https://example.org/index.php/j/article/view/3")
    assert m3["title"] == "Sleep Architecture and Mood Regulation"
    assert m3["authors"] == ["Elena Petrova", "Ivan Dimitrov"]
    assert m3["doi"] == "10.7777/ojs2.test"

    # Single "Last, First" author must NOT be split into two fake tokens.
    m4 = extract_html_metadata(
        '<meta name="citation_author" content="Smith, John">',
        "https://example.org/index.php/j/article/view/4",
    )
    assert m4["authors"] == ["Smith, John"]


def test_pdf_discovery_and_pdfjs_unwrapping():
    crawler = OJSCrawler()
    article_url = "https://example.org/index.php/psy/article/view/44"
    html = """
    <html><body>
      <a class="galley-link" href="/index.php/psy/article/viewFile/44/99">Texto completo</a>
      <a class="obj_galley_link" href="/index.php/psy/article/view/44/100">Descargar PDF</a>
      <a data-pdf-url="/files/direct_44.pdf" href="#">View</a>
      <iframe src="/pdfjs/web/viewer.html?file=%2Fuploads%2Fpaper_44.pdf"></iframe>
      <a href="https://external-site.org/other.pdf">External PDF</a>
      <iframe src="/pdfjs/web/viewer.html?file=https%3A%2F%2Fevil.org%2Fref.pdf"></iframe>
    </body></html>
    """
    candidates = crawler.collect_pdf_candidates(BeautifulSoup(html, "lxml"), article_url)
    assert "https://example.org/index.php/psy/article/viewFile/44/99" in candidates
    assert "https://example.org/index.php/psy/article/view/44/100" in candidates
    assert "https://example.org/files/direct_44.pdf" in candidates
    assert "https://example.org/uploads/paper_44.pdf" in candidates
    assert not any("external-site.org" in c for c in candidates)
    assert not any("evil.org" in c for c in candidates)


def test_archive_pagination_and_alphanumeric_issue_slugs():
    crawler = OJSCrawler()

    # Plural /issue/archives (ccsenet.org) + multilingual archive labels
    ccsenet_html = """
    <html><body>
      <nav>
        <a href="/journal/index.php/jfr/issue/archives">All Issues</a>
        <a href="/journal/index.php/jfr/issue/current">Current</a>
      </nav>
    </body></html>
    """
    archives, j_urls = crawler.discover_archive_urls(
        BeautifulSoup(ccsenet_html, "lxml"),
        "https://www.ccsenet.org/journal/index.php/jfr/issue/archives",
    )
    assert "https://www.ccsenet.org/journal/index.php/jfr/issue/archives" in archives
    currents = crawler.discover_current_issue_urls(
        BeautifulSoup(ccsenet_html, "lxml"),
        "https://journals.ieditore.com/index.php/NEU/en/issue/archive",
        ["https://journals.ieditore.com/index.php/NEU/en"],
    )
    assert any(u.endswith("/issue/current") for u in currents)

    # Alphanumeric issue slug (ejournals.epublishing.ekt.gr/.../issue/view/29_1)
    ekt_html = """
    <html><body>
      <a href="/index.php/psychology/issue/view/29_1">Vol 29 No 1</a>
      <a href="/index.php/psychology/issue/view/28-2">Vol 28 No 2</a>
    </body></html>
    """
    issues = crawler.collect_issue_links(
        BeautifulSoup(ekt_html, "lxml"),
        "https://ejournals.epublishing.ekt.gr/index.php/psychology/issue/archive",
        "https://ejournals.epublishing.ekt.gr",
    )
    assert "https://ejournals.epublishing.ekt.gr/index.php/psychology/issue/view/29_1" in issues
    assert "https://ejournals.epublishing.ekt.gr/index.php/psychology/issue/view/28-2" in issues

    # Multilingual & numeric pagination
    pag_es = '<div class="cmp_pagination"><a href="?page=2">Siguiente</a></div>'
    assert crawler.collect_pagination(
        BeautifulSoup(pag_es, "lxml"),
        "https://example.org/index.php/j/issue/archive?page=1",
        "https://example.org",
    ) == ["https://example.org/index.php/j/issue/archive?page=2"]

    pag_num = '<div><a href="?archivePage=1">1</a><a href="?archivePage=2">2</a><a href="?archivePage=3">3</a></div>'
    assert crawler.collect_pagination(
        BeautifulSoup(pag_num, "lxml"),
        "https://example.org/index.php/j/issue/archive?archivePage=1",
        "https://example.org",
    ) == ["https://example.org/index.php/j/issue/archive?archivePage=2"]


def test_multilingual_arabic_thai_cyrillic_authors():
    # Previously stripped to empty key -> 15 zero-author articles in 81-site batch!
    samples = [
        ("أحمد محمد علي", "Arabic"),
        ("فاطمة الزهراء حسن", "Arabic"),
        ("สมชาย ใจดี", "Thai"),
        ("สุภาพร วงศ์ไทย", "Thai"),
        ("Иван Петров", "Cyrillic"),
        ("Мария Георгиева", "Cyrillic"),
        ("Isabel Brünecke", "Latin Unicode"),
    ]
    for name, label in samples:
        assert is_valid_author_display_name(name), f"Rejected valid {label} name: {name}"
        assert _looks_like_person_name(name), f"PDF person check rejected {label}: {name}"

    # Non-person Arabic/Thai terms must still be rejected
    assert not _looks_like_person_name("جامعة الملك سعود")
    assert not _looks_like_person_name("มหาวิทยาลัยเชียงใหม่")
    assert not _looks_like_person_name("บทคัดย่อ การวิจัย")

    merged, src, _ = merge_html_and_pdf_authors(
        html_authors=["أحمد محمد علي", "فاطمة الزهراء حسن"],
        html_source="HTML_CITATION",
        pdf_authors=["أحمد محمد علي"],
        pdf_source="PDF_LAYOUT",
    )
    assert [m["name"] for m in merged] == ["أحمد محمد علي", "فاطمة الزهراء حسن"]
    assert src == "HTML_CITATION"


def test_title_validation_and_entity_cleanup():
    assert clean_display_text("Stress &amp; Coping &#8211; A Review") == "Stress & Coping – A Review"

    bad_titles = [
        "Table of Contents",
        "Editorial Board",
        "Author Guidelines",
        "Copyright Notice",
        "Book Review",
        "Full Text",
        "pp. 12-34",
        "ISSN 1234-5678",
        "e-ISSN: 2045-123X",
        "Vol. 12, No. 3 (2025)",
        "Something Broken &amp;",
        "Editorial",
    ]
    for bt in bad_titles:
        assert is_bad_title(bt), f"Should reject bad title: {bt!r}"

    good_titles = [
        "Emotional Regulation and Academic Stress in University Students",
        "Mindfulness-Based Interventions for Chronic Pain: A Meta-Analysis",
        "Psihološki učinci digitalnog okruženja na adolescente",
        "فاعلية برنامج إرشادي لتنمية المرونة النفسية لدى طلبة الجامعة",
    ]
    for gt in good_titles:
        assert not is_bad_title(gt), f"Should accept valid title: {gt!r}"


def test_failure_classification_antibot_and_retry_after():
    anubis_html = "<html><title>Making sure you're not a bot!</title><script src='/.within.website/x/cmd/anubis/static/js/main.mjs'></script></html>"
    assert detect_anti_bot_challenge(anubis_html) == "anubis_pow"
    assert classify_failure(html=anubis_html) == "ANTI_BOT_CHALLENGE"

    assert classify_failure(error="[Errno 11002] getaddrinfo failed") == "DNS_ERROR"
    assert classify_failure(error="SSL: CERTIFICATE_VERIFY_FAILED") == "SSL_ERROR"
    assert classify_failure(error=httpx.ReadTimeout("timed out")) == "TIMEOUT"
    assert classify_failure(status_code=429) == "RATE_LIMITED"
    assert classify_failure(status_code=403) == "HTTP_403_BLOCKED"
    assert classify_failure(status_code=404) == "HTTP_4XX"
    assert classify_failure(status_code=503) == "HTTP_5XX"
    assert classify_failure(error="All connection attempts failed") == "CONNECTION_ERROR"
    assert classify_failure(error="Response did not contain a PDF signature") == "INVALID_PDF"

    resp_429 = httpx.Response(429, headers={"Retry-After": "7"})
    assert _retry_after_seconds(resp_429, 2.0) == 7.0
    resp_huge = httpx.Response(429, headers={"Retry-After": "999"})
    assert _retry_after_seconds(resp_huge, 2.0) == 30.0
    resp_none = httpx.Response(503)
    assert _retry_after_seconds(resp_none, 2.0) == 2.0


def test_shared_correspondence_and_multiple_emails():
    # Legitimate explicitly evidenced shared correspondence email must stay on both authors.
    shared_ev = [{
        "email": "lab-team@univ.edu",
        "source": "pymupdf",
        "before_segment": "Shared correspondence for Alice Smith and Bob Jones:",
        "context": "Shared correspondence for Alice Smith and Bob Jones: lab-team@univ.edu",
    }]
    res_shared = build_author_email_records(
        author_values=["Alice Smith", "Bob Jones"],
        email_values=["lab-team@univ.edu"],
        email_evidence=shared_ev,
    )
    deduped_shared = deduplicate_author_records(res_shared["authors"])
    assert len(deduped_shared) == 2
    assert deduped_shared[0]["email"] == "lab-team@univ.edu"
    assert deduped_shared[1]["email"] == "lab-team@univ.edu"

    # Un-evidenced email MUST NOT be duplicated across authors!
    plain_ev = [{
        "email": "alice.smith@univ.edu",
        "source": "pymupdf",
        "before_segment": "Alice Smith",
        "context": "Alice Smith, Bob Jones alice.smith@univ.edu",
    }]
    res_plain = build_author_email_records(
        author_values=["Alice Smith", "Bob Jones"],
        email_values=["alice.smith@univ.edu"],
        email_evidence=plain_ev,
    )
    deduped_plain = deduplicate_author_records(res_plain["authors"])
    assert deduped_plain[0]["email"] == "alice.smith@univ.edu"
    assert deduped_plain[1]["email"] is None

    # Multiple explicitly evidenced emails for a single author are preserved.
    multi_ev = [
        {"email": "alice.smith@univ.edu", "source": "pymupdf", "before_segment": "Alice Smith", "context": "Alice Smith alice.smith@univ.edu"},
        {"email": "asmith.alt@gmail.com", "source": "pymupdf", "before_segment": "Alice Smith", "context": "Alice Smith asmith.alt@gmail.com"},
    ]
    res_multi = build_author_email_records(
        author_values=["Alice Smith"],
        email_values=["alice.smith@univ.edu", "asmith.alt@gmail.com"],
        email_evidence=multi_ev,
    )
    assert res_multi["authors"][0]["email"] == "alice.smith@univ.edu"
    assert set(res_multi["authors"][0]["published_emails"]) == {
        "alice.smith@univ.edu",
        "asmith.alt@gmail.com",
    }


def test_independent_confidence_scores_and_agreement():
    high = compute_extraction_confidences(
        title="Cognitive Flexibility Across Cultures",
        title_source="HTML_CITATION",
        html_title="Cognitive Flexibility Across Cultures",
        pdf_title="Cognitive Flexibility Across Cultures",
        authors=[{"name": "Alice Smith", "email": "alice@univ.edu", "email_match_confidence": 0.96}],
        author_source="PDF_LAYOUT",
        html_authors=["Alice Smith"],
        pdf_authors=["Alice Smith"],
        emails=["alice@univ.edu"],
        email_source="PDF_CONTEXT",
    )
    assert high["title_confidence"] >= 0.95
    assert high["author_confidence"] >= 0.95
    assert high["email_confidence"] == 0.96
    assert high["html_pdf_agreement"]["title_similarity"] == 1.0
    assert high["html_pdf_agreement"]["author_overlap"] == 1.0

    # Independent: good title + zero authors + zero emails must NOT cross-contaminate!
    partial = compute_extraction_confidences(
        title="Cognitive Flexibility Across Cultures",
        title_source="HTML_CITATION",
        html_title="Cognitive Flexibility Across Cultures",
        pdf_title=None,
        authors=[],
        author_source=None,
        html_authors=[],
        pdf_authors=[],
        emails=[],
        email_source=None,
    )
    assert partial["title_confidence"] >= 0.90
    assert partial["author_confidence"] == 0.0
    assert partial["email_confidence"] == 0.0


def test_no_unnecessary_ocr_on_native_pdf():
    pdfs = sorted((ROOT / "data" / "pdfs").glob("*.pdf"))
    if not pdfs:
        return
    with patch("app.metadata_extractor.ocr_page") as mock_ocr:
        meta = extract_pdf_metadata(pdfs[0])
        assert meta["extraction_status"] == "COMPLETED"
        mock_ocr.assert_not_called()


def test_soft_404_detection_and_retry_after_cap():
    import asyncio
    import httpx
    from unittest.mock import AsyncMock
    from app.ojs import JournalAccessBlocked, OJSCrawler, _retry_after_seconds, detect_soft_404

    assert detect_soft_404("<html><head><title>404 Not Found</title></head></html>") is True
    assert detect_soft_404("<html><head><title>Asian Journal of Medicine</title></head></html>") is False

    # Retry-After remains bounded at 30.0s (preserving existing robustness contract).
    r_big = httpx.Response(503, headers={"Retry-After": "120"})
    assert _retry_after_seconds(r_big, 2.0) == 30.0

    async def _run():
        crawler = OJSCrawler()
        fake_resp = httpx.Response(
            200,
            text="<html><head><title>404 Not Found</title></head><body>missing</body></html>",
            request=httpx.Request("GET", "https://www.ajmrhs.com/journal"),
        )
        with patch.object(crawler, "get", AsyncMock(return_value=fake_resp)):
            try:
                await crawler.fetch_soup("https://www.ajmrhs.com/journal")
                raise AssertionError("Expected JournalAccessBlocked for soft-404")
            except JournalAccessBlocked as exc:
                assert exc.category == "SOFT_404_OR_BOT_GATE"

    asyncio.run(_run())


def test_browser_search_closes_on_error():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    async def _run():
        crawler = OJSCrawler()
        fake_page = MagicMock()
        fake_page.goto = AsyncMock(side_effect=RuntimeError("boom"))
        fake_browser = MagicMock()
        fake_browser.new_page = AsyncMock(return_value=fake_page)
        fake_browser.close = AsyncMock()
        fake_pw = MagicMock()
        fake_pw.chromium.launch = AsyncMock(return_value=fake_browser)
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=fake_pw)
        cm.__aexit__ = AsyncMock(return_value=False)

        with patch("app.ojs.async_playwright", return_value=cm):
            out = await crawler.browser_search("https://example.org/", "cancer")
        assert out is None
        fake_browser.close.assert_awaited_once()

    asyncio.run(_run())


def main():
    tests = [
        test_ojs_version_and_page_detection,
        test_adaptive_html_meta_and_dom_fallbacks,
        test_pdf_discovery_and_pdfjs_unwrapping,
        test_archive_pagination_and_alphanumeric_issue_slugs,
        test_multilingual_arabic_thai_cyrillic_authors,
        test_title_validation_and_entity_cleanup,
        test_failure_classification_antibot_and_retry_after,
        test_shared_correspondence_and_multiple_emails,
        test_independent_confidence_scores_and_agreement,
        test_no_unnecessary_ocr_on_native_pdf,
        test_soft_404_detection_and_retry_after_cap,
        test_browser_search_closes_on_error,
    ]
    passed = 0
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
        passed += 1
    print(f"\nALL {passed}/{len(tests)} ROBUSTNESS TESTS PASSED")


if __name__ == "__main__":
    main()
