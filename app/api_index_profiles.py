"""Profiles for verified unauthenticated API-First Medical Literature Index targets.

Only sites verified live to support public, unauthenticated keyword-search APIs
are enabled (19 sites across 12 reusable adapters, including 8 DSpace 7+ repos
handled by one shared ``dspace7`` adapter). Excluded/auth-required/enrichment-only
targets are recorded clearly for honest reporting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse


@dataclass(frozen=True)
class ApiIndexSpec:
    source_id: str
    display_name: str
    website_url: str
    domains: tuple[str, ...]
    api_base_url: str
    adapter_key: str
    response_format: str  # json | xml | atom
    pagination_type: str  # offset | page | cursor | token | none
    rate_limit_seconds: float = 0.5
    requires_auth: bool = False
    support_class: str = "FULL"  # FULL | METADATA | PARTIAL | EXCLUDED
    notes: str = ""
    extra: dict[str, str] = field(default_factory=dict)


API_INDEX_SPECS: tuple[ApiIndexSpec, ...] = (
    # --- Group A: Bibliographic & Medical Literature APIs ---
    ApiIndexSpec(
        source_id="pubmed",
        display_name="PubMed",
        website_url="https://pubmed.ncbi.nlm.nih.gov/",
        domains=("pubmed.ncbi.nlm.nih.gov",),
        api_base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils/",
        adapter_key="pubmed_eutils",
        response_format="xml",
        pagination_type="offset",
        rate_limit_seconds=0.4,  # 3 req/s without key
        support_class="FULL",
        notes="ESearch + EFetch PubmedArticleSet XML; extracts affiliations & embedded emails.",
    ),
    ApiIndexSpec(
        source_id="pmc",
        display_name="PubMed Central",
        website_url="https://pmc.ncbi.nlm.nih.gov/",
        domains=("pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov"),
        api_base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils/",
        adapter_key="pmc_eutils",
        response_format="xml",
        pagination_type="offset",
        rate_limit_seconds=0.4,
        support_class="FULL",
        notes="ESearch + EFetch JATS XML; overlaps Engine 4 ncbi_pmc cleanly.",
    ),
    ApiIndexSpec(
        source_id="europepmc",
        display_name="Europe PMC",
        website_url="https://europepmc.org/",
        domains=("europepmc.org", "www.ebi.ac.uk"),
        api_base_url="https://www.ebi.ac.uk/europepmc/webservices/rest/",
        adapter_key="europepmc",
        response_format="json",
        pagination_type="cursor",
        rate_limit_seconds=0.35,
        support_class="FULL",
        notes="REST resultType=core + fullTextXML + OA PDF links.",
    ),
    ApiIndexSpec(
        source_id="crossref",
        display_name="Crossref",
        website_url="https://www.crossref.org/",
        domains=("crossref.org", "api.crossref.org"),
        api_base_url="https://api.crossref.org/works",
        adapter_key="crossref",
        response_format="json",
        pagination_type="offset",
        rate_limit_seconds=0.4,
        support_class="METADATA",
        notes="Polite pool (mailto); enriches full-text via DOI/publisher links.",
    ),
    ApiIndexSpec(
        source_id="openaire",
        display_name="OpenAIRE Graph v2",
        website_url="https://explore.openaire.eu/",
        domains=("explore.openaire.eu", "openaire.eu", "api.openaire.eu"),
        api_base_url="https://api.openaire.eu/graph/v2/researchProducts",
        adapter_key="openaire_v2",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.4,
        support_class="PARTIAL",
        notes="Graph v2 public search (v1 returns 405).",
    ),
    ApiIndexSpec(
        source_id="openalex",
        display_name="OpenAlex",
        website_url="https://openalex.org/",
        domains=("openalex.org", "api.openalex.org"),
        api_base_url="https://api.openalex.org/works",
        adapter_key="openalex",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.4,
        support_class="FULL",
        notes="Works anonymously within $0.10/day (100 searches/day) rate limit.",
    ),
    ApiIndexSpec(
        source_id="arxiv",
        display_name="arXiv",
        website_url="https://arxiv.org/",
        domains=("arxiv.org", "export.arxiv.org"),
        api_base_url="https://export.arxiv.org/api/query",
        adapter_key="arxiv_atom",
        response_format="atom",
        pagination_type="offset",
        rate_limit_seconds=3.0,  # arXiv recommends 1 req / 3 s
        support_class="FULL",
        notes="Atom XML feed + direct OA PDF URLs.",
    ),
    ApiIndexSpec(
        source_id="zenodo",
        display_name="Zenodo",
        website_url="https://zenodo.org/",
        domains=("zenodo.org",),
        api_base_url="https://zenodo.org/api/records",
        adapter_key="zenodo",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=2.0,  # 30 req/min observed
        support_class="FULL",
        notes="REST records search + direct PDF files.",
    ),
    ApiIndexSpec(
        source_id="figshare",
        display_name="Figshare",
        website_url="https://figshare.com/",
        domains=("figshare.com", "api.figshare.com"),
        api_base_url="https://api.figshare.com/v2/articles/search",
        adapter_key="figshare",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
        notes="POST search + article detail for authors/files.",
    ),
    # --- Group B: Verified DSpace 7+ Institutional Repositories (one shared adapter!) ---
    ApiIndexSpec(
        source_id="unil_iris",
        display_name="University of Lausanne — IRIS",
        website_url="https://iris.unil.ch/",
        domains=("iris.unil.ch", "api.unil.ch"),
        api_base_url="https://api.unil.ch/iris/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    ApiIndexSpec(
        source_id="helsinki_helda",
        display_name="University of Helsinki — Helda",
        website_url="https://helda.helsinki.fi/",
        domains=("helda.helsinki.fi",),
        api_base_url="https://helda.helsinki.fi/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    ApiIndexSpec(
        source_id="gothenburg_gupea",
        display_name="University of Gothenburg — GUPEA",
        website_url="https://gupea.ub.gu.se/",
        domains=("gupea.ub.gu.se",),
        api_base_url="https://gupea.ub.gu.se/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    ApiIndexSpec(
        source_id="uct_openuct",
        display_name="University of Cape Town — OpenUCT",
        website_url="https://open.uct.ac.za/",
        domains=("open.uct.ac.za",),
        api_base_url="https://open.uct.ac.za/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    ApiIndexSpec(
        source_id="melbourne_minerva",
        display_name="University of Melbourne — Minerva Access",
        website_url="https://minerva-access.unimelb.edu.au/",
        domains=("minerva-access.unimelb.edu.au",),
        api_base_url="https://minerva-access.unimelb.edu.au/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    ApiIndexSpec(
        source_id="auckland_researchspace",
        display_name="University of Auckland — ResearchSpace",
        website_url="https://researchspace.auckland.ac.nz/",
        domains=("researchspace.auckland.ac.nz",),
        api_base_url="https://researchspace.auckland.ac.nz/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    ApiIndexSpec(
        source_id="toronto_tspace",
        display_name="University of Toronto — TSpace (Scholaris)",
        website_url="https://utoronto.scholaris.ca/",
        domains=("utoronto.scholaris.ca",),
        api_base_url="https://utoronto.scholaris.ca/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    ApiIndexSpec(
        source_id="rice_repository",
        display_name="Rice University Repository",
        website_url="https://repository.rice.edu/",
        domains=("repository.rice.edu",),
        api_base_url="https://repository.rice.edu/server/api/discover/search/objects",
        adapter_key="dspace7",
        response_format="json",
        pagination_type="page",
        rate_limit_seconds=0.5,
        support_class="FULL",
    ),
    # --- Group B: Other Verified Public APIs ---
    ApiIndexSpec(
        source_id="bergen_nva",
        display_name="University of Bergen — BORA (via Norway NVA)",
        website_url="https://bora.uib.no/",
        domains=("bora.uib.no", "nva.sikt.no", "api.nva.unit.no"),
        api_base_url="https://api.nva.unit.no/search/resources",
        adapter_key="nva_bora",
        response_format="json",
        pagination_type="offset",
        rate_limit_seconds=0.5,
        support_class="PARTIAL",
        notes="bora.uib.no/oai/request redirects to nva.sikt.no; public NVA search API active.",
    ),
    ApiIndexSpec(
        source_id="hal",
        display_name="HAL Open Science",
        website_url="https://hal.science/",
        domains=("hal.science", "api.archives-ouvertes.fr"),
        api_base_url="https://api.archives-ouvertes.fr/search/",
        adapter_key="hal",
        response_format="json",
        pagination_type="offset",
        rate_limit_seconds=0.4,
        support_class="FULL",
        notes="Returns title, authors, affiliations, abstract, DOI, and direct PDF (fileMain_s).",
    ),
)

# Targets explicitly EXCLUDED or enrichment-only after live verification.
EXCLUDED_API_TARGETS: dict[str, dict[str, str]] = {
    "datacite.org": {"status": "EXCLUDED", "reason": "HTTP 503 under heavy load / ReadTimeout during live validation."},
    "pubtator3": {"status": "EXCLUDED", "reason": "HTTP 400 database update maintenance; enrichment-oriented."},
    "litsense2": {"status": "PARTIAL", "reason": "Sentence/passage-level API only (no titles, authors, or DOIs)."},
    "biomedcentral.com": {"status": "EXCLUDED", "reason": "Springer Nature API requires API key and returned HTTP 502."},
    "lup.lub.lu.se": {"status": "EXCLUDED", "reason": "HTTP 404 on /search/ws/export; no verified public JSON search API."},
    "repositori.upf.edu": {"status": "EXCLUDED", "reason": "Connection ReadError on repeated live probes."},
    "spiral.imperial.ac.uk": {"status": "EXCLUDED", "reason": "HTTP 405 Human Verification gate."},
    "researchcommons.waikato.ac.nz": {"status": "EXCLUDED", "reason": "HTTP 403 system offline / blocked."},
    "circle.ubc.ca": {"status": "EXCLUDED", "reason": "Returns HTML SPA, not a public JSON REST search API."},
    "dspace.lib.cranfield.ac.uk": {"status": "EXCLUDED", "reason": "HTTP 403 Cloudflare challenge."},
    "dspace.osu.eu": {"status": "EXCLUDED", "reason": "DNS resolution failure (getaddrinfo failed)."},
}

SPEC_BY_ID: dict[str, ApiIndexSpec] = {s.source_id: s for s in API_INDEX_SPECS}


def resolve_api_index_spec(url_or_id: str) -> ApiIndexSpec | None:
    """Resolve a user-supplied website URL or source_id to a verified ``ApiIndexSpec``."""
    raw = (url_or_id or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if low in SPEC_BY_ID:
        return SPEC_BY_ID[low]
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = (parsed.path or "").lower()

    # Disambiguate ncbi.nlm.nih.gov special paths (exclude pubtator3 / litsense2!).
    if host.endswith("ncbi.nlm.nih.gov"):
        if "pubtator3" in path or "litsense2" in path:
            return None
        if "pubmed" in host:
            return SPEC_BY_ID["pubmed"]
        if host.startswith("pmc.") or "/pmc" in path:
            return SPEC_BY_ID["pmc"]

    for spec in API_INDEX_SPECS:
        for dom in spec.domains:
            d = dom.lower().removeprefix("www.")
            if host == d or host.endswith(f".{d}"):
                return spec
    return None


def get_exclusion_reason(url_or_id: str) -> dict[str, str] | None:
    raw = (url_or_id or "").lower()
    for key, info in EXCLUDED_API_TARGETS.items():
        if key in raw:
            return info
    return None
