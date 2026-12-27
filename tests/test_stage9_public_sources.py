"""Stage 9 regression tests for permitted public scholarly endpoints.

Tests OAI-PMH (oai_dc), PLOS Search API + JATS XML, Europe PMC OA JATS XML +
timeout fallback, and Crossref Works metadata-only lookup using deterministic
mocked fixtures (zero external network calls).
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.publisher_public_sources import (
    fetch_crossref_journal_works,
    fetch_europe_pmc_articles,
    fetch_plos_articles,
    parse_oai_dc_xml,
)

SAMPLE_OAI_DC = """<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
    <record>
      <header><identifier>oai:viamedica.pl:article/110351</identifier></header>
      <metadata>
        <oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"
                   xmlns:dc="http://purl.org/dc/elements/1.1/">
          <dc:title>Pediatric Epilepsy Outcomes in Early Childhood</dc:title>
          <dc:creator>Anna Kowalska</dc:creator>
          <dc:creator>Jan Nowak</dc:creator>
          <dc:date>2026-04-15</dc:date>
          <dc:description>Prospective observational cohort examining seizure freedom.</dc:description>
          <dc:subject>epilepsy</dc:subject>
          <dc:subject>pediatrics</dc:subject>
          <dc:identifier>https://journals.viamedica.pl/child_neurology/article/view/110351</dc:identifier>
          <dc:identifier>10.5603/cnne.110351</dc:identifier>
        </oai_dc:dc>
      </metadata>
    </record>
    <record>
      <header status="deleted"><identifier>oai:viamedica.pl:article/999</identifier></header>
    </record>
  </ListRecords>
</OAI-PMH>
"""

SAMPLE_JATS_MINI = """<?xml version="1.0" encoding="UTF-8"?>
<article>
  <front>
    <article-meta>
      <article-id pub-id-type="doi">10.1371/journal.pone.0300001</article-id>
      <title-group><article-title>Open Access Mental Health Trial Outcomes</article-title></title-group>
      <contrib-group>
        <contrib contrib-type="author" corresp="yes">
          <name><surname>Patel</surname><given-names>Priya</given-names></name>
          <xref ref-type="aff" rid="a1">1</xref>
          <xref ref-type="corresp" rid="c1">*</xref>
        </contrib>
      </contrib-group>
      <aff id="a1"><label>1</label>City Medical Institute</aff>
      <author-notes><corresp id="c1"><email>p.patel@example.edu</email></corresp></author-notes>
      <pub-date><year>2026</year></pub-date>
      <abstract><p>Randomized evaluation of brief cognitive interventions.</p></abstract>
      <kwd-group><kwd>mental health</kwd></kwd-group>
    </article-meta>
  </front>
</article>
"""


def test_parse_oai_dc_xml_skips_deleted_and_preserves_order():
    recs = parse_oai_dc_xml(SAMPLE_OAI_DC, max_records=10)
    assert len(recs) == 1
    r = recs[0]
    assert r["source_strategy"] == "OAI_PMH_DC"
    assert r["title"] == "Pediatric Epilepsy Outcomes in Early Childhood"
    assert [a["name"] for a in r["authors"]] == ["Anna Kowalska", "Jan Nowak"]
    assert [a["author_order"] for a in r["authors"]] == [1, 2]
    assert r["doi"] == "10.5603/cnne.110351"
    assert r["publication_year"] == 2026
    assert r["keywords"] == ["epilepsy", "pediatrics"]
    assert r["article_url"] == "https://journals.viamedica.pl/child_neurology/article/view/110351"


def test_plos_api_with_jats_mock():
    def fake_get(self, url, params=None, **kw):
        if "api.plos.org" in str(url):
            return httpx.Response(200, json={
                "response": {
                    "numFound": 120,
                    "docs": [{"id": "10.1371/journal.pone.0300001", "title_display": "Fallback", "author_display": ["P Patel"]}],
                }
            })
        return httpx.Response(200, text=SAMPLE_JATS_MINI)

    with patch.object(httpx.Client, "get", fake_get):
        out = fetch_plos_articles(query="title:mental", max_results=1, fetch_jats=True)
    assert out["status"] == 200
    assert out["hit_count"] == 120
    rec = out["records"][0]
    assert rec["source_strategy"] == "PLOS_API_JATS_XML"
    assert rec["title"] == "Open Access Mental Health Trial Outcomes"
    assert rec["authors"][0]["email"] == "p.patel@example.edu"
    assert rec["pdf_url"].endswith("type=printable")


def test_europe_pmc_oa_jats_and_timeout_fallback():
    def fake_ok(self, url, params=None, **kw):
        if "search" in str(url):
            return httpx.Response(200, json={
                "hitCount": 500,
                "resultList": {"result": [{"pmcid": "PMC12345", "doi": "10.7759/cureus.99", "isOpenAccess": "Y"}]},
            })
        return httpx.Response(200, text=SAMPLE_JATS_MINI)

    with patch.object(httpx.Client, "get", fake_ok):
        out = fetch_europe_pmc_articles('JOURNAL:"Cureus"', max_results=1, fetch_jats=True)
    assert out["records"][0]["source_strategy"] == "EUROPE_PMC_JATS_XML"
    assert out["records"][0]["affiliations"] == ["City Medical Institute"]

    # Timeout on fullTextXML must gracefully fall back to Europe PMC core metadata.
    def fake_timeout(self, url, params=None, **kw):
        if "fullTextXML" in str(url):
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, json={
            "hitCount": 1,
            "resultList": {"result": [{
                "pmcid": "PMC12345",
                "doi": "10.1186/s12916-026-1",
                "title": "BMC Open Access Study",
                "authorString": "Alice Smith, Bob Jones.",
                "pubYear": "2026",
                "isOpenAccess": "Y",
            }]},
        })

    with patch.object(httpx.Client, "get", fake_timeout):
        fb = fetch_europe_pmc_articles('JOURNAL:"BMC medicine"', max_results=1, fetch_jats=True)
    assert fb["records"][0]["source_strategy"] == "EUROPE_PMC_METADATA"
    assert fb["records"][0]["title"] == "BMC Open Access Study"
    assert [a["name"] for a in fb["records"][0]["authors"]] == ["Alice Smith", "Bob Jones"]


def test_crossref_metadata_only_mock():
    def fake_cr(self, url, params=None, **kw):
        return httpx.Response(200, json={
            "message": {
                "total-results": 1302,
                "items": [{
                    "DOI": "10.1027/1016-9040/a000359",
                    "title": ["European Psychology Review"],
                    "author": [{"given": "Maria", "family": "Weber"}],
                    "issued": {"date-parts": [[2025]]},
                    "URL": "https://doi.org/10.1027/1016-9040/a000359",
                }],
            }
        })

    with patch.object(httpx.Client, "get", fake_cr):
        res = fetch_crossref_journal_works(issn="1016-9040", max_results=1)
    assert res["status"] == 200
    assert res["total_results"] == 1302
    rec = res["records"][0]
    assert rec["source_strategy"] == "CROSSREF_METADATA"
    assert rec["doi"] == "10.1027/1016-9040/a000359"
    assert rec["authors"][0]["name"] == "Maria Weber"
    assert rec["publication_year"] == 2025


def main():
    tests = [
        test_parse_oai_dc_xml_skips_deleted_and_preserves_order,
        test_plos_api_with_jats_mock,
        test_europe_pmc_oa_jats_and_timeout_fallback,
        test_crossref_metadata_only_mock,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} STAGE 9 PUBLIC SOURCE TESTS PASSED")


if __name__ == "__main__":
    main()
