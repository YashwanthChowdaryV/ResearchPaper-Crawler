"""Dynamic DOM article, issue, and archive link discovery for Pattern 6."""
from __future__ import annotations

import re
from typing import Iterable
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.js_profiles import JsSiteProfile
from app.publisher_discovery import canonicalize_url, deduplicate_urls, same_host

_NON_ARTICLE_RE = re.compile(
    r"(?i)(?:/(?:login|logout|register|signin|signup|contact|about|privacy|cookie|"
    r"policy|terms|faq|help|editorial|guidelines|instructions|submit|subscribe|"
    r"advertising|careers|permissions|reprints|alerts|rss|sitemap|tag|category|"
    r"search|author-instructions|special-issues?|masthead|office)(?:/|$|\?))"
)
_BINARY_RE = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|ico|css|js|woff2?|ttf|zip|mp4)$", re.I)


def discover_article_links_dom(
    html_or_soup: str | BeautifulSoup,
    page_url: str,
    profile: JsSiteProfile | None = None,
    extra_patterns: Iterable[str] = (),
) -> list[str]:
    """Extract canonical same-host article URLs from a JS-rendered DOM."""
    soup = html_or_soup if isinstance(html_or_soup, BeautifulSoup) else BeautifulSoup(html_or_soup or "", "lxml")
    patterns = [re.compile(p, re.I) for p in ((profile.article_link_patterns if profile else ()) + tuple(extra_patterns))]
    if not patterns:
        patterns = [re.compile(r"/article[s]?/[^/?#]+|/content/\d+|/doi/(?:full|abs)/10\.\d{4,9}/", re.I)]

    found: list[str] = []
    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(page_url, raw)
        parsed = urlparse(full)
        if not same_host(page_url, full):
            continue
        if _BINARY_RE.search(parsed.path) or _NON_ARTICLE_RE.search(parsed.path):
            continue
        if parsed.path.lower().endswith(".pdf"):
            continue
        if any(pat.search(full) or pat.search(parsed.path) for pat in patterns):
            found.append(canonicalize_url(full))
    return deduplicate_urls(found)


def discover_listing_links_dom(
    html_or_soup: str | BeautifulSoup,
    page_url: str,
    profile: JsSiteProfile | None = None,
) -> list[str]:
    """Extract canonical same-host issue/archive listing URLs from a rendered DOM."""
    soup = html_or_soup if isinstance(html_or_soup, BeautifulSoup) else BeautifulSoup(html_or_soup or "", "lxml")
    raw_pats = profile.listing_link_patterns if (profile and profile.listing_link_patterns) else (
        r"/issues?/?$", r"/archives?/?$", r"/volumes?/?", r"/issue/\d+",
    )
    patterns = [re.compile(p, re.I) for p in raw_pats]
    found: list[str] = []
    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(page_url, raw)
        if not same_host(page_url, full):
            continue
        path = urlparse(full).path
        if _BINARY_RE.search(path):
            continue
        if any(pat.search(full) or pat.search(path) for pat in patterns):
            found.append(canonicalize_url(full))
    # Prioritize concrete issue pages (with numbers/slugs) before generic /issues roots.
    found = deduplicate_urls(found)
    return sorted(found, key=lambda u: 0 if re.search(r"/\d+", urlparse(u).path) else 1)
