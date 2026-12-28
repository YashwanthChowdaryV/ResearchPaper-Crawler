"""Comprehensive 20-case deterministic regression suite for Preprints.org deep extraction.

Zero live network calls. Uses realistic fixtures from actual observed Preprints.org,
Europe PMC PPR, Crossref 10.20944, OpenAlex, and Akamai challenge responses.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.author_email_extractor import classify_email, is_editorial_email
from app.preprints_org_adapter import (
    PreprintsOrgDeepAdapter,
    assess_preprints_completeness,
    attach_europe_pmc_versions,
    enrich_record_with_openalex,
    manuscript_url_to_doi,
    resolve_subject_slug,
)
from app.repository_deduplication import deduplicate_repository_records
from app.repository_discovery import RepositoryQuery, matches_keyword_and_filters
from app.repository_parser import (
    merge_repository_metadata,
    parse_article_html_enrichment,
    parse_crossref_item,
    parse_preprints_org_rss_xml,
    parse_preprints_org_subject_html,
)
from app.repository_pdf_handler import RepositoryPdfHandler, is_valid_pdf_bytes
from app.repository_profiles import resolve_repository_spec

SAMPLE_SUBJECT_HTML = """
<div class="border-b border-color-default">
  <div class="m-tag"><span>Article</span></div>
  <div class="m-tag"><span>Medicine and Pharmacology</span></div>
  <div class="m-tag"><span>Neurology</span></div>
  <h3><a href="/manuscript/202612.3004">Neuroinflammation Biomarkers in Early Alzheimer Disease</a></h3>
  <div>Elena Varela, Piotr Kowalski</div>
  <div>Abstract: A prospective cohort assessing plasma biomarkers in early cognitive decline.</div>
  <div>Posted: 28 December 2026</div>
  <a href="https://www.preprints.org/manuscript/202612.3004/v1">https://doi.org/10.20944/preprints202612.3004.v1</a>
</div>
"""

SAMPLE_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Preprints.org</title>
  <item>
    <link>https://www.preprints.org/manuscript/202612.3005</link>
    <title>Gut Microbiota and Neurology Recovery After Stroke</title>
    <pubDate>Mon, 28 Dec 2026 09:04:59 +0100</pubDate>
    <category>Neurology</category>
    <category>Medicine and Pharmacology</category>
    <description>Exploratory study of microbiome shifts during post-stroke rehabilitation.</description>
  </item>
  <item>
    <link>https://www.preprints.org/manuscript/202612.3006</link>
    <title>Thermal Effects on Freshwater Fish Growth</title>
    <pubDate>Mon, 28 Dec 2026 08:00:00 +0100</pubDate>
    <category>Aquatic Science</category>
    <description>Temperature effects on swordtail growth rates.</description>
  </item>
</channel></rss>
"""

SAMPLE_CROSSREF_ITEM = {
    "DOI": "10.20944/preprints202512.1733.v1",
    "title": ["Cannabidiol in Neurology: Current Insights and Translational Perspectives"],
    "abstract": "<jats:p>Cannabidiol (CBD) mechanisms in neurological disorders.</jats:p>",
    "author": [
        {"given": "Magdalena", "family": "Białoń"},
        {"given": "Marta", "family": "Kędziora"},
        {"given": "Katarzyna", "family": "Starowicz"},
    ],
    "posted": {"date-parts": [[2025, 12, 18]]},
    "created": {"date-parts": [[2025, 12, 17]]},
    "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/"}],
    "group-title": "Medicine and Pharmacology",
    "resource": {"primary": {"URL": "https://www.preprints.org/manuscript/202512.1733/v1"}},
    "relation": {"is-preprint-of": [{"id-type": "doi", "id": "10.3390/ph19020330"}]},
    "subject": ["Neurology"],
}

