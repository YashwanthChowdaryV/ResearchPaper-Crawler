"""Dedicated regression tests for the upgraded multi-source Preprints.org adapter.

Uses realistic fixtures modelled on actual observed Preprints.org HTML, RSS 2.0,
Crossref 10.20944 JSON, and Akamai bot-gate responses. Zero live network calls.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_adapters import PreprintsOrgAdapter
from app.repository_deduplication import deduplicate_repository_records
from app.repository_discovery import RepositoryQuery
from app.repository_parser import (
    merge_repository_metadata,
    parse_article_html_enrichment,
    parse_crossref_item,
    parse_preprints_org_rss_xml,
    parse_preprints_org_subject_html,
)
from app.repository_pdf_handler import is_valid_pdf_bytes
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
        {"given": "Ana", "family": "Petrović", "affiliation": [{"name": "University of Belgrade"}]},
        {"given": "Marko", "family": "Novak", "affiliation": [{"name": "Medical Faculty"}]},
    ],
    "posted": {"date-parts": [[2025, 12, 18]]},
    "created": {"date-parts": [[2025, 12, 17]]},
    "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/"}],
    "group-title": "Medicine and Pharmacology",
    "resource": {"primary": {"URL": "https://www.preprints.org/manuscript/202512.1733/v1"}},
    "relation": {"is-preprint-of": [{"id-type": "doi", "id": "10.3390/ph19020330"}]},
    "subject": ["Neurology"],
}


def test_subject_html_and_rss_parsing():
    recs = parse_preprints_org_subject_html(SAMPLE_SUBJECT_HTML)
    assert len(recs) == 1
    r = recs[0]
    assert r["title"] == "Neuroinflammation Biomarkers in Early Alzheimer Disease"
    assert r["doi"] == "10.20944/preprints202612.3004.v1"
    assert r["canonical_article_id"] == "10.20944/preprints202612.3004"
    assert r["version"] == "v1"
    assert [a["name"] for a in r["authors"]] == ["Elena Varela", "Piotr Kowalski"]
    assert r["publication_date"] == "28 December 2026"
    assert "Neurology" in r["subject_categories"]

    rss_recs = parse_preprints_org_rss_xml(SAMPLE_RSS_XML)
    assert len(rss_recs) == 2
    assert rss_recs[0]["publication_date"] == "2026-12-28"
    assert rss_recs[0]["canonical_article_id"] == "10.20944/preprints202612.3005"


def test_crossref_enrichment_preserves_better_primary_metadata():
    primary = parse_preprints_org_subject_html(SAMPLE_SUBJECT_HTML)[0]
    cr = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    assert cr["external_ids"]["published_version_doi"] == "10.3390/ph19020330"
    assert cr["license"] == "https://creativecommons.org/licenses/by/4.0/"
    assert cr["submission_date"] == "2025-12-17"
    assert cr["canonical_article_id"] == "10.20944/preprints202512.1733"
    assert cr["version"] == "v1"

    # Primary title & authors must NOT be overwritten by weaker secondary record.
    orig_title = primary["title"]
    merge_repository_metadata(primary, cr)
    assert primary["title"] == orig_title
    assert primary["license"] == "https://creativecommons.org/licenses/by/4.0/"
    assert primary["external_ids"]["published_version_doi"] == "10.3390/ph19020330"


def test_article_html_pdf_and_supplementary_separation():
    html = (
        '<html><head>'
        '<meta name="citation_pdf_url" content="/manuscript/202612.3004/v1/download">'
        '<meta name="citation_version_number" content="2">'
        '<meta name="dc.relation" content="doi:10.20944/preprints202612.3004.v1">'
        '</head><body>'
        '<a href="/files/rs-1/v1/Additionalfile1.xlsx">Supp</a>'
        '<a href="/files/rs-1/v1/SupplementaryChecklist.docx">Checklist</a>'
        '</body></html>'
    )
    hm = parse_article_html_enrichment(html, "https://www.preprints.org/manuscript/202612.3004/v2")
    assert hm["pdf_url"] == "https://www.preprints.org/manuscript/202612.3004/v1/download"
    assert hm["version_number"] == "2"
    assert len(hm["supplementary_files"]) == 2


def test_akamai_challenge_rejected_as_pdf():
    akamai_html = b'<!DOCTYPE html><html><head><meta http-equiv="refresh" content="5; URL=\'/x?bm-verify=ABC\'"/></head><body><img src="/_sec/akamai-logo.svg"/>Powered by Akamai</body></html>'
    ok, reason = is_valid_pdf_bytes(akamai_html, "text/html")
    assert ok is False and reason == "ANTI_BOT_CHALLENGE"


def test_version_tracking_does_not_merge_v1_and_v2():
    v1 = parse_crossref_item(SAMPLE_CROSSREF_ITEM, "preprints_org", "Preprints.org")
    v2_item = dict(SAMPLE_CROSSREF_ITEM, DOI="10.20944/preprints202512.1733.v2", posted={"date-parts": [[2026, 1, 5]]})
    v2 = parse_crossref_item(v2_item, "preprints_org", "Preprints.org")
    unique, stats = deduplicate_repository_records([v1, v2])
    assert stats["unique_count"] == 2
    assert stats["distinct_versions_preserved"] == 1
    assert {u["version"] for u in unique} == {"v1", "v2"}
    assert unique[0]["canonical_article_id"] == unique[1]["canonical_article_id"]
    assert len(unique[0]["version_history"]) == 2


async def _test_adapter_multisource_and_doi_lookup():
    adapter = PreprintsOrgAdapter()
    spec = resolve_repository_spec("preprints_org")

    # 1. Direct DOI lookup
    with patch("app.repository_adapters.crossref_work_by_doi", new=AsyncMock(return_value=SAMPLE_CROSSREF_ITEM)), \
         patch("app.repository_adapters.fetch_public_html", new=AsyncMock(return_value={"status_code": 200, "final_url": "https://www.preprints.org/manuscript/202512.1733/v1", "gated": True, "html": ""})):
        res = await adapter.search(None, spec, RepositoryQuery(keyword="10.20944/preprints202512.1733.v1", max_articles=1))
        assert res["strategy_used"] == "PREPRINTS_ORG_DOI_LOOKUP"
        assert "ARTICLE_PAGE_AKAMAI_GATED" in res["records"][0]["validation_warnings"]
        assert res["records"][0]["pdf_url"].endswith("/download")

    # 2. Multi-source keyword search filters out unrelated fish article!
    with patch("app.repository_adapters.preprints_org_subject_page", new=AsyncMock(return_value={"status_code": 200, "url": "https://www.preprints.org/subject/browse/medicine-and-pharmacology", "gated": False, "html": SAMPLE_SUBJECT_HTML})), \
         patch("app.repository_adapters.preprints_org_rss_feed", new=AsyncMock(return_value={"status_code": 200, "url": "https://www.preprints.org/rss/medicine-and-pharmacology.xml", "xml": SAMPLE_RSS_XML})), \
         patch("app.repository_adapters.crossref_works_search", new=AsyncMock(return_value={"status_code": 200, "total": 1, "items": [SAMPLE_CROSSREF_ITEM]})), \
         patch("app.repository_adapters.fetch_public_html", new=AsyncMock(return_value={"status_code": 200, "final_url": "https://x", "gated": True, "html": ""})):
        res = await adapter.search(None, spec, RepositoryQuery(keyword="neurology", max_articles=5))
        titles = [r["title"] for r in res["records"]]
        assert "SUBJECT_HTML" in res["strategy_used"] and "RSS" in res["strategy_used"] and "CROSSREF_10.20944" in res["strategy_used"]
        assert len(res["records"]) == 3
        assert all("Fish Growth" not in t for t in titles)


def main():
    test_subject_html_and_rss_parsing()
    print("PASS: test_subject_html_and_rss_parsing")
    test_crossref_enrichment_preserves_better_primary_metadata()
    print("PASS: test_crossref_enrichment_preserves_better_primary_metadata")
    test_article_html_pdf_and_supplementary_separation()
    print("PASS: test_article_html_pdf_and_supplementary_separation")
    test_akamai_challenge_rejected_as_pdf()
    print("PASS: test_akamai_challenge_rejected_as_pdf")
    test_version_tracking_does_not_merge_v1_and_v2()
    print("PASS: test_version_tracking_does_not_merge_v1_and_v2")
    asyncio.run(_test_adapter_multisource_and_doi_lookup())
    print("PASS: test_adapter_multisource_and_doi_lookup")
    print("\nALL 6/6 PREPRINTS.ORG ADAPTER TESTS PASSED")


if __name__ == "__main__":
    main()
