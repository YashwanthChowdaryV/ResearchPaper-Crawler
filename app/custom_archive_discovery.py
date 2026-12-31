"""Shared discovery helpers for custom HTML, PHP, WordPress, table, and card archives.

Reuses canonicalization, deduplication, pagination, PDF, and sitemap helpers
from ``app.publisher_discovery`` without duplicating them.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Iterable
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.publisher_discovery import (
    canonicalize_url,
    deduplicate_urls,
    discover_pagination_links,
    discover_pdf_links,
    discover_xml_links,
    parse_sitemap_xml,
    same_host,
)

# Navigation/non-article link exclusions shared across custom archive families.
NON_ARTICLE_PATH_RE = re.compile(
    r"(?i)(?:/(?:login|logout|register|signin|signup|contact|about|privacy|cookie|"
    r"policy|terms|faq|help|editorial|editors|board|guidelines|instructions|"
    r"submit|submission|apc|fee|subscribe|subscription|indexing|metrics|news|"
    r"announcements?|events?|calendar|sitemap|tag|category|author|search|feed|"
    r"aims|scope|copyright|ethics|open-access|digital-preservation|reviewer|"
    r"call-for-papers|special-issues?|masthead|office|publisher|gdpr|privacy-policy)"
    r"(?:/|$|\?|\.php|\.html))"
)

DIRECT_PDF_SKIP_RE = re.compile(
    r"(?i)(?:gdpr|privacy|guideline|instruction|brochure|flyer|poster|cover|toc|contents|"
    r"template|copyright|ethics|author-?form|policy|editorial-?board|masthead|"
    r"adatkezelesi|szerkesztoilevel|editor[-_]?s?[-_]?letter|appendix)"
)

ARCHIVE_LINK_RE = re.compile(
    r"(?i)(?:/(?:archive|archives|archivo|archivos|arhiva|issues?|volumes?|past-issue|"
    r"all-issues|current-issue|back-issues|journals/[^/]+-(?:vol|\d+)|numer-|numero/|"
    r"tekuci-broj|folyoirat)|past-articles\.php\?issueid=\d+|/\d{4}/\d+/?$|/issues/[^/]+/\d+/\d+|"
    r"/v\d+[ns]\d+/?$|/[a-z]{2}/(?:arhiva|archive)/\d+[-/]\d{4}/?$|/\d{4}-\d+(?:\.\d+)?\.html?$)"
)

FULL_ISSUE_PDF_RE = re.compile(
    r"(?i)(?:full[-_\s]*issue|complete[-_\s]*volume|volume_no_\d+_issue_\d+\.pdf$|"
    r"insights-\d+-\d{4}\.pdf$|entire[-_\s]*issue|all[-_\s]*articles|"
    r"download\s+der\s+gesamten\s+ausgabe|gesamte[n]?\s+ausgabe|komplette\s+ausgabe|ganzes\s+heft)"
)

DOI_TEXT_RE = re.compile(r"(10\.\d{4,9}/[^\s<>\"{}|\\^`\[\]]+)", re.I)


def resolve_page_base_url(soup: BeautifulSoup, page_url: str) -> str:
    """Resolve HTML ``<base href="...">`` if present, else return ``page_url``.

    Prevents doubled path segments (e.g. ``/archive/archive/november-2026/``)
    on sites that declare a document ``<base href>``.
    """
    base_tag = soup.find("base", href=True)
    if base_tag is not None:
        raw_base = (base_tag.get("href") or "").strip()
        if raw_base:
            return urljoin(page_url, raw_base)
    return page_url


def is_full_issue_pdf(pdf_url: str, link_text: str = "") -> bool:
    """Return True if a PDF URL/label looks like a combined full-issue download."""
    return bool(FULL_ISSUE_PDF_RE.search(pdf_url or "") or FULL_ISSUE_PDF_RE.search(link_text or ""))


def extract_inline_article_cards(
    soup: BeautifulSoup,
    page_url: str,
) -> list[dict]:
    """Extract article metadata + direct PDF URL from structured ``<article>`` issue cards.

    Supports journals whose issue pages publish rich HTML article cards
    (title, author list, DOI, keywords, abstract) linked directly to PDFs
    instead of separate HTML article landing pages (e.g., AUCPP).
    """
    base_url = resolve_page_base_url(soup, page_url)
    cards: list[dict] = []
    seen_pdfs: set[str] = set()

    for art in soup.select("article"):
        # Find the article's title/PDF link (prefer heading link ending in .pdf).
        title_link = None
        for sel in ("h1 a[href], h2 a[href], h3 a[href], h4 a[href]", "a[href$='.pdf'], a[href*='.pdf?']"):
            cand = art.select_one(sel)
            if cand is not None:
                raw_href = (cand.get("href") or "").strip()
                if raw_href and ".pdf" in raw_href.lower():
                    title_link = cand
                    break
        if title_link is None:
            continue

        pdf_url = urljoin(base_url, (title_link.get("href") or "").strip())
        if not same_host(page_url, pdf_url):
            continue
        title_txt = re.sub(r"\s+", " ", title_link.get_text(" ", strip=True)).strip()
        if is_full_issue_pdf(pdf_url, title_txt):
            continue
        canon_pdf = canonicalize_url(pdf_url)
        if canon_pdf in seen_pdfs:
            continue
        seen_pdfs.add(canon_pdf)

        # Clean trailing "(PDF)" marker from accessible screen-reader spans.
        title_txt = re.sub(r"\s*\(\s*PDF\s*\)\s*$", "", title_txt, flags=re.I).strip()

        # Authors in published order.
        authors: list[dict] = []
        author_nodes = art.select("ul.author-list li, .authors li, .author-list li, [rel='author']")
        for i, node in enumerate(author_nodes, 1):
            nm = re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip(" ,;")
            if nm and len(nm) >= 3:
                authors.append({"name": nm, "author_order": i, "source": "HTML_CARD"})

        # DOI from explicit doi.org link or <dt>DOI</dt><dd>.
        doi = None
        doi_link = art.select_one('a[href*="doi.org/"]')
        if doi_link is not None:
            m = DOI_TEXT_RE.search(doi_link.get("href") or "")
            if m:
                doi = m.group(1).rstrip(".,;)")
        if not doi:
            m = DOI_TEXT_RE.search(art.get_text(" ", strip=True))
            if m:
                doi = m.group(1).rstrip(".,;)")

        # Keywords & abstract.
        keywords: list[str] = []
        for dt in art.select("dt"):
            label = dt.get_text(" ", strip=True).lower()
            dd = dt.find_next_sibling("dd")
            if dd is not None and "keyword" in label:
                raw_kw = dd.get_text(" ", strip=True)
                keywords = [k.strip() for k in re.split(r"[;,]", raw_kw) if k.strip()]
                break

        abstract = None
        abs_el = art.select_one(".article-entry__abstract, .abstract, section[aria-label='Abstract']")
        if abs_el is not None:
            abs_txt = re.sub(r"\s+", " ", abs_el.get_text(" ", strip=True)).strip()
            abs_txt = re.sub(r"^Abstract\s*:?\s*", "", abs_txt, flags=re.I).strip()
            if abs_txt:
                abstract = abs_txt

        if title_txt:
            cards.append({
                "article_url": canon_pdf,
                "pdf_url": canon_pdf,
                "title": title_txt,
                "title_source": "HTML_CARD",
                "authors": authors,
                "author_source": "HTML_CARD" if authors else None,
                "doi": doi,
                "keywords": keywords,
                "abstract": abstract,
            })

    return cards


def discover_direct_pdf_entries(
    soup: BeautifulSoup,
    page_url: str,
    url_patterns: Iterable[re.Pattern] | None = None,
    min_title_len: int = 8,
) -> list[dict[str, str]]:
    """Extract direct PDF links along with anchor/row title hints from tables or lists.

    Used by direct-PDF archives (dLibra/PAN, TQMP static HTML tables, Joomla/OJAFR).
    """
    patterns = tuple(url_patterns or ())
    base_url = resolve_page_base_url(soup, page_url)
    entries: list[dict[str, str]] = []
    seen: set[str] = set()

    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(base_url, raw)
        if not same_host(page_url, full):
            continue
        parsed = urlparse(full)
        low_full = full.lower()
        is_pdf = (
            parsed.path.lower().endswith(".pdf")
            or "handler=pdf" in low_full
            or "/fulltext.pdf" in low_full
            or any(p.search(full) for p in patterns)
        )
        if not is_pdf:
            continue
        if DIRECT_PDF_SKIP_RE.search(parsed.path):
            continue
        canon = canonicalize_url(full)
        if canon in seen:
            continue

        # Infer article title hint & bounded row context from the smallest enclosing container.
        link_txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        if is_full_issue_pdf(canon, link_txt):
            continue

        row_context = ""
        best_container = None
        node = a.parent
        while node is not None and getattr(node, "name", None) not in ("body", "html", "[document]", None):
            if node.name in ("li", "p", "td", "tr", "article", "div"):
                txt = re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()
                pdf_link_count = len(node.select("a[href*='.pdf'], a[href*='handler=pdf']"))
                if len(txt) >= min_title_len and len(txt) <= 800 and pdf_link_count <= 2:
                    best_container = node
                    row_context = txt
                    break
                if best_container is None and len(txt) >= min_title_len and len(txt) <= 400:
                    best_container = node
                    row_context = txt
            node = node.parent

        if is_full_issue_pdf(canon, row_context):
            continue
        # On journals where the PDF link sits in a short citation/access line below
        # the title paragraph (e.g. "Neurol Rehabil 2026; 32(1): 5-15 OPEN ACCESS: [Volltext (pdf)]"),
        # pull the immediately preceding title/author sibling when it has no PDF link of its own.
        if (
            best_container is not None
            and best_container.name in ("p", "div")
            and len(row_context) < 120
            and re.search(r"(?i)(?:open\s+access|volltext|\[abstract\]|\b\d{4}\s*;)", row_context)
        ):
            prev_sib = best_container.find_previous_sibling(["p", "h1", "h2", "h3", "h4", "h5", "div"])
            if prev_sib is not None and not prev_sib.select("a[href*='.pdf'], a[href*='handler=pdf']"):
                prev_txt = re.sub(r"\s+", " ", prev_sib.get_text(" ", strip=True)).strip()
                if 10 <= len(prev_txt) <= 300:
                    row_context = f"{prev_txt} — {row_context}"
        seen.add(canon)

        title_hint = link_txt
        norm_anchor = re.sub(r"[\[\]()]", " ", link_txt.lower())
        norm_anchor = re.sub(r"\s+", " ", norm_anchor).strip()
        generic_anchor = (
            len(title_hint) < min_title_len
            or norm_anchor in {
                "pdf", "full text", "full text pdf", "download", "view pdf",
                "download pdf", "volltext", "volltext pdf", "fulltext",
            }
        )
        if generic_anchor and row_context:
            cleaned_hint = re.sub(
                r"(?i)\b(?:full\s+information|full\s+text\s+pdf|download\s+pdf|volltext\s*\(\s*pdf\s*\)|pdf)\b",
                "",
                row_context,
            )
            cleaned_hint = cleaned_hint.replace("\xa0", " ").replace("&nbsp", " ")
            cleaned_hint = re.sub(r"\s+", " ", cleaned_hint).strip(" |-–—:[]()")
            if len(cleaned_hint) >= min_title_len:
                title_hint = cleaned_hint[:260]
        entries.append({"pdf_url": canon, "title_hint": title_hint, "row_context": row_context[:600]})

    return entries


def discover_rss_links(soup: BeautifulSoup, page_url: str) -> list[str]:
    base_url = resolve_page_base_url(soup, page_url)
    found: list[str] = []
    for link in soup.select('link[type*="rss"], link[type*="atom"]'):
        href = (link.get("href") or "").strip()
        if href:
            full = urljoin(base_url, href)
            if same_host(page_url, full):
                found.append(full)
    for a in soup.select('a[href*="rss"], a[href*="feed"]'):
        href = (a.get("href") or "").strip()
        if href and re.search(r"(?:rss|feed|atom)", href, re.I):
            full = urljoin(base_url, href)
            if same_host(page_url, full):
                found.append(full)
    return deduplicate_urls(found)


def parse_rss_article_links(xml_text: str, base_url: str, max_items: int = 50) -> list[str]:
    """Parse RSS 2.0 or Atom feed XML to collect same-host article URLs."""
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return []
    urls: list[str] = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower()
        if tag == "link":
            cand = (el.text or "").strip() or (el.attrib.get("href") or "").strip()
            if cand and same_host(base_url, cand) and not NON_ARTICLE_PATH_RE.search(cand):
                urls.append(cand)
                if len(urls) >= max_items:
                    break
    return deduplicate_urls(urls)


def discover_archive_links(
    soup: BeautifulSoup,
    page_url: str,
    extra_patterns: Iterable[re.Pattern] | None = None,
) -> list[str]:
    patterns = tuple(extra_patterns or ())
    base_url = resolve_page_base_url(soup, page_url)
    out: list[str] = []
    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(base_url, raw)
        if not same_host(page_url, full):
            continue
        if any(p.search(full) for p in patterns) or ARCHIVE_LINK_RE.search(full):
            out.append(full)
    return deduplicate_urls(out)


def discover_card_article_links(
    soup: BeautifulSoup,
    page_url: str,
    article_patterns: Iterable[re.Pattern] | None = None,
) -> list[str]:
    """Discover article links inside main content containers, cards, or tables."""
    patterns = tuple(article_patterns or ())
    base_url = resolve_page_base_url(soup, page_url)
    container = soup.select_one("main, #content, .site-content, .entry-content, .content, #main") or soup
    out: list[str] = []
    for a in container.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        full = urljoin(base_url, raw)
        if not same_host(page_url, full):
            continue
        if NON_ARTICLE_PATH_RE.search(full):
            continue
        if re.search(r"\.(?:png|jpe?g|gif|svg|css|js|ico|zip|pdf)$", urlparse(full).path, re.I):
            continue
        if patterns:
            if any(p.search(full) for p in patterns):
                out.append(full)
        else:
            out.append(full)
    return deduplicate_urls(out)


__all__ = [
    "ARCHIVE_LINK_RE",
    "NON_ARTICLE_PATH_RE",
    "canonicalize_url",
    "deduplicate_urls",
    "discover_archive_links",
    "discover_card_article_links",
    "discover_direct_pdf_entries",
    "discover_pagination_links",
    "discover_pdf_links",
    "discover_rss_links",
    "discover_xml_links",
    "extract_inline_article_cards",
    "is_full_issue_pdf",
    "parse_rss_article_links",
    "parse_sitemap_xml",
    "resolve_page_base_url",
    "same_host",
]
