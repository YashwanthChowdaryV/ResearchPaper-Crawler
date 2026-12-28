"""Unit tests for repository metadata normalization, validation, and JATS/API parsers."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_metadata import classify_record_completeness, normalize_doi, validate_repository_record
from app.repository_parser import (
    parse_biorxiv_item,
    parse_crossref_item,
    parse_europe_pmc_item,
    parse_figshare_article,
    parse_jats_article_set,
    parse_jats_to_repository_record,
    parse_osf_preprint,
    parse_scielo_articlemeta_item,
    parse_zenodo_hit,
)

SAMPLE_JATS = """
<pmc-articleset>
  <article>
    <front>
      <article-meta>
        <article-id pub-id-type="doi">10.1000/neuro.2026.1</article-id>
        <title-group><article-title>Cognitive Impairment Mechanisms in Aging</article-title></title-group>
        <contrib-group>
          <contrib contrib-type="author">
            <name><surname>Varela</surname><given-names>Elena</given-names></name>
            <email>elena.varela@uni.edu</email>
            <xref ref-type="aff" rid="a1"/>
          </contrib>
          <contrib contrib-type="author">
            <name><surname>Kowalski</surname><given-names>Piotr</given-names></name>
            <xref ref-type="aff" rid="a2"/>
          </contrib>
        </contrib-group>
        <aff id="a1">Department of Neurology, University Hospital</aff>
        <aff id="a2">Institute of Neuroscience, Warsaw</aff>
        <abstract><p>Longitudinal cohort study of mild cognitive impairment.</p></abstract>
        <pub-date><year>2026</year><month>04</month><day>12</day></pub-date>
        <kwd-group><kwd>neurology</kwd><kwd>cognition</kwd></kwd-group>
      </article-meta>
    </front>
  </article>
</pmc-articleset>
"""


def test_jats_parsing_and_completeness():
    arts = parse_jats_article_set(SAMPLE_JATS)
    assert len(arts) == 1
    rec = parse_jats_to_repository_record(arts[0], "pmc", "PubMed Central", external_ids={"pmcid": "1234567"})
    assert rec["title"] == "Cognitive Impairment Mechanisms in Aging"
    assert rec["doi"] == "10.1000/neuro.2026.1"
    assert [a["name"] for a in rec["authors"]] == ["Elena Varela", "Piotr Kowalski"]
    assert rec["authors"][0]["email"] == "elena.varela@uni.edu"
    assert rec["external_ids"]["pmcid"] == "PMC1234567"
    assert rec["field_sources"]["title"] == "JATS_XML"
    assert classify_record_completeness(rec) == "FULL_EXTRACTION"


def test_api_parsers_normalization():
    assert normalize_doi("https://doi.org/10.1101/2026.01.02.99999.") == "10.1101/2026.01.02.99999"

    ep = parse_europe_pmc_item({
        "id": "PMC7654321",
        "pmcid": "PMC7654321",
        "pmid": "39999999",
        "title": "Parkinson Disease Biomarkers",
        "doi": "10.12688/f1000research.12345.1",
        "isOpenAccess": "Y",
        "firstPublicationDate": "2026-03-01",
        "authorList": {"author": [{"fullName": "Anna Novak", "authorAffiliationDetailsList": {"authorAffiliation": [{"affiliation": "Clinic A"}]}}]},
        "fullTextUrlList": {"fullTextUrl": [{"documentStyle": "pdf", "availabilityCode": "OA", "url": "https://example.org/p.pdf"}]},
    })
    assert ep["external_ids"]["pmcid"] == "PMC7654321"
    assert ep["pdf_url"] == "https://example.org/p.pdf"
    assert ep["affiliations"] == ["Clinic A"]

    br = parse_biorxiv_item({"title": "Stroke Rehab", "doi": "10.1101/2026.02.01.111", "version": "2", "authors": "A. One; B. Two", "date": "2026-02-01", "author_corresponding": "A. One", "author_corresponding_institution": "Med Center"}, server="medrxiv")
    assert br["article_url"].endswith("v2") and br["pdf_url"].endswith("v2.full.pdf")
    assert [a["name"] for a in br["authors"]] == ["A. One", "B. Two"]

    cr = parse_crossref_item({"title": ["Mental Health Intervention"], "DOI": "10.2196/preprints.555", "author": [{"given": "Maya", "family": "Lin", "affiliation": [{"name": "UCLA"}]}], "issued": {"date-parts": [[2025, 11, 5]]}}, "jmir_preprints", "JMIR Preprints")
    assert cr["publication_date"] == "2025-11-05" and cr["authors"][0]["name"] == "Maya Lin"

    zn = parse_zenodo_hit({"id": 42, "doi": "10.5281/zenodo.42", "links": {"self_html": "https://zenodo.org/records/42"}, "metadata": {"title": "Nutrition Data Report", "access_right": "open", "creators": [{"name": "Doe, Jane", "affiliation": "ETH"}]}, "files": [{"key": "report.pdf", "links": {"self": "https://zenodo.org/api/records/42/files/report.pdf/content"}}]})
    assert zn["authors"][0]["name"] == "Jane Doe" and zn["pdf_url"].endswith("report.pdf/content")

    fs = parse_figshare_article({"id": 77, "title": "Cancer Imaging", "doi": "10.6084/m9.figshare.77", "authors": [{"full_name": "Kai Wu"}], "files": [{"name": "paper.pdf", "download_url": "https://ndownloader.figshare.com/files/77"}]})
    assert fs["pdf_url"].endswith("/files/77")

    osf = parse_osf_preprint({"id": "abc", "attributes": {"title": "Clinical Psychology Study", "date_created": "2026-01-01T00:00:00Z"}, "links": {"html": "https://osf.io/preprints/abc"}})
    assert osf["publication_type"] == "preprint"

    sc = parse_scielo_articlemeta_item({"code": "S0004-282X2025000100101", "article": {"v12": [{"_": "Neurology in Brazil"}], "v237": [{"_": "10.1590/0004-282X-2025"}], "v10": [{"n": "Joao", "s": "Silva"}]}})
    assert sc["title"] == "Neurology in Brazil" and sc["authors"][0]["name"] == "Joao Silva"

    warns = validate_repository_record({"title": "Valid Academic Title Here", "authors": [{"name": "Jane Doe", "author_order": 2}], "validation_warnings": []})
    assert "AUTHOR_ORDER_INCONSISTENT" in warns


def main():
    tests = [test_jats_parsing_and_completeness, test_api_parsers_normalization]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} REPOSITORY METADATA TESTS PASSED")


if __name__ == "__main__":
    main()
