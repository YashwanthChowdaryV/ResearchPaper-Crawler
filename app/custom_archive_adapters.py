"""Reusable adapters for custom HTML, PHP, WordPress, table, card, and SPA archives.

Consolidates the 19 initial target websites into 6 reusable adapter families
plus ``GenericCustomArchiveAdapter``:
  1. DirectPdfTableAdapter      (#1 czasopisma.pan.pl, #10 tqmp.org, #13 ojafr.ir)
  2. WordPressJournalAdapter    (#2 ajns.paans.org, #6 mppt.hu, #16 foodchemistryjournal.com, #18 reesme.com)
  3. PhpQueryArchiveAdapter     (#4 southsudanmedicaljournal.com, #14 japsonline.com, #17 pediatriconcall.com)
  4. CustomCardArchiveAdapter   (#3 aucpp.ro, #7 insights.eaipp.org, #8 journal.psyntegra.com, #12 jelsciences.com, #19 neuralpress.org)
  5. NextJsDirectArticleAdapter (#15 reseaprojournals.com)
  6. SpaScholasticaReuseAdapter (#5 najp.us — reuses ScholasticaAdapter)
  7. GenericCustomArchiveAdapter (fallback + #9 cliospsyche.org, #11 sciencexcel.com)
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.custom_archive_discovery import (
    NON_ARTICLE_PATH_RE,
    canonicalize_url,
    deduplicate_urls,
    discover_archive_links,
    discover_card_article_links,
    discover_direct_pdf_entries,
    discover_pagination_links,
    discover_pdf_links,
    discover_xml_links,
    extract_inline_article_cards,
    resolve_page_base_url,
    same_host,
)
from app.publisher_adapters import ScholasticaAdapter


class BaseCustomArchiveAdapter:
    name: str = "generic_custom"
    archive_pattern: str = "GENERIC_ARCHIVE"
    requires_js_rendering: bool = False
    direct_pdf_mode: bool = False
    listing_patterns: tuple[re.Pattern, ...] = ()
    article_patterns: tuple[re.Pattern, ...] = ()
    pdf_patterns: tuple[re.Pattern, ...] = ()
    dom_selectors: dict[str, str] = {}

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        if soup is None:
            return []
        found = discover_archive_links(soup, start_url, self.listing_patterns)
        # Prioritize concrete non-abstract HTML issue pages (e.g. /2026-1.65787.html).
        def _rank(u: str) -> int:
            low_u = (u or "").lower()
            if re.search(r"/\d{4}-\d+(?:\.\d+)?\.html?$", low_u) and "/abstract-" not in low_u:
                return 0
            if re.search(r"/abstract-\d{4}-\d+", low_u):
                return 2
            return 1
        return sorted(found, key=_rank)

    def is_article_url(self, url: str) -> bool:
        return bool(self.article_patterns and any(p.search(url or "") for p in self.article_patterns))

    def discover_articles(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return discover_card_article_links(soup, page_url, self.article_patterns)

    def discover_direct_pdfs(self, soup: BeautifulSoup, page_url: str) -> list[dict[str, str]]:
        return discover_direct_pdf_entries(soup, page_url, self.pdf_patterns)

    def discover_listings(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return discover_archive_links(soup, page_url, self.listing_patterns)

    def discover_pagination(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return discover_pagination_links(soup, page_url)

    def discover_pdfs(self, soup: BeautifulSoup, article_url: str) -> list[str]:
        base_url = resolve_page_base_url(soup, article_url)
        found = list(discover_pdf_links(soup, base_url, self.pdf_patterns))
        # Also match custom query-based PDF download handlers defined in pdf_patterns.
        if self.pdf_patterns:
            for a in soup.select("a[href]"):
                raw = (a.get("href") or "").strip()
                if not raw or raw.startswith(("#", "javascript:", "mailto:")):
                    continue
                full = urljoin(base_url, raw)
                if same_host(article_url, full) and any(p.search(full) for p in self.pdf_patterns):
                    found.append(full)
        return deduplicate_urls(found)

    def discover_xmls(self, soup: BeautifulSoup, article_url: str) -> list[str]:
        return discover_xml_links(soup, resolve_page_base_url(soup, article_url))

    def extract_inline_cards(self, soup: BeautifulSoup, page_url: str) -> list[dict[str, Any]]:
        """Extract structured inline ``<article>`` cards linked directly to PDFs."""
        return []


class DirectPdfTableAdapter(BaseCustomArchiveAdapter):
    """For dLibra (#1), static HTML tables (#10), and Joomla PDF tables (#13)."""

    name = "direct_pdf_table"
    archive_pattern = "DIRECT_PDF_TABLE"
    direct_pdf_mode = True
    pdf_patterns = (
        re.compile(r"/Content/\d+/PDF/.+\.pdf", re.I),
        re.compile(r"/RegularArticles/vol[^/]+/p\d+/p\d+\.pdf", re.I),
        re.compile(r"/attachments/article/\d+/.+\.pdf", re.I),
        re.compile(r"handler=pdf", re.I),
    )
    listing_patterns = (
        re.compile(r"option=com_content&view=article&id=\d+", re.I),
    )


class WordPressJournalAdapter(BaseCustomArchiveAdapter):
    """For WordPress journals (#2 AJNS, #6 MPPT, #16 FoodChem, #18 REESME)."""

    name = "wordpress_journal"
    archive_pattern = "WORDPRESS_ARCHIVE"
    listing_patterns = (
        re.compile(r"/journals/ajns-\d{4}-vol-\d+-n\w+", re.I),
        re.compile(r"/archivo/numero/\d+/?$", re.I),
        re.compile(r"/ARCHIVO_REESME/(?:index|issues/\d+|issue/archive)", re.I),
        re.compile(r"/en/project/volume-\d+", re.I),
        re.compile(r"/v\d+[ns]\d+/?$", re.I),
        re.compile(r"/archive/?$", re.I),
        re.compile(r"/folyoirat/?$", re.I),
        re.compile(r"/en/journal/?$", re.I),
    )
    article_patterns = (
        re.compile(r"/ARCHIVO_REESME/articles/\d+\.html?$", re.I),
        re.compile(r"/article/[^/?#]+/?$", re.I),
        re.compile(r"/\d{4}/\d{2}/\d{2}/[^/?#]+/?$", re.I),
        re.compile(r"/\d{4}/\d{2}/[^/?#]+/?$", re.I),
    )
    pdf_patterns = (
        re.compile(r"sdm_process_download=1", re.I),
    )

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        found = super().seed_listing_urls(start_url, soup)
        # Prioritize concrete volume/issue pages ahead of secondary/index archive links.
        def _rank(u: str) -> int:
            if re.search(r"/ARCHIVO_REESME/issues/\d+|/v\d+[ns]\d+/?$|/journals/ajns-|/en/project/volume-\d+", u, re.I):
                return 0
            if re.search(r"/archivo/numero/\d+", u, re.I):
                return 1
            if re.search(r"/archive/?$", u, re.I):
                return 2
            return 3
        return sorted(found, key=_rank)

    def discover_articles(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        found = super().discover_articles(soup, page_url)
        if found:
            return found
        # Fallback for WP issue pages whose article posts live directly under host/<slug>/.
        base_url = resolve_page_base_url(soup, page_url)
        container = soup.select_one("main, #content, .site-content, .entry-content, article") or soup
        out: list[str] = []
        for a in container.select("a[href]"):
            raw = (a.get("href") or "").strip()
            if not raw or raw.startswith(("#", "javascript:", "mailto:")):
                continue
            full = urljoin(base_url, raw)
            parsed = urlparse(full)
            if parsed.netloc.lower() != urlparse(page_url).netloc.lower():
                continue
            if NON_ARTICLE_PATH_RE.search(full):
                continue
            # Never treat issue listing pages or Spanish info/guideline pages as article slugs.
            if re.search(
                r"/(?:journals|en/project|archivo/numero|ARCHIVO_REESME/issues)/|"
                r"informacion-para-(?:autores|bibliotecarios|revisores)|"
                r"politica-de-|normas-para-autores",
                parsed.path,
                re.I,
            ):
                continue
            path = parsed.path.strip("/")
            # Accept multi-word hyphenated slugs or PDFs linked on WP pages.
            if path.count("-") >= 3 and len(path) >= 24 and not path.lower().endswith((".png", ".jpg", ".css", ".js")):
                out.append(full)
        return deduplicate_urls(out)


class PhpQueryArchiveAdapter(BaseCustomArchiveAdapter):
    """For PHP/ASP.NET issue archives (#4 SSMJ, #14 JAPS, #17 Pediatric Oncall)."""

    name = "php_query_archive"
    archive_pattern = "PHP_OR_ASP_QUERY_ARCHIVE"
    listing_patterns = (
        re.compile(r"/past-articles\.php\?issueid=\d+", re.I),
        re.compile(r"/archive/(?:archive/)?[a-z]+-\d{4}/?$", re.I),
        re.compile(r"/pediatric-journal/(?:all-issues|issue/\d+|volume-\d+)", re.I),
        re.compile(r"/past-issue\.php", re.I),
    )
    article_patterns = (
        re.compile(r"/abstract\.php\?(?:.*&)?article_?id=\d+", re.I),
        re.compile(r"/article\.php\?id=\d+", re.I),
        re.compile(r"/articles/[^/?#]+/[^/?#]+", re.I),
        re.compile(r"/archive/(?:archive/)?[a-z]+-\d{4}/[^/?#]+\.html?$", re.I),
        re.compile(r"/archive/archive/[a-z]+-\d{4}/[^/?#]+", re.I),
        re.compile(r"/pediatric-journal/[^/?#]+/\d+", re.I),
    )
    pdf_patterns = (
        re.compile(r"/articles?-pdf/\d+", re.I),
    )

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        found = super().seed_listing_urls(start_url, soup)
        # Prioritize concrete issue pages before generic archive/nav links.
        return sorted(
            found,
            key=lambda u: 0 if re.search(r"issueid=\d+|/archive/(?:archive/)?[a-z]+-\d{4}/?$|/issue/\d+", u, re.I) else 1,
        )


class CustomCardArchiveAdapter(BaseCustomArchiveAdapter):
    """For custom card/issue CMS sites (#3 AUCPP, #7 EAIPP, #8 Psyntegra, #12 JEL, #19 NeuralPress)."""

    name = "custom_card_archive"
    archive_pattern = "CUSTOM_CARD_ARCHIVE"
    listing_patterns = (
        re.compile(r"/archive/volume-\d+-issue-\d+", re.I),
        re.compile(r"/[a-z]{2}/(?:arhiva|archive|issues?)/\d+[-/]\d{4}/?$", re.I),
        re.compile(r"/en/(?:arhiva|tekuci-broj)/?$", re.I),
        re.compile(r"/\d{4}/(?:toc|\d+)/?$", re.I),
        re.compile(r"/issues/[^/?#]+/\d+/\d+/?$", re.I),
        re.compile(r"/volume-\d+", re.I),
    )
    article_patterns = (
        re.compile(r"/[a-z]{2}/(?:arhiva|archive|issues?)/\d+[-/]\d{4}/\d+/?$", re.I),
        re.compile(r"/articles?/(?:[^/?#]+/){1,4}[^/?#]{4,}/?$", re.I),
        re.compile(r"/article[s]?/[^/?#]{8,}", re.I),
        re.compile(r"/\d{4}/\d{2,}/?$", re.I),
        re.compile(r"/archive/volume-\d+-issue-\d+/[^/?#]+", re.I),
        re.compile(r"/en/[^/?#]+-\d+", re.I),
    )

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        found = super().seed_listing_urls(start_url, soup)
        # Prioritize concrete issue pages before generic archive/language switchers.
        return sorted(
            found,
            key=lambda u: 0 if re.search(
                r"/archive/volume-\d+-issue-\d+|/[a-z]{2}/(?:arhiva|archive)/\d+[-/]\d{4}/?$|/issues/[^/?#]+/\d+/\d+/?$",
                u,
                re.I,
            ) else 1,
        )

    def discover_articles(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        found = super().discover_articles(soup, page_url)
        return found

    def extract_inline_cards(self, soup: BeautifulSoup, page_url: str) -> list[dict[str, Any]]:
        return extract_inline_article_cards(soup, page_url)


class NextJsDirectArticleAdapter(BaseCustomArchiveAdapter):
    """For Next.js SSR journal sites (#15 ReseaPro Journals)."""

    name = "nextjs_direct_article"
    archive_pattern = "NEXTJS_SSR_ARCHIVE"
    article_patterns = (
        re.compile(r"/journals/[^/]+/archive/[a-z0-9][a-z0-9-]{12,}/?$", re.I),
    )
    listing_patterns = (
        re.compile(r"/journals/[^/]+/archive/?$", re.I),
        re.compile(r"/journals/[^/]+/articles-in-press/?$", re.I),
    )
    pdf_patterns = (re.compile(r"/fulltext\.pdf$", re.I),)


class SpaScholasticaReuseAdapter(BaseCustomArchiveAdapter):
    """Directly reuses existing ``ScholasticaAdapter`` for Scholastica-hosted custom domains (#5 najp.us)."""

    name = "spa_scholastica_reuse"
    archive_pattern = "SCHOLASTICA_SPA"
    requires_js_rendering = True

    def __init__(self):
        self._delegate = ScholasticaAdapter()

    def seed_listing_urls(self, start_url: str, soup: BeautifulSoup | None = None) -> list[str]:
        return self._delegate.seed_listing_urls(start_url, soup)

    def is_article_url(self, url: str) -> bool:
        return self._delegate.is_article_url(url)

    def discover_articles(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return self._delegate.discover_articles(soup, page_url)

    def discover_listings(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        return self._delegate.discover_listings(soup, page_url)

    def discover_pdfs(self, soup: BeautifulSoup, article_url: str) -> list[str]:
        return self._delegate.discover_pdfs(soup, article_url)

    def discover_xmls(self, soup: BeautifulSoup, article_url: str) -> list[str]:
        return self._delegate.discover_xmls(soup, article_url)


class GenericCustomArchiveAdapter(BaseCustomArchiveAdapter):
    name = "generic_custom"
    archive_pattern = "GENERIC_ARCHIVE"

    def discover_articles(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        # On generic archive/issue pages that already expose multiple direct article PDFs
        # or concrete issue links (e.g., mixed HTML+PDF archives like hippocampus.de),
        # avoid treating arbitrary nav/shop/publisher links as HTML article pages.
        direct_pdfs = discover_direct_pdf_entries(soup, page_url)
        if len(direct_pdfs) >= 3:
            return []
        self_canon = canonicalize_url(page_url)
        issue_links = [
            u for u in discover_archive_links(soup, page_url)
            if canonicalize_url(u) != self_canon
            and not urlparse(u).path.lower().endswith(".pdf")
            and re.search(r"(?:/\d{4}-\d+(?:\.\d+)?\.html?$|/issue[s]?/\d+|issueid=\d+)", u, re.I)
        ]
        if len(deduplicate_urls(issue_links)) >= 3:
            return []
        return super().discover_articles(soup, page_url)


CUSTOM_ADAPTER_REGISTRY: dict[str, BaseCustomArchiveAdapter] = {
    "direct_pdf_table": DirectPdfTableAdapter(),
    "wordpress_journal": WordPressJournalAdapter(),
    "php_query_archive": PhpQueryArchiveAdapter(),
    "custom_card_archive": CustomCardArchiveAdapter(),
    "nextjs_direct_article": NextJsDirectArticleAdapter(),
    "spa_scholastica_reuse": SpaScholasticaReuseAdapter(),
    "generic_custom": GenericCustomArchiveAdapter(),
}


def identify_custom_archive(
    url: str,
    html_text: str = "",
    headers: dict[str, str] | None = None,
    soup: BeautifulSoup | None = None,
) -> dict[str, Any]:
    """Classify a custom HTML/PHP archive website with confidence and signals."""
    host = urlparse(url or "").netloc.lower()
    low = (html_text or "")[:120000].lower()
    hdrs = {k.lower(): str(v).lower() for k, v in (headers or {}).items()}
    signals: list[str] = []

    def _out(tech: str, adapter: str, pattern: str, conf: float) -> dict[str, Any]:
        return {
            "technology": tech,
            "adapter": adapter,
            "archive_pattern": pattern,
            "confidence": round(min(0.99, conf), 3),
            "signals": signals,
            "checked_url": url,
        }

    # Known domain/platform fingerprints from Stage 2 verified analysis.
    if "najp.us" in host or ("scholastica" in low and "journal-website" in low):
        signals.append("sig:scholastica_spa")
        return _out("SCHOLASTICA_ANGULAR_SPA", "spa_scholastica_reuse", "SCHOLASTICA_SPA", 0.96)
    if "reseaprojournals.com" in host or "next.js" in hdrs.get("x-powered-by", ""):
        signals.append("sig:nextjs_ssr")
        return _out("NEXTJS_SSR", "nextjs_direct_article", "NEXTJS_SSR_ARCHIVE", 0.94)
    if "czasopisma.pan.pl" in host or "dlibra" in low:
        signals.append("sig:dlibra_pdf_archive")
        return _out("DLIBRA_ARCHIVE", "direct_pdf_table", "DIRECT_PDF_TABLE", 0.95)
    if "tqmp.org" in host:
        signals.append("domain:tqmp.org")
        return _out("STATIC_HTML_TABLE", "direct_pdf_table", "DIRECT_PDF_TABLE", 0.95)
    if "ojafr.ir" in host or "joomla! 1.5" in low:
        signals.append("sig:joomla_1_5_pdf_table")
        return _out("JOOMLA_PHP_TABLE", "direct_pdf_table", "DIRECT_PDF_TABLE", 0.92)
    if "japsonline.com" in host or "southsudanmedicaljournal.com" in host or "pediatriconcall.com" in host:
        signals.append("domain:php_or_asp_archive")
        tech = "ASPNET_TABLE" if "pediatriconcall.com" in host else "PHP_ARCHIVE"
        return _out(tech, "php_query_archive", "PHP_OR_ASP_QUERY_ARCHIVE", 0.92)
    if any(d in host for d in ("ajns.paans.org", "mppt.hu", "foodchemistryjournal.com", "reesme.com")):
        signals.append("domain:wordpress_journal")
        return _out("WORDPRESS", "wordpress_journal", "WORDPRESS_ARCHIVE", 0.92)
    if any(d in host for d in ("aucpp.ro", "insights.eaipp.org", "journal.psyntegra.com", "jelsciences.com", "neuralpress.org")):
        signals.append("domain:custom_card_cms")
        return _out("CUSTOM_CMS", "custom_card_archive", "CUSTOM_CARD_ARCHIVE", 0.88)
    if "sucuri" in hdrs.get("server", ""):
        signals.append("sig:sucuri_waf")
        return _out("SUCURI_PROTECTED", "generic_custom", "GENERIC_ARCHIVE", 0.90)

    # Generic structural detection for unfamiliar websites.
    if "wp-content" in low or "wp-includes" in low:
        signals.append("sig:wordpress")
        return _out("WORDPRESS", "wordpress_journal", "WORDPRESS_ARCHIVE", 0.78)
    if ".php" in urlparse(url or "").path.lower() or "php" in hdrs.get("x-powered-by", ""):
        signals.append("sig:php")
        return _out("PHP_CUSTOM", "php_query_archive", "PHP_OR_ASP_QUERY_ARCHIVE", 0.70)
    if soup is not None and soup.find("table") and len(discover_direct_pdf_entries(soup, url)) >= 2:
        # Mixed archive indexes (e.g. hippocampus.de) publish a few giant issue PDFs
        # alongside many HTML issue pages. Traverse the HTML issue pages instead of
        # classifying the entire index as a flat direct-PDF table.
        self_canon = canonicalize_url(url)
        issue_links = [
            u for u in discover_archive_links(soup, url)
            if canonicalize_url(u) != self_canon
            and not urlparse(u).path.lower().endswith(".pdf")
            and re.search(r"(?:/\d{4}-\d+(?:\.\d+)?\.html?$|/issue[s]?/\d+|issueid=\d+|/vol(?:ume)?[-_/\d])", u, re.I)
        ]
        if len(deduplicate_urls(issue_links)) >= 3:
            signals.append("sig:mixed_archive_with_issue_links")
            return _out("MIXED_HTML_ISSUE_ARCHIVE", "generic_custom", "GENERIC_ARCHIVE", 0.80)
        signals.append("sig:table_with_pdfs")
        return _out("STATIC_HTML_TABLE", "direct_pdf_table", "DIRECT_PDF_TABLE", 0.75)
    return _out("UNKNOWN", "generic_custom", "GENERIC_ARCHIVE", 0.30)


def get_custom_adapter(identification: dict[str, Any] | str) -> BaseCustomArchiveAdapter:
    if isinstance(identification, str):
        return CUSTOM_ADAPTER_REGISTRY.get(identification, CUSTOM_ADAPTER_REGISTRY["generic_custom"])
    key = (identification or {}).get("adapter") or "generic_custom"
    return CUSTOM_ADAPTER_REGISTRY.get(key, CUSTOM_ADAPTER_REGISTRY["generic_custom"])
