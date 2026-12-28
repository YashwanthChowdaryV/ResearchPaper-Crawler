"""Repository platform registry, canonical aliases, rate limits, and profile store.

Reuses ``app.adapter_profiles.AdapterProfileStore`` for Windows-safe atomic JSON
persistence with ``msvcrt.locking``. PMC and NCBI PMC deliberately map to the
same canonical ``repository_id = "pmc"``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.adapter_profiles import AdapterProfileStore

DEFAULT_REPOSITORY_PROFILE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "repository_profiles.json"
)

default_repository_profile_store = AdapterProfileStore(DEFAULT_REPOSITORY_PROFILE_PATH)


@dataclass(frozen=True)
class RepositoryPlatformSpec:
    repository_id: str
    display_name: str
    category: str
    adapter_key: str
    canonical_url: str
    domains: tuple[str, ...]
    primary_strategy: str
    fallback_strategy: str | None = None
    doi_prefix: str | None = None
    rate_limit_seconds: float = 0.5
    supports_jats_xml: bool = False
    supports_direct_pdf: bool = False
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


# Canonical specifications for all 15 target platforms (14 distinct entries since
# PMC and NCBI PMC share the exact same underlying repository "pmc").
REPOSITORY_SPECS: dict[str, RepositoryPlatformSpec] = {
    "pmc": RepositoryPlatformSpec(
        repository_id="pmc",
        display_name="PubMed Central (NCBI PMC)",
        category="biomedical_repository",
        adapter_key="ncbi_pmc",
        canonical_url="https://pmc.ncbi.nlm.nih.gov/",
        domains=("pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov"),
        primary_strategy="NCBI_EUTILS_JATS_XML",
        fallback_strategy="EUROPE_PMC_REST",
        rate_limit_seconds=0.4,
        supports_jats_xml=True,
        supports_direct_pdf=True,
        notes="PMC and NCBI PMC share one canonical repository_id ('pmc') and one adapter.",
    ),
    "europepmc": RepositoryPlatformSpec(
        repository_id="europepmc",
        display_name="Europe PMC",
        category="biomedical_repository",
        adapter_key="europe_pmc",
        canonical_url="https://europepmc.org/",
        domains=("europepmc.org", "www.ebi.ac.uk"),
        primary_strategy="EUROPE_PMC_REST_JATS_XML",
        fallback_strategy="NCBI_EUTILS",
        rate_limit_seconds=0.4,
        supports_jats_xml=True,
        supports_direct_pdf=True,
    ),
    "medrxiv": RepositoryPlatformSpec(
        repository_id="medrxiv",
        display_name="medRxiv",
        category="preprint_server",
        adapter_key="csh_preprint",
        canonical_url="https://www.medrxiv.org/",
        domains=("medrxiv.org", "www.medrxiv.org"),
        primary_strategy="EUROPE_PMC_PPR_AND_BIORXIV_API",
        fallback_strategy="BIORXIV_DATE_API",
        doi_prefix="10.1101",
        rate_limit_seconds=0.6,
        supports_jats_xml=True,
        supports_direct_pdf=True,
        extra={"server": "medrxiv"},
    ),
    "biorxiv": RepositoryPlatformSpec(
        repository_id="biorxiv",
        display_name="bioRxiv",
        category="preprint_server",
        adapter_key="csh_preprint",
        canonical_url="https://www.biorxiv.org/",
        domains=("biorxiv.org", "www.biorxiv.org"),
        primary_strategy="EUROPE_PMC_PPR_AND_BIORXIV_API",
        fallback_strategy="BIORXIV_DATE_API",
        doi_prefix="10.1101",
        rate_limit_seconds=0.6,
        supports_jats_xml=True,
        supports_direct_pdf=True,
        extra={"server": "biorxiv"},
    ),
    "preprints_org": RepositoryPlatformSpec(
        repository_id="preprints_org",
        display_name="Preprints.org",
        category="preprint_server",
        adapter_key="preprints_org",
        canonical_url="https://www.preprints.org/",
        domains=("preprints.org", "www.preprints.org"),
        primary_strategy="CROSSREF_PREFIX_API",
        fallback_strategy="EUROPE_PMC_PPR",
        doi_prefix="10.20944",
        rate_limit_seconds=0.6,
        supports_direct_pdf=True,
    ),
    "researchsquare": RepositoryPlatformSpec(
        repository_id="researchsquare",
        display_name="Research Square",
        category="preprint_platform",
        adapter_key="research_square",
        canonical_url="https://www.researchsquare.com/",
        domains=("researchsquare.com", "www.researchsquare.com"),
        primary_strategy="EUROPE_PMC_PPR",
        fallback_strategy="CROSSREF_PREFIX_API",
        doi_prefix="10.21203",
        rate_limit_seconds=0.5,
        supports_direct_pdf=True,
        extra={"epmc_publisher": "Research Square"},
    ),
    "osf_preprints": RepositoryPlatformSpec(
        repository_id="osf_preprints",
        display_name="OSF Preprints",
        category="preprint_platform",
        adapter_key="osf_preprints",
        canonical_url="https://osf.io/preprints/",
        domains=("osf.io", "api.osf.io"),
        primary_strategy="OSF_V2_API",
        fallback_strategy="CROSSREF_PREFIX_API",
        doi_prefix="10.31234",
        rate_limit_seconds=0.7,
        supports_direct_pdf=True,
        notes="OSF v2 API returned HTTP 500 intermittently during probe; falls back cleanly to Crossref.",
    ),
    "jmir_preprints": RepositoryPlatformSpec(
        repository_id="jmir_preprints",
        display_name="JMIR Preprints",
        category="publishing_platform",
        adapter_key="jmir_preprints",
        canonical_url="https://www.jmir.org/preprints/",
        domains=("jmir.org", "www.jmir.org", "preprints.jmir.org"),
        primary_strategy="CROSSREF_PREFIX_POSTED_CONTENT",
        fallback_strategy="EUROPE_PMC_REST",
        doi_prefix="10.2196",
        rate_limit_seconds=0.6,
        notes="preprints.jmir.org returns HTTP 202 challenge; Crossref posted-content API provides verified metadata.",
    ),
    "scielo": RepositoryPlatformSpec(
        repository_id="scielo",
        display_name="SciELO",
        category="indexing_platform",
        adapter_key="scielo",
        canonical_url="https://www.scielo.org/en/",
        domains=("scielo.org", "www.scielo.org", "search.scielo.org", "articlemeta.scielo.org"),
        primary_strategy="SCIELO_ARTICLEMETA_API",
        fallback_strategy="EUROPE_PMC_REST",
        rate_limit_seconds=0.6,
        notes="search.scielo.org returns HTTP 403; official ArticleMeta API returns HTTP 200.",
    ),
    "f1000research": RepositoryPlatformSpec(
        repository_id="f1000research",
        display_name="F1000Research",
        category="publishing_platform",
        adapter_key="f1000_platform",
        canonical_url="https://f1000research.com/",
        domains=("f1000research.com", "www.f1000research.com"),
        primary_strategy="EUROPE_PMC_REST_JATS_XML",
        fallback_strategy="CROSSREF_PREFIX_API",
        doi_prefix="10.12688",
        rate_limit_seconds=0.4,
        supports_jats_xml=True,
        supports_direct_pdf=True,
        extra={"epmc_journal": "F1000Res"},
    ),
    "wellcome_open_research": RepositoryPlatformSpec(
        repository_id="wellcome_open_research",
        display_name="Wellcome Open Research",
        category="publishing_platform",
        adapter_key="f1000_platform",
        canonical_url="https://wellcomeopenresearch.org/",
        domains=("wellcomeopenresearch.org", "www.wellcomeopenresearch.org"),
        primary_strategy="EUROPE_PMC_REST_JATS_XML",
        fallback_strategy="CROSSREF_PREFIX_API",
        doi_prefix="10.12688",
        rate_limit_seconds=0.4,
        supports_jats_xml=True,
        supports_direct_pdf=True,
        extra={"epmc_journal": "Wellcome Open Res"},
    ),
    "ssrn_health": RepositoryPlatformSpec(
        repository_id="ssrn_health",
        display_name="SSRN — Health Sciences",
        category="research_repository",
        adapter_key="ssrn",
        canonical_url="https://www.ssrn.com/index.cfm/en/health/",
        domains=("ssrn.com", "www.ssrn.com", "papers.ssrn.com"),
        primary_strategy="CROSSREF_PREFIX_API",
        fallback_strategy=None,
        doi_prefix="10.2139",
        rate_limit_seconds=0.7,
        notes="ssrn.com returns HTTP 403; Crossref prefix 10.2139 provides metadata-only fallback (no restricted PDF download).",
    ),
    "zenodo": RepositoryPlatformSpec(
        repository_id="zenodo",
        display_name="Zenodo",
        category="multidisciplinary_repository",
        adapter_key="zenodo",
        canonical_url="https://zenodo.org/",
        domains=("zenodo.org", "www.zenodo.org"),
        primary_strategy="ZENODO_REST_API",
        fallback_strategy=None,
        doi_prefix="10.5281",
        rate_limit_seconds=0.5,
        supports_direct_pdf=True,
    ),
    "figshare": RepositoryPlatformSpec(
        repository_id="figshare",
        display_name="Figshare",
        category="multidisciplinary_repository",
        adapter_key="figshare",
        canonical_url="https://figshare.com/",
        domains=("figshare.com", "www.figshare.com", "api.figshare.com"),
        primary_strategy="FIGSHARE_REST_API",
        fallback_strategy=None,
        doi_prefix="10.6084",
        rate_limit_seconds=0.5,
        supports_direct_pdf=True,
    ),
}

# Target list preserving all 15 requested URLs (PMC + NCBI PMC map to canonical "pmc").
TARGET_REPOSITORY_URLS: list[str] = [
    "https://pmc.ncbi.nlm.nih.gov/",
    "https://europepmc.org/",
    "https://www.ncbi.nlm.nih.gov/pmc/",
    "https://www.medrxiv.org/",
    "https://www.biorxiv.org/",
    "https://www.preprints.org/",
    "https://www.researchsquare.com/",
    "https://osf.io/preprints/",
    "https://www.jmir.org/preprints/",
    "https://www.scielo.org/en/",
    "https://f1000research.com/",
    "https://wellcomeopenresearch.org/",
    "https://www.ssrn.com/index.cfm/en/health/",
    "https://zenodo.org/",
    "https://figshare.com/",
]


def resolve_repository_spec(url_or_id: str) -> RepositoryPlatformSpec | None:
    """Resolve a repository URL or canonical ID to its ``RepositoryPlatformSpec``."""
    raw = (url_or_id or "").strip()
    if not raw:
        return None
    key = raw.lower()
    if key in REPOSITORY_SPECS:
        return REPOSITORY_SPECS[key]
    if key in {"ncbi_pmc", "ncbi", "pubmed_central"}:
        return REPOSITORY_SPECS["pmc"]
    if key in {"ssrn"}:
        return REPOSITORY_SPECS["ssrn_health"]
    if key in {"osf"}:
        return REPOSITORY_SPECS["osf_preprints"]
    if key in {"jmir"}:
        return REPOSITORY_SPECS["jmir_preprints"]
    if key in {"wellcome"}:
        return REPOSITORY_SPECS["wellcome_open_research"]
    if key in {"f1000"}:
        return REPOSITORY_SPECS["f1000research"]
    if key in {"preprints"}:
        return REPOSITORY_SPECS["preprints_org"]

    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = parsed.netloc.lower()
    path = parsed.path.lower()

    if host == "pmc.ncbi.nlm.nih.gov" or (host == "www.ncbi.nlm.nih.gov" and path.startswith("/pmc")):
        return REPOSITORY_SPECS["pmc"]

    for spec in REPOSITORY_SPECS.values():
        if any(host == d or host.endswith(f".{d}") for d in spec.domains):
            return spec
    return None
