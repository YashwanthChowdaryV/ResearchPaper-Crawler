"""Reusable site profiles and configuration registry for Pattern 6 (JS-Rendered Crawler).

Avoids hardcoding site-specific logic in the core crawler engine. Also records
classified metadata for the 25 initial medical publisher candidates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True)
class JsSiteProfile:
    profile_id: str
    display_name: str
    domain_patterns: tuple[str, ...]
    architecture: str  # ANGULAR_SPA | NUXT_SSR | NUXT3 | NEXT_JS | VUE_SPA | EMBER_SPA | REACT_SSR | GENERIC_JS
    classification: str  # JS_REQUIRED | JS_ENHANCED | PUBLIC_API_AVAILABLE | STATIC_HTML | BLOCKED_OR_RESTRICTED
    wait_selector: str | None = None
    article_link_patterns: tuple[str, ...] = ()
    listing_link_patterns: tuple[str, ...] = ()
    pdf_link_patterns: tuple[str, ...] = ()
    next_page_selector: str | None = None
    load_more_selector: str | None = None
    max_scrolls: int = 3
    search_url_template: str | None = None
    public_search_api_template: str | None = None
    public_fallback_source: str | None = None  # "epmc_crossref"
    issn_map: dict[str, str] = field(default_factory=dict)  # path token -> official ISSN
    prefer_json_api: bool = False
    existing_engine_hint: str | None = None
    notes: str = ""
    extra_selectors: dict[str, str] = field(default_factory=dict)

    def matches_url(self, url: str) -> bool:
        host = urlparse(url or "").netloc.lower()
        return any(re.search(pat, host, re.I) for pat in self.domain_patterns)


JS_PROFILES: dict[str, JsSiteProfile] = {
    "scholastica_angular": JsSiteProfile(
        profile_id="scholastica_angular",
        display_name="Scholastica Angular SPA Journals",
        domain_patterns=(r"(?:^|\.)scholasticahq\.com$", r"(?:^|\.)najp\.us$"),
        architecture="ANGULAR_SPA",
        classification="JS_REQUIRED",
        wait_selector="a[href*='/article/'], a[href*='/issue/']",
        article_link_patterns=(r"/article/\d+-[^/?#]+/?$",),
        listing_link_patterns=(r"/issue/\d+-[^/?#]+/?$", r"/issues/?$", r"/articles/?$"),
        pdf_link_patterns=(r"/article/\d+[^?#]*\.pdf", r"attachment/\d+"),
        next_page_selector="a[rel='next'], button:has-text('Next')",
        max_scrolls=2,
        search_url_template=None,
        public_search_api_template="/api/v1/articles?embed=authors,section&per_page={limit}&search={keyword}",
        existing_engine_hint="publisher:scholastica / custom_archive:spa_scholastica_reuse",
        notes="Angular SPA; initial HTTP shell lacks issue/article links until JS executes. Public JSON API /api/v1/articles?search= searches across Scholastica-hosted journals (platform-wide).",
    ),
    "sciltp_nuxt3": JsSiteProfile(
        profile_id="sciltp_nuxt3",
        display_name="SciLTP Nuxt 3 Journals",
        domain_patterns=(r"(?:^|\.)sciltp\.com$",),
        architecture="NUXT3",
        classification="JS_REQUIRED",
        wait_selector="a[href*='/articles/'], a[href*='/volumes-and-issues/']",
        article_link_patterns=(r"/journals/[^/]+/articles/\d+/?$",),
        listing_link_patterns=(r"/journals/[^/]+/volumes-and-issues/\d+_\d+_\d+$", r"/journals/[^/]+/volumes-and-issues/?$"),
        pdf_link_patterns=(r"media\.sciltp\.com/articles/\d+/\d+\.pdf$",),
        max_scrolls=2,
        existing_engine_hint="publisher:nuxt_publisher",
        notes="Nuxt 3 client-hydrated issue listings and PDF links.",
    ),
    "openalex_vue": JsSiteProfile(
        profile_id="openalex_vue",
        display_name="OpenAlex Works Web UI (Vue SPA)",
        domain_patterns=(r"(?:^|\.)openalex\.org$",),
        architecture="VUE_SPA",
        classification="PUBLIC_API_AVAILABLE",
        wait_selector="a[href*='/W'], main",
        article_link_patterns=(r"/works/W\d+/?$", r"^https?://openalex\.org/W\d+/?$"),
        search_url_template="https://openalex.org/works?filter=default.search:{keyword}",
        prefer_json_api=True,
        existing_engine_hint="api_index:openalex",
        notes="Vue/Vuetify SPA consuming public unauthenticated api.openalex.org JSON.",
    ),
    "osf_ember": JsSiteProfile(
        profile_id="osf_ember",
        display_name="OSF Preprints (Ember SPA)",
        domain_patterns=(r"(?:^|\.)osf\.io$",),
        architecture="EMBER_SPA",
        classification="PUBLIC_API_AVAILABLE",
        wait_selector="a[href*='/preprints/'], main",
        article_link_patterns=(r"/preprints/[^/]+/[a-z0-9]{5,}/?$", r"osf\.io/[a-z0-9]{5}_v\d+"),
        search_url_template="https://osf.io/preprints/discover?q={keyword}",
        prefer_json_api=True,
        existing_engine_hint="medical_repository:osf_preprints",
        notes="Ember SPA; initial HTML shell is empty while JSON APIs serve preprint metadata.",
    ),
    "europepmc_spa": JsSiteProfile(
        profile_id="europepmc_spa",
        display_name="Europe PMC Search UI",
        domain_patterns=(r"(?:^|\.)europepmc\.org$",),
        architecture="ANGULAR_SPA",
        classification="PUBLIC_API_AVAILABLE",
        wait_selector="a[href*='/article/']",
        article_link_patterns=(r"/article/(?:PMC|MED|PPR)/[A-Za-z0-9]+",),
        search_url_template="https://europepmc.org/search?query={keyword}",
        prefer_json_api=True,
        existing_engine_hint="api_index:europepmc",
        notes="Dynamic search UI backed by public unauthenticated Europe PMC REST API.",
    ),
    "frontiers_nuxt": JsSiteProfile(
        profile_id="frontiers_nuxt",
        display_name="Frontiers Journals (Nuxt SSR)",
        domain_patterns=(r"(?:^|\.)frontiersin\.org$",),
        architecture="NUXT_SSR",
        classification="JS_ENHANCED",
        wait_selector="a[href*='/articles/10.3389/']",
        article_link_patterns=(r"/journals/[^/]+/articles/10\.3389/[^/]+/(?:full|abstract)",),
        listing_link_patterns=(r"/journals/[^/]+/articles/?$", r"/journals/[^/]+/volumes"),
        pdf_link_patterns=(r"/articles/10\.3389/[^/]+/pdf/?$",),
        load_more_selector="button:has-text('Load more'), button:has-text('Show more')",
        max_scrolls=3,
        existing_engine_hint="publisher:frontiers",
        notes="Nuxt SSR with client-side article hydration and Load More pagination.",
    ),
    "reseapro_nextjs": JsSiteProfile(
        profile_id="reseapro_nextjs",
        display_name="ReseaPro Journals (Next.js)",
        domain_patterns=(r"(?:^|\.)reseaprojournals\.com$",),
        architecture="NEXT_JS",
        classification="JS_ENHANCED",
        wait_selector="a[href*='/archive/']",
        article_link_patterns=(r"/journals/[^/]+/archive/[a-z0-9][a-z0-9-]{12,}/?$",),
        existing_engine_hint="custom_archive:nextjs_direct_article",
        notes="Next.js SSR archive with hydrated client routes.",
    ),
    "nature_medicine": JsSiteProfile(
        profile_id="nature_medicine",
        display_name="Nature Medicine",
        domain_patterns=(r"(?:^|\.)nature\.com$",),
        architecture="STATIC_SSR",
        classification="STATIC_HTML",
        article_link_patterns=(r"/articles/s\d+-\d+-\d+-\w+",),
        pdf_link_patterns=(r"/articles/s\d+-\d+-\d+-\w+\.pdf$",),
        notes="Server-rendered HTML exposes 24+ article links immediately without JS.",
    ),
    "jci_journal": JsSiteProfile(
        profile_id="jci_journal",
        display_name="Journal of Clinical Investigation",
        domain_patterns=(r"(?:^|\.)jci\.org$",),
        architecture="CUSTOM_JS_ENHANCED",
        classification="JS_ENHANCED",
        wait_selector="a[href*='/articles/view/']",
        article_link_patterns=(r"/articles/view/\d+/?$",),
        pdf_link_patterns=(r"/articles/view/\d+/files/pdf", r"/articles/view/\d+/pdf"),
        notes="Initial HTML returns 109 article links; JS enhances interactive widgets/search.",
    ),
    # ------------------------------------------------------------------
    # International medical publishing families (Cloudflare/CloudFront/WK)
    # Strictly zero bypass: official Crossref + Europe PMC OA fallback
    # ------------------------------------------------------------------
    "lww_wolters_kluwer": JsSiteProfile(
        profile_id="lww_wolters_kluwer",
        display_name="Lippincott / Wolters Kluwer Journals",
        domain_patterns=(r"(?:^|\.)journals\.lww\.com$",),
        architecture="WK_LWW_CLOUDFLARE",
        classification="BLOCKED_OR_RESTRICTED",
        article_link_patterns=(r"/fulltext/\d{4}/\d+/", r"/abstract/\d{4}/\d+/"),
        public_fallback_source="epmc_crossref",
        issn_map={
            "anesthesiology": "0003-3022",
            "greenjournal": "0029-7844",
            "annalsofsurgery": "0003-4932",
            "spinejournal": "0362-2436",
            "plasreconsurg": "0032-1052",
            "clinorthop": "0009-921X",
            "jbjsjournal": "0021-9355",
        },
        existing_engine_hint="api_index:crossref / api_index:europepmc",
        notes="Cloudflare 403 on direct frontend; falls back to official Europe PMC OA JATS XML / Crossref Works API by ISSN.",
    ),
    "aha_journals": JsSiteProfile(
        profile_id="aha_journals",
        display_name="American Heart Association Journals (Atypon)",
        domain_patterns=(r"(?:^|\.)ahajournals\.org$",),
        architecture="ATYPON_LITERATUM_CLOUDFLARE",
        classification="BLOCKED_OR_RESTRICTED",
        article_link_patterns=(r"/doi/(?:full|abs)/10\.1161/",),
        public_fallback_source="epmc_crossref",
        issn_map={
            "/circ": "0009-7322",
            "/str": "0039-2499",
            "/res": "0009-7330",
            "/hyp": "0194-911X",
        },
        existing_engine_hint="api_index:crossref / api_index:europepmc",
        notes="Cloudflare 403 on Atypon Literatum frontend; falls back to official Europe PMC OA / Crossref Works API by ISSN.",
    ),
    "asco_pubs": JsSiteProfile(
        profile_id="asco_pubs",
        display_name="ASCO Publications (Atypon)",
        domain_patterns=(r"(?:^|\.)ascopubs\.org$",),
        architecture="ATYPON_LITERATUM_CLOUDFLARE",
        classification="BLOCKED_OR_RESTRICTED",
        article_link_patterns=(r"/doi/(?:full|abs)/10\.1200/",),
        public_fallback_source="epmc_crossref",
        issn_map={
            "/jco": "0732-183X",
            "/op": "2688-1527",
            "/go": "2687-8941",
        },
        existing_engine_hint="api_index:crossref / api_index:europepmc",
        notes="Cloudflare 403 on Atypon frontend; falls back to official Europe PMC OA / Crossref Works API by ISSN.",
    ),
    "jns_publishing": JsSiteProfile(
        profile_id="jns_publishing",
        display_name="Journal of Neurosurgery Publishing",
        domain_patterns=(r"(?:^|\.)thejns\.org$",),
        architecture="CUSTOM_CLOUDFRONT",
        classification="BLOCKED_OR_RESTRICTED",
        article_link_patterns=(r"/view/journals/[^/]+/[^/]+/[^/]+/article-",),
        public_fallback_source="epmc_crossref",
        issn_map={
            "thejns.org": "0022-3085",
        },
        existing_engine_hint="publisher:generic / api_index:crossref",
        notes="CloudFront 403 on direct frontend; falls back to official Europe PMC OA / Crossref Works API by ISSN.",
    ),
    "jbjs_wk": JsSiteProfile(
        profile_id="jbjs_wk",
        display_name="Journal of Bone & Joint Surgery (Wolters Kluwer)",
        domain_patterns=(r"(?:^|\.)jbjs\.org$",),
        architecture="WK_MARKETING_SHELL",
        classification="BLOCKED_OR_RESTRICTED",
        public_fallback_source="epmc_crossref",
        issn_map={
            "jbjs.org": "0021-9355",
        },
        existing_engine_hint="api_index:crossref / api_index:europepmc",
        notes="Empty-body WK/SSO marketing shell (full articles hosted on Cloudflare-gated journals.lww.com); uses official public APIs.",
    ),
    "sage_journals": JsSiteProfile(
        profile_id="sage_journals",
        display_name="SAGE Journals (Atypon)",
        domain_patterns=(r"(?:^|\.)journals\.sagepub\.com$",),
        architecture="ATYPON_LITERATUM_CLOUDFLARE",
        classification="BLOCKED_OR_RESTRICTED",
        article_link_patterns=(r"/doi/(?:full|abs)/10\.1177/",),
        public_fallback_source="epmc_crossref",
        issn_map={
            "/smo": "2050-3121",
            "/imr": "0300-0605",
            "/tan": "1756-2856",
            "/tam": "1758-8340",
        },
        existing_engine_hint="api_index:europepmc / api_index:crossref",
        notes="Cloudflare 403 on Atypon frontend; OA SAGE journals have rich Europe PMC JATS XML (incl. author emails).",
    ),
    "wiley_onlinelibrary": JsSiteProfile(
        profile_id="wiley_onlinelibrary",
        display_name="Wiley Online Library (Atypon)",
        domain_patterns=(r"(?:^|\.)onlinelibrary\.wiley\.com$",),
        architecture="ATYPON_LITERATUM_CLOUDFLARE",
        classification="BLOCKED_OR_RESTRICTED",
        article_link_patterns=(r"/doi/(?:full|abs|epdf)/10\.1002/",),
        public_fallback_source="epmc_crossref",
        issn_map={
            "15525279": "1552-5260",
            "14681331": "1351-5101",
            "21901511": "2190-5991",
            "13652222": "0954-7894",
            "13652710": "0269-4727",
            "10969071": "0146-6615",
        },
        existing_engine_hint="api_index:europepmc / api_index:crossref",
        notes="Cloudflare 403 on Atypon frontend; falls back to official Europe PMC OA JATS XML / Crossref Works API by ISSN.",
    ),
    "generic_js": JsSiteProfile(
        profile_id="generic_js",
        display_name="Generic JS-Rendered Academic Site",
        domain_patterns=(),
        architecture="GENERIC_JS",
        classification="JS_ENHANCED",
        wait_selector="main, article, body",
        article_link_patterns=(
            r"/article[s]?/[^/?#]+",
            r"/content/\d+",
            r"/doi/(?:full|abs)/10\.\d{4,9}/",
            r"/fullarticle/\d+",
        ),
        listing_link_patterns=(
            r"/issues?/?$",
            r"/archives?/?$",
            r"/volumes?/?",
        ),
        pdf_link_patterns=(r"\.pdf(?:\?|$)", r"/download/pdf", r"/pdf/?$"),
        next_page_selector="a[rel='next'], button[aria-label*='next' i], a:has-text('Next')",
        load_more_selector="button:has-text('Load more'), button:has-text('Show more')",
        max_scrolls=3,
    ),
}


def resolve_js_profile(url: str) -> JsSiteProfile:
    """Return the most specific matching ``JsSiteProfile`` or ``generic_js``."""
    for pid, prof in JS_PROFILES.items():
        if pid == "generic_js":
            continue
        if prof.matches_url(url):
            return prof
    return JS_PROFILES["generic_js"]


def resolve_profile_issn(url: str, profile: JsSiteProfile | None = None) -> str | None:
    """Resolve official journal ISSN from a profile's ``issn_map`` for public API fallback."""
    prof = profile or resolve_js_profile(url)
    if not prof.issn_map:
        return None
    low_url = (url or "").lower()
    for token, issn in prof.issn_map.items():
        if token.lower() in low_url:
            return issn
    return None


def profile_to_dict(profile: JsSiteProfile) -> dict[str, Any]:
    return {
        "profile_id": profile.profile_id,
        "display_name": profile.display_name,
        "architecture": profile.architecture,
        "classification": profile.classification,
        "prefer_json_api": profile.prefer_json_api,
        "public_fallback_source": profile.public_fallback_source,
        "existing_engine_hint": profile.existing_engine_hint,
    }
