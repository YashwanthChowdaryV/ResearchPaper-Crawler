"""Reusable multi-publisher async crawler compatible with feature/publisher-extractor.

Completely isolated from ``app/ojs.py`` behavior. Respects access restrictions:
never bypasses Cloudflare, CAPTCHA, or WAF protections.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.firebase_store import store
from app.pdf_guard import PdfTooLargeError, run_pdf_task_async, stream_download_pdf_bytes
from app.publisher_adapters import get_adapter, identify_publisher_platform
from app.publisher_discovery import canonicalize_url, deduplicate_urls
from app.publisher_parser import parse_publisher_article
from app.publisher_profiles import default_publisher_profile_store
from app.publisher_public_sources import (
    fetch_crossref_journal_works,
    fetch_europe_pmc_articles,
    fetch_oai_pmh_records,
    fetch_plos_articles,
    record_matches_journal_identity,
)

# Journal-scoped public API fallback specifications (never keyed by platform family!).
# Prevents a blocked journal from silently inheriting another journal's ISSN/DOI prefix.
_JOURNAL_FALLBACK_SPECS: tuple[dict[str, str], ...] = (
    {
        "host": "econtent.hogrefe.com",
        "path_prefix": "/loi/epo",
        "issn": "1016-9040",
        "expected_issn": "1016-9040",
        "expected_container_title": "European Psychologist",
    },
    {
        "host": "ingentaconnect.com",
        "path_prefix": "/content/napicu/jpic",
        "issn": "1742-6464",
        "expected_issn": "1742-6464",
        "expected_container_title": "Journal of Psychiatric Intensive Care",
    },
    {
        "host": "scholarlypublishingcollective.org",
        "path_prefix": "/amhca/jmhc",
        "prefix": "10.17744",
        "expected_container_title": "Journal of Mental Health Counseling",
    },
    {
        "host": "neurology.org",
        "exact_host": "true",
        "path_prefix": "/",
        "allowed_paths": "/|/loi/wnl|/toc/wnl|/content/wnl",
        "issn": "0028-3878",
        "expected_issn": "0028-3878",
        "expected_container_title": "Neurology",
    },
    {
        "host": "medwinpublishers.com",
        "path_prefix": "/journals/act",
        "prefix": "10.23880",
        "expected_doi_prefix": "10.23880/act",
    },
    {
        "host": "thejns.org",
        "path_prefix": "/caselessons",
        "query_title": "Journal of Neurosurgery Case Lessons",
        "expected_container_title": "Journal of Neurosurgery: Case Lessons",
    },
)

_ISSN_EXTRACT_RE = re.compile(r"\b(\d{4}-\d{3}[\dXx])\b")


def extract_journal_identity_from_html(html_text: str | None) -> dict[str, str]:
    """Extract trustworthy journal-level ISSN / title meta tags when present."""
    if not html_text or detect_anti_bot_challenge(html_text):
        return {}
    soup = BeautifulSoup(html_text[:80000], "lxml")
    found_issn = None
    for meta_name in ("citation_issn", "prism.issn", "prism.eissn", "dc.identifier"):
        for tag in soup.find_all("meta", attrs={"name": re.compile(f"^{re.escape(meta_name)}$", re.I)}):
            val = (tag.get("content") or "").strip()
            if not val:
                continue
            if meta_name == "dc.identifier" and "issn" not in val.lower() and not re.fullmatch(r"\d{4}-\d{3}[\dXx]", val):
                continue
            m = _ISSN_EXTRACT_RE.search(val)
            if m:
                found_issn = m.group(1).upper()
                break
        if found_issn:
            break
    if not found_issn:
        return {}
    spec: dict[str, str] = {
        "issn": found_issn,
        "expected_issn": found_issn,
        "source": "html_meta_issn",
    }
    title_tag = soup.find("meta", attrs={"name": re.compile(r"^citation_journal_title$", re.I)})
    if title_tag and (title_tag.get("content") or "").strip():
        spec["expected_container_title"] = (title_tag.get("content") or "").strip()
    return spec


def resolve_journal_fallback_spec(start_url: str, html_text: str | None = None) -> dict[str, str] | None:
    """Resolve a Crossref/EPMC fallback spec strictly for the *requested* journal.

    Returns ``None`` whenever journal identity cannot be established safely
    (never falls back to another journal sharing the same platform family).
    """
    parsed = urlparse((start_url or "").strip())
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = (parsed.path or "/").lower().rstrip("/") or "/"

    for spec in _JOURNAL_FALLBACK_SPECS:
        target_host = spec["host"].lower().removeprefix("www.")
        host_match = (host == target_host) if spec.get("exact_host") == "true" else (host == target_host or host.endswith(f".{target_host}"))
        if not host_match:
            continue

        allowed_paths = spec.get("allowed_paths")
        if allowed_paths:
            prefixes = [p.strip().lower().rstrip("/") or "/" for p in allowed_paths.split("|")]
            if not any(path == p or (p != "/" and path.startswith(p + "/")) for p in prefixes):
                continue
        else:
            p_pref = (spec.get("path_prefix") or "/").lower().rstrip("/") or "/"
            if p_pref != "/" and not (path == p_pref or path.startswith(p_pref + "/")):
                continue

        out = dict(spec)
        out.setdefault("source", "journal_url_map")
        return out

    meta_spec = extract_journal_identity_from_html(html_text)
    if meta_spec:
        return meta_spec
    return None

_EPMC_FALLBACK_QUERIES: dict[str, str] = {
    "CUREUS": 'JOURNAL:"Cureus" AND OPEN_ACCESS:Y',
    "SPRINGER_NATURE_BMC": 'JOURNAL:"BMC medicine" AND OPEN_ACCESS:Y',
}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

_ANTI_BOT_RE = re.compile(
    r"just a moment\.\.\.|challenges\.cloudflare\.com|cf-browser-verification|"
    r"g-recaptcha|hcaptcha\.com/1/api\.js|making sure you['’]re not a bot|anubis_challenge",
    re.I,
)


def detect_anti_bot_challenge(html_text: str | None) -> str | None:
    if not html_text:
        return None
    m = _ANTI_BOT_RE.search(html_text[:25000])
    if not m:
        return None
    hit = m.group(0).lower()
    if "cloudflare" in hit or "just a moment" in hit or "cf-browser" in hit:
        return "cloudflare_challenge"
    if "anubis" in hit or "not a bot" in hit:
        return "anubis_pow"
    return "captcha_gate"


def classify_failure(error: Any = None, status_code: int | None = None, html: str | None = None) -> str:
    if html and detect_anti_bot_challenge(html):
        return "ANTI_BOT_CHALLENGE"
    if status_code is not None:
        if status_code == 429:
            return "RATE_LIMITED"
        if status_code in (401, 403):
            return "HTTP_403_BLOCKED"
        if status_code == 503:
            return "HTTP_503_UNAVAILABLE"
        if 400 <= status_code < 500:
            return "HTTP_4XX"
        if 500 <= status_code < 600:
            return "HTTP_5XX"
    text = str(error or "").lower()
    if isinstance(error, httpx.TimeoutException) or "timeout" in text:
        return "TIMEOUT"
    if "getaddrinfo" in text or "dns" in text:
        return "DNS_ERROR"
    if "ssl" in text or "certificate_verify_failed" in text:
        return "SSL_ERROR"
    if "connect" in text:
        return "CONNECTION_ERROR"
    return "UNKNOWN_ERROR"


def _retry_after_seconds(resp: httpx.Response, default_wait: float) -> float:
    raw = (resp.headers.get("retry-after") or "").strip()
    if raw.isdigit():
        return min(12.0, max(1.0, float(raw)))
    return min(12.0, max(0.5, default_wait))


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


class PublisherCrawler:
    """Async crawler supporting multiple publishing platforms via adapters."""

    def __init__(self, timeout_seconds: float | None = None, delay_seconds: float | None = None):
        self.timeout = timeout_seconds if timeout_seconds is not None else settings.request_timeout_seconds
        self.delay = delay_seconds if delay_seconds is not None else max(1.0, settings.request_delay_seconds)
        self.client: httpx.AsyncClient | None = None
        self._js_engine: Any = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=self.timeout, follow_redirects=True)
        return self

    async def __aexit__(self, *args):
        try:
            if self._js_engine is not None:
                await self._js_engine.close()
                self._js_engine = None
        finally:
            if self.client:
                await self.client.aclose()

    async def _get(self, url: str) -> httpx.Response:
        assert self.client is not None
        for attempt in range(3):
            try:
                await asyncio.sleep(self.delay)
                resp = await self.client.get(url)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    wait_s = _retry_after_seconds(resp, float(2 ** attempt)) if resp.status_code in (429, 503) else float(2 ** attempt)
                    await asyncio.sleep(wait_s)
                    continue
                return resp
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 2:
                    raise
                await asyncio.sleep(2 ** attempt)
        raise RuntimeError(f"Failed after retries: {url}")

    async def _render_js_page(
        self,
        url: str,
        *,
        wait_selector: str | None = None,
        wait_ms: int = 800,
        diagnostics: dict[str, Any] | None = None,
    ) -> str | None:
        """Render a client-side SPA page via the shared ``JsBrowserEngine``.

        Reuses one headless Chromium instance per crawl, uses ``domcontentloaded``
        with bounded selector/content waits (never ``networkidle``), handles
        ``TargetClosedError`` safely, and records structured diagnostics instead
        of swallowing exceptions silently. Never used to bypass anti-bot gates.
        """
        from app.js_browser_engine import JsBrowserEngine

        if self._js_engine is None:
            self._js_engine = JsBrowserEngine(
                timeout_seconds=min(float(self.timeout), 30.0),
                user_agent=DEFAULT_HEADERS["User-Agent"],
                headless=True,
            )

        try:
            res = await self._js_engine.render_page(
                url,
                wait_selector=wait_selector,
                wait_ms=wait_ms,
                scroll_count=0,
                capture_json=False,
            )
        except Exception as exc:
            err_name = type(exc).__name__
            fcat = "TARGET_CLOSED" if "TargetClosed" in err_name else classify_failure(error=exc)
            if diagnostics is not None:
                diagnostics.setdefault("errors", []).append({
                    "phase": "js_render",
                    "url": url,
                    "error": f"{err_name}: {str(exc)[:220]}",
                    "failure_category": fcat,
                })
                diagnostics["js_render_failures"] = diagnostics.get("js_render_failures", 0) + 1
            return None

        if res.restriction:
            if diagnostics is not None:
                diagnostics["failure_category"] = diagnostics.get("failure_category") or "ANTI_BOT_CHALLENGE"
                diagnostics.setdefault("errors", []).append({
                    "phase": "js_render",
                    "url": res.final_url or url,
                    "challenge": res.restriction,
                    "failure_category": "ANTI_BOT_CHALLENGE",
                })
            return None

        if res.error:
            if diagnostics is not None:
                diagnostics.setdefault("errors", []).append({
                    "phase": "js_render",
                    "url": res.final_url or url,
                    "error": res.error,
                    "failure_category": res.error_type or "BROWSER_ERROR",
                })
                diagnostics["js_render_failures"] = diagnostics.get("js_render_failures", 0) + 1
            return None

        if not (res.html or "").strip():
            if diagnostics is not None:
                diagnostics.setdefault("errors", []).append({
                    "phase": "js_render",
                    "url": res.final_url or url,
                    "error": "Empty HTML content returned after JS rendering",
                    "failure_category": "EMPTY_RENDERED_CONTENT",
                })
                diagnostics["js_render_failures"] = diagnostics.get("js_render_failures", 0) + 1
            return None

        return res.html

    async def _download_pdf(self, pdf_url: str, output_dir: Path) -> dict[str, Any] | None:
        assert self.client is not None
        await asyncio.sleep(self.delay)
        content, status_code, final_url, _headers = await stream_download_pdf_bytes(
            self.client,
            pdf_url,
            max_bytes=int(settings.max_pdf_bytes),
            timeout=self.timeout,
            retries=2,
            follow_redirects=True,
        )
        if status_code != 200 or b"%PDF-" not in content[:1024]:
            return None
        digest = hashlib.sha256(content).hexdigest()
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / f"{digest}.pdf"
        if not path.exists():
            path.write_bytes(content)
        return {"path": path, "sha256": digest, "final_url": final_url, "size_bytes": len(content)}

    async def _try_public_api_fallback(
        self,
        start_url: str,
        identification: dict[str, Any],
        adapter_name: str,
        keyword: str,
        max_pdfs: int,
        diagnostics: dict[str, Any],
        home_html: str | None = None,
    ) -> dict[str, Any] | None:
        """Use permitted official public APIs/OAI-PMH when direct pages are gated."""
        platform_name = identification.get("platform") or "UNKNOWN"
        host = urlparse(start_url).netloc.lower()
        limit = max(1, int(max_pdfs))

        try:
            if platform_name == "PLOS":
                q = f"title:{keyword.strip()}" if keyword and keyword.strip() else "title:research"
                data = await asyncio.to_thread(fetch_plos_articles, q, limit, True)
                recs = data.get("records") or []
                if recs:
                    is_full = any(r.get("source_strategy") == "PLOS_API_JATS_XML" for r in recs)
                    return self._format_fallback_result(
                        start_url, identification, adapter_name, recs,
                        diagnostics, "FULL_EXTRACTION" if is_full else "METADATA_ONLY",
                        recs[0].get("source_strategy") or "PLOS_SEARCH_API",
                        discovered_count=data.get("hit_count", len(recs)),
                    )

            if platform_name == "OJS_2X" and "viamedica.pl" in host:
                # Derive /{journal}/oai from /{journal}/issue/archive
                m = re.match(r"^(https?://[^/]+/[^/?#]+)", start_url, re.I)
                if m:
                    oai_url = m.group(1) + "/oai"
                    data = await asyncio.to_thread(fetch_oai_pmh_records, oai_url, limit)
                    recs = data.get("records") or []
                    if recs:
                        return self._format_fallback_result(
                            start_url, identification, adapter_name, recs,
                            diagnostics, "PARTIAL_EXTRACTION", "OAI_PMH_DC",
                            discovered_count=len(recs),
                        )

            if platform_name in _EPMC_FALLBACK_QUERIES:
                q = _EPMC_FALLBACK_QUERIES[platform_name]
                if keyword and keyword.strip():
                    q = f"({q}) AND {keyword.strip()}"
                data = await asyncio.to_thread(fetch_europe_pmc_articles, q, limit, True)
                recs = data.get("records") or []
                if recs:
                    is_full = any(r.get("source_strategy") == "EUROPE_PMC_JATS_XML" for r in recs)
                    return self._format_fallback_result(
                        start_url, identification, adapter_name, recs,
                        diagnostics, "FULL_EXTRACTION" if is_full else "METADATA_ONLY",
                        recs[0].get("source_strategy") or "EUROPE_PMC_METADATA",
                        discovered_count=data.get("hit_count", len(recs)),
                    )

            spec = resolve_journal_fallback_spec(start_url, home_html)
            if spec is not None:
                # Prefer official ISSN-scoped Europe PMC OA + NCBI EFetch JATS XML when available
                # because Crossref Works API never exposes author email addresses.
                if spec.get("issn"):
                    try:
                        from app.js_api_discovery import fetch_public_journal_api_fallback

                        epmc_fb = await asyncio.to_thread(
                            fetch_public_journal_api_fallback,
                            spec["issn"],
                            keyword or "",
                            limit,
                            True,
                        )
                        epmc_recs = epmc_fb.get("records") or []
                        if epmc_recs and epmc_fb.get("mode") == "europe_pmc":
                            has_jats = any(r.get("source_strategy") == "EUROPE_PMC_JATS_XML" for r in epmc_recs)
                            has_emails = any(
                                isinstance(a, dict) and a.get("email")
                                for r in epmc_recs for a in (r.get("authors") or [])
                            )
                            return self._format_fallback_result(
                                start_url, identification, adapter_name, epmc_recs,
                                diagnostics,
                                "FULL_EXTRACTION" if (has_jats and has_emails) else "METADATA_ONLY",
                                "EUROPE_PMC_JATS_XML" if has_jats else "EUROPE_PMC_METADATA",
                                discovered_count=int(epmc_fb.get("hit_count") or len(epmc_recs)),
                            )
                    except Exception:
                        pass
                data = await asyncio.to_thread(
                    fetch_crossref_journal_works,
                    spec.get("issn"),
                    spec.get("prefix"),
                    spec.get("query_title"),
                    limit,
                    25.0,
                    spec.get("expected_issn") or spec.get("issn"),
                    spec.get("expected_doi_prefix"),
                    spec.get("expected_container_title"),
                )
                rejected = int(data.get("rejected_count") or 0)
                if rejected:
                    diagnostics["crossref_identity_rejected"] = diagnostics.get("crossref_identity_rejected", 0) + rejected
                raw_recs = data.get("records") or []
                # Defense-in-depth identity check before accepting fallback records.
                recs = [
                    r for r in raw_recs
                    if record_matches_journal_identity(
                        r,
                        expected_issn=spec.get("expected_issn") or spec.get("issn"),
                        expected_doi_prefix=spec.get("expected_doi_prefix"),
                        expected_container_title=spec.get("expected_container_title"),
                        require_positive_match=bool(spec.get("prefix") or spec.get("query_title")),
                    )
                ]
                if recs:
                    return self._format_fallback_result(
                        start_url, identification, adapter_name, recs,
                        diagnostics, "METADATA_ONLY", "CROSSREF_METADATA",
                        discovered_count=data.get("total_results", len(recs)),
                    )
                diagnostics["errors"].append({
                    "phase": "public_api_fallback",
                    "url": start_url,
                    "error": "CROSSREF_NO_IDENTITY_VERIFIED_RECORDS",
                    "failure_category": "FALLBACK_IDENTITY_UNVERIFIED",
                })
            elif platform_name in ("ATYPON_LITERATUM", "INGENTA", "SILVERCHAIR", "AAN_NEUROLOGY", "MEDWIN", "JNS"):
                diagnostics["errors"].append({
                    "phase": "public_api_fallback",
                    "url": start_url,
                    "error": f"No verified journal-level fallback spec for {start_url} (refusing cross-journal substitution)",
                    "failure_category": "FALLBACK_IDENTITY_UNKNOWN",
                })
        except Exception as exc:
            diagnostics["errors"].append({
                "phase": "public_api_fallback",
                "url": start_url,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            })
        return None

    def _format_fallback_result(
        self,
        start_url: str,
        identification: dict[str, Any],
        adapter_name: str,
        records: list[dict[str, Any]],
        diagnostics: dict[str, Any],
        support_status: str,
        source_strategy: str,
        discovered_count: int,
    ) -> dict[str, Any]:
        diagnostics["valid_titles"] = sum(1 for r in records if r.get("title"))
        diagnostics["valid_authors"] = sum(len(r.get("authors") or []) for r in records)
        diagnostics["emails_found"] = sum(len(r.get("emails") or []) for r in records)
        diagnostics["emails_matched"] = sum(
            1 for r in records for a in (r.get("authors") or []) if isinstance(a, dict) and a.get("email")
        )
        diagnostics["source_strategy"] = source_strategy
        return {
            "platform": "publisher",
            "support_status": support_status,
            "source_strategy": source_strategy,
            "journal": {
                "start_url": start_url,
                "resolved_url": start_url,
                "platform_detection": identification,
                "updated_at": _utcnow(),
            },
            "adapter_used": adapter_name,
            "discovered_article_count": discovered_count,
            "matching_pdf_count": len(records),
            "diagnostics": diagnostics,
            "results": records,
        }

    async def crawl(
        self,
        start_url: str,
        keyword: str = "",
        job_id: str = "",
        max_pages: int = 2,
        max_pdfs: int = 5,
        persist_to_firestore: bool = True,
        download_pdfs: bool = True,
        enable_public_api_fallback: bool = True,
    ) -> dict[str, Any]:
        diagnostics: dict[str, Any] = {
            "pages_fetched": 0,
            "article_pages_opened": 0,
            "pdf_candidates_found": 0,
            "pdf_downloaded": 0,
            "invalid_or_failed_pdfs": 0,
            "keyword_matches": 0,
            "valid_titles": 0,
            "valid_authors": 0,
            "emails_found": 0,
            "emails_matched": 0,
            "firebase_saved": 0,
            "failure_category": None,
            "errors": [],
        }

        try:
            home_resp = await self._get(start_url)
            diagnostics["pages_fetched"] += 1
        except Exception as exc:
            fcat = classify_failure(error=exc)
            diagnostics["failure_category"] = fcat
            diagnostics["errors"].append({"url": start_url, "error": str(exc)[:250], "failure_category": fcat})
            return self._empty_result(start_url, "UNKNOWN", "generic", diagnostics)

        home_html = home_resp.text or ""
        home_url = str(home_resp.url)
        home_soup = BeautifulSoup(home_html, "lxml")
        identification = identify_publisher_platform(home_url, home_html, home_soup)
        if identification.get("platform") == "UNKNOWN" and home_url != start_url:
            start_ident = identify_publisher_platform(start_url, "", None)
            if start_ident.get("platform") != "UNKNOWN":
                identification = start_ident
        adapter = get_adapter(identification)

        challenge = detect_anti_bot_challenge(home_html) or adapter.detect_access_gate(home_url, home_html)
        if challenge or home_resp.status_code in (401, 403, 503):
            fcat = "ANTI_BOT_CHALLENGE" if challenge else classify_failure(status_code=home_resp.status_code)
            diagnostics["failure_category"] = fcat
            diagnostics["errors"].append({
                "url": home_url,
                "status_code": home_resp.status_code,
                "challenge": challenge,
                "failure_category": fcat,
            })
            if enable_public_api_fallback:
                fb = await self._try_public_api_fallback(
                    home_url, identification, adapter.name, keyword, max_pdfs, diagnostics, home_html=home_html
                )
                if fb is not None:
                    return fb
            return self._empty_result(start_url, identification["platform"], adapter.name, diagnostics, identification)

        if adapter.requires_js_rendering:
            rendered = await self._render_js_page(
                home_url,
                wait_selector=getattr(adapter, "wait_selector", None),
                diagnostics=diagnostics,
            )
            if rendered and not detect_anti_bot_challenge(rendered):
                home_html = rendered
                home_soup = BeautifulSoup(home_html, "lxml")

        article_urls: list[str] = []
        if adapter.is_article_url(home_url):
            article_urls.append(canonicalize_url(home_url))
        else:
            article_urls.extend(adapter.discover_articles(home_soup, home_url))

        listing_queue = adapter.seed_listing_urls(home_url, home_soup)
        seen_listings: set[str] = {canonicalize_url(home_url)}
        pages_opened = 1
        pages_budget = max(1, int(max_pages))

        while listing_queue and pages_opened < pages_budget and len(article_urls) < max(1, max_pdfs) * 3:
            list_url = canonicalize_url(listing_queue.pop(0))
            if list_url in seen_listings:
                continue
            seen_listings.add(list_url)
            try:
                l_resp = await self._get(list_url)
                pages_opened += 1
                diagnostics["pages_fetched"] += 1
                if l_resp.status_code != 200:
                    continue
                l_html = l_resp.text or ""
                if detect_anti_bot_challenge(l_html):
                    diagnostics["failure_category"] = "ANTI_BOT_CHALLENGE"
                    break
                if adapter.requires_js_rendering:
                    rendered_l = await self._render_js_page(
                        str(l_resp.url),
                        wait_selector=getattr(adapter, "wait_selector", None),
                        diagnostics=diagnostics,
                    )
                    if rendered_l and not detect_anti_bot_challenge(rendered_l):
                        l_html = rendered_l
                l_soup = BeautifulSoup(l_html, "lxml")
                article_urls.extend(adapter.discover_articles(l_soup, str(l_resp.url)))
                # Prioritize discovered issue links over generic archive/nav pages.
                discovered_listings = adapter.discover_listings(l_soup, str(l_resp.url))
                for nxt in discovered_listings:
                    if nxt not in seen_listings and nxt not in listing_queue and len(listing_queue) < pages_budget * 4:
                        listing_queue.append(nxt)
                for pag in adapter.discover_pagination(l_soup, str(l_resp.url)):
                    if pag not in seen_listings and pag not in listing_queue and len(listing_queue) < pages_budget * 4:
                        listing_queue.append(pag)
            except Exception as exc:
                diagnostics["errors"].append({
                    "phase": "discovery",
                    "url": list_url,
                    "error": str(exc)[:200],
                    "failure_category": classify_failure(error=exc),
                })

        article_urls = deduplicate_urls(article_urls)
        if not article_urls:
            diagnostics["failure_category"] = diagnostics["failure_category"] or "NO_ARTICLES_FOUND"

        output_dir = Path(settings.local_data_dir) / "pdfs"
        results: list[dict[str, Any]] = []
        kw_low = (keyword or "").strip().casefold()
        max_pdf_limit = max(0, int(max_pdfs))
        seen_pdf_urls: set[str] = set()
        diagnostics.setdefault("pdfs_checked_no_keyword_match", 0)

        for art_url in article_urls:
            if len(results) >= max_pdf_limit:
                break
            if download_pdfs and diagnostics["pdf_downloaded"] >= max_pdf_limit:
                break
            try:
                art_resp = await self._get(art_url)
                diagnostics["article_pages_opened"] += 1
                art_html = art_resp.text or ""
                art_final_url = str(art_resp.url)
                gate = detect_anti_bot_challenge(art_html) or adapter.detect_access_gate(art_final_url, art_html)
                if gate or art_resp.status_code != 200:
                    fcat = gate or classify_failure(status_code=art_resp.status_code)
                    diagnostics["failure_category"] = diagnostics["failure_category"] or fcat
                    diagnostics["errors"].append({
                        "phase": "article_fetch",
                        "url": art_url,
                        "final_url": art_final_url,
                        "status_code": art_resp.status_code,
                        "challenge": gate,
                        "failure_category": fcat,
                    })
                    continue

                if adapter.requires_js_rendering:
                    rendered_art = await self._render_js_page(
                        art_final_url,
                        wait_selector=getattr(adapter, "wait_selector", None),
                        diagnostics=diagnostics,
                    )
                    if rendered_art and not detect_anti_bot_challenge(rendered_art):
                        art_html = rendered_art
                art_soup = BeautifulSoup(art_html, "lxml")

                xml_text = None
                xml_candidates = adapter.discover_xmls(art_soup, art_final_url)
                if xml_candidates:
                    try:
                        xr = await self._get(xml_candidates[0])
                        if xr.status_code == 200 and "<article" in (xr.text or "")[:1000]:
                            xml_text = xr.text
                    except Exception:
                        xml_text = None

                # Pre-filter using HTML/JATS metadata BEFORE downloading PDF to avoid wasted bandwidth/cap exhaustion.
                html_preview = parse_publisher_article(
                    article_url=canonicalize_url(art_final_url),
                    html_text=art_html,
                    jats_xml_text=xml_text,
                    pdf_path=None,
                    pdf_url=None,
                    dom_selectors=adapter.dom_selectors,
                    adapter_name=adapter.name,
                    platform_name=identification["platform"],
                )
                if kw_low and html_preview.get("title"):
                    preview_hay = " ".join([
                        html_preview.get("title") or "",
                        html_preview.get("abstract") or "",
                        " ".join(html_preview.get("keywords") or []),
                    ]).casefold()
                    has_rich_preview = bool(html_preview.get("abstract") or html_preview.get("keywords") or len(preview_hay) >= 120)
                    if has_rich_preview and kw_low not in preview_hay:
                        diagnostics["pdfs_checked_no_keyword_match"] += 1
                        continue

                pdf_info = None
                pdf_candidates = adapter.discover_pdfs(art_soup, art_final_url)
                diagnostics["pdf_candidates_found"] += len(pdf_candidates)
                if download_pdfs and pdf_candidates and diagnostics["pdf_downloaded"] < max_pdf_limit:
                    cand_pdf_url = canonicalize_url(pdf_candidates[0])
                    if cand_pdf_url not in seen_pdf_urls:
                        seen_pdf_urls.add(cand_pdf_url)
                        try:
                            pdf_info = await self._download_pdf(pdf_candidates[0], output_dir)
                            if pdf_info:
                                diagnostics["pdf_downloaded"] += 1
                            else:
                                diagnostics["invalid_or_failed_pdfs"] += 1
                        except PdfTooLargeError as exc:
                            diagnostics["pdf_too_large"] = diagnostics.get("pdf_too_large", 0) + 1
                            diagnostics["invalid_or_failed_pdfs"] += 1
                            diagnostics["errors"].append({
                                "phase": "pdf_download",
                                "url": pdf_candidates[0],
                                "error": str(exc)[:200],
                                "failure_category": "PDF_TOO_LARGE",
                            })
                        except Exception as exc:
                            diagnostics["invalid_or_failed_pdfs"] += 1
                            diagnostics["errors"].append({
                                "phase": "pdf_download",
                                "url": pdf_candidates[0],
                                "error": str(exc)[:200],
                                "failure_category": classify_failure(error=exc),
                            })

                if pdf_info is not None:
                    try:
                        parsed = await run_pdf_task_async(
                            parse_publisher_article,
                            article_url=canonicalize_url(art_final_url),
                            html_text=art_html,
                            jats_xml_text=xml_text,
                            pdf_path=pdf_info["path"],
                            pdf_url=pdf_info["final_url"],
                            dom_selectors=adapter.dom_selectors,
                            adapter_name=adapter.name,
                            platform_name=identification["platform"],
                            timeout=float(settings.pdf_processing_timeout_seconds),
                        )
                    except TimeoutError as exc:
                        diagnostics["pdf_timeouts"] = diagnostics.get("pdf_timeouts", 0) + 1
                        diagnostics["errors"].append({
                            "phase": "pdf_processing",
                            "url": pdf_info["final_url"],
                            "error": f"PDF_PROCESSING_TIMEOUT: {str(exc)[:180]}",
                            "failure_category": "TIMEOUT",
                        })
                        parsed = html_preview
                else:
                    parsed = html_preview
                parsed["pdf_downloaded"] = bool(pdf_info)

                if kw_low:
                    hay = " ".join([
                        parsed.get("title") or "",
                        parsed.get("abstract") or "",
                        " ".join(parsed.get("keywords") or []),
                    ]).casefold()
                    if kw_low not in hay:
                        diagnostics["pdfs_checked_no_keyword_match"] += 1
                        continue
                    diagnostics["keyword_matches"] += 1

                if parsed.get("title"):
                    diagnostics["valid_titles"] += 1
                diagnostics["valid_authors"] += len(parsed.get("authors") or [])
                diagnostics["emails_found"] += len(parsed.get("emails") or [])
                diagnostics["emails_matched"] += sum(1 for a in (parsed.get("authors") or []) if a.get("email"))
                results.append(parsed)

                if persist_to_firestore and pdf_info:
                    try:
                        article_id = _stable_id(parsed["article_url"])
                        journal_id = _stable_id(urlparse(start_url).netloc.lower())
                        store.save_pdf_and_records(
                            pdf_info["path"],
                            {
                                "pdf_id": pdf_info["sha256"],
                                "article_id": article_id,
                                "source_pdf_url": pdf_info["final_url"],
                                "sha256": pdf_info["sha256"],
                                "size_bytes": pdf_info["size_bytes"],
                                "platform": "publisher",
                                "downloaded_at": _utcnow(),
                            },
                            {
                                "article_id": article_id,
                                "journal_id": journal_id,
                                "article_url": parsed["article_url"],
                                "pdf_id": pdf_info["sha256"],
                                "platform": "publisher",
                                "publisher_platform": parsed["publisher_platform"],
                                "adapter_used": parsed["adapter_used"],
                                "title": parsed["title"],
                                "title_source": parsed["title_source"],
                                "doi": parsed["doi"],
                                "keyword": keyword,
                                "publication_year": parsed["publication_year"],
                                "author_source": parsed["author_source"],
                                "emails": parsed["emails"],
                                "email_source": parsed["email_source"],
                                "unassigned_emails": parsed["unassigned_emails"],
                                "editorial_emails": parsed["editorial_emails"],
                                "title_confidence": parsed["title_confidence"],
                                "author_confidence": parsed["author_confidence"],
                                "email_confidence": parsed["email_confidence"],
                                "review_flags": parsed["review_flags"],
                                "evidence_trace": parsed["evidence_trace"],
                                "extraction_trace": parsed["extraction_trace"],
                                "created_at": _utcnow(),
                            },
                            parsed["authors"],
                            [{"field": "extraction_trace", **parsed["extraction_trace"]}],
                        )
                        diagnostics["firebase_saved"] += 1
                    except Exception as exc:
                        diagnostics["errors"].append({
                            "phase": "firebase_save",
                            "url": parsed["article_url"],
                            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                        })

            except Exception as exc:
                diagnostics["errors"].append({
                    "phase": "article_processing",
                    "url": art_url,
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                    "failure_category": classify_failure(error=exc),
                })

        # If article fetches were gated (e.g. Via Medica /bc.php), try public OAI-PMH fallback.
        if (
            not results
            and enable_public_api_fallback
            and diagnostics.get("failure_category")
            in {"BROWSER_VERIFICATION_GATE", "ANTI_BOT_CHALLENGE", "HTTP_403_BLOCKED", "NO_ARTICLES_FOUND"}
        ):
            fb = await self._try_public_api_fallback(
                home_url, identification, adapter.name, keyword, max_pdfs, diagnostics, home_html=home_html
            )
            if fb is not None:
                return fb

        try:
            default_publisher_profile_store.record_observation(
                url=home_url,
                platform=identification["platform"],
                title_source=results[0].get("title_source") if results else None,
                author_source=results[0].get("author_source") if results else None,
                email_source=results[0].get("email_source") if results else None,
                succeeded=bool(results and any(r.get("title") for r in results)),
                failure_category=diagnostics.get("failure_category"),
            )
        except Exception:
            pass

        support_status = (
            "FULL_EXTRACTION" if (results and any(r.get("title") and r.get("authors") for r in results))
            else ("PARTIAL_EXTRACTION" if results else ("BLOCKED" if diagnostics.get("failure_category") else "UNAVAILABLE"))
        )
        return {
            "platform": "publisher",
            "support_status": support_status,
            "source_strategy": results[0].get("title_source") if results else None,
            "journal": {
                "start_url": start_url,
                "resolved_url": home_url,
                "platform_detection": identification,
                "updated_at": _utcnow(),
            },
            "adapter_used": adapter.name,
            "discovered_article_count": len(article_urls),
            "matching_pdf_count": len(results),
            "diagnostics": diagnostics,
            "results": results,
        }

    @staticmethod
    def _empty_result(
        start_url: str,
        platform_name: str,
        adapter_name: str,
        diagnostics: dict[str, Any],
        identification: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "platform": "publisher",
            "journal": {
                "start_url": start_url,
                "resolved_url": start_url,
                "platform_detection": identification or {
                    "platform": platform_name,
                    "adapter": adapter_name,
                    "confidence": 0.0,
                    "signals": [],
                },
                "updated_at": _utcnow(),
            },
            "adapter_used": adapter_name,
            "discovered_article_count": 0,
            "matching_pdf_count": 0,
            "diagnostics": diagnostics,
            "results": [],
        }
