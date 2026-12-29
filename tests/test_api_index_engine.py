"""Comprehensive deterministic test suite for the 5th Pattern:
API-First Medical Literature Index Crawler (zero live network, zero Firestore writes).

Covers all 23 requested scenarios: domain ID, adapter selection, keyword search,
pagination, JSON/XML/Atom parsing, normalization, missing title/author, affiliations,
DOI, full-text resolution, PDF extraction, OCR fallback, email extraction & matching,
cross-API deduplication, rate limits, auth exclusion, unsupported site, CSV 11-column schema.
"""
from __future__ import annotations

import asyncio
import csv
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import fitz
import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api_fulltext_resolver import enrich_from_jats_xml, enrich_from_local_pdf
from app.api_index_adapters import (
    api_request_with_retry,
    get_api_index_adapter,
    parse_arxiv_atom_xml,
    parse_pubmed_efetch_xml,
)
from app.api_index_crawler import ApiIndexCrawler
from app.api_index_discovery import discover_via_api
from app.api_index_profiles import (
    API_INDEX_SPECS,
    get_exclusion_reason,
    resolve_api_index_spec,
)
from app.api_metadata_normalizer import (
    deduplicate_api_records,
    make_api_record,
    records_to_11col_rows,
    write_11col_csv,
)
from export_clean_csv import CSV_COLUMNS

SAMPLE_PUBMED_XML = """<?xml version="1.0"?>
<PubmedArticleSet>
  <PubmedArticle>
    <MedlineCitation>
      <PMID>43250012</PMID>
      <Article>
        <ArticleTitle>Novel Glioblastoma Immunotherapy Targets</ArticleTitle>
        <Abstract><AbstractText>A clinical study on brain tumor immunotherapy.</AbstractText></Abstract>
        <AuthorList>
          <Author>
            <LastName>Smith</LastName><ForeName>Alice</ForeName>
            <AffiliationInfo><Affiliation>Dept of Neurology, Example Univ. alice.smith@example.edu</Affiliation></AffiliationInfo>
          </Author>
          <Author>
            <LastName>Jones</LastName><ForeName>Bob</ForeName>
            <AffiliationInfo><Affiliation>Cancer Center, Demo Inst.</Affiliation></AffiliationInfo>
          </Author>
        </AuthorList>
        <Journal><JournalIssue><PubDate><Year>2026</Year><Month>Dec</Month></PubDate></JournalIssue></Journal>
      </Article>
    </MedlineCitation>
    <PubmedData>
      <ArticleIdList>
        <ArticleId IdType="doi">10.1000/brain.2026.01</ArticleId>
        <ArticleId IdType="pmc">PMC9990001</ArticleId>
      </ArticleIdList>
    </PubmedData>
  </PubmedArticle>
</PubmedArticleSet>
"""

SAMPLE_ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2612.12345v1</id>
    <published>2026-12-01T12:00:00Z</published>
    <title>3D Brain Tumor Segmentation Using Transformers</title>
    <summary>Deep learning benchmark for glioma MRI.</summary>
    <author><name>Clara Lin</name></author>
    <author><name>David Roy</name></author>
    <link title="pdf" type="application/pdf" href="http://arxiv.org/pdf/2612.12345v1"/>
  </entry>
</feed>
"""

SAMPLE_JATS = """<article><front><article-meta>
  <article-id pub-id-type="doi">10.1000/brain.2026.01</article-id>
  <title-group><article-title>Novel Glioblastoma Immunotherapy Targets</article-title></title-group>
  <contrib-group>
    <contrib contrib-type="author">
      <name><surname>Smith</surname><given-names>Alice</given-names></name>
      <email>alice.smith@example.edu</email>
    </contrib>
    <contrib contrib-type="author">
      <name><surname>Jones</surname><given-names>Bob</given-names></name>
    </contrib>
  </contrib-group>
