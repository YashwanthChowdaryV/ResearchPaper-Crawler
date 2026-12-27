"""Independent unit & fixture tests for the multi-publisher extraction engine.

Covers platform detection, adapters, Highwire/DC/JSON-LD/JATS XML/embedded JSON,
discovery, pagination, PDF/XML links, title/author/affiliation/email/DOI extraction,
duplicate URL canonicalization, failure classification, atomic profile store, and
schema backward compatibility.
"""
from __future__ import annotations

import concurrent.futures
import sys
import tempfile
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.publisher_adapters import (
    ADAPTER_REGISTRY,
    get_adapter,
    identify_publisher_platform,
)
from app.publisher_crawler import classify_failure, detect_anti_bot_challenge, _retry_after_seconds
from app.publisher_discovery import (
    canonicalize_url,
    deduplicate_urls,
    discover_pagination_links,
    discover_pdf_links,
    discover_xml_links,
    parse_sitemap_xml,
)
from app.publisher_metadata import extract_embedded_json_metadata, parse_jats_xml
from app.publisher_parser import parse_publisher_article
from app.publisher_profiles import PublisherProfileStore
from app.schemas import CrawlRequest, PublisherCrawlRequest

SAMPLE_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns:xlink="http://www.w3.org/1999/xlink" article-type="research-article">
  <front>
    <journal-meta>
      <journal-title-group><journal-title>Frontiers in Medicine</journal-title></journal-title-group>
      <publisher><publisher-name>Frontiers Media SA</publisher-name></publisher>
    </journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.3389/fmed.2026.1898857</article-id>
      <title-group><article-title>GraphRAG Verification in Clinical Pharmacology</article-title></title-group>
      <contrib-group>
        <contrib contrib-type="author" corresp="yes">
          <name><surname>Ryzhenko</surname><given-names>Victor</given-names></name>
          <contrib-id contrib-id-type="orcid">https://orcid.org/0000-0002-1825-0097</contrib-id>
          <xref ref-type="aff" rid="aff1">1</xref>
          <xref ref-type="corresp" rid="c001">*</xref>
        </contrib>
        <contrib contrib-type="author">
          <name><surname>Burlaka</surname><given-names>Bogdan</given-names></name>
          <xref ref-type="aff" rid="aff2">2</xref>
        </contrib>
      </contrib-group>
      <aff id="aff1"><label>1</label>Department of Medical Informatics, Zaporizhzhia University</aff>
      <aff id="aff2"><label>2</label>Department of Medicines Technology, Zaporizhzhia University</aff>
      <author-notes>
        <corresp id="c001">Correspondence: <email>v.ryzhenko@example.edu</email></corresp>
        <corresp id="c002">Editorial: <email>editorial@frontiersin.org</email></corresp>
      </author-notes>
      <pub-date pub-type="epub"><day>12</day><month>5</month><year>2026</year></pub-date>
      <abstract><p>This research evaluates a multi-agent GraphRAG pipeline for pharmacotherapy safety verification across complex prescriptions.</p></abstract>
      <kwd-group><kwd>GraphRAG</kwd><kwd>pharmacotherapy</kwd></kwd-group>
    </article-meta>
  </front>