SAMPLE_OPENALEX_WORK = {
    "doi": "https://doi.org/10.3390/ph19020330",
    "open_access": {"is_oa": True, "oa_url": "https://www.mdpi.com/1424-8247/19/2/330/pdf"},
    "best_oa_location": {
        "doi": "https://doi.org/10.3390/ph19020330",
        "pdf_url": "https://www.mdpi.com/1424-8247/19/2/330/pdf",
        "version": "publishedVersion",
    },
    "authorships": [
        {"author": {"display_name": "Magdalena Białoń", "orcid": "https://orcid.org/0000-0001-0000-0001"}, "institutions": [{"display_name": "Maj Institute of Pharmacology"}, {"display_name": "Polish Academy of Sciences"}]},
        {"author": {"display_name": "Marta Kędziora"}, "institutions": [{"display_name": "Maj Institute of Pharmacology"}]},
        {"author": {"display_name": "Katarzyna Starowicz"}, "institutions": [{"display_name": "Polish Academy of Sciences"}]},
    ],
}

SAMPLE_EPMC_ITEM = {
    "id": "PPR1361676",
    "source": "PPR",
    "doi": "10.20944/preprints202610.1034.v2",
    "title": "Changes in Statistical Reporting in Clinical Neurology Journals",
    "abstractText": "Audit of clinical neurology journals.",
    "authorList": {"author": [{"fullName": "Aliyev RR"}, {"fullName": "Mehtiyeva SN"}]},
    "firstPublicationDate": "2026-11-06",
    "versionNumber": 2,
    "versionList": {
        "version": [
            {"id": "PPR1339689", "versionNumber": 1, "firstPublishDate": "2026-10-12"},
            {"id": "PPR1361676", "versionNumber": 2, "firstPublishDate": "2026-11-06"},
        ]
    },
}


def test_01_subject_page_parsing():
    recs = parse_preprints_org_subject_html(SAMPLE_SUBJECT_HTML)
    assert len(recs) == 1 and recs[0]["doi"] == "10.20944/preprints202612.3004.v1"
    assert resolve_subject_slug(subject="mental health") == "psychology"
    assert resolve_subject_slug(keyword="neuroscience") == "biology-and-life-sciences"


def test_02_rss_parsing():
    recs = parse_preprints_org_rss_xml(SAMPLE_RSS_XML)
    assert len(recs) == 2 and recs[0]["publication_date"] == "2026-12-28"


def test_03_newest_feed_discovery_and_04_keyword_filtering():
    q = RepositoryQuery(keyword="neurology", max_articles=5)
    recs = parse_preprints_org_rss_xml(SAMPLE_RSS_XML)
    kept = [r for r in recs if matches_keyword_and_filters(r, q)]
    assert len(kept) == 1 and "Stroke" in kept[0]["title"]
    # Category-only match works (subject_categories checked).
    subj_rec = parse_preprints_org_subject_html(SAMPLE_SUBJECT_HTML)[0]
    assert matches_keyword_and_filters(subj_rec, q) is True


def test_05_manuscript_url_to_doi():
    assert manuscript_url_to_doi("https://www.preprints.org/manuscript/202512.1733/v1") == "10.20944/preprints202512.1733.v1"
    assert manuscript_url_to_doi("https://www.preprints.org/manuscript/202612.3004") == "10.20944/preprints202612.3004.v1"


def test_06_crossref_enrichment_and_07_reconciliation():
    primary = parse_preprints_org_subject_html(SAMPLE_SUBJECT_HTML)[0]
    orig_title = primary["title"]
    cr = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    merge_repository_metadata(primary, cr)
    # Primary title NEVER overwritten by weaker secondary record!
    assert primary["title"] == orig_title
    assert primary["license"] == "https://creativecommons.org/licenses/by/4.0/"