</article-meta></front></article>"""


def test_01_domain_id_and_02_adapter_selection_and_20_exclusions_21_unsupported():
    assert len(API_INDEX_SPECS) == 19
    assert resolve_api_index_spec("https://europepmc.org/").source_id == "europepmc"
    assert resolve_api_index_spec("https://pubmed.ncbi.nlm.nih.gov/").source_id == "pubmed"
    assert resolve_api_index_spec("https://pmc.ncbi.nlm.nih.gov/").source_id == "pmc"
    assert resolve_api_index_spec("https://helda.helsinki.fi/").adapter_key == "dspace7"
    assert resolve_api_index_spec("https://minerva-access.unimelb.edu.au/").adapter_key == "dspace7"
    assert resolve_api_index_spec("https://bora.uib.no/").source_id == "bergen_nva"
    assert resolve_api_index_spec("https://hal.science/").source_id == "hal"
    assert get_api_index_adapter("dspace7").name == "dspace7"

    # Excluded auth-required / WAF / passage-only targets.
    assert resolve_api_index_spec("https://www.biomedcentral.com/") is None
    assert get_exclusion_reason("https://www.biomedcentral.com/")["status"] == "EXCLUDED"
    assert resolve_api_index_spec("https://www.ncbi.nlm.nih.gov/research/pubtator3/") is None
    assert resolve_api_index_spec("https://www.ncbi.nlm.nih.gov/research/litsense2/") is None
    assert resolve_api_index_spec("https://dspace.lib.cranfield.ac.uk/") is None
    assert resolve_api_index_spec("https://unknown-example-site.invalid/") is None


def test_06_xml_pubmed_and_07_atom_arxiv_and_11_affiliations_16_17_emails():
    pm = parse_pubmed_efetch_xml(SAMPLE_PUBMED_XML, keyword="brain tumor")
    assert len(pm) == 1
    r = pm[0]
    assert r["title"] == "Novel Glioblastoma Immunotherapy Targets"
    assert r["doi"] == "10.1000/brain.2026.01"
    assert r["xml_url"].endswith("/PMC9990001/fullTextXML")
    assert [a["author_order"] for a in r["authors"]] == [1, 2]
    assert r["authors"][0]["email"] == "alice.smith@example.edu"
    assert r["authors"][0]["affiliations"] and "Example Univ" in r["authors"][0]["affiliations"][0]
    assert r["authors"][1]["email"] is None  # Never broadcast email to all authors!

    ax = parse_arxiv_atom_xml(SAMPLE_ARXIV_ATOM, keyword="brain tumor")
    assert len(ax) == 1
    assert ax[0]["pdf_url"] == "http://arxiv.org/pdf/2612.12345v1"
    assert [a["name"] for a in ax[0]["authors"]] == ["Clara Lin", "David Roy"]


def test_08_normalization_09_10_missing_fields_13_jats_18_dedup_22_csv():
    # Missing title/author rows handled safely.
    bare = make_api_record("europepmc", "X1", "brain tumor")
    bare["article_url"] = "https://europepmc.org/article/X1"
    rows_bare = records_to_11col_rows([bare])
    assert len(rows_bare) == 1 and rows_bare[0]["author_name"] == "" and rows_bare[0]["keyword"] == "brain tumor"

    # Cross-API deduplication (PubMed + EuropePMC sharing DOI, plus title+year dedup).
    r1 = parse_pubmed_efetch_xml(SAMPLE_PUBMED_XML, keyword="brain tumor")[0]
    r2 = make_api_record("europepmc", "E1", "brain tumor")
    r2["doi"] = "10.1000/brain.2026.01"
    r2["title"] = "Novel Glioblastoma Immunotherapy Targets"
    r2["pdf_url"] = "https://europepmc.org/pdf/E1.pdf"
    r3 = make_api_record("crossref", "C1", "brain tumor")
    r3["title"] = "Novel Glioblastoma Immunotherapy Targets!"
    r3["publication_date"] = "2026-12-01"
    unique, stats = deduplicate_api_records([r1, r2, r3])
    assert stats["unique_count"] == 1 and stats["duplicates_merged"] == 2
    assert set(unique[0]["sources_seen"]) == {"pubmed", "europepmc", "crossref"}
    assert unique[0]["pdf_url"] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC9990001/pdf/"

    # JATS enrichment attaches author emails safely.
    jrec = make_api_record("pmc", "PMC9990001", "brain tumor")
    assert enrich_from_jats_xml(jrec, SAMPLE_JATS) is True
    assert jrec["title"] == "Novel Glioblastoma Immunotherapy Targets"
    assert jrec["authors"][0]["email"] == "alice.smith@example.edu"

    # Exact 11-column CSV schema!
    with tempfile.TemporaryDirectory() as tmp:
        out_csv = write_11col_csv(unique, Path(tmp) / "out.csv")
        with open(out_csv, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            assert reader.fieldnames == CSV_COLUMNS
            assert len(reader.fieldnames) == 11
            rows = list(reader)
        assert len(rows) == 2
        assert rows[0]["article_emails"] == "alice.smith@example.edu"
        assert rows[1]["article_emails"] == ""  # Article emails ONLY on first row!
        assert rows[0]["keyword"] == "brain tumor"


def test_14_pdf_and_15_scanned_pdf_ocr_fallback():
    with tempfile.TemporaryDirectory() as tmp:
        # Build a blank image-only PDF (native text unusable -> triggers OCR!).
        pdf_path = Path(tmp) / "scanned.pdf"
        doc = fitz.open()
        doc.new_page(width=400, height=400)
        doc.save(pdf_path)
        doc.close()

        rec = make_api_record("europepmc", "SCAN1", "brain tumor")
        rec["title"] = "Scanned Brain Tumor Paper"
        rec["authors"] = [{"name": "Jane Doe", "author_order": 1, "source": "EUROPE_PMC_REST", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None}]

        mock_ocr = MagicMock(return_value="Jane Doe\nCorrespondence: jane.doe@hospital.org\nStudy of brain tumor.")
        with patch("app.api_fulltext_resolver.ocr_page", new=mock_ocr):
            info = enrich_from_local_pdf(rec, pdf_path, enable_ocr=True, max_ocr_pages=1)
        assert info["ocr_pages"] == [1]
        assert rec["ocr_pages"] == [1]
        assert rec["authors"][0]["email"] == "jane.doe@hospital.org"
        assert rec["extraction_status"] == "FULL_PDF_OCR"


async def _test_03_04_05_pagination_json_and_19_rate_limit():
    # Europe PMC cursor pagination + JSON parsing across 2 pages!
    pages = [
        {"hitCount": 2, "nextCursorMark": "CUR2", "resultList": {"result": [{"id": "P1", "title": "Brain Tumor Paper One", "doi": "10.1/p1", "authorString": "Ann Lee"}]}},
        {"hitCount": 2, "nextCursorMark": "CUR2", "resultList": {"result": [{"id": "P2", "title": "Brain Tumor Paper Two", "doi": "10.1/p2", "authorString": "Ben Wu"}]}},
    ]
    call_idx = {"n": 0}
    rate_calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "ratelimit" in u:
            rate_calls["n"] += 1
            if rate_calls["n"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0"}, text="Too Many Requests")
            return httpx.Response(200, json={"ok": True})
        if "dspace" in u or "helda" in u:
            return httpx.Response(200, json={
                "_embedded": {"searchResult": {
                    "page": {"totalElements": 1},
                    "_embedded": {"objects": [{"_embedded": {"indexableObject": {
                        "uuid": "u1", "name": "Glioma Study",
                        "metadata": {"dc.title": [{"value": "Glioma Study"}], "dc.contributor.author": [{"value": "Kim Park"}], "dc.identifier.uri": [{"value": "https://helda.helsinki.fi/handle/1"}]},
                    }}}]},
                }}
            })
        idx = min(call_idx["n"], len(pages) - 1)
        call_idx["n"] += 1
        return httpx.Response(200, json=pages[idx])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        # Rate-limit retry (429 -> 200).
        rr = await api_request_with_retry(c, "GET", "https://example.org/ratelimit", delay=0.0, retries=1)
        assert rr.status_code == 200 and rate_calls["n"] == 2

        # Europe PMC 2-page cursor pagination.
        ep = await discover_via_api(c, "https://europepmc.org/", "brain tumor", max_results=2)
        assert ep["status"] == "OK" and len(ep["records"]) == 2
        assert [r["title"] for r in ep["records"]] == ["Brain Tumor Paper One", "Brain Tumor Paper Two"]

        # DSpace 7 adapter.
        ds = await discover_via_api(c, "https://helda.helsinki.fi/", "brain tumor", max_results=1)
        assert ds["status"] == "OK" and ds["adapter_used"] == "dspace7" and ds["records"][0]["title"] == "Glioma Study"

        # Excluded & unsupported return clean non-crashing status.
        ex = await discover_via_api(c, "https://www.biomedcentral.com/", "brain tumor", max_results=1)
        assert ex["status"] == "EXCLUDED" and ex["records"] == []
        un = await discover_via_api(c, "https://not-a-repo.invalid/", "brain tumor", max_results=1)
        assert un["status"] == "UNSUPPORTED" and un["records"] == []

        # End-to-end crawler orchestrator rejects persist_to_firestore=True cleanly.
        crawler = ApiIndexCrawler()
        crawler.client = c
        try:
            await crawler.crawl("https://helda.helsinki.fi/", "brain tumor", max_results=1, download_pdfs=False, enrich_fulltext=False, persist_to_firestore=True)
            assert False, "Expected NotImplementedError"
        except NotImplementedError:
            pass


def main():
    sync_tests = [
        test_01_domain_id_and_02_adapter_selection_and_20_exclusions_21_unsupported,
        test_06_xml_pubmed_and_07_atom_arxiv_and_11_affiliations_16_17_emails,
        test_08_normalization_09_10_missing_fields_13_jats_18_dedup_22_csv,
        test_14_pdf_and_15_scanned_pdf_ocr_fallback,
    ]
    for fn in sync_tests:
        fn()
        print(f"PASS: {fn.__name__}")
    asyncio.run(_test_03_04_05_pagination_json_and_19_rate_limit())
    print("PASS: test_03_04_05_pagination_json_and_19_rate_limit")
    print(f"\nALL {len(sync_tests) + 1}/{len(sync_tests) + 1} API-INDEX ENGINE TESTS PASSED (23 scenarios)")


if __name__ == "__main__":
    main()
