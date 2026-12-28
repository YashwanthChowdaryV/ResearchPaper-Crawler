"""Comprehensive deterministic regression suite for Preprints.org (Stages 3 & 4).

Zero live network calls. Uses realistic fixtures from actual observed Preprints.org,
Europe PMC PPR, Crossref 10.20944, OpenAlex (including ``download_pub``), and Akamai responses.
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
    _compare_and_recover_authors,
    _extract_authors_from_crossref,
    _match_author_strictly,
    assess_preprints_completeness,
    attach_europe_pmc_versions,
    enrich_record_with_openalex,
    manuscript_url_to_doi,
    normalize_abstract_preserving_paragraphs,
    reconcile_field,
    reconstruct_openalex_abstract,
    resolve_published_version_from_crossref,
    resolve_subject_slug,
    sync_pdf_download_statuses,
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
    <description>Exploratory study of microbiome shifts...</description>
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
    "abstract": "<jats:p>First paragraph on CBD mechanisms.</jats:p><jats:p>Second paragraph on clinical outcomes in neurology.</jats:p>",
    "author": [
        {"given": "Magdalena", "family": "Białoń", "ORCID": "https://orcid.org/0000-0001-0000-0001"},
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

SAMPLE_PUBLISHED_CROSSREF_ITEM = {
    "DOI": "10.3390/ph19020330",
    "title": ["Cannabidiol in Neurology: Current Insights and Translational Perspectives"],
    "container-title": ["Pharmaceuticals"],
    "published-online": {"date-parts": [[2026, 2, 18]]},
}

SAMPLE_OPENALEX_WORK = {
    "doi": "https://doi.org/10.3390/ph19020330",
    "title": "Cannabidiol in Neurology: Current Insights and Translational Perspectives",
    "publication_date": "2026-02-18",
    "open_access": {"is_oa": True, "oa_url": "https://www.mdpi.com/1424-8247/19/2/330/pdf"},
    "primary_location": {"source": {"display_name": "Pharmaceuticals"}},
    "best_oa_location": {
        "doi": "https://doi.org/10.3390/ph19020330",
        "pdf_url": "https://www.mdpi.com/1424-8247/19/2/330/pdf",
        "version": "publishedVersion",
        "source": {"display_name": "Pharmaceuticals"},
    },
    "locations": [
        {
            "doi": "https://doi.org/10.20944/preprints202512.1733.v1",
            "pdf_url": "https://www.preprints.org/frontend/manuscript/9fde475f68a1f9e8488753d4799cfd27/download_pub",
            "version": "submittedVersion",
            "source": {"display_name": "Preprints.org"},
        },
        {
            "doi": "https://doi.org/10.20944/preprints202512.1733.v1",
            "pdf_url": "https://www.preprints.org/manuscript/202512.1733/v1/download",
            "version": "submittedVersion",
            "source": {"display_name": "Preprints.org"},
        },
        {
            "doi": "https://doi.org/10.3390/ph19020330",
            "pdf_url": "https://www.mdpi.com/1424-8247/19/2/330/pdf",
            "version": "publishedVersion",
            "source": {"display_name": "Pharmaceuticals"},
        },
    ],
    "abstract_inverted_index": {
        "Cannabidiol": [0], "demonstrates": [1], "broad": [2], "neuroprotective": [3],
        "activity": [4], "across": [5], "preclinical": [6], "and": [7], "clinical": [8],
        "models": [9], "of": [10], "neurological": [11], "disease": [12], "with": [13], "strong": [14], "safety.": [15],
    },
    "authorships": [
        {"author": {"display_name": "Magdalena Białoń", "orcid": "https://orcid.org/0000-0001-0000-0001"}, "institutions": [{"display_name": "Maj Institute of Pharmacology", "ror": "https://ror.org/01abc"}, {"display_name": "Polish Academy of Sciences"}]},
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
    "authorList": {"author": [
        {"fullName": "Aliyev RR", "authorId": {"type": "ORCID", "value": "0000-0002-1111-2222"}},
        {"fullName": "Mehtiyeva SN"},
    ]},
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
    recs = parse_preprints_org_subject_html(SAMPLE_SUBJECT_HTML, "https://www.preprints.org/subject/browse/medicine-and-pharmacology")
    assert len(recs) == 1
    r = recs[0]
    assert r["doi"] == "10.20944/preprints202612.3004.v1"
    assert r["version"] == "v1"
    assert r["canonical_article_id"] == "10.20944/preprints202612.3004"
    assert len(r["authors"]) == 2
    assert r["subject_categories"] == ["Medicine and Pharmacology", "Neurology"]


def test_02_rss_parsing():
    recs = parse_preprints_org_rss_xml(SAMPLE_RSS_XML)
    assert len(recs) == 2
    assert recs[0]["doi"] == "10.20944/preprints202612.3005.v1"
    assert recs[0]["publication_date"] == "2026-12-28"
    assert recs[0]["authors"] == []  # Never invent RSS authors!


def test_03_newest_feed_discovery_and_04_keyword_filtering():
    recs = parse_preprints_org_rss_xml(SAMPLE_RSS_XML)
    q = RepositoryQuery(keyword="neurology", max_articles=10)
    kept = [r for r in recs if matches_keyword_and_filters(r, q)]
    assert len(kept) == 1 and "Stroke" in kept[0]["title"]
    assert resolve_subject_slug(None, "mental health") == "psychology"


def test_05_manuscript_url_to_doi_and_missing_doi():
    assert manuscript_url_to_doi("https://www.preprints.org/manuscript/202512.1733/v1") == "10.20944/preprints202512.1733.v1"
    assert manuscript_url_to_doi("https://www.preprints.org/manuscript/202612.3004") == "10.20944/preprints202612.3004.v1"
    assert manuscript_url_to_doi("https://example.org/not-a-manuscript") is None
    # Missing DOI degrades gracefully in completeness assessment.
    empty = {"title": "No DOI Preprint", "authors": []}
    comp = assess_preprints_completeness(empty)
    assert comp["metadata_fields"]["doi"] is False
    assert comp["preprint_pdf_available"] is False


def test_06_author_recovery_multi_source_and_strict_affiliation_mapping():
    # Recover missing authors from OpenAlex when RSS has 0 authors.
    rss_rec = parse_preprints_org_rss_xml(SAMPLE_RSS_XML)[0]
    enrich_record_with_openalex(rss_rec, SAMPLE_OPENALEX_WORK)
    assert len(rss_rec["authors"]) == 3
    assert [a["author_order"] for a in rss_rec["authors"]] == [1, 2, 3]
    assert rss_rec["authors"][0]["orcid"] == "https://orcid.org/0000-0001-0000-0001"
    assert "Maj Institute of Pharmacology" in rss_rec["authors"][0]["affiliations"]

    # Strict matching MUST NOT collide two different authors sharing surname "Smith"!
    cands = [
        {"name": "John Smith", "affiliations": ["Uni A"]},
        {"name": "Jane Smith", "affiliations": ["Uni B"]},
    ]
    assert _match_author_strictly({"name": "J. Smith"}, cands) == (None, None)
    assert _match_author_strictly({"name": "Smith J"}, cands) == (None, None)
    # Europe PMC "Family GI" matches "R. Aliyev" exactly and "Rufat Aliyev" via unique surname+initial!
    m, method = _match_author_strictly({"name": "Aliyev RR"}, [{"name": "R. Aliyev", "affiliations": ["Baku Uni"]}])
    assert m is not None and method == "FULL_NAME_EXACT"
    m2, method2 = _match_author_strictly({"name": "Aliyev RR"}, [{"name": "Rufat Aliyev", "affiliations": ["Baku Uni"]}])
    assert m2 is not None and method2 == "SURNAME_INITIAL_UNIQUE"

    # Multi-source order/count disagreement is logged honestly, never silently merged.
    rec = {"authors": [{"name": "Elena Varela", "author_order": 1}, {"name": "Piotr Kowalski", "author_order": 2}], "field_sources": {"authors": "PREPRINTS_ORG_SUBJECT_HTML"}}
    _compare_and_recover_authors(rec, {
        "PREPRINTS_ORG_SUBJECT_HTML": rec["authors"],
        "CROSSREF_API": [{"name": "Piotr Kowalski"}, {"name": "Elena Varela"}, {"name": "Extra Author"}],
    })
    assert rec["author_comparison"]["has_count_disagreement"] is True
    assert rec["author_comparison"]["has_order_disagreement"] is True
    assert len(rec["authors"]) == 2  # Primary preserved!


def test_07_abstract_recovery_paragraphs_and_reconciliation_conflicts():
    # Paragraph structure preserved from JATS XML.
    norm_abs = normalize_abstract_preserving_paragraphs(SAMPLE_CROSSREF_ITEM["abstract"])
    assert "\n\n" in (norm_abs or "")
    assert "First paragraph" in (norm_abs or "") and "Second paragraph" in (norm_abs or "")

    # OpenAlex inverted index reconstruction.
    oa_abs = reconstruct_openalex_abstract(SAMPLE_OPENALEX_WORK["abstract_inverted_index"])
    assert oa_abs == "Cannabidiol demonstrates broad neuroprotective activity across preclinical and clinical models of neurological disease with strong safety."

    # Truncated RSS snippet replaced by complete Crossref abstract with conflict recorded!
    rec = parse_preprints_org_rss_xml(SAMPLE_RSS_XML)[0]
    assert rec["abstract"].endswith("...")
    replaced = reconcile_field(rec, "abstract", norm_abs, "CROSSREF_API", 0.88, allow_replace_truncated=True)
    assert replaced is True
    assert "Second paragraph" in rec["abstract"]
    assert rec["field_metadata"]["abstract"]["conflicts"][0]["accepted"] is True
    assert rec["field_metadata"]["abstract"]["retrieved_at"]

    # Complete official abstract MUST NOT be replaced by shorter secondary abstract!
    replaced_bad = reconcile_field(rec, "abstract", "Short summary only.", "OPENALEX_API", 0.70, allow_replace_truncated=True)
    assert replaced_bad is False
    assert "Second paragraph" in rec["abstract"]
    assert rec["field_metadata"]["abstract"]["conflicts"][-1]["accepted"] is False


def test_08_published_version_relationship_and_09_pdf_separation():
    cr = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    cr["authors"] = _extract_authors_from_crossref(SAMPLE_CROSSREF_ITEM)
    resolve_published_version_from_crossref(cr, SAMPLE_CROSSREF_ITEM, is_published_work=False)
    resolve_published_version_from_crossref(cr, SAMPLE_PUBLISHED_CROSSREF_ITEM, is_published_work=True)
    enrich_record_with_openalex(cr, SAMPLE_OPENALEX_WORK)

    # Original preprint PDF prioritizes /frontend/manuscript/.../download_pub over /download!
    assert "frontend/manuscript/" in cr["preprint_pdf_url"] and cr["preprint_pdf_url"].endswith("download_pub")
    assert cr["pdf_url"] == cr["preprint_pdf_url"]
    assert cr["preprint_pdf_download_status"] == "NOT_ATTEMPTED"

    # Published journal PDF is strictly SEPARATE!
    assert cr["published_version_pdf_url"] == "https://www.mdpi.com/1424-8247/19/2/330/pdf"
    assert cr["published_pdf_download_status"] == "NOT_ATTEMPTED"
    pv = cr["published_version"]
    assert pv["preprint_doi"] == "10.20944/preprints202512.1733.v1"
    assert pv["published_doi"] == "10.3390/ph19020330"
    assert pv["journal_name"] == "Pharmaceuticals"
    assert pv["publication_date"] == "2026-02-18"
    assert pv["relationship_source"] == "CROSSREF_RELATION"

    # Completeness MUST keep metadata separate from PDF availability!
    comp = assess_preprints_completeness(cr)
    assert comp["metadata_completeness_score"] == 1.0
    assert comp["published_version_relationship_complete"] is True
    assert comp["preprint_pdf_available"] is False  # Not downloaded yet!

    # Simulate valid original preprint PDF attempt -> flips preprint_pdf_available True!
    cr["pdf_download_attempts"] = [{"pdf_signature_valid": True, "download_result": "SUCCESS"}]
    sync_pdf_download_statuses(cr)
    assert cr["preprint_pdf_download_status"] == "VALID_PDF"
    assert assess_preprints_completeness(cr)["preprint_pdf_available"] is True


def test_10_email_classification():
    from app.author_email_extractor import build_author_email_records, extract_emails_from_text
    assert is_editorial_email("editorial@preprints.org") is True
    assert is_editorial_email("support@preprints.org") is True
    assert classify_email("k.starowicz@if-pan.krakow.pl") == "author_candidate"

    # Unicode hyphen-wrap repair (e.g. jelsciences.com PDF line wrap).
    assert extract_emails_from_text("complexityre\u2010\nsearch@yahoo.com") == ["complexityresearch@yahoo.com"]
    assert extract_emails_from_text("user@uni\u2010\nkonstanz.de") == ["user@uni-konstanz.de"]

    # Single-author '*' correspondence marker (MDPI / Preprints.org).
    ev_star = {
        "email": "starow@if-pan.krakow.pl",
        "source": "pdf_text",
        "line_text": "* Correspondence: starow@if-pan.krakow.pl",
        "before_segment": "* Correspondence",
        "before_context": "Magdalena Białoń †, Marta Kędziora † and Katarzyna Starowicz * Maj Institute * Correspondence",
        "context": "",
        "is_correspondence_labeled": True,
    }
    res = build_author_email_records(
        ["Magdalena Białoń", "Marta Kędziora", "Katarzyna Starowicz"],
        ["starow@if-pan.krakow.pl"],
        [ev_star],
    )
    assert res["authors"][2]["email"] == "starow@if-pan.krakow.pl"
    assert res["authors"][2]["email_match_source"] == "correspondence_asterisk:pdf_text"
    assert res["unassigned_emails"] == []

    # Ambiguous '*' marker on TWO authors must NOT guess!
    ev_ambig = {
        "email": "shared@example.edu",
        "source": "pdf_text",
        "line_text": "* Correspondence: shared@example.edu",
        "before_segment": "* Correspondence",
        "before_context": "Alice Alpha *, Bob Beta * Dept * Correspondence",
        "context": "",
        "is_correspondence_labeled": True,
    }
    res_amb = build_author_email_records(["Alice Alpha", "Bob Beta"], ["shared@example.edu"], [ev_ambig])
    assert all(a.get("email_match_source") != "correspondence_asterisk:pdf_text" for a in res_amb["authors"])


def test_11_version_preservation_and_epmc_orcid():
    v1 = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    v2_item = dict(SAMPLE_CROSSREF_ITEM, DOI="10.20944/preprints202512.1733.v2", posted={"date-parts": [[2026, 1, 5]]})
    v2 = parse_crossref_item(v2_item, "preprints_org", "Preprints.org")
    pub = {"repository_id": "openalex", "title": v1["title"], "doi": "10.3390/ph19020330", "authors": v1["authors"], "version": "publishedVersion"}
    unique, stats = deduplicate_repository_records([v1, v2, pub])
    assert stats["unique_count"] == 3
    assert stats["distinct_versions_preserved"] >= 1

    ep_rec = {"version": None, "revision_dates": [], "submission_date": None, "authors": [{"name": "Aliyev RR", "author_order": 1}]}
    attach_europe_pmc_versions(ep_rec, SAMPLE_EPMC_ITEM)
    assert ep_rec["version"] == "v2"
    assert ep_rec["submission_date"] == "2026-10-12"
    assert len(ep_rec["version_history"]) == 2
    assert ep_rec["authors"][0]["orcid"] == "https://orcid.org/0000-0002-1111-2222"


def test_12_pdf_candidate_html_challenge_and_invalid_pdf():
    hm = parse_article_html_enrichment('<meta name="citation_pdf_url" content="/manuscript/202612.3004/v1/download">', "https://www.preprints.org/manuscript/202612.3004/v1")
    assert hm["pdf_url"] == "https://www.preprints.org/manuscript/202612.3004/v1/download"

    akamai = b'<!DOCTYPE html><html><meta http-equiv="refresh" content="5; URL=\'/x?bm-verify=1\'"><img src="/_sec/akamai-logo.svg"></html>'
    assert is_valid_pdf_bytes(akamai, "text/html") == (False, "ANTI_BOT_CHALLENGE")
    assert is_valid_pdf_bytes(b'{"detail":"not found"}' * 5, "application/json") == (False, "JSON_RESPONSE_NOT_PDF")
    assert is_valid_pdf_bytes(b'<?xml version="1.0"?><err/>' * 4, "application/xml") == (False, "XML_RESPONSE_NOT_PDF")


async def _test_13_pagination_dedup_cache_and_http_errors():
    adapter = PreprintsOrgDeepAdapter()
    spec = resolve_repository_spec("preprints_org")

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
        assert rss_mock.await_count == 1
        assert len(res1["records"]) == 4
        assert "EUROPE_PMC_PPR" in res1["strategy_used"]
        assert sub_mock.await_count == 2  # p1 + p2 stopped cleanly on repeat!
        assert len(res2["records"]) == 4

    # Access restriction & timeout classification.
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
        test_05_manuscript_url_to_doi_and_missing_doi,
        test_06_author_recovery_multi_source_and_strict_affiliation_mapping,
        test_07_abstract_recovery_paragraphs_and_reconciliation_conflicts,
        test_08_published_version_relationship_and_09_pdf_separation,
        test_10_email_classification,
        test_11_version_preservation_and_epmc_orcid,
        test_12_pdf_candidate_html_challenge_and_invalid_pdf,
    ]
    for fn in sync_tests:
        fn()
        print(f"PASS: {fn.__name__}")
    asyncio.run(_test_13_pagination_dedup_cache_and_http_errors())
    print("PASS: test_13_pagination_dedup_cache_and_http_errors")
    print(f"\nALL {len(sync_tests) + 1}/{len(sync_tests) + 1} PREPRINTS.ORG STAGE 4 TESTS PASSED")


if __name__ == "__main__":
    main()