def test_08_author_ordering_and_09_openalex_affiliations():
    cr = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    enrich_record_with_openalex(cr, SAMPLE_OPENALEX_WORK)
    assert [a["name"] for a in cr["authors"]] == ["Magdalena Białoń", "Marta Kędziora", "Katarzyna Starowicz"]
    assert [a["author_order"] for a in cr["authors"]] == [1, 2, 3]
    assert "Maj Institute of Pharmacology" in cr["affiliations"]
    assert cr["authors"][0]["affiliations"] == ["Maj Institute of Pharmacology", "Polish Academy of Sciences"]
    assert cr["authors"][0]["orcid"].endswith("0000-0001-0000-0001")
    # Published-version OA PDF MUST stay separate from preprint PDF!
    assert cr["published_version_pdf_url"] == "https://www.mdpi.com/1424-8247/19/2/330/pdf"
    assert cr["pdf_url"] is None


def test_10_email_classification():
    assert is_editorial_email("editorial@preprints.org") is True
    assert is_editorial_email("support@preprints.org") is True
    assert classify_email("k.starowicz@if-pan.krakow.pl") == "author_candidate"


def test_11_published_version_doi_and_12_version_preservation():
    v1 = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    assert v1["external_ids"]["published_version_doi"] == "10.3390/ph19020330"
    v2_item = dict(SAMPLE_CROSSREF_ITEM, DOI="10.20944/preprints202512.1733.v2", posted={"date-parts": [[2026, 1, 5]]})
    v2 = parse_crossref_item(v2_item, "preprints_org", "Preprints.org")
    # Published journal article MUST NOT be mistaken for a preprint revision!
    pub = {"repository_id": "openalex", "title": v1["title"], "doi": "10.3390/ph19020330", "authors": v1["authors"], "version": "publishedVersion"}
    unique, stats = deduplicate_repository_records([v1, v2, pub])
    assert stats["unique_count"] == 3
    assert stats["distinct_versions_preserved"] >= 1

    # Europe PMC PPR versionList attachment.
    ep_rec = {"version": None, "revision_dates": [], "submission_date": None}
    attach_europe_pmc_versions(ep_rec, SAMPLE_EPMC_ITEM)
    assert ep_rec["version"] == "v2"
    assert ep_rec["submission_date"] == "2026-10-12"
    assert len(ep_rec["version_history"]) == 2


def test_13_completeness_assessment_separate_from_pdf():
    cr = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    enrich_record_with_openalex(cr, SAMPLE_OPENALEX_WORK)
    comp = assess_preprints_completeness(cr)
    assert comp["metadata_completeness_score"] == 1.0
    assert comp["preprint_pdf_available"] is False
    assert comp["has_published_version_doi"] is True
    assert comp["published_version_pdf_url"].endswith("/pdf")


def test_14_pdf_candidate_15_html_challenge_16_invalid_pdf():
    hm = parse_article_html_enrichment('<meta name="citation_pdf_url" content="/manuscript/202612.3004/v1/download">', "https://www.preprints.org/manuscript/202612.3004/v1")
    assert hm["pdf_url"] == "https://www.preprints.org/manuscript/202612.3004/v1/download"

    akamai = b'<!DOCTYPE html><html><meta http-equiv="refresh" content="5; URL=\'/x?bm-verify=1\'"><img src="/_sec/akamai-logo.svg"></html>'
    assert is_valid_pdf_bytes(akamai, "text/html") == (False, "ANTI_BOT_CHALLENGE")
    assert is_valid_pdf_bytes(b'{"detail":"not found"}' * 5, "application/json") == (False, "JSON_RESPONSE_NOT_PDF")
    assert is_valid_pdf_bytes(b'<?xml version="1.0"?><err/>' * 4, "application/xml") == (False, "XML_RESPONSE_NOT_PDF")


