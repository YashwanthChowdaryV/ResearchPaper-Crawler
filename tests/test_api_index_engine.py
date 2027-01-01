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
        fake_pm = {
            "title": None,
            "authors": [],
            "emails": [],
            "doi": None,
            "ocr_pages": [],
            "ocr_timed_out": False,
            "pdf_type": "IMAGE_BASED",
            "metadata_sources": {},
            "warnings": [],
        }
        with (
            patch("app.api_fulltext_resolver.extract_pdf_metadata", return_value=fake_pm),
            patch("app.api_fulltext_resolver.ocr_page", new=mock_ocr),
        ):
            info = enrich_from_local_pdf(rec, pdf_path, enable_ocr=True, max_ocr_pages=1)
        mock_ocr.assert_called_once()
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

        # Persistence integration (mocked): False -> 0 writes; True -> saves unique records; error -> caught safely!
        crawler = ApiIndexCrawler()
        crawler.client = c
        save_mock = MagicMock()
        with patch("app.api_index_crawler.store.save_pdf_and_records", new=save_mock):
            r_dry = await crawler.crawl("https://helda.helsinki.fi/", "brain tumor", max_results=1, download_pdfs=False, enrich_fulltext=False, persist_to_firestore=False)
            assert save_mock.call_count == 0 and r_dry["diagnostics"]["firebase_saved"] == 0
            r_live = await crawler.crawl("https://helda.helsinki.fi/", "brain tumor", max_results=1, download_pdfs=False, enrich_fulltext=False, persist_to_firestore=True)
            assert save_mock.call_count == 1 and r_live["diagnostics"]["firebase_saved"] == 1
        err_mock = MagicMock(side_effect=RuntimeError("mock firestore outage"))
        with patch("app.api_index_crawler.store.save_pdf_and_records", new=err_mock):
            r_err = await crawler.crawl("https://helda.helsinki.fi/", "brain tumor", max_results=1, download_pdfs=False, enrich_fulltext=False, persist_to_firestore=True)
            assert r_err["record_count"] == 1 and r_err["diagnostics"]["firebase_saved"] == 0
            assert any(e.get("phase") == "firebase_save" for e in r_err["diagnostics"]["errors"])


