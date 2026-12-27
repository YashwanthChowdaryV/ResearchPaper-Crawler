"""Stage 9 controlled live validation for the remaining 10 publisher websites.

Uses ONLY permitted public APIs/OAI-PMH/JATS XML (no bypassing of Cloudflare,
CAPTCHA, /bc.php, or WAF gates). Writes reports/publisher_stage9_coverage_report.csv.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(r"C:\ojs_academic_crawler")
sys.path.insert(0, str(ROOT))

from app.publisher_public_sources import (
    fetch_crossref_journal_works,
    fetch_europe_pmc_articles,
    fetch_oai_pmh_records,
    fetch_plos_articles,
)

OUT = ROOT / "reports" / "publisher_stage9_coverage_report.csv"

COLUMNS = [
    "Website",
    "Platform",
    "HTTP status",
    "Discovered issues",
    "Discovered articles",
    "PDF availability",
    "Metadata completeness",
    "Extraction strategy",
    "Failure reason",
    "Support status",
]


def _completeness(rec: dict | None) -> str:
    if not rec:
        return "0/5"
    checks = [
        bool(rec.get("title")),
        bool(rec.get("authors")),
        bool(rec.get("doi")),
        bool(rec.get("affiliations")),
        bool(rec.get("emails")),
    ]
    labels = [name for ok, name in zip(checks, ("title", "authors", "doi", "aff", "email")) if ok]
    return f"{sum(checks)}/5 ({';'.join(labels)})"


def main():
    rows = []

    # 1. Via Medica (OJS 2.3.6.0 public OAI-PMH oai_dc feed)
    vm = fetch_oai_pmh_records("https://journals.viamedica.pl/child_neurology/oai", max_records=5)
    vm_rec = vm["records"][0] if vm.get("records") else None
    rows.append({
        "Website": "https://journals.viamedica.pl/child_neurology/issue/archive",
        "Platform": "OJS_2X",
        "HTTP status": f"direct=200/bc.php; oai={vm['status']}",
        "Discovered issues": "7 articles on archive",
        "Discovered articles": vm.get("count", 0),
        "PDF availability": "BLOCKED_BY_BC_PHP",
        "Metadata completeness": _completeness(vm_rec),
        "Extraction strategy": "OAI_PMH_DC + CROSSREF_PREFIX_10.5603",
        "Failure reason": "Article HTML/PDF gated by /bc.php browser verification",
        "Support status": "PARTIAL_EXTRACTION" if vm_rec else "BLOCKED",
    })

    # 2. PLOS (Official PLOS Search API + Open JATS XML)
    plos = fetch_plos_articles(query="title:research", max_results=2, fetch_jats=True)
    plos_rec = plos["records"][0] if plos.get("records") else None
    plos_full = bool(plos_rec and plos_rec.get("source_strategy") == "PLOS_API_JATS_XML")
    rows.append({
        "Website": "https://plos.org/",
        "Platform": "PLOS",
        "HTTP status": f"home=403; api={plos['status']}",
        "Discovered issues": "search_api",
        "Discovered articles": plos.get("hit_count", 0),
        "PDF availability": "AVAILABLE_VIA_JOURNALS_PLOS_ORG" if plos_rec and plos_rec.get("pdf_url") else "UNKNOWN",
        "Metadata completeness": _completeness(plos_rec),
        "Extraction strategy": plos_rec.get("source_strategy") if plos_rec else "PLOS_SEARCH_API",
        "Failure reason": "plos.org marketing homepage returns 403; official API+XML open",
        "Support status": "FULL_EXTRACTION" if plos_full else ("METADATA_ONLY" if plos_rec else "BLOCKED"),
    })

    # 3. Cureus (Europe PMC OA + Crossref ISSN 2168-8184)
    cureus = fetch_europe_pmc_articles('JOURNAL:"Cureus" AND OPEN_ACCESS:Y', max_results=2, fetch_jats=True)
    cur_rec = cureus["records"][0] if cureus.get("records") else None
    cur_full = bool(cur_rec and cur_rec.get("source_strategy") == "EUROPE_PMC_JATS_XML")
    rows.append({
        "Website": "https://www.cureus.com/",
        "Platform": "CUREUS",
        "HTTP status": f"direct=403_cf; epmc={cureus['status']}",
        "Discovered issues": "epmc_open_access",
        "Discovered articles": cureus.get("hit_count", 0),
        "PDF availability": "OA_PMC_PDF_LINK" if (cur_rec and cur_rec.get("pdf_url")) else "DIRECT_BLOCKED",
        "Metadata completeness": _completeness(cur_rec),
        "Extraction strategy": cur_rec.get("source_strategy") if cur_rec else "EUROPE_PMC_API",
        "Failure reason": "Direct site Cloudflare-gated; OA articles available via Europe PMC",
        "Support status": "FULL_EXTRACTION" if cur_full else ("METADATA_ONLY" if cur_rec else "BLOCKED"),
    })

    # 4. BMC / Springer Nature (Europe PMC OA + Crossref ISSN 1741-7015)
    bmc = fetch_europe_pmc_articles('JOURNAL:"BMC medicine" AND OPEN_ACCESS:Y', max_results=2, fetch_jats=True)
    bmc_rec = bmc["records"][0] if bmc.get("records") else None
    bmc_full = bool(bmc_rec and bmc_rec.get("source_strategy") == "EUROPE_PMC_JATS_XML")
    rows.append({
        "Website": "https://www.biomedcentral.com/",
        "Platform": "SPRINGER_NATURE_BMC",
        "HTTP status": f"direct=503; epmc={bmc['status']}",
        "Discovered issues": "epmc_open_access",
        "Discovered articles": bmc.get("hit_count", 0),
        "PDF availability": "OA_PMC_PDF_LINK" if (bmc_rec and bmc_rec.get("pdf_url")) else "DIRECT_503",
        "Metadata completeness": _completeness(bmc_rec),
        "Extraction strategy": bmc_rec.get("source_strategy") if bmc_rec else "EUROPE_PMC_API",
        "Failure reason": "Direct site returns Varnish 503; OA articles available via Europe PMC",
        "Support status": "FULL_EXTRACTION" if bmc_full else ("METADATA_ONLY" if bmc_rec else "UNAVAILABLE"),
    })

    # 5-10. Gated / subscription sites via official Crossref Works API (honest METADATA_ONLY)
    metadata_only_specs = [
        ("https://econtent.hogrefe.com/loi/epo", "ATYPON_LITERATUM", "direct=403_cf", "issn", "1016-9040", "Cloudflare challenge on direct site; metadata via Crossref ISSN 1016-9040"),
        ("https://thejns.org/caselessons/", "JNS", "direct=403_cf", "query_title", "Journal of Neurosurgery Case Lessons", "CloudFront HTTP 403 on direct site; metadata via Crossref"),
        ("https://www.ingentaconnect.com/content/napicu/jpic", "INGENTA", "direct=403_cf", "issn", "1742-6464", "Cloudflare challenge on direct site; metadata via Crossref ISSN 1742-6464"),
        ("https://scholarlypublishingcollective.org/amhca/jmhc/article-abstract/47/2/169/401427/Counselor-Competency-to-Work-With-Clients", "SILVERCHAIR", "direct=403_cf", "prefix", "10.17744", "Cloudflare challenge on direct site; metadata via Crossref prefix 10.17744"),
        ("https://www.neurology.org/", "AAN_NEUROLOGY", "direct=403_cf", "issn", "0028-3878", "Cloudflare challenge on direct site; metadata via Crossref ISSN 0028-3878"),
        ("https://medwinpublishers.com/journals/act/", "MEDWIN", "direct=403_cf", "prefix", "10.23880", "Cloudflare 403 on direct site; metadata via Crossref prefix 10.23880"),
    ]
    for url, plat, direct_status, mode, arg, reason in metadata_only_specs:
        cr = fetch_crossref_journal_works(
            issn=arg if mode == "issn" else None,
            prefix=arg if mode == "prefix" else None,
            query_title=arg if mode == "query_title" else None,
            max_results=2,
        )
        cr_rec = cr["records"][0] if cr.get("records") else None
        rows.append({
            "Website": url,
            "Platform": plat,
            "HTTP status": f"{direct_status}; crossref={cr['status']}",
            "Discovered issues": "crossref_api",
            "Discovered articles": cr.get("total_results", 0),
            "PDF availability": "DIRECT_BLOCKED",
            "Metadata completeness": _completeness(cr_rec),
            "Extraction strategy": "CROSSREF_METADATA",
            "Failure reason": reason,
            "Support status": "METADATA_ONLY" if cr_rec else "BLOCKED",
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)

    for r in rows:
        print(f"{r['Platform']:20s} | {r['Support status']:20s} | arts={str(r['Discovered articles']):>7s} | meta={r['Metadata completeness']}")
    print(f"\nSaved -> {OUT}")


if __name__ == "__main__":
    main()