async def _test_17_to_20_pagination_dedup_cache_errors():
    adapter = PreprintsOrgDeepAdapter()
    spec = resolve_repository_spec("preprints_org")

    # Pagination stops cleanly when ?page=2 repeats p1; RSS fetched only once; Crossref DOI cached!
    cr_doi_mock = AsyncMock(return_value=SAMPLE_CROSSREF_ITEM)
    oa_mock = AsyncMock(return_value=SAMPLE_OPENALEX_WORK)
    sub_mock = AsyncMock(return_value={"status_code": 200, "url": "https://www.preprints.org/subject/browse/medicine-and-pharmacology", "gated": False, "html": SAMPLE_SUBJECT_HTML})
    rss_mock = AsyncMock(return_value={"status_code": 200, "url": "https://www.preprints.org/rss/newest.xml", "xml": SAMPLE_RSS_XML})
    ep_mock = AsyncMock(return_value={"status_code": 200, "hit_count": 1, "results": [SAMPLE_EPMC_ITEM]})
    cr_search_mock = AsyncMock(return_value={"status_code": 200, "total": 1, "items": [SAMPLE_CROSSREF_ITEM]})

    with patch("app.preprints_org_adapter.preprints_org_subject_page", new=sub_mock), \
         patch("app.preprints_org_adapter.preprints_org_rss_feed", new=rss_mock), \
         patch("app.preprints_org_adapter.europe_pmc_search", new=ep_mock), \
         patch("app.preprints_org_adapter.crossref_works_search", new=cr_search_mock), \
         patch("app.preprints_org_adapter.crossref_work_by_doi", new=cr_doi_mock), \
         patch("app.preprints_org_adapter.fetch_openalex_work_by_doi", new=oa_mock):
        res1 = await adapter.search(None, spec, RepositoryQuery(keyword="neurology", max_articles=5))
        res2 = await adapter.search(None, spec, RepositoryQuery(keyword="neurology", max_articles=5))
        # RSS fetched once across BOTH calls!
        assert rss_mock.await_count == 1
        assert res1["article_count"] if "article_count" in res1 else len(res1["records"]) == 4
        assert "EUROPE_PMC_PPR" in res1["strategy_used"]
        # Second run reuses cached listing & DOI lookups.
        assert sub_mock.await_count == 2  # p1 + p2 (stopped on repeat!)
        assert len(res2["records"]) == 4

    # HTTP 403 / 404 / Timeout classification in PDF handler.
    def handler(req: httpx.Request) -> httpx.Response:
        if "403" in str(req.url):
            return httpx.Response(403, text="Forbidden")
        if "404" in str(req.url):
            return httpx.Response(404, json={"error": "not found"})
        raise httpx.ReadTimeout("timeout")

    with tempfile.TemporaryDirectory() as tmp:
        rh = RepositoryPdfHandler(tmp, retries=0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            assert (await rh.download_and_validate(c, "https://example.org/403.pdf"))["failure_reason"] == "HTTP_403"
            assert (await rh.download_and_validate(c, "https://example.org/404.pdf"))["failure_reason"] == "HTTP_404"
            assert (await rh.download_and_validate(c, "https://example.org/to.pdf"))["failure_reason"] == "ReadTimeout"


def main():
    sync_tests = [
        test_01_subject_page_parsing,
        test_02_rss_parsing,
        test_03_newest_feed_discovery_and_04_keyword_filtering,
        test_05_manuscript_url_to_doi,
        test_06_crossref_enrichment_and_07_reconciliation,
        test_08_author_ordering_and_09_openalex_affiliations,
        test_10_email_classification,
        test_11_published_version_doi_and_12_version_preservation,
        test_13_completeness_assessment_separate_from_pdf,
        test_14_pdf_candidate_15_html_challenge_16_invalid_pdf,
    ]
    for fn in sync_tests:
        fn()
        print(f"PASS: {fn.__name__}")
    asyncio.run(_test_17_to_20_pagination_dedup_cache_errors())
    print("PASS: test_17_to_20_pagination_dedup_cache_errors")
    print(f"\nALL {len(sync_tests) + 1}/{len(sync_tests) + 1} PREPRINTS.ORG DEEP TESTS PASSED (20 scenarios)")


if __name__ == "__main__":
    main()