def test_16_hardened_dedup_merge_and_duplicate_author_guard():
    from app.api_metadata_normalizer import merge_api_records

    # Distinct non-empty DOIs MUST NOT merge even with identical title & year!
    a = make_api_record("europepmc", "A1", "cancer")
    a["title"] = "Identical Study Title On Cancer Therapy"
    a["publication_date"] = "2026-01-01"
    a["doi"] = "10.1000/paper.one"
    b = make_api_record("crossref", "B1", "cancer")
    b["title"] = "Identical Study Title On Cancer Therapy"
    b["publication_date"] = "2026-02-01"
    b["doi"] = "10.1000/paper.two"
    uniq, stats = deduplicate_api_records([a, b])
    assert stats["unique_count"] == 2 and stats["duplicates_merged"] == 0

    # Differently ordered authors MUST match strictly by (surname, initial), NOT blind zip!
    p = make_api_record("pubmed", "P1", "diabetes")
    p["authors"] = [
        {"name": "Alice Smith", "author_order": 1, "source": "PUBMED", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
        {"name": "Bob Jones", "author_order": 2, "source": "PUBMED", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
    ]
    p["emails"] = ["bob.jones@uni.edu"]
    p["unassigned_emails"] = ["bob.jones@uni.edu"]
    s = make_api_record("europepmc", "E1", "diabetes")
    s["authors"] = [
        {"name": "Jones B", "author_order": 1, "source": "EPMC", "affiliations": ["Hospital X"], "email": "bob.jones@uni.edu", "email_match_confidence": 0.99, "email_match_source": "JATS_XML"},
        {"name": "Smith A", "author_order": 2, "source": "EPMC", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
    ]
    merge_api_records(p, s)
    assert p["authors"][0]["email"] is None  # Alice did NOT receive Bob's email!
    assert p["authors"][1]["email"] == "bob.jones@uni.edu"
    assert p["authors"][1]["affiliations"] == ["Hospital X"]
    assert p["unassigned_emails"] == []  # Newly matched email removed from unassigned!

    # Duplicate author rows inside one article are removed cleanly while preserving order.
    dup_rec = make_api_record("helda", "H1", "brain tumor")
    dup_rec["title"] = "Brain Tumor Case"
    dup_rec["authors"] = [
        {"name": "Ann Lee", "author_order": 1, "source": "DSPACE7_API", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
        {"name": "ann lee", "author_order": 2, "source": "DSPACE7_API", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
        {"name": "Ben Roy", "author_order": 3, "source": "DSPACE7_API", "affiliations": [], "email": None, "email_match_confidence": None, "email_match_source": None},
    ]
    rows = records_to_11col_rows([dup_rec])
    assert [(r["author_order"], r["author_name"]) for r in rows] == [(1, "Ann Lee"), (2, "Ben Roy")]

    # Real Crossref regression: issued.date-parts == [[None]] (seen live on 10.62830/mmj1-4-9) must NOT crash!
    from app.repository_parser import parse_crossref_item
    cr_bad_date = parse_crossref_item(
        {"DOI": "10.62830/mmj1-4-9", "title": ["Cardiovascular Case"], "issued": {"date-parts": [[None]]}, "created": {"date-parts": [[2024, 7, 31]]}},
        "crossref", "Crossref",
    )
    assert cr_bad_date["publication_date"] == "2024-07-31"


def test_17_all_19_profiles_resolve_and_no_duplicate_source_ids():
    ids = [s.source_id for s in API_INDEX_SPECS]
    assert len(ids) == 19 and len(set(ids)) == 19
    for spec in API_INDEX_SPECS:
        resolved = resolve_api_index_spec(spec.website_url)
        assert resolved is not None and resolved.source_id == spec.source_id
        assert get_api_index_adapter(spec.adapter_key) is not None


async def _test_18_malformed_json_dspace_mimetype_and_efetch_jats_fallback():
    from app.api_fulltext_resolver import ApiFullTextResolver

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "europepmc/webservices/rest/search" in u:
            return httpx.Response(200, text="<html>Bad Gateway HTML</html>")
        if "esearch.fcgi" in u and "db=pmc" in u:
            return httpx.Response(200, json={"esearchresult": {"count": "2", "idlist": ["111", "222"]}})
        if "efetch.fcgi" in u and "db=pmc" in u and "111" in u and "222" in u:
            # Deliberately return ONLY 222 first to verify embedded PMCID wins over index order!
            return httpx.Response(200, text=(
                "<pmc-articleset><article><front><article-meta>"
                "<article-id pub-id-type='pmcid'>PMC222</article-id>"
                "<title-group><article-title>Second Paper Returned First</article-title></title-group>"
                "<contrib-group><contrib contrib-type='author'><name><surname>Lee</surname><given-names>Ann</given-names></name></contrib></contrib-group>"
                "</article-meta></front></article></pmc-articleset>"
            ))
        if "fullTextXML" in u:
            return httpx.Response(503, text="Timeout")
        if "efetch.fcgi" in u and "id=99999" in u:
            return httpx.Response(200, text=SAMPLE_JATS)
        if "helda.helsinki.fi/server/api/discover/search/objects" in u:
            return httpx.Response(200, json={
                "_embedded": {"searchResult": {
                    "page": {"totalElements": 1},
                    "_embedded": {"objects": [{"_embedded": {"indexableObject": {
                        "uuid": "u2", "name": "MimeType PDF Item",
                        "metadata": {"dc.title": [{"value": "MimeType PDF Item"}], "dc.contributor": [{"value": "Carl Sagan"}]},
                        "_links": {"bundles": {"href": "https://helda.helsinki.fi/server/api/bundles/u2"}},
                    }}}]},
                }}
            })
        if "bundles/u2" in u:
            return httpx.Response(200, json={"_embedded": {"bundles": [
                {"name": "LICENSE", "_links": {"bitstreams": {"href": "https://helda.helsinki.fi/server/api/bs/lic"}}},
                {"name": "ORIGINAL", "_links": {"bitstreams": {"href": "https://helda.helsinki.fi/server/api/bs/orig"}}},
            ]}})
        if "bs/orig" in u:
            return httpx.Response(200, json={"_embedded": {"bitstreams": [
                {"name": "manuscript_no_ext", "mimeType": "application/pdf", "_links": {"content": {"href": "https://helda.helsinki.fi/dl/u2"}}},
            ]}})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        # Malformed HTTP 200 HTML instead of JSON MUST NOT crash!
        bad = await discover_via_api(c, "https://europepmc.org/", "cancer", max_results=2)
        assert bad["status"] == "HTTP_502" and bad["error"] == "MALFORMED_JSON"

        # PMC EFetch embedded PMCID wins over index order!
        pmc = await discover_via_api(c, "https://pmc.ncbi.nlm.nih.gov/", "cancer", max_results=2)
        assert pmc["status"] == "OK" and pmc["records"][0]["source_record_id"] == "PMC222"

        # DSpace 7 resolves PDF by mimeType + falls back to dc.contributor!
        ds = await discover_via_api(c, "https://helda.helsinki.fi/", "cancer", max_results=1)
        assert ds["records"][0]["pdf_url"] == "https://helda.helsinki.fi/dl/u2"
        assert ds["records"][0]["authors"][0]["name"] == "Carl Sagan"

        # NCBI EFetch db=pmc fallback kicks in when Europe PMC fullTextXML returns 503!
        with tempfile.TemporaryDirectory() as tmp:
            resolver = ApiFullTextResolver(tmp)
            rec = make_api_record("europepmc", "E99", "brain tumor")
            rec["xml_url"] = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC99999/fullTextXML"
            rec["pdf_url"] = "https://europepmc.org/articles/PMC99999?pdf=render"
            await resolver.enrich(c, rec, download_pdfs=True, enable_ocr=False)
            assert rec["extraction_status"] == "FULL_JATS_XML"
            assert rec["authors"][0]["email"] == "alice.smith@example.edu"


async def _test_19_zenodo_test_filter_and_worker_degraded_flag():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": {"total": 2, "hits": [
            {"id": 1, "metadata": {"title": "Contributor Test", "creators": [{"name": "Diabetes Prueba"}]}},
            {"id": 2, "metadata": {"title": "Type 2 Diabetes Biomarkers Cohort", "creators": [{"name": "Marie Curie"}]}},
        ]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        res = await discover_via_api(c, "https://zenodo.org/", "diabetes", max_results=1)
        assert res["status"] == "OK"
        assert len(res["records"]) == 1
        assert res["records"][0]["title"] == "Type 2 Diabetes Biomarkers Cohort"

    # M7: worker flags degraded=True and failure_category when api_index returns HTTP_503.
    import types
    from unittest.mock import AsyncMock, patch
    from app import worker

    jobs = {"j-503": {"job_id": "j-503", "status": "QUEUED"}}
    fake_res = {
        "source_id": "europepmc",
        "display_name": "Europe PMC",
        "support_class": "FULL_TEXT_XML",
        "adapter_used": "europepmc",
        "status": "HTTP_503",
        "error": "HTTP 503",
        "total_available": 0,
        "record_count": 0,
        "records": [],
        "diagnostics": {},
    }
    fake_crawler = AsyncMock()
    fake_crawler.__aenter__.return_value = fake_crawler
    fake_crawler.__aexit__.return_value = False
    fake_crawler.crawl.return_value = fake_res
    args = types.SimpleNamespace(
        job_id="j-503", engine="api_index", journal_url="https://europepmc.org/",
        keyword="diabetes", max_pages=1, max_pdfs=3, dry_run=True, no_download_pdfs=True,
    )
    with patch("app.worker.store.get_job", side_effect=lambda jid: dict(jobs[jid])), \
         patch("app.worker.store.save_job", side_effect=lambda j: jobs.__setitem__(j["job_id"], dict(j))), \
         patch("app.api_index_crawler.ApiIndexCrawler", return_value=fake_crawler):
        await worker.run_job(args)
    assert jobs["j-503"]["status"] == "COMPLETED"
    assert jobs["j-503"]["degraded"] is True
    assert jobs["j-503"]["failure_category"] == "HTTP_503"


def main():
    sync_tests = [
        test_01_domain_id_and_02_adapter_selection_and_20_exclusions_21_unsupported,
        test_06_xml_pubmed_and_07_atom_arxiv_and_11_affiliations_16_17_emails,
        test_08_normalization_09_10_missing_fields_13_jats_18_dedup_22_csv,
        test_14_pdf_and_15_scanned_pdf_ocr_fallback,
        test_16_hardened_dedup_merge_and_duplicate_author_guard,
        test_17_all_19_profiles_resolve_and_no_duplicate_source_ids,
    ]
    for fn in sync_tests:
        fn()
        print(f"PASS: {fn.__name__}")
    asyncio.run(_test_03_04_05_pagination_json_and_19_rate_limit())
    print("PASS: test_03_04_05_pagination_json_and_19_rate_limit")
    asyncio.run(_test_18_malformed_json_dspace_mimetype_and_efetch_jats_fallback())
    print("PASS: test_18_malformed_json_dspace_mimetype_and_efetch_jats_fallback")
    asyncio.run(_test_19_zenodo_test_filter_and_worker_degraded_flag())
    print("PASS: test_19_zenodo_test_filter_and_worker_degraded_flag")
    print(f"\nALL {len(sync_tests) + 3}/{len(sync_tests) + 3} API-INDEX ENGINE TESTS PASSED")


if __name__ == "__main__":
    main()
