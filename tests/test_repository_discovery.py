"""Unit tests for repository discovery queries, filters, pagination, and URL canonicalization."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_discovery import (
    RepositoryQuery,
    build_europe_pmc_query,
    build_ncbi_pmc_query,
    canonicalize_repository_url,
    matches_keyword_and_filters,
    paginate_limit,
)
from app.repository_profiles import TARGET_REPOSITORY_URLS, resolve_repository_spec


def test_canonical_pmc_alias_and_all_15_urls():
    assert len(TARGET_REPOSITORY_URLS) == 15
    for url in TARGET_REPOSITORY_URLS:
        spec = resolve_repository_spec(url)
        assert spec is not None, f"Unresolved URL: {url}"
    assert resolve_repository_spec("https://pmc.ncbi.nlm.nih.gov/").repository_id == "pmc"
    assert resolve_repository_spec("https://www.ncbi.nlm.nih.gov/pmc/").repository_id == "pmc"
    assert resolve_repository_spec("https://www.ncbi.nlm.nih.gov/pmc/").adapter_key == "ncbi_pmc"
    assert resolve_repository_spec("https://www.medrxiv.org/").adapter_key == "csh_preprint"
    assert resolve_repository_spec("https://www.biorxiv.org/").adapter_key == "csh_preprint"
    assert resolve_repository_spec("https://f1000research.com/").adapter_key == "f1000_platform"
    assert resolve_repository_spec("https://wellcomeopenresearch.org/").adapter_key == "f1000_platform"


def test_query_builders_and_filters():
    q = RepositoryQuery(
        keyword="Alzheimer's disease",
        date_from="2024-01-01",
        date_to="2025-12-31",
        subject="neurology",
        max_articles=12,
    )
    pmc_q = build_ncbi_pmc_query(q)
    assert "open access[filter]" in pmc_q
    assert "2024/01/01" in pmc_q and "2025/12/31" in pmc_q
    ep_q = build_europe_pmc_query(q, extra_filter='JOURNAL:"F1000Res"')
    assert 'JOURNAL:"F1000Res"' in ep_q and "OPEN_ACCESS:y" in ep_q
    assert "FIRST_PDATE:[2024-01-01 TO 2025-12-31]" in ep_q

    assert matches_keyword_and_filters({"title": "Alzheimer's disease in neurology", "publication_date": "2025-02-10"}, q) is True
    assert matches_keyword_and_filters({"title": "Diabetes study", "publication_date": "2025-02-10"}, q) is False
    assert matches_keyword_and_filters({"title": "Alzheimer's disease in neurology", "publication_date": "2020-01-01"}, q) is False


def test_url_canonicalization_and_pagination():
    u = "HTTPS://EuropePMC.org/article/PMC/PMC12345/?utm_source=x&fbclid=y&a=1#top"
    assert canonicalize_repository_url(u) == "https://europepmc.org/article/PMC/PMC12345?a=1"
    assert paginate_limit(0, 10, 25) == 10
    assert paginate_limit(8, 10, 5) == 2
    assert paginate_limit(10, 10, 5) == 0


def main():
    tests = [test_canonical_pmc_alias_and_all_15_urls, test_query_builders_and_filters, test_url_canonicalization_and_pagination]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} REPOSITORY DISCOVERY TESTS PASSED")


if __name__ == "__main__":
    main()
