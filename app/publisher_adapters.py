"""Confidence-based publisher platform identification & lightweight adapters.

Each adapter encapsulates ONLY platform-specific rules:
  - article discovery patterns
  - listing/archive discovery routes
  - PDF/XML URL patterns
  - optional fallback DOM selectors
  - access-restriction quirks (e.g. Via Medica /bc.php browser verification)

All HTML/JATS/PDF/email extraction stays in shared modules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.publisher_discovery import (
    DEFAULT_ARTICLE_PATTERNS,
    DEFAULT_LISTING_PATTERNS,
    discover_article_links,
    discover_listing_links,
    discover_pagination_links,
    discover_pdf_links,
    discover_xml_links,
)


class BasePublisherAdapter:
    name: str = "generic"
    platform_family: str = "GENERIC_PUBLISHER"
    article_patterns: tuple[re.Pattern, ...] = DEFAULT_ARTICLE_PATTERNS
    listing_patterns: tuple[re.Pattern, ...] = DEFAULT_LISTING_PATTERNS
    pdf_patterns: tuple[re.Pattern, ...] = ()
    dom_selectors: dict[str, str] = {}
    default_listing_paths: tuple[str, ...] = ()
    requires_js_rendering: bool = False
    wait_selector: str | None = None
    allow_pdf_subdomains: bool = False

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        urls = [start_url]
        parsed = urlparse(start_url)
        base_root = f"{parsed.scheme}://{parsed.netloc}"
        for rel in self.default_listing_paths:
            urls.append(urljoin(base_root + "/", rel.lstrip("/")))
        if soup is not None:
            urls.extend(discover_listing_links(soup, start_url, self.listing_patterns))
        return list(dict.fromkeys(urls))

    def is_article_url(self, url: str) -> bool:
        return any(pat.search(url or "") for pat in self.article_patterns)

    def discover_articles(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return discover_article_links(soup, page_url, self.article_patterns)

    def discover_listings(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return discover_listing_links(soup, page_url, self.listing_patterns)

    def discover_pagination(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return discover_pagination_links(soup, page_url)

    def discover_pdfs(self, soup: BeautifulSoup, article_url: str) -> list[str]:
        return discover_pdf_links(
            soup,
            article_url,
            self.pdf_patterns,
            allow_cross_subdomain=self.allow_pdf_subdomains,
        )

    def discover_xmls(self, soup: BeautifulSoup, article_url: str) -> list[str]:
        return discover_xml_links(soup, article_url)

    def detect_access_gate(self, final_url: str, html_text: str) -> str | None:
        return None


class FrontiersAdapter(BasePublisherAdapter):
    name = "frontiers"
    platform_family = "FRONTIERS"
    article_patterns = (re.compile(r"/journals/[^/]+/articles/10\.3389/[^/]+/(?:full|abstract)", re.I),)
    listing_patterns = (
        re.compile(r"/journals/[^/]+/articles/?$", re.I),
        re.compile(r"/journals/[^/]+/volumes(?:\?volume-id=\d+)?$", re.I),
    )
    pdf_patterns = (re.compile(r"/articles/10\.3389/[^/]+/pdf/?$", re.I),)

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        urls = super().seed_listing_urls(start_url, soup)
        m = re.match(r"^(https?://[^/]+/journals/[^/?#]+)", start_url, re.I)
        if m:
            urls.insert(0, m.group(1) + "/articles")
        return list(dict.fromkeys(urls))


class ArphaPensoftAdapter(BasePublisherAdapter):
    name = "arpha_pensoft"
    platform_family = "ARPHA_PENSOFT"
    article_patterns = (re.compile(r"/article/\d+/?$", re.I),)
    listing_patterns = (
        re.compile(r"/articles/?$", re.I),
        re.compile(r"/issues/?$", re.I),
    )
    pdf_patterns = (re.compile(r"/article/\d+/download/pdf/\d+", re.I),)
    default_listing_paths = ("articles", "issues")


class ViaMedicaOjsAdapter(BasePublisherAdapter):
    """Via Medica hosts OJS 2.3.6.0; article pages redirect to /bc.php verification."""

    name = "viamedica_ojs"
    platform_family = "OJS_2X"
    article_patterns = (re.compile(r"/article/view/\d+/?$", re.I),)
    listing_patterns = (
        re.compile(r"/issue/archive/?$", re.I),
        re.compile(r"/issue/view/\d+/?$", re.I),
    )
    pdf_patterns = (re.compile(r"/article/(?:download|viewFile)/\d+/\d+", re.I),)

    def detect_access_gate(self, final_url: str, html_text: str) -> str | None:
        if "/bc.php" in (final_url or "").lower() or "browser verification" in (html_text or "")[:4000].lower():
            return "BROWSER_VERIFICATION_GATE"
        return None


class SciPubAdapter(BasePublisherAdapter):
    name = "scipub"
    platform_family = "SCIPUB"
    article_patterns = (
        re.compile(r"/[^/]+/[a-z]+\.\d{4}\.\d+\.\d+/?$", re.I),
        re.compile(r"/abstract/10\.\d{4,9}/", re.I),
        re.compile(r"/[^/]+/article/\d+", re.I),
    )
    listing_patterns = (
        re.compile(r"/[^/]+/issue/\d+/?$", re.I),
        re.compile(r"/[^/]+/archive/?$", re.I),
    )
    pdf_patterns = (re.compile(r"/[^/]+/[a-z]+\.\d{4}\.\d+\.\d+\.pdf$", re.I),)

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        urls: list[str] = []
        if soup is not None:
            found = discover_listing_links(soup, start_url, self.listing_patterns)
            # Prioritize concrete /issue/{id} pages before /archive.
            urls.extend(sorted(found, key=lambda u: 0 if "/issue/" in u else 1))
        m = re.match(r"^(https?://[^/]+/[^/?#]+)/", start_url, re.I)
        if m:
            arch = m.group(1) + "/archive"
            if arch not in urls:
                urls.append(arch)
        return list(dict.fromkeys(urls))


class IjmrAdapter(BasePublisherAdapter):
    name = "ijmr"
    platform_family = "IJMR_CUSTOM"
    article_patterns = (
        re.compile(r"^https?://(?:www\.)?ijmr\.org\.in/[a-z0-9][a-z0-9-]{18,}/?$", re.I),
    )
    listing_patterns = (
        re.compile(r"/issue/\d{4}-\d+-\d+/?$", re.I),
        re.compile(r"/archives/?$", re.I),
        re.compile(r"/current-issue/?$", re.I),
    )
    pdf_patterns = (re.compile(r"/view-pdf/\?", re.I),)
    default_listing_paths = ("archives/", "current-issue/")

    _SKIP_SLUGS = (
        "/tag/", "/category/", "/for-", "/subscribe", "/media-amp", "/archives",
        "/current-issue", "/issue/", "/view-pdf", "/content/", "/about",
        "/contact", "/privacy", "/policy", "/editorial", "/author",
    )

    def discover_articles(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        container = soup.select_one("main, #content, .site-content, .entry-content") or soup
        out: list[str] = []
        seen: set[str] = set()
        for a in container.select("a[href]"):
            raw = (a.get("href") or "").strip()
            if not raw or raw.startswith(("#", "javascript:", "mailto:")):
                continue
            full = urljoin(page_url, raw)
            if "ijmr.org.in" not in full.lower():
                continue
            low = full.lower()
            if any(skip in low for skip in self._SKIP_SLUGS):
                continue
            if re.search(r"\.(?:png|jpe?g|gif|svg|pdf|xml)$", urlparse(full).path, re.I):
                continue
            if any(pat.search(full) for pat in self.article_patterns):
                canon = full.rstrip("/")
                if canon not in seen:
                    seen.add(canon)
                    out.append(canon)
        return out

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        urls: list[str] = []
        if soup is not None:
            found = discover_listing_links(soup, start_url, self.listing_patterns)
            urls.extend(sorted(found, key=lambda u: 0 if "/issue/" in u else 1))
        for rel in self.default_listing_paths:
            u = urljoin("https://ijmr.org.in/", rel)
            if u not in urls:
                urls.append(u)
        return list(dict.fromkeys(urls))


class ScholasticaAdapter(BasePublisherAdapter):
    """Scholastica renders its /issues and /issue/* views as an Angular SPA."""

    name = "scholastica"
    platform_family = "SCHOLASTICA"
    requires_js_rendering = True
    article_patterns = (re.compile(r"/article/\d+-[^/?#]+/?$", re.I),)
    listing_patterns = (
        re.compile(r"/issue/\d+-[^/?#]+/?$", re.I),
        re.compile(r"/issues/?$", re.I),
    )
    default_listing_paths = ("issues",)

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        urls: list[str] = []
        if soup is not None:
            found = discover_listing_links(soup, start_url, self.listing_patterns)
            urls.extend(sorted(found, key=lambda u: 0 if "/issue/" in u else 1))
        parsed = urlparse(start_url)
        issues_url = f"{parsed.scheme}://{parsed.netloc}/issues"
        if issues_url not in urls:
            urls.append(issues_url)
        return list(dict.fromkeys(urls))


class NuxtPublisherAdapter(BasePublisherAdapter):
    """For Nuxt 3 SSR publishers (e.g. SciLTP) with client-hydrated article lists."""

    name = "nuxt_publisher"
    platform_family = "NUXT_SSR"
    requires_js_rendering = True
    wait_selector = "a[href*='/articles/'], a[href*='/volumes-and-issues/']"
    allow_pdf_subdomains = True
    article_patterns = (
        re.compile(r"/journals/[^/]+/articles/\d+/?$", re.I),
        re.compile(r"/article/10\.\d{4,9}/", re.I),
    )
    listing_patterns = (
        re.compile(r"/journals/[^/]+/volumes-and-issues/\d+_\d+_\d+$", re.I),
        re.compile(r"/journals/[^/]+/volumes-and-issues/?$", re.I),
    )
    pdf_patterns = (re.compile(r"media\.sciltp\.com/articles/\d+/\d+\.pdf$", re.I),)

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        urls: list[str] = []
        if soup is not None:
            found = discover_listing_links(soup, start_url, self.listing_patterns)
            # Skip empty trailing in-progress issues if older populated issues exist.
            issue_links = sorted(
                [u for u in found if re.search(r"/\d+_\d+_\d+$", u)],
                reverse=True,
            )
            urls.extend(issue_links)
            urls.extend([u for u in found if u not in issue_links])
        return list(dict.fromkeys(urls))


class TermediaAdapter(BasePublisherAdapter):
    name = "termedia"
    platform_family = "TERMEDIA"
    # ,1,1.html = full text article; skip ,0,1.html abstract-only duplicate.
    article_patterns = (re.compile(r"/[^/]+,\d+,\d+,1,1\.html$", re.I),)
    listing_patterns = (
        re.compile(r"/Journal/[^/]+/Numer-\d+-\d{4}/?$", re.I),
        re.compile(r"/Journal/[^/]+-\d+/?$", re.I),
        re.compile(r"/Journal/[^/]+/Archive/?$", re.I),
    )

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        urls: list[str] = []
        if soup is not None:
            found = discover_listing_links(soup, start_url, self.listing_patterns)
            urls.extend(sorted(found, key=lambda u: 0 if "/Numer-" in u else 1))
        return list(dict.fromkeys(urls))


class GenericPublisherAdapter(BasePublisherAdapter):
    name = "generic"
    platform_family = "GENERIC_PUBLISHER"


ADAPTER_REGISTRY: dict[str, BasePublisherAdapter] = {
    "frontiers": FrontiersAdapter(),
    "arpha_pensoft": ArphaPensoftAdapter(),
    "viamedica_ojs": ViaMedicaOjsAdapter(),
    "scipub": SciPubAdapter(),
    "ijmr": IjmrAdapter(),
    "scholastica": ScholasticaAdapter(),
    "nuxt_publisher": NuxtPublisherAdapter(),
    "termedia": TermediaAdapter(),
    "generic": GenericPublisherAdapter(),
}


def identify_publisher_platform(
    url: str,
    html_text: str = "",
    soup: BeautifulSoup | None = None,
) -> dict[str, Any]:
    """Identify the publishing platform with confidence score and signals."""
    host = urlparse(url or "").netloc.lower()
    path = urlparse(url or "").path.lower()
    sample = (html_text or "")[:120000].lower()
    signals: list[str] = []

    def _result(platform: str, adapter_name: str, conf: float) -> dict[str, Any]:
        return {
            "platform": platform,
            "adapter": adapter_name,
            "confidence": round(min(0.99, conf), 3),
            "signals": signals,
            "checked_url": url,
        }

    # Strong domain/HTML matches
    if "frontiersin.org" in host:
        signals.append("domain:frontiersin.org")
        return _result("FRONTIERS", "frontiers", 0.98)
    if "pensoft.net" in host or "arpha" in sample:
        signals.append("domain_or_sig:arpha_pensoft")
        return _result("ARPHA_PENSOFT", "arpha_pensoft", 0.96)
    if "viamedica.pl" in host:
        signals.append("domain:viamedica.pl")
        if soup and soup.find("meta", attrs={"name": re.compile("^generator$", re.I)}):
            signals.append("meta:generator:ojs")
        return _result("OJS_2X", "viamedica_ojs", 0.96)
    if "thescipub.com" in host:
        signals.append("domain:thescipub.com")
        return _result("SCIPUB", "scipub", 0.95)
    if "ijmr.org.in" in host:
        signals.append("domain:ijmr.org.in")
        return _result("IJMR_CUSTOM", "ijmr", 0.95)
    if "scholasticahq.com" in host or "assets.scholasticahq" in sample:
        signals.append("domain_or_sig:scholastica")
        return _result("SCHOLASTICA", "scholastica", 0.96)
    if "sciltp.com" in host:
        signals.append("domain:sciltp.com")
        return _result("NUXT_SSR", "nuxt_publisher", 0.95)
    if "termedia.pl" in host:
        signals.append("domain:termedia.pl")
        return _result("TERMEDIA", "termedia", 0.95)

    # Recognized major publisher architectures (often Cloudflare/WAF gated)
    if "literatum" in sample or "/loi/" in path or "pb-assets" in sample or "hogrefe.com" in host:
        signals.append("sig:atypon_literatum")
        return _result("ATYPON_LITERATUM", "generic", 0.90)
    if "ingentaconnect.com" in host or "/content/" in path and "ingenta" in sample:
        signals.append("sig:ingenta_connect")
        return _result("INGENTA", "generic", 0.90)
    if "scholarlypublishingcollective.org" in host or "silverchair" in sample or "/article-abstract/" in path:
        signals.append("sig:silverchair")
        return _result("SILVERCHAIR", "generic", 0.88)
    if "plos.org" in host:
        signals.append("domain:plos.org")
        return _result("PLOS", "generic", 0.92)
    if "biomedcentral.com" in host or "springernature" in sample:
        signals.append("domain_or_sig:springer_nature_bmc")
        return _result("SPRINGER_NATURE_BMC", "generic", 0.90)
    if "cureus.com" in host:
        signals.append("domain:cureus.com")
        return _result("CUREUS", "generic", 0.92)
    if "neurology.org" in host:
        signals.append("domain:neurology.org")
        return _result("AAN_NEUROLOGY", "generic", 0.88)
    if "thejns.org" in host:
        signals.append("domain:thejns.org")
        return _result("JNS", "generic", 0.88)
    if "medwinpublishers.com" in host:
        signals.append("domain:medwinpublishers.com")
        return _result("MEDWIN", "generic", 0.88)
    if "__nuxt__" in sample or "data-nuxt-data" in sample:
        signals.append("sig:nuxt_ssr")
        return _result("NUXT_SSR", "nuxt_publisher", 0.72)

    if soup and soup.find("meta", attrs={"name": re.compile("^citation_title$", re.I)}):
        signals.append("meta:citation_title")
        return _result("SCHOLARLY_HTML_GENERIC", "generic", 0.65)
    return _result("UNKNOWN", "generic", 0.25)


def get_adapter(identification: dict[str, Any] | str) -> BasePublisherAdapter:
    if isinstance(identification, str):
        return ADAPTER_REGISTRY.get(identification, ADAPTER_REGISTRY["generic"])
    name = (identification or {}).get("adapter") or "generic"
    return ADAPTER_REGISTRY.get(name, ADAPTER_REGISTRY["generic"])