</article>
"""


def test_platform_identification_and_adapters():
    cases = [
        ("https://www.frontiersin.org/journals/medicine", "", "FRONTIERS", "frontiers"),
        ("https://ejfa.pensoft.net/articles", "", "ARPHA_PENSOFT", "arpha_pensoft"),
        ("https://journals.viamedica.pl/child_neurology/issue/archive", "", "OJS_2X", "viamedica_ojs"),
        ("https://thescipub.com/aji/about", "", "SCIPUB", "scipub"),
        ("https://ijmr.org.in/archives/", "", "IJMR_CUSTOM", "ijmr"),
        ("https://nzjp.scholasticahq.com/issues", "", "SCHOLASTICA", "scholastica"),
        ("https://www.sciltp.com/journals/ijctm/volumes-and-issues", "", "NUXT_SSR", "nuxt_publisher"),
        ("https://www.termedia.pl/Journal/Neuro-46/Archive", "", "TERMEDIA", "termedia"),
        ("https://econtent.hogrefe.com/loi/epo", "pb-assets literatum", "ATYPON_LITERATUM", "generic"),
        ("https://www.ingentaconnect.com/content/napicu/jpic", "ingenta", "INGENTA", "generic"),
        ("https://scholarlypublishingcollective.org/amhca/jmhc/article-abstract/47/2/169/401427/x", "silverchair", "SILVERCHAIR", "generic"),
        ("https://plos.org/", "", "PLOS", "generic"),
        ("https://www.biomedcentral.com/", "", "SPRINGER_NATURE_BMC", "generic"),
        ("https://www.cureus.com/", "", "CUREUS", "generic"),
        ("https://unknown-journal.example/", '<meta name="citation_title" content="X">', "SCHOLARLY_HTML_GENERIC", "generic"),
        ("https://totally-unknown.example/", "<html></html>", "UNKNOWN", "generic"),
    ]
    for url, html, exp_plat, exp_adapter in cases:
        ident = identify_publisher_platform(url, html, BeautifulSoup(html, "lxml"))
        assert ident["platform"] == exp_plat, f"{url}: expected {exp_plat}, got {ident['platform']}"
        assert ident["adapter"] == exp_adapter, f"{url}: expected {exp_adapter}, got {ident['adapter']}"
        adapter = get_adapter(ident)
        assert adapter.name == exp_adapter
        assert adapter.name in ADAPTER_REGISTRY


def test_jats_xml_full_extraction():
    meta = parse_jats_xml(SAMPLE_JATS, "https://www.frontiersin.org/articles/10.3389/fmed.2026.1898857/full")
    assert meta["title"] == "GraphRAG Verification in Clinical Pharmacology"
    assert meta["doi"] == "10.3389/fmed.2026.1898857"
    assert meta["authors"] == ["Victor Ryzhenko", "Bogdan Burlaka"]
    assert meta["publication_date"] == "2026-05-12"
    assert meta["publication_year"] == 2026
    assert meta["keywords"] == ["GraphRAG", "pharmacotherapy"]
    assert meta["corresponding_author"] == "Victor Ryzhenko"
    assert meta["corresponding_email"] == "v.ryzhenko@example.edu"
    assert "editorial@frontiersin.org" in meta["editorial_emails"]
    assert "editorial@frontiersin.org" not in meta["emails"]
    assert meta["author_records"][0]["affiliations"] == ["Department of Medical Informatics, Zaporizhzhia University"]
    assert meta["author_records"][1]["affiliations"] == ["Department of Medicines Technology, Zaporizhzhia University"]
    assert meta["author_records"][0]["email"] == "v.ryzhenko@example.edu"
    assert meta["author_records"][1]["email"] is None
    assert "0000-0002-1825-0097" in meta["orcid_ids"]


def test_discovery_pagination_pdf_xml_and_sitemap():
    # Canonicalization & deduplication
    urls = deduplicate_urls([
        "https://ejfa.pensoft.net/article/212163/?utm_source=x#top",
        "https://ejfa.pensoft.net/article/212163/",
        "https://ejfa.pensoft.net/article/216746?fbclid=abc",
    ])
    assert urls == [
        "https://ejfa.pensoft.net/article/212163",
        "https://ejfa.pensoft.net/article/216746",
    ]
    assert canonicalize_url("https://ijmr.org.in/view-pdf/?article=abc&utm_medium=email") == "https://ijmr.org.in/view-pdf?article=abc"

    # Frontiers discovery
    f_adapter = get_adapter("frontiers")
    f_soup = BeautifulSoup(
        '<a href="/journals/medicine/articles/10.3389/fmed.2026.1898857/full">A</a>'
        '<a href="/journals/medicine/articles/10.3389/fmed.2026.1898857/full?utm_source=nav">A dup</a>'
        '<a href="https://other.org/journals/medicine/articles/10.3389/fmed.2026.1/full">Ext</a>',
        "lxml",
    )
    found_f = f_adapter.discover_articles(f_soup, "https://www.frontiersin.org/journals/medicine/articles")
    assert found_f == ["https://www.frontiersin.org/journals/medicine/articles/10.3389/fmed.2026.1898857/full"]

    # Pensoft PDF + XML discovery
    p_soup = BeautifulSoup(
        '<meta name="citation_pdf_url" content="/article/212163/download/pdf/1865114">'
        '<meta name="citation_xml_url" content="/article/212163/download/xml/1865115">'
        '<iframe src="/pdfjs/viewer.html?file=%2Farticle%2F99%2Fdownload%2Fpdf%2F1"></iframe>',
        "lxml",
    )
    pdfs = discover_pdf_links(p_soup, "https://ejfa.pensoft.net/article/212163/")
    xmls = discover_xml_links(p_soup, "https://ejfa.pensoft.net/article/212163/")
    assert "https://ejfa.pensoft.net/article/212163/download/pdf/1865114" in pdfs
    assert "https://ejfa.pensoft.net/article/99/download/pdf/1" in pdfs
    assert xmls == ["https://ejfa.pensoft.net/article/212163/download/xml/1865115"]

    # IJMR PDF link
    ij_soup = BeautifulSoup('<a href="/view-pdf/?article=07efad8db">Download PDF</a>', "lxml")
    assert "https://ijmr.org.in/view-pdf?article=07efad8db" in discover_pdf_links(ij_soup, "https://ijmr.org.in/issue/2026-164-6/")

    # Pagination
    pag_soup = BeautifulSoup('<a href="?page=1">1</a><a href="?page=2">2</a><a href="?page=3">3</a>', "lxml")
    assert discover_pagination_links(pag_soup, "https://example.org/articles?page=1") == ["https://example.org/articles?page=2"]

    # Sitemap XML
    sm_xml = '<urlset><url><loc>https://ejfa.pensoft.net/article/1</loc></url><url><loc>https://evil.org/article/2</loc></url></urlset>'
    assert parse_sitemap_xml(sm_xml, "https://ejfa.pensoft.net/") == ["https://ejfa.pensoft.net/article/1"]


def test_embedded_json_and_parser_consolidation():
    html = """
    <html><head>
      <script id="__NEXT_DATA__" type="application/json">
        {"props":{"article":{"articleTitle":"Neural Biomarkers in Depression","doi":"10.9999/nbd.2026","authors":["Alice Smith","Carlos Méndez"],"pdfUrl":"/pdfs/nbd.pdf"}}}
      </script>
    </head><body></body></html>
    """
    emb = extract_embedded_json_metadata(html, "https://www.sciltp.com/articles/1")
    assert emb["title"] == "Neural Biomarkers in Depression"
    assert emb["doi"] == "10.9999/nbd.2026"
    assert emb["authors"] == ["Alice Smith", "Carlos Méndez"]
    assert emb["pdf_url"] == "https://www.sciltp.com/pdfs/nbd.pdf"

    parsed = parse_publisher_article(
        article_url="https://www.frontiersin.org/journals/medicine/articles/10.3389/fmed.2026.1898857/full",
        html_text=html,
        jats_xml_text=SAMPLE_JATS,
        adapter_name="frontiers",
        platform_name="FRONTIERS",
    )
    assert parsed["platform"] == "publisher"
    assert parsed["title_source"] == "JATS_XML"
    assert parsed["author_source"] == "JATS_XML"
    assert parsed["doi"] == "10.3389/fmed.2026.1898857"
    assert parsed["title_confidence"] >= 0.95
    assert parsed["author_confidence"] >= 0.95
    assert parsed["email_confidence"] >= 0.95


def test_failure_gates_and_retries():
    assert detect_anti_bot_challenge("<html><title>Just a moment...</title></html>") == "cloudflare_challenge"
    assert classify_failure(status_code=403) == "HTTP_403_BLOCKED"
    assert classify_failure(status_code=503) == "HTTP_503_UNAVAILABLE"
    assert classify_failure(status_code=429) == "RATE_LIMITED"
    assert classify_failure(error=httpx.ReadTimeout("timeout")) == "TIMEOUT"
    assert _retry_after_seconds(httpx.Response(429, headers={"Retry-After": "9"}), 2.0) == 9.0

    vm = get_adapter("viamedica_ojs")
    assert vm.detect_access_gate("https://journals.viamedica.pl/bc.php?target=1", "Browser verification") == "BROWSER_VERIFICATION_GATE"
    assert vm.detect_access_gate("https://journals.viamedica.pl/child_neurology/article/view/1", "<h1>Title</h1>") is None


def test_publisher_profile_store_concurrency_and_guard():
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "publisher_profiles.json"
        store = PublisherProfileStore(p)

        def _write(i: int):
            PublisherProfileStore(p).record_observation(
                url="https://www.frontiersin.org/journals/medicine",
                platform="FRONTIERS",
                title_source="JATS_XML",
                succeeded=(i % 2 == 0),
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_write, range(18)))

        data = store.load()
        entry = data["profiles"]["host:www.frontiersin.org"]
        assert entry["observations"] == 18
        assert entry["status"] == "candidate"
        assert store.get_validated_profile("https://www.frontiersin.org/") is None

        store.validate_profile("host:www.frontiersin.org", validated_by="pytest")
        assert store.get_validated_profile("https://www.frontiersin.org/") is not None


def test_schema_backward_compatibility():
    ojs_req = CrawlRequest(journal_url="https://revistes.ub.edu/index.php/joned/issue/archive", keyword="research")
    assert ojs_req.keyword == "research"
    pub_req = PublisherCrawlRequest(journal_url="https://www.frontiersin.org/journals/medicine")
    assert pub_req.max_pages == 2
    assert pub_req.max_pdfs == 5


def test_stage8_five_site_discovery_patterns():
    # 1. Termedia: archive -> Numer-N-YYYY -> ,1,1.html (excluding ,0,1.html abstract dup)
    tm = get_adapter("termedia")
    tm_arch = BeautifulSoup(
        '<a href="/Journal/Neuropsychiatria_i_Neuropsychologia-46/Numer-1-2026">1/2026</a>'
        '<a href="/Journal/Neuropsychiatria_i_Neuropsychologia-46/Info">Info</a>',
        "lxml",
    )
    assert tm.seed_listing_urls("https://www.termedia.pl/Journal/Neuropsychiatria_i_Neuropsychologia-46/Archive", tm_arch)[0].endswith("/Numer-1-2026")
    tm_issue = BeautifulSoup(
        '<a href="/Depresja,46,58177,1,1.html">Full</a>'
        '<a href="/Depresja,46,58177,0,1.html">Abstract</a>',
        "lxml",
    )
    tm_arts = tm.discover_articles(tm_issue, "https://www.termedia.pl/Journal/Neuropsychiatria_i_Neuropsychologia-46/Numer-1-2026")
    assert tm_arts == ["https://www.termedia.pl/Depresja,46,58177,1,1.html"]

    # 2. Scholastica: Angular SPA flag + /issue/ID-slug -> /article/ID-slug
    sc = get_adapter("scholastica")
    assert sc.requires_js_rendering is True
    sc_issues = BeautifulSoup('<a href="/issue/13707-vol-55-issue-1-2026">Vol 55</a>', "lxml")
    assert sc.seed_listing_urls("https://nzjp.scholasticahq.com/issues", sc_issues)[0].endswith("/issue/13707-vol-55-issue-1-2026")
    sc_art_page = BeautifulSoup('<a href="/article/156031-examining-personality">Read</a>', "lxml")
    assert sc.discover_articles(sc_art_page, "https://nzjp.scholasticahq.com/issue/13707-vol-55-issue-1-2026") == [
        "https://nzjp.scholasticahq.com/article/156031-examining-personality"
    ]

    # 3. SciPub: /aji/issue/ID -> /aji/ajisp.2024.1.10 + .pdf
    sp = get_adapter("scipub")
    sp_issue = BeautifulSoup(
        '<a href="/aji/ajisp.2024.1.10">Paper</a>'
        '<a href="/aji/ajisp.2024.1.10.pdf">View PDF</a>',
        "lxml",
    )
    assert sp.discover_articles(sp_issue, "https://thescipub.com/aji/issue/1454") == [
        "https://thescipub.com/aji/ajisp.2024.1.10"
    ]
    assert sp.discover_pdfs(sp_issue, "https://thescipub.com/aji/ajisp.2024.1.10") == [
        "https://thescipub.com/aji/ajisp.2024.1.10.pdf"
    ]

    # 4. IJMR: <main> slug articles (excluding nav/tag/issue/images) + /view-pdf/
    ij = get_adapter("ijmr")
    ij_issue = BeautifulSoup(
        '<header><a href="https://ijmr.org.in/for-authors/">Instructions</a></header>'
        '<main>'
        '<a href="https://ijmr.org.in/transitioning-from-exposures-to-exposomics-opportunities/">Article</a>'
        '<a href="https://ijmr.org.in/issue/2026-164-5/">Prev Issue</a>'
        '<a href="https://ijmr.org.in/view-pdf/?&article=abc123">PDF</a>'
        '<a href="https://ijmr.org.in/content/175/2026/164/6/img/g1.png">Img</a>'
        '</main>',
        "lxml",
    )
    assert ij.discover_articles(ij_issue, "https://ijmr.org.in/issue/2026-164-6/") == [
        "https://ijmr.org.in/transitioning-from-exposures-to-exposomics-opportunities"
    ]
    assert ij.discover_pdfs(ij_issue, "https://ijmr.org.in/issue/2026-164-6/") == [
        "https://ijmr.org.in/view-pdf?article=abc123"
    ]

    # 5. SciLTP (Nuxt SSR): /journals/ijctm/articles/{id} + media.sciltp.com PDF subdomain
    sl = get_adapter("nuxt_publisher")
    assert sl.requires_js_rendering is True
    assert sl.allow_pdf_subdomains is True
    sl_issue = BeautifulSoup(
        '<a href="/journals/ijctm/articles/2508001039">Paper</a>'
        '<a href="https://media.sciltp.com/articles/2508001039/2508001039.pdf">PDF</a>'
        '<a href="https://unrelated.org/bad.pdf">Bad</a>',
        "lxml",
    )
    assert sl.discover_articles(sl_issue, "https://www.sciltp.com/journals/ijctm/volumes-and-issues/2026_2_1") == [
        "https://www.sciltp.com/journals/ijctm/articles/2508001039"
    ]
    assert sl.discover_pdfs(sl_issue, "https://www.sciltp.com/journals/ijctm/articles/2508001039") == [
        "https://media.sciltp.com/articles/2508001039/2508001039.pdf"
    ]


def main():
    tests = [
        test_platform_identification_and_adapters,
        test_jats_xml_full_extraction,
        test_discovery_pagination_pdf_xml_and_sitemap,
        test_embedded_json_and_parser_consolidation,
        test_failure_gates_and_retries,
        test_publisher_profile_store_concurrency_and_guard,
        test_schema_backward_compatibility,
        test_stage8_five_site_discovery_patterns,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} PUBLISHER ENGINE TESTS PASSED")


if __name__ == "__main__":
    main()
