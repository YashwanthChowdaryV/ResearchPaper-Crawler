"""Reusable publisher URL canonicalization, discovery, pagination, and link helpers."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Iterable
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

DEFAULT_ARTICLE_PATTERNS = (
    re.compile(r"/articles?/10\.\d{4,9}/", re.I),
    re.compile(r"/articles?/\d{3,}", re.I),
    re.compile(r"/article/\d+/?$", re.I),
    re.compile(r"/article/view/\d+", re.I),
    re.compile(r"/article-abstract/\d+/\d+/\d+/\d+", re.I),
    re.compile(r"/doi/(?:abs|full|pdf)/10\.\d{4,9}/", re.I),
    re.compile(r"/content/[^/]+/[^/]+/\d{4}/\d+", re.I),
    re.compile(r"/abstract/10\.\d{4,9}/", re.I),
)

DEFAULT_LISTING_PATTERNS = (
    re.compile(r"/(?:issue|issues|volumes?|volumes-and-issues|archives?|loi|toc)/", re.I),
    re.compile(r"/articles/?$", re.I),
    re.compile(r"/Journal/[^/]+/Archive", re.I),
)

NEXT_LABELS = {
    "next", "›", "»", "next page", "older", "more", "siguiente", "próxima",
    "suivant", "weiter", "następna", "dalej", "sljedeća",
}


def same_host(base_url: str, candidate_url: str) -> bool:
    a = urlparse(base_url or "").netloc.lower()
    b = urlparse(candidate_url or "").netloc.lower()
    return bool(a and b and (a == b or a.removeprefix("www.") == b.removeprefix("www.")))


def canonicalize_url(url: str) -> str:
    """Drop fragment and common tracking params while preserving meaningful query keys."""
    parsed = urlparse((url or "").strip())
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith(("utm_", "fbclid", "gclid", "mc_cid", "mc_eid"))
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((
        (parsed.scheme or "https").lower(),
        parsed.netloc.lower(),
        path,
        "",
        urlencode(kept_params),
        "",
    ))


def deduplicate_urls(urls: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        if not raw:
            continue
        canon = canonicalize_url(raw)
        if canon not in seen:
            seen.add(canon)
            out.append(canon)
    return out


def discover_article_links(
    soup: BeautifulSoup,
    page_url: str,
    article_patterns: Iterable[re.Pattern] | None = None,
    allow_cross_subdomain: bool = False,
) -> list[str]:
    patterns = tuple(article_patterns or DEFAULT_ARTICLE_PATTERNS)
    base_host = urlparse(page_url).netloc.lower().removeprefix("www.")
    found: list[str] = []
    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(page_url, raw)
        cand_host = urlparse(full).netloc.lower().removeprefix("www.")
        if not allow_cross_subdomain and cand_host != base_host:
            continue
        if allow_cross_subdomain and not (cand_host == base_host or cand_host.endswith("." + base_host)):
            continue
        if re.search(r"\.(?:png|jpe?g|gif|svg|css|js|ico|zip)$", urlparse(full).path, re.I):
            continue
        if any(pat.search(full) for pat in patterns):
            found.append(full)
    return deduplicate_urls(found)


def discover_listing_links(
    soup: BeautifulSoup,
    page_url: str,
    listing_patterns: Iterable[re.Pattern] | None = None,
) -> list[str]:
    patterns = tuple(listing_patterns or DEFAULT_LISTING_PATTERNS)
    found: list[str] = []
    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(page_url, raw)
        if not same_host(page_url, full):
            continue
        if any(pat.search(full) for pat in patterns):
            found.append(full)
    return deduplicate_urls(found)


def discover_pagination_links(soup: BeautifulSoup, page_url: str) -> list[str]:
    urls: list[str] = []
    parsed_cur = urlparse(page_url)
    cur_params = dict(parse_qsl(parsed_cur.query, keep_blank_values=False))
    numeric: list[tuple[int, str]] = []

    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw:
            continue
        full = urljoin(page_url, raw)
        if not same_host(page_url, full):
            continue
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).lower()
        rel = " ".join(a.get("rel", [])).lower()
        classes = " ".join(a.get("class", [])).lower() if isinstance(a.get("class"), list) else ""
        aria = (a.get("aria-label") or "").lower()

        if "next" in rel or "next" in classes.split() or "next" in aria or text in NEXT_LABELS:
            urls.append(full)
            continue

        h_params = dict(parse_qsl(urlparse(full).query, keep_blank_values=False))
        for key in ("page", "p", "pg", "pageNumber", "startPage"):
            if key in h_params and h_params[key].isdigit():
                cur_n = int(cur_params[key]) if cur_params.get(key, "").isdigit() else 1
                num = int(h_params[key])
                if num == cur_n + 1:
                    numeric.append((num, full))

    if not urls and numeric:
        numeric.sort(key=lambda item: item[0])
        urls.append(numeric[0][1])
    return deduplicate_urls(urls)


def discover_pdf_links(
    soup: BeautifulSoup,
    article_url: str,
    pdf_patterns: Iterable[re.Pattern] | None = None,
    allow_cross_subdomain: bool = False,
) -> list[str]:
    """Collect candidate PDF endpoints from meta tags, links, iframes, and PDF.js."""
    candidates: list[str] = []
    extra_pats = tuple(pdf_patterns or ())
    base_host = urlparse(article_url or "").netloc.lower().removeprefix("www.")

    def _allowed(cand_url: str) -> bool:
        if same_host(article_url, cand_url):
            return True
        if allow_cross_subdomain and base_host:
            chost = urlparse(cand_url).netloc.lower().removeprefix("www.")
            return chost == base_host or chost.endswith("." + base_host)
        return False

    for meta in soup.find_all("meta", attrs={"name": re.compile("^citation_pdf_url$", re.I)}):
        content = (meta.get("content") or "").strip()
        if content:
            candidates.append(urljoin(article_url, content))

    for el in soup.select("a[href], [data-pdf-url], iframe[src], embed[src], object[data]"):
        raw = (
            el.get("data-pdf-url")
            or el.get("href")
            or el.get("src")
            or el.get("data")
            or ""
        ).strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(article_url, raw)
        # Unwrap same-site PDF.js ?file=... links
        params = dict(parse_qsl(urlparse(full).query, keep_blank_values=False))
        if params.get("file"):
            unwrapped = urljoin(article_url, unquote(params["file"]))
            if _allowed(unwrapped):
                full = unwrapped
        if not _allowed(full):
            continue
        path_low = urlparse(full).path.lower()
        label = " ".join([
            el.get_text(" ", strip=True) if hasattr(el, "get_text") else "",
            el.get("title", ""),
            el.get("aria-label", ""),
        ]).lower()
        if (
            path_low.endswith(".pdf")
            or "/pdf" in path_low
            or "/download/pdf/" in path_low
            or "/view-pdf" in path_low
            or "download pdf" in label
            or "full text pdf" in label
            or any(pat.search(full) for pat in extra_pats)
        ):
            candidates.append(full)

    return deduplicate_urls(candidates)


def discover_xml_links(soup: BeautifulSoup, article_url: str) -> list[str]:
    """Collect candidate JATS XML URLs from citation_xml_url and same-host XML links."""
    candidates: list[str] = []
    for meta in soup.find_all("meta", attrs={"name": re.compile("^citation_xml_url$", re.I)}):
        content = (meta.get("content") or "").strip()
        if content:
            candidates.append(urljoin(article_url, content))
    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw:
            continue
        full = urljoin(article_url, raw)
        if not same_host(article_url, full):
            continue
        hl = full.lower()
        if hl.endswith(".xml") or "/download/xml/" in hl or "/xml/" in hl or "article_xml" in hl:
            candidates.append(full)
    return deduplicate_urls(candidates)


def parse_sitemap_xml(xml_text: str, base_url: str, max_urls: int = 200) -> list[str]:
    """Parse sitemap.xml / sitemap index URLs safely without external XML libs."""
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return []
    urls: list[str] = []
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag == "loc" and elem.text:
            loc = elem.text.strip()
            if same_host(base_url, loc):
                urls.append(loc)
                if len(urls) >= max_urls:
                    break
    return deduplicate_urls(urls)
