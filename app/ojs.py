import asyncio
import hashlib
import json
import re
import uuid
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse, urlencode, parse_qsl, unquote
from typing import Any

import fitz
import httpx
from playwright.async_api import async_playwright
from bs4 import BeautifulSoup
from app.config import settings
from app.firebase_store import store
from app.metadata_extractor import extract_pdf_metadata
from app.pdf_guard import PdfTooLargeError, run_pdf_task_async, stream_download_pdf_bytes
from app.html_metadata_extractor import extract_html_metadata
from app.author_email_extractor import (
    extract_pdf_email_evidence,
    extract_emails_from_text,
    extract_email_evidence_from_text,
    build_author_email_records,
    is_editorial_email,
    is_suspicious_email,
)
from app.author_merger import (
    select_best_title,
    merge_html_and_pdf_authors,
    deduplicate_author_records,
    compute_extraction_confidences,
)
from app.adapter_profiles import default_adapter_store
from app.crawl_intelligence import (
    StrategyTrace,
    plan_extraction_strategy,
    should_skip_article,
    verify_cross_source,
)

from app.ocr_extractor import ocr_page

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.I)
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
ARTICLE_PATH_RE = re.compile(r"/article/view/\d+", re.I)
ISSUE_PATH_RE = re.compile(r"/issue/view/[A-Za-z0-9_-]+", re.I)
ARCHIVE_PATH_RE = re.compile(r"/issue/archives?/?$", re.I)
PDF_DOWNLOAD_PATH_RE = re.compile(
    r"/article/(?:download|viewFile)/\d+/\d+(?:/\d+)?/?$", re.I
)
GALLEY_OR_DOWNLOAD_PATH_RE = re.compile(
    r"/article/(?:view|download|viewFile)/\d+/\d+(?:/\d+)?/?$", re.I
)
MOJIBAKE_HINT_RE = re.compile(r"[ÃÂ][\x80-\xbf\u0152-\u02dc\u2013-\u203a\u20ac\u2122]")

ARCHIVE_LABELS = {
    "archive", "archives", "all issues", "back issues", "past issues",
    "previous issues", "issues", "archivo", "archivos", "números anteriores",
    "numeros anteriores", "arquivo", "arquivos", "edições anteriores",
    "edicoes anteriores", "archivio", "numeri arretrati", "archiv",
    "arşiv", "arsiv", "архив", "archives des numéros",
}

NEXT_PAGE_LABELS = {
    "next", "›", "»", "next page", "siguiente", "próxima", "proxima",
    "suivant", "weiter", "sljedeća", "sljedeca", "sonraki", "older",
    "more issues", "ver más", "ver mas", "avanti", "volgende", "następna",
    "следећа", "следваща", "следующая",
}

PDF_LABEL_TOKENS = (
    "pdf", "download", "transferir", "descargar", "baixar",
    "télécharger", "telecharger", "scarica", "pełny tekst", "pelny tekst",
    "tam metin", "full text", "texto completo", "texte intégral",
    "testo completo", "volltext", "galley",
)

ANTI_BOT_PATTERNS = (
    ("anubis_pow", re.compile(r"making sure you['’]re not a bot|anubis_challenge|anubis_pow|/.within\.website/", re.I)),
    ("cloudflare_challenge", re.compile(r"cf-browser-verification|challenges\.cloudflare\.com/turnstile|just a moment\.\.\.", re.I)),
    ("captcha_gate", re.compile(r"g-recaptcha|hcaptcha\.com/1/api\.js|verify you are human", re.I)),
)


def detect_anti_bot_challenge(html_or_text: str | None) -> str | None:
    """Detect client-side anti-bot/PoW/CAPTCHA gates cleanly without bypassing them."""
    if not html_or_text:
        return None
    sample = html_or_text[:25000]
    for label, pattern in ANTI_BOT_PATTERNS:
        if pattern.search(sample):
            return label
    return None


def classify_failure(
    error: Any = None,
    status_code: int | None = None,
    html: str | None = None,
) -> str:
    """Classify crawler failures into stable diagnostic categories."""
    if html and detect_anti_bot_challenge(html):
        return "ANTI_BOT_CHALLENGE"

    if status_code is not None:
        if status_code == 429:
            return "RATE_LIMITED"
        if status_code in (401, 403):
            return "HTTP_403_BLOCKED"
        if 400 <= status_code < 500:
            return "HTTP_4XX"
        if 500 <= status_code < 600:
            return "HTTP_5XX"

    text = str(error or "").lower()
    if isinstance(error, httpx.TimeoutException) or "timeout" in text or "timed out" in text:
        return "TIMEOUT"
    if "getaddrinfo" in text or "name or service not known" in text or "errno 11001" in text or "errno 11002" in text or "dns" in text:
        return "DNS_ERROR"
    if "certificate_verify_failed" in text or "ssl" in text or "tls" in text:
        return "SSL_ERROR"
    if "anti-bot" in text or "anubis" in text or "captcha" in text or "turnstile" in text:
        return "ANTI_BOT_CHALLENGE"
    if "429" in text or "rate limit" in text or "too many requests" in text:
        return "RATE_LIMITED"
    if "403" in text or "forbidden" in text or "access blocked" in text or "denied" in text:
        return "HTTP_403_BLOCKED"
    if isinstance(error, httpx.ConnectError) or "connecterror" in text or "connection refused" in text or "connection reset" in text or "all connection attempts failed" in text:
        return "CONNECTION_ERROR"
    if "pdf signature" in text or "invalid pdf" in text or "not a pdf" in text:
        return "INVALID_PDF"
    if "no ojs issue links" in text or "no issues" in text:
        return "NO_ISSUES_FOUND"
    if "no pdf" in text or "could not resolve candidate" in text:
        return "NO_PDF_FOUND"
    if re.search(r"\b4\d\d\b", text):
        return "HTTP_4XX"
    if re.search(r"\b5\d\d\b", text):
        return "HTTP_5XX"
    return "UNKNOWN_ERROR"


_SOFT_404_TITLE_RE = re.compile(
    r"<title[^>]*>\s*(?:404(?:\s*[-–—:|]\s*|\s+)(?:not\s+found|page\s+not\s+found|error)|"
    r"page\s+not\s+found|file\s+not\s+found|error\s+404)\s*</title>",
    re.I,
)


def detect_soft_404(html_or_text: str | None) -> bool:
    """Return True when an HTTP 200 page is actually a soft-404 error page."""
    if not html_or_text:
        return False
    return bool(_SOFT_404_TITLE_RE.search(html_or_text[:10000]))


def _retry_after_seconds(response: httpx.Response, default_wait: float) -> float:
    raw = (response.headers.get("retry-after") or "").strip()
    if raw.isdigit():
        return min(30.0, max(1.0, float(raw)))
    return min(30.0, max(0.5, default_wait))


def now():
    return datetime.now(timezone.utc).isoformat()


def stable_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def repair_mojibake(value: str | None) -> str | None:
    """Conservatively fix UTF-8 text mis-decoded as Latin-1 (e.g., 'BrÃ¼necke' -> 'Brünecke').

    Never alters valid Unicode such as Portuguese 'Ângela Leite'.
    """
    if not value or not isinstance(value, str):
        return value
    if not MOJIBAKE_HINT_RE.search(value):
        return value
    try:
        repaired = value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value
    return repaired if len(repaired) < len(value) else value


def normalize_emails(*values) -> list[str]:
    """Accept strings, lists, and email dicts; return unique syntax-valid emails."""
    found = []
    for value in values:
        if value is None:
            continue
        if isinstance(value, dict):
            value = value.get("email") or value.get("value") or []
        if isinstance(value, str):
            candidates = extract_emails_from_text(value)
        elif isinstance(value, (list, tuple, set)):
            candidates = []
            for item in value:
                if isinstance(item, dict):
                    item = item.get("email") or item.get("value") or ""
                if isinstance(item, str):
                    candidates.extend(extract_emails_from_text(item))
        else:
            candidates = []
        for email in candidates:
            normalized = email.strip().lower()
            if normalized not in found:
                found.append(normalized)
    return found


def _ascii_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in value if not unicodedata.combining(ch)).casefold()


class JournalAccessBlocked(Exception):
    """Raised when both HTTP and normal browser navigation are denied or gated."""

    def __init__(self, message: str, category: str = "HTTP_403_BLOCKED"):
        super().__init__(message)
        self.category = category


class OJSCrawler:
    def __init__(self):
        self.headers = {"User-Agent": settings.user_agent}
        self.timeout = settings.request_timeout_seconds
        self.client: httpx.AsyncClient | None = None
        self.visited_pages: set[str] = set()
        self.pdf_urls: set[str] = set()
        self.result_articles: dict[str, dict] = {}
        self.last_pdf_failure: dict | None = None
        self.last_resolver_failure: dict | None = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(
            headers=self.headers, timeout=self.timeout, follow_redirects=True
        )
        return self

    async def __aexit__(self, *args):
        if self.client:
            await self.client.aclose()

    async def get(self, url: str):
        assert self.client

        for attempt in range(3):
            try:
                await asyncio.sleep(settings.request_delay_seconds)

                response = await self.client.get(url)

                if response.status_code in (429, 500, 502, 503, 504):
                    if attempt < 2:
                        wait_s = _retry_after_seconds(response, float(2 ** attempt)) if response.status_code in (429, 503) else float(2 ** attempt)
                        await asyncio.sleep(wait_s)
                        continue

                return response

            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 2:
                    raise

                await asyncio.sleep(2 ** attempt)

        raise RuntimeError(f"Failed to fetch URL after retries: {url}")
    def same_site(self, base: str, candidate: str) -> bool:
        a, b = urlparse(base), urlparse(candidate)
        return a.netloc.lower() == b.netloc.lower()

    async def fetch_soup(self, url: str):
        response = await self.get(url)

        if response.status_code == 403:
            browser_result = await self.browser_fetch_page(url)
            if browser_result and browser_result.get("status") not in (401, 403):
                html = browser_result.get("html") or ""
                if html.strip():
                    final_url = browser_result.get("url") or url
                    return final_url, BeautifulSoup(html, "lxml"), response

            raise JournalAccessBlocked(
                f"HTTP 403 and browser navigation was also denied or returned no page: {url}"
            )

        response.raise_for_status()
        # Prefer strict UTF-8 decoding when servers mis-declare ISO-8859-1.
        try:
            html_text = response.content.decode("utf-8")
        except UnicodeDecodeError:
            html_text = response.text
        challenge = detect_anti_bot_challenge(html_text)
        if challenge:
            raise JournalAccessBlocked(
                f"Anti-bot challenge detected ({challenge}); access not bypassed: {url}",
                category="ANTI_BOT_CHALLENGE",
            )
        if detect_soft_404(html_text):
            raise JournalAccessBlocked(
                f"Soft-404 error page returned with HTTP 200: {url}",
                category="SOFT_404_OR_BOT_GATE",
            )
        return str(response.url), BeautifulSoup(html_text, "lxml"), response

    def detect_ojs(self, soup: BeautifulSoup, url: str) -> dict:
        html = str(soup).lower()
        parsed_path = urlparse(url).path.lower()
        signals = []
        ojs_version = None
        ojs_major = None

        gen_tag = soup.select_one('meta[name="generator"][content*="Open Journal Systems" i]')
        if gen_tag:
            signals.append("OJS generator metadata")
            gen_content = gen_tag.get("content") or ""
            ver_match = re.search(r"open journal systems\s+([\d.]+)", gen_content, re.I)
            if ver_match:
                ojs_version = ver_match.group(1)
                ojs_major = int(ojs_version.split(".", 1)[0])

        if "pkp" in html or "ojs" in html or "open journal systems" in html:
            signals.append("PKP/OJS text or assets")
        if soup.select_one('a[href*="/issue/archive"], a[href*="/issue/archives"], a[href*="/issue/view/"]'):
            signals.append("OJS issue route")
        if soup.select_one('a[href*="/article/view/"]'):
            signals.append("OJS article route")
        if soup.select_one('a[href*="/article/viewFile/"], #articleTitle, #authorString'):
            signals.append("OJS 2.x DOM/route")
        if soup.select_one('.obj_article_details, .pkp_structure_page, .cmp_pagination, a.obj_galley_link'):
            signals.append("OJS 3.x DOM/theme")
        if "/catalog/category/" in parsed_path or soup.select_one('.cmp_monograph_list, a[href*="/catalog/book/"]'):
            signals.append("PKP catalog route")

        # Determine platform variant without breaking OJS_CANDIDATE consumers.
        if ojs_major == 2 or soup.select_one('#articleTitle, #authorString, a[href*="/article/viewFile/"]'):
            platform = "OJS_2X"
        elif ojs_major == 3 or soup.select_one('.obj_article_details, .pkp_structure_page, a.obj_galley_link'):
            platform = "OJS_3X"
        elif "/catalog/category/" in parsed_path:
            platform = "OJS_CATALOG"
        elif signals:
            platform = "OJS_GENERIC"
        else:
            platform = "UNKNOWN"

        if ARCHIVE_PATH_RE.search(parsed_path):
            page_type = "archive"
        elif ISSUE_PATH_RE.search(parsed_path):
            page_type = "issue"
        elif ARTICLE_PATH_RE.search(parsed_path):
            page_type = "article"
        elif "/search" in parsed_path:
            page_type = "search"
        elif "/catalog/" in parsed_path:
            page_type = "catalog"
        else:
            page_type = "home"

        return {
            "platform": platform,
            "ojs_version": ojs_version,
            "ojs_major": ojs_major,
            "page_type": page_type,
            "signals": signals,
            "confidence": min(0.99, 0.45 + 0.14 * len(signals)) if signals else 0.0,
            "checked_url": url,
        }

    def find_search_page(self, soup: BeautifulSoup, current_url: str) -> str | None:
        candidates = []
        for a in soup.select("a[href]"):
            href = urljoin(current_url, a.get("href", ""))
            text = clean_text(a.get_text(" ", strip=True)).lower()
            href_lower = href.lower()
            if self.same_site(current_url, href) and (
                "search" in href_lower or text in {"search", "advanced search"}
            ):
                candidates.append(href)
        return candidates[0] if candidates else None

    def inspect_search_form(self, soup: BeautifulSoup, page_url: str) -> dict | None:
        forms = soup.find_all("form")
        ranked = []
        for form in forms:
            inputs = form.find_all(["input", "textarea"])
            searchable = []
            for inp in inputs:
                typ = (inp.get("type") or "text").lower()
                name = (inp.get("name") or "").lower()
                placeholder = (inp.get("placeholder") or "").lower()
                aria = (inp.get("aria-label") or "").lower()
                if typ in {"search", "text"} and (
                    typ == "search" or "search" in name or "query" in name
                    or "keyword" in name or "search" in placeholder or "keyword" in placeholder
                    or "search" in aria
                ):
                    searchable.append(inp)
            if searchable:
                ranked.append((form, searchable))
        if not ranked:
            # OJS variants sometimes have an unlabelled text input on a search route.
            for form in forms:
                inputs = form.find_all("input")
                text_inputs = [x for x in inputs if (x.get("type") or "text").lower() in {"text", "search"}]
                if text_inputs:
                    ranked.append((form, text_inputs))
        if not ranked:
            return None

        form, candidates = ranked[0]
        field = candidates[0]
        action = urljoin(page_url, form.get("action") or page_url)
        method = (form.get("method") or "get").lower()
        hidden = {
            x.get("name"): x.get("value", "")
            for x in form.select('input[type="hidden"][name]')
        }
        return {
            "action": action,
            "method": method,
            "field_name": field.get("name") or "query",
            "field_type": field.get("type") or "text",
            "form_id": form.get("id"),
            "hidden_fields": hidden,
            "submit_button": clean_text(
                (form.find(["button", "input"], attrs={"type": re.compile("submit", re.I)}) or {}).get("value", "")
                if form.find(["button", "input"], attrs={"type": re.compile("submit", re.I)})
                else "submit"
            ),
        }

    async def submit_search(self, form_info: dict, keyword: str):
        assert self.client
        data = dict(form_info["hidden_fields"])
        data[form_info["field_name"]] = keyword
        response = None
        for attempt in range(3):
            try:
                await asyncio.sleep(settings.request_delay_seconds)
                if form_info["method"] == "post":
                    response = await self.client.post(form_info["action"], data=data)
                else:
                    response = await self.client.get(form_info["action"], params=data)
                if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    wait_s = _retry_after_seconds(response, float(2 ** attempt)) if response.status_code in (429, 503) else float(2 ** attempt)
                    await asyncio.sleep(wait_s)
                    continue
                break
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 2:
                    raise
                await asyncio.sleep(2 ** attempt)
        assert response is not None
        response.raise_for_status()
        # Prefer strict UTF-8 decoding when servers mis-declare ISO-8859-1.
        try:
            html_text = response.content.decode("utf-8")
        except UnicodeDecodeError:
            html_text = response.text
        return str(response.url), BeautifulSoup(html_text, "lxml"), response

    async def browser_fetch_page(self, url: str):
        """
        Fetch a page with a normal Chromium navigation when HTTPX receives 403.
        This is a compatibility fallback, not an attempt to defeat CAPTCHA,
        authentication, paywalls, or other access controls.
        """
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    context = await browser.new_context(user_agent=settings.user_agent)
                    page = await context.new_page()
                    response = await page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=self.timeout * 1000,
                    )
                    await page.wait_for_timeout(500)
                    status = response.status if response else None
                    html = await page.content()
                    final_url = page.url
                    return {"url": final_url, "html": html, "status": status}
                finally:
                    await browser.close()
        except Exception as exc:
            return {
                "url": url,
                "html": "",
                "status": None,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            }

    async def browser_search(self, start_url: str, keyword: str):
        """Use a real browser to reveal and submit visible or collapsed OJS search UI."""
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page(user_agent=settings.user_agent)
                    await page.goto(start_url, wait_until="domcontentloaded", timeout=self.timeout * 1000)

                    # First inspect current page, then try likely search toggles/navigation links.
                    input_selectors = [
                        'input[type="search"]',
                        'input[name*="search" i]',
                        'input[name*="query" i]',
                        'input[name*="keyword" i]',
                        'input[placeholder*="search" i]',
                        'input[aria-label*="search" i]',
                        'input[type="text"]',
                    ]

                    async def locate_input():
                        for selector in input_selectors:
                            locator = page.locator(selector)
                            count = await locator.count()
                            for index in range(min(count, 20)):
                                candidate = locator.nth(index)
                                try:
                                    if await candidate.is_visible():
                                        return candidate
                                except Exception:
                                    continue
                        return None

                    search_input = await locate_input()
                    if search_input is None:
                        toggles = page.locator(
                            'button[aria-label*="search" i], a[aria-label*="search" i], '
                            'button[title*="search" i], a[title*="search" i], '
                            'button:has-text("Search"), a:has-text("Search")'
                        )
                        for i in range(min(await toggles.count(), 12)):
                            try:
                                await toggles.nth(i).click(timeout=1500)
                                await page.wait_for_timeout(400)
                                search_input = await locate_input()
                                if search_input is not None:
                                    break
                            except Exception:
                                continue

                    # If no search box is exposed on the supplied page, follow a same-site search link.
                    if search_input is None:
                        links = page.locator('a[href*="search" i]')
                        for i in range(min(await links.count(), 8)):
                            try:
                                href = await links.nth(i).get_attribute("href")
                                if href:
                                    await page.goto(urljoin(page.url, href), wait_until="domcontentloaded",
                                                    timeout=self.timeout * 1000)
                                    search_input = await locate_input()
                                    if search_input is not None:
                                        break
                            except Exception:
                                continue

                    if search_input is None:
                        return None

                    await search_input.fill(keyword)
                    # Prefer a form submit control; otherwise press Enter.
                    form = search_input.locator("xpath=ancestor::form[1]")
                    submitted = False
                    if await form.count():
                        buttons = form.locator('button[type="submit"], input[type="submit"]')
                        if await buttons.count():
                            await buttons.first.click()
                            submitted = True
                    if not submitted:
                        await search_input.press("Enter")
                    await page.wait_for_load_state("domcontentloaded", timeout=self.timeout * 1000)
                    await page.wait_for_timeout(700)
                    return {"url": page.url, "html": await page.content()}
                finally:
                    await browser.close()
        except Exception:
            return None

    def normalize_article_url(self, url: str) -> str | None:
        """Return the canonical OJS article landing-page URL, dropping galley IDs."""
        parsed = urlparse(url)
        match = re.search(r"(/article/view/\d+)(?:/\d+)?/?$", parsed.path, re.I)
        if not match:
            return None
        # Keep the full prefix (for example /index.php/tj4) before the
        # article route. OJS journal context paths are part of the URL.
        canonical_path = parsed.path[:match.start(1)] + match.group(1)
        return urlunparse((parsed.scheme, parsed.netloc, canonical_path, "", "", ""))

    def normalize_pdf_url(self, url: str) -> str:
        """Normalize insignificant URL differences for the same PDF endpoint."""
        parsed = urlparse(url)
        path = parsed.path
        if PDF_DOWNLOAD_PATH_RE.search(path):
            path = path.rstrip("/")
        return urlunparse((
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            parsed.params,
            parsed.query,
            "",
        ))

    def _unwrap_pdfjs_url(self, url: str, base_url: str) -> str:
        """Unwrap PDF.js viewer URLs (e.g., viewer.html?file=/.../paper.pdf)."""
        parsed = urlparse(url)
        if not parsed.query:
            return url
        params = dict(parse_qsl(parsed.query, keep_blank_values=False))
        file_param = params.get("file") or params.get("pdf")
        if not file_param:
            return url
        unwrapped = urljoin(base_url, unquote(file_param).strip())
        if self.same_site(base_url, unwrapped):
            return unwrapped
        return url

    def collect_article_links(self, soup: BeautifulSoup, page_url: str, base_url: str):
        """Collect canonical article URLs while preserving an OJS journal context path.

        Some OJS themes emit root-relative links such as /article/view/123 even
        when the journal is mounted at /index.php/{journalPath}. In that case,
        restore the context from the issue page URL before normalizing.
        """
        found = {}
        page_parsed = urlparse(page_url)
        context_match = re.match(r"^(.*?/index\.php/[^/]+)(?:/|$)", page_parsed.path, re.I)
        context_prefix = context_match.group(1) if context_match else ""

        for a in soup.select("a[href]"):
            raw_href = (a.get("href") or "").strip()
            if not raw_href:
                continue

            href = urljoin(str(page_url), raw_href)
            parsed_href = urlparse(href)

            # Restore /index.php/{journalPath} when a theme emits /article/view/N.
            if (context_prefix
                    and parsed_href.netloc.lower() == page_parsed.netloc.lower()
                    and re.match(r"^/article/(?:view|download)/\d+", parsed_href.path, re.I)):
                restored_path = context_prefix + parsed_href.path
                href = urlunparse((parsed_href.scheme, parsed_href.netloc, restored_path,
                                   parsed_href.params, parsed_href.query, parsed_href.fragment))

            if not self.same_site(base_url, href):
                continue
            canonical = self.normalize_article_url(href)
            if canonical:
                title = clean_text(a.get_text(" ", strip=True))
                existing = found.get(canonical, {})
                found[canonical] = {
                    "article_url": canonical,
                    "link_text": title or existing.get("link_text", ""),
                }
        return list(found.values())

    def discover_journal_urls(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        """Discover journal contexts exposed by an OJS multi-journal homepage."""
        reserved = {
            "index", "login", "register", "user", "about", "help",
            "search", "announcement", "announcement/view", "$$$call$$$",
        }
        found = []
        parsed_page = urlparse(page_url)
        segments = [part for part in parsed_page.path.split("/") if part]

        # If the supplied URL is already /index.php/{journalPath}, retain it.
        if len(segments) >= 2 and segments[-2].lower() == "index.php":
            context = segments[-1]
            if context.lower() not in reserved and not context.isdigit():
                found.append(urlunparse((parsed_page.scheme, parsed_page.netloc,
                                         "/".join(segments[:-1] + [context]), "", "", "")))

        for anchor in soup.select("a[href]"):
            href = urljoin(page_url, anchor.get("href", ""))
            if not self.same_site(page_url, href):
                continue
            parsed = urlparse(href)
            parts = [part for part in parsed.path.split("/") if part]
            try:
                index = next(i for i, part in enumerate(parts) if part.lower() == "index.php")
            except StopIteration:
                continue
            if len(parts) <= index + 1:
                continue
            context = parts[index + 1]
            if context.lower() in reserved or context.isdigit():
                continue
            # Only accept journal root links, not arbitrary deeper routes.
            if len(parts) > index + 2 and parts[index + 2] not in {"issue", "about", "user"}:
                continue
            root_path = "/" + "/".join(parts[:index + 2])
            found.append(urlunparse((parsed.scheme, parsed.netloc, root_path, "", "", "")))

        # For OJS deployments mounted below a prefix without index.php contexts.
        if not found and not any(part.lower() == "index.php" for part in segments):
            root = page_url.rstrip("/")
            found.append(root)
        return list(dict.fromkeys(found))

    def discover_archive_urls(self, soup: BeautifulSoup, page_url: str) -> tuple[list[str], list[str]]:
        """Find explicit archive links (including plural /issue/archives and
        multilingual labels), then derive journal-specific OJS archive routes."""
        archives = []
        for anchor in soup.select("a[href]"):
            raw_href = (anchor.get("href") or "").strip()
            if not raw_href:
                continue
            href = urljoin(page_url, raw_href)
            if not self.same_site(page_url, href):
                continue
            path = urlparse(href).path
            label = clean_text(anchor.get_text(" ", strip=True)).lower()
            if ARCHIVE_PATH_RE.search(path):
                archives.append(href.split("#", 1)[0])
            elif label in ARCHIVE_LABELS and ("issue" in path.lower() or "archiv" in path.lower() or "arquiv" in path.lower()):
                archives.append(href.split("#", 1)[0])

        journal_urls = self.discover_journal_urls(soup, page_url)
        for journal_url in journal_urls:
            archives.append(urljoin(journal_url.rstrip("/") + "/", "issue/archive"))

        # A supplied archive URL (singular or plural) can itself be the starting page.
        if ARCHIVE_PATH_RE.search(urlparse(page_url).path):
            archives.append(page_url)
        return list(dict.fromkeys(archives)), journal_urls

    def discover_current_issue_urls(self, soup: BeautifulSoup, page_url: str, journal_urls: list[str]) -> list[str]:
        """Find /issue/current fallback links when /issue/archive yields 0 issues."""
        found = []
        for anchor in soup.select("a[href]"):
            href = urljoin(page_url, (anchor.get("href") or "").strip())
            if self.same_site(page_url, href) and re.search(r"/issue/current/?$", urlparse(href).path, re.I):
                found.append(href.split("#", 1)[0])
        for journal_url in journal_urls:
            found.append(urljoin(journal_url.rstrip("/") + "/", "issue/current"))
        return list(dict.fromkeys(found))

    def collect_pagination(self, soup: BeautifulSoup, page_url: str, base_url: str):
        urls = []
        parsed_cur = urlparse(page_url)
        cur_params = dict(parse_qsl(parsed_cur.query, keep_blank_values=False))
        numeric_candidates: list[tuple[int, str]] = []

        for a in soup.select("a[href]"):
            raw_href = (a.get("href") or "").strip()
            if not raw_href:
                continue
            href = urljoin(page_url, raw_href)
            if not self.same_site(base_url, href):
                continue
            text = clean_text(a.get_text(" ", strip=True)).lower()
            rel = " ".join(a.get("rel", [])).lower()
            classes = " ".join(a.get("class", [])).lower() if isinstance(a.get("class"), list) else ""
            aria = (a.get("aria-label") or "").lower()

            if (
                "next" in rel
                or "next" in classes.split()
                or "next" in aria
                or text in NEXT_PAGE_LABELS
                or a.find_parent(class_=re.compile(r"cmp_pagination|pagination", re.I)) and ("next" in text or text in {"›", "»", ">"})
            ):
                urls.append(href.split("#", 1)[0])
                continue

            # Track numeric pagination (?page=N, ?archivePage=N, ?issuesPage=N)
            parsed_href = urlparse(href)
            h_params = dict(parse_qsl(parsed_href.query, keep_blank_values=False))
            for key in ("page", "archivePage", "issuesPage", "searchPage"):
                if key in h_params and h_params[key].isdigit():
                    cur_num = int(cur_params[key]) if cur_params.get(key, "").isdigit() else 1
                    num = int(h_params[key])
                    if num == cur_num + 1:
                        numeric_candidates.append((num, href.split("#", 1)[0]))

        if not urls and numeric_candidates:
            numeric_candidates.sort(key=lambda item: item[0])
            urls.append(numeric_candidates[0][1])

        return list(dict.fromkeys(urls))

    def collect_issue_links(self, soup: BeautifulSoup, page_url: str, base_url: str):
        out = []
        for a in soup.select("a[href]"):
            href = urljoin(page_url, a.get("href", ""))
            if self.same_site(base_url, href) and ISSUE_PATH_RE.search(urlparse(href).path):
                parsed = urlparse(href)
                out.append(urlunparse((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "", "")))
        return list(dict.fromkeys(out))

    def collect_pdf_candidates(self, soup, article_url):
        """Collect direct PDF links, OJS 2.x/3.x galley links, PDF.js links, and data attributes."""
        candidates = []
        article_parsed = urlparse(article_url)
        context_match = re.match(
            r"^(.*?/index\.php/[^/]+)(?:/|$)", article_parsed.path, re.I
        )
        context_prefix = context_match.group(1) if context_match else ""

        for element in soup.select(
            "a[href], a[data-pdf-url], [data-pdf-url], "
            "iframe[src], embed[src], object[data], "
            'meta[name="citation_pdf_url"]'
        ):
            href = (
                element.get("data-pdf-url")
                or element.get("href")
                or element.get("src")
                or element.get("data")
                or element.get("content")
            )
            if not href:
                continue

            url = urljoin(article_url, href.strip())
            url = self._unwrap_pdfjs_url(url, article_url)
            parsed = urlparse(url)
            if parsed.netloc.lower() == article_parsed.netloc.lower():
                if context_prefix and re.match(
                    r"^/article/(?:view|download|viewFile)/\d+", parsed.path, re.I
                ):
                    url = urlunparse((
                        parsed.scheme, parsed.netloc,
                        context_prefix + parsed.path,
                        parsed.params, parsed.query, parsed.fragment,
                    ))
                    parsed = urlparse(url)

            classes = (
                " ".join(element.get("class", []))
                if isinstance(element.get("class"), list)
                else str(element.get("class") or "")
            )
            label = " ".join([
                element.get_text(" ", strip=True)
                if hasattr(element, "get_text") else "",
                element.get("title", ""),
                element.get("aria-label", ""),
                classes,
            ]).lower()
            path = parsed.path.lower()
            is_galley_class = bool(re.search(r"\b(galley-link|obj_galley_link|file)\b", classes, re.I))
            is_meta_pdf = element.name == "meta" and (element.get("name") or "").lower() == "citation_pdf_url"
            has_pdf_label = any(tok in label for tok in PDF_LABEL_TOKENS)
            has_data_pdf = bool(element.get("data-pdf-url"))

            if (
                is_meta_pdf
                or has_data_pdf
                or path.endswith(".pdf")
                or is_galley_class
                or has_pdf_label
                or GALLEY_OR_DOWNLOAD_PATH_RE.search(path)
            ):
                # Keep crawling within the journal host. External references
                # (for example APA coverage-list PDFs) are not article galleys.
                if not self.same_site(article_url, url):
                    continue
                candidates.append(self.normalize_pdf_url(url))

        return list(dict.fromkeys(candidates))

    async def resolve_pdf_url(self, candidate_url: str, article_url: str):
        """Resolve an OJS galley HTML page (2.x/3.x or PDF.js viewer) to its PDF endpoint."""
        self.last_resolver_failure = None
        candidate = self._unwrap_pdfjs_url(urljoin(article_url, candidate_url), article_url)
        parsed = urlparse(candidate)
        path = parsed.path.lower()

        if not self.same_site(article_url, candidate):
            self.last_resolver_failure = {
                "url": candidate,
                "reason": "Candidate is outside the article host",
                "failure_category": "NO_PDF_FOUND",
            }
            return None

        if path.endswith(".pdf") or PDF_DOWNLOAD_PATH_RE.search(path):
            return candidate

        try:
            response = await self.get(candidate)
        except Exception as exc:
            self.last_resolver_failure = {
                "url": candidate,
                "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
                "failure_category": classify_failure(error=exc),
            }
            return None

        content = response.content or b""
        if response.status_code != 200:
            self.last_resolver_failure = {
                "url": candidate,
                "final_url": str(response.url),
                "status_code": response.status_code,
                "content_type": response.headers.get("content-type"),
                "reason": "Galley/page request returned a non-200 status",
                "failure_category": classify_failure(status_code=response.status_code),
            }
            return None

        if b"%PDF-" in content[:1024]:
            return str(response.url)

        content_type = (response.headers.get("content-type") or "").lower()
        if "html" not in content_type and not content.lstrip().lower().startswith(
            (b"<!doctype html", b"<html")
        ):
            self.last_resolver_failure = {
                "url": candidate,
                "final_url": str(response.url),
                "status_code": response.status_code,
                "content_type": content_type,
                "reason": "Candidate was neither a PDF nor an HTML galley page",
                "failure_category": "INVALID_PDF",
            }
            return None

        page_url = str(response.url)
        soup = BeautifulSoup(response.text, "lxml")
        page_parsed = urlparse(page_url)
        context_match = re.match(
            r"^(.*?/index\.php/[^/]+)(?:/|$)", page_parsed.path, re.I
        )
        context_prefix = context_match.group(1) if context_match else ""
        download_links = []

        for element in soup.select(
            "a[href], [data-pdf-url], iframe[src], embed[src], object[data], "
            'meta[name="citation_pdf_url"]'
        ):
            href = (
                element.get("data-pdf-url")
                or element.get("href")
                or element.get("src")
                or element.get("data")
                or element.get("content")
            )
            if not href:
                continue

            target = self._unwrap_pdfjs_url(urljoin(page_url, href.strip()), page_url)
            target_parsed = urlparse(target)
            if target_parsed.netloc.lower() == page_parsed.netloc.lower():
                if context_prefix and re.match(
                    r"^/article/(?:view|download|viewFile)/\d+",
                    target_parsed.path, re.I
                ):
                    target = urlunparse((
                        target_parsed.scheme, target_parsed.netloc,
                        context_prefix + target_parsed.path,
                        target_parsed.params, target_parsed.query,
                        target_parsed.fragment,
                    ))
                    target_parsed = urlparse(target)

            if not self.same_site(article_url, target):
                continue

            label = " ".join([
                element.get_text(" ", strip=True)
                if hasattr(element, "get_text") else "",
                element.get("title", ""),
                element.get("aria-label", ""),
                " ".join(element.get("class", []))
                if isinstance(element.get("class"), list) else "",
            ]).lower()
            target_path = target_parsed.path.lower()

            is_download = bool(PDF_DOWNLOAD_PATH_RE.search(target_path))
            is_pdf_file = target_path.endswith(".pdf")
            has_download_label = any(token in label for token in PDF_LABEL_TOKENS)
            if is_download or is_pdf_file or has_download_label:
                rank = 0 if is_download else 1 if is_pdf_file else 2
                download_links.append((rank, target))

        if download_links:
            download_links.sort(key=lambda item: item[0])
            return download_links[0][1]

        self.last_resolver_failure = {
            "url": candidate,
            "final_url": page_url,
            "status_code": response.status_code,
            "content_type": content_type,
            "reason": "HTML page loaded, but no PDF download link was found",
            "failure_category": "NO_PDF_FOUND",
        }
        return None

    async def fetch_pdf(self, url: str, output_dir: Path):
        assert self.client
        self.last_pdf_failure = None

        try:
            content, status_code, final_url, resp_headers = await stream_download_pdf_bytes(
                self.client,
                url,
                max_bytes=int(settings.max_pdf_bytes),
                timeout=self.timeout,
                retries=0,
                follow_redirects=True,
            )
        except PdfTooLargeError as exc:
            self.last_pdf_failure = {
                "url": url,
                "reason": str(exc)[:200],
                "failure_category": "PDF_TOO_LARGE",
            }
            return None
        except Exception as exc:
            self.last_pdf_failure = {
                "url": url,
                "reason": f"Request failed: {type(exc).__name__}: {str(exc)[:200]}",
                "failure_category": classify_failure(error=exc),
            }
            return None

        if status_code != 200:
            self.last_pdf_failure = {
                "url": url,
                "final_url": final_url,
                "status_code": status_code,
                "content_type": resp_headers.get("content-type"),
                "content_length": len(content),
                "reason": "Download endpoint returned a non-200 status",
                "failure_category": classify_failure(status_code=status_code),
            }
            return None

        if b"%PDF-" not in content[:1024]:
            self.last_pdf_failure = {
                "url": url,
                "final_url": final_url,
                "status_code": status_code,
                "content_type": resp_headers.get("content-type"),
                "content_length": len(content),
                "content_disposition": resp_headers.get("content-disposition"),
                "first_bytes": repr(content[:40]),
                "reason": "Response did not contain a PDF signature in the first 1024 bytes",
                "failure_category": "INVALID_PDF",
            }
            return None

        digest = hashlib.sha256(content).hexdigest()
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / f"{digest}.pdf"
        if not path.exists():
            path.write_bytes(content)

        return {
            "path": path,
            "sha256": digest,
            "final_url": final_url,
            "size_bytes": len(content),
            "content_type": resp_headers.get("content-type"),
        }



    def extract_pdf(self, pdf_path: Path, keyword: str, pdf_url: str):
        """Extract PDF metadata, clean email evidence, and keyword matches.

        OCR is delegated strictly to ``extract_pdf_metadata`` (only for genuinely
        scanned/unreadable documents) so clean native-text pages are never
        needlessly OCR'd.
        """
        metadata = extract_pdf_metadata(pdf_path, pdf_url=pdf_url)
        page_texts = metadata.get("page_texts") or []

        if not page_texts:
            with fitz.open(pdf_path) as document:
                page_texts = [
                    {
                        "page": page_no,
                        "text": page.get_text("text", sort=False) or "",
                        "text_source": "pymupdf",
                    }
                    for page_no, page in enumerate(document, start=1)
                ]

        if "email_evidence" in metadata and metadata["email_evidence"] is not None:
            email_evidence = list(metadata.get("email_evidence") or [])
            emails = list(metadata.get("emails") or [])
        else:
            email_data = extract_pdf_email_evidence(pdf_path, page_texts=page_texts)
            email_evidence = list(email_data.get("email_evidence") or [])
            emails = list(dict.fromkeys(
                list(metadata.get("emails") or [])
                + list(email_data.get("emails") or [])
            ))

        def normalize_for_match(value: str) -> str:
            value = unicodedata.normalize("NFKD", value or "")
            value = "".join(ch for ch in value if not unicodedata.combining(ch))
            value = value.casefold()
            value = value.replace("-\n", "").replace("-\r\n", "")
            value = re.sub(r"[\s\u00ad]+", " ", value)
            return value.strip()

        normalized_keyword = normalize_for_match(keyword)
        matched_pages = []
        for item in page_texts:
            if not isinstance(item, dict):
                continue
            normalized_page = normalize_for_match(item.get("text") or "")
            if normalized_keyword and normalized_keyword in normalized_page:
                matched_pages.append(item.get("page"))

        return {
            "matched": bool(matched_pages),
            "matched_pages": matched_pages,
            "page_count": metadata.get("page_count", len(page_texts)),
            "content_start_page": metadata.get("content_start_page", 1),
            "title": metadata.get("title"),
            "doi": metadata.get("doi"),
            "authors": metadata.get("authors", []),
            "authors_detailed": metadata.get("authors_detailed", []),
            "emails": emails,
            "editorial_emails": metadata.get("editorial_emails", []),
            "unassigned_emails": metadata.get("unassigned_emails", []),
            "email_evidence": email_evidence,
            "corresponding_author": metadata.get("corresponding_author"),
            "corresponding_email": metadata.get("corresponding_email"),
            "publication_year": metadata.get("publication_year"),
            "document_type": metadata.get("document_type"),
            "metadata_sources": metadata.get("metadata_sources", {}),
            "field_confidence": metadata.get("field_confidence", {}),
            "field_evidence": metadata.get("field_evidence", {}),
            "warnings": list(metadata.get("warnings") or []),
            "suspicious_author_candidates": metadata.get("suspicious_author_candidates", []),
            "pdf_metadata": metadata.get("pdf_metadata", {}),
            "pdf_metadata_author": (metadata.get("pdf_metadata") or {}).get("author"),
            "ocr_pages": list(metadata.get("ocr_pages") or []),
            "ocr_attempted": bool(metadata.get("ocr_attempted", False)),
            "ocr_available": metadata.get("ocr_available"),
            "evidence_trace": dict(metadata.get("evidence_trace") or {}),
            "email_ocr_pages": [],
            "email_ocr_warnings": [],
            "page_texts": page_texts,
        }
    
        
    def build_author_records(
        self,
        author_values,
        email_values,
        source="unknown",
        corresponding_author=None,
        corresponding_email=None,
        email_evidence=None,
    ):
        """Build minimal author/email records using platform-independent evidence."""
        result = build_author_email_records(
            author_values=author_values,
            email_values=email_values,
            email_evidence=email_evidence,
            corresponding_author=corresponding_author,
            corresponding_email=corresponding_email,
            source=source,
        )
        return result["authors"]

    async def crawl(self, journal_url: str, keyword: str, job_id: str,
                    max_pages: int, max_pdfs: int,
                    force_reprocess: bool = False,
                    skip_existing: bool = False):
        diagnostics = {
            "article_pages_opened": 0,
            "pdf_candidates_found": 0,
            "galley_pages_opened": 0,
            "download_urls_resolved": 0,
            "pdf_download_attempts": 0,
            "pdf_downloaded": 0,
            "invalid_or_failed_pdfs": 0,
            "keyword_matches": 0,
            "firebase_saved": 0,
            "duplicate_pdf_urls_skipped": 0,
            "duplicate_pdf_content_skipped": 0,
            "skipped_existing_articles": 0,
            "review_flagged_articles": 0,
            "pdfs_using_ocr": 0,
            "ocr_pages_processed": 0,
            "valid_titles": 0,
            "valid_authors": 0,
            "missing_author_names": 0,
            "emails_found": 0,
            "emails_matched": 0,
            "unassigned_emails": 0,
            "editorial_emails": 0,
            "failed_extractions": 0,
            "errors": []
        }
        try:
            base_url, home_soup, _ = await self.fetch_soup(journal_url)
        except JournalAccessBlocked as exc:
            failure_category = getattr(exc, "category", None) or classify_failure(error=exc)
            blocked_detection = {
                "platform": "ANTI_BOT_CHALLENGE" if failure_category == "ANTI_BOT_CHALLENGE" else "BLOCKED",
                "signals": [],
                "confidence": 0.0,
                "checked_url": journal_url,
                "reason": str(exc),
                "failure_category": failure_category,
            }
            return {
                "journal": {
                    "start_url": journal_url,
                    "resolved_url": journal_url,
                    "platform_detection": blocked_detection,
                    "updated_at": now(),
                },
                "search": {
                    "search_page": None,
                    "search_status": failure_category if failure_category == "ANTI_BOT_CHALLENGE" else "BLOCKED",
                    "search_form": None,
                    "search_result_url": None,
                },
                "discovered_article_count": 0,
                "matching_pdf_count": 0,
                "diagnostics": {
                    "article_pages_opened": 0,
                    "pdf_candidates_found": 0,
                    "pdf_downloaded": 0,
                    "invalid_or_failed_pdfs": 0,
                    "keyword_matches": 0,
                    "firebase_saved": 0,
                    "failure_category": failure_category,
                    "errors": [{"url": journal_url, "error": str(exc), "failure_category": failure_category}],
                },
                "results": [],
            }

        detection = self.detect_ojs(home_soup, base_url)
        # Only validated profiles may ever influence strategy planning.
        validated_profile = default_adapter_store.get_validated_profile(
            base_url,
            platform=detection.get("platform"),
            ojs_major=detection.get("ojs_major"),
        )
        parsed_base = urlparse(base_url)
        base_segments = [part for part in parsed_base.path.split("/") if part]
        journal_id = stable_id(
            f"{parsed_base.netloc.lower()}/{base_segments[0] if base_segments else ''}"
        )
        journal_data = {
            "journal_id": journal_id, "start_url": journal_url,
            "resolved_url": base_url, "platform_detection": detection, "updated_at": now()
        }
        store.save_journal(journal_id, journal_data)

        search_page = self.find_search_page(home_soup, base_url)
        if not search_page:
            # Some supplied URLs are already archive pages or use a different menu layout.
            search_page = None

        search_result = None
        search_status = "NOT_FOUND"
        articles = []
        search_form = None
        discovered_journals = []

        # Crawl-local tracking prevents one job affecting another.
        visited_pages = set()

        if search_page:
            try:
                _, search_soup, _ = await self.fetch_soup(search_page)
                search_form = self.inspect_search_form(search_soup, search_page)

                if search_form:
                    result_url, result_soup, _ = await self.submit_search(search_form, keyword)
                    search_result = result_url

                    search_articles = self.collect_article_links(
                        result_soup, result_url, base_url
                    )
                    for article in search_articles:
                        article.setdefault("discovery_sources", []).append("search")
                    articles.extend(search_articles)

                    search_status = "SUBMITTED"
                    queue = self.collect_pagination(result_soup, result_url, base_url)
                    page_count = 1

                    while queue and page_count < max_pages:
                        next_url = queue.pop(0)

                        if next_url in visited_pages:
                            continue

                        visited_pages.add(next_url)

                        try:
                            _, next_soup, _ = await self.fetch_soup(next_url)
                            page_articles = self.collect_article_links(
                                next_soup, next_url, base_url
                            )

                            for article in page_articles:
                                article.setdefault("discovery_sources", []).append("search")

                            articles.extend(page_articles)
                            queue.extend(
                                self.collect_pagination(next_soup, next_url, base_url)
                            )
                            page_count += 1

                        except Exception as exc:
                            diagnostics["errors"].append({
                                "url": next_url,
                                "error": f"Search pagination failed: {str(exc)[:250]}"
                            })

                else:
                    search_status = "PAGE_FOUND_FORM_NOT_IDENTIFIED"

            except Exception as exc:
                search_status = f"FAILED: {type(exc).__name__}: {str(exc)[:180]}"

        # Browser search fallback.
        if not articles:
            try:
                browser_result = await self.browser_search(base_url, keyword)

                if browser_result:
                    browser_soup = BeautifulSoup(browser_result["html"], "lxml")
                    browser_articles = self.collect_article_links(
                        browser_soup, browser_result["url"], base_url
                    )

                    for article in browser_articles:
                        article.setdefault("discovery_sources", []).append("browser_search")

                    articles.extend(browser_articles)

                    if browser_articles:
                        search_status = "BROWSER_SEARCH_SUBMITTED"
                        search_result = browser_result["url"]
                    elif search_status in {
                        "NOT_FOUND", "PAGE_FOUND_FORM_NOT_IDENTIFIED"
                    }:
                        search_status = "BROWSER_SEARCH_NO_ARTICLE_LINKS"

            except Exception as exc:
                diagnostics["errors"].append({
                    "phase": "browser_search",
                    "error": str(exc)[:250]
                })

        # Independent archive discovery: run even when search found articles.
        try:
            archive_links, journal_urls = self.discover_archive_urls(
                home_soup, base_url
            )

            if not journal_urls:
                journal_urls = [base_url.rstrip("/")]

            discovered_journals = journal_urls

            archive_queue = list(archive_links)
            seen_archive_urls = set()
            archive_pages_opened = 0
            issue_pages_opened = 0
            total_issue_links_found = 0

            # If the user supplied an issue URL directly (e.g. /issue/view/29_1),
            # inspect its article links immediately before walking archives.
            if ISSUE_PATH_RE.search(urlparse(base_url).path):
                direct_articles = self.collect_article_links(home_soup, base_url, base_url)
                if direct_articles:
                    total_issue_links_found += 1
                    issue_journal_id = stable_id(
                        urlparse(base_url).netloc
                        + urlparse(base_url).path.rstrip("/")
                    )
                    for article in direct_articles:
                        article["journal_id"] = issue_journal_id
                        article["journal_url"] = base_url
                        article.setdefault("discovery_sources", []).append("direct_issue")
                    articles.extend(direct_articles)

            while archive_queue and archive_pages_opened < max_pages:
                archive_url = archive_queue.pop(0)

                if archive_url in seen_archive_urls:
                    continue

                seen_archive_urls.add(archive_url)

                try:
                    _, archive_soup, _ = await self.fetch_soup(archive_url)
                    archive_pages_opened += 1

                    issue_links = self.collect_issue_links(
                        archive_soup, archive_url, base_url
                    )
                    total_issue_links_found += len(issue_links)

                    # Follow archive pagination.
                    for page_url in self.collect_pagination(
                        archive_soup, archive_url, base_url
                    ):
                        if page_url not in seen_archive_urls:
                            archive_queue.append(page_url)

                    if not issue_links:
                        diagnostics["errors"].append({
                            "url": archive_url,
                            "error": "Archive page loaded but no OJS issue links were found",
                            "failure_category": "NO_ISSUES_FOUND",
                        })

                    for issue_url in issue_links:
                        if issue_pages_opened >= max_pages:
                            break

                        if issue_url in visited_pages:
                            continue

                        visited_pages.add(issue_url)

                        try:
                            _, issue_soup, _ = await self.fetch_soup(issue_url)
                            issue_pages_opened += 1

                            issue_articles = self.collect_article_links(
                                issue_soup, issue_url, base_url
                            )

                            journal_match = next(
                                (
                                    j for j in journal_urls
                                    if urlparse(issue_url).path.startswith(
                                        urlparse(j).path.rstrip("/") + "/"
                                    )
                                ),
                                journal_urls[0] if journal_urls else base_url,
                            )

                            issue_journal_id = stable_id(
                                urlparse(journal_match).netloc
                                + urlparse(journal_match).path.rstrip("/")
                            )

                            for article in issue_articles:
                                article["journal_id"] = issue_journal_id
                                article["journal_url"] = journal_match
                                article.setdefault(
                                    "discovery_sources", []
                                ).append("archive")

                            articles.extend(issue_articles)

                        except Exception as exc:
                            diagnostics["errors"].append({
                                "url": issue_url,
                                "error": str(exc)[:300]
                            })

                except Exception as exc:
                    diagnostics["errors"].append({
                        "url": archive_url,
                        "error": f"Archive discovery failed: {str(exc)[:300]}",
                        "failure_category": classify_failure(error=exc),
                    })

            # Fallback to /issue/current when /issue/archive yielded 0 issues
            # (e.g., journals.ieditore.com/index.php/NEU/en/issue/archive).
            if total_issue_links_found == 0 and not articles:
                current_urls = self.discover_current_issue_urls(
                    home_soup, base_url, journal_urls
                )
                for current_url in current_urls:
                    if current_url in visited_pages:
                        continue
                    visited_pages.add(current_url)
                    try:
                        _, current_soup, _ = await self.fetch_soup(current_url)
                        current_articles = self.collect_article_links(
                            current_soup, current_url, base_url
                        )
                        if current_articles:
                            total_issue_links_found += 1
                            for article in current_articles:
                                article.setdefault("discovery_sources", []).append("current_issue")
                            articles.extend(current_articles)
                            break
                    except Exception as exc:
                        diagnostics["errors"].append({
                            "url": current_url,
                            "error": f"Current issue fallback failed: {str(exc)[:250]}",
                            "failure_category": classify_failure(error=exc),
                        })

            # Save discovered journal contexts.
            for discovered_url in discovered_journals:
                discovered_id = stable_id(
                    urlparse(discovered_url).netloc
                    + urlparse(discovered_url).path.rstrip("/")
                )

                discovered_data = {
                    "journal_id": discovered_id,
                    "start_url": discovered_url,
                    "resolved_url": discovered_url,
                    "platform_detection": detection,
                    "updated_at": now(),
                }

                try:
                    store.save_journal(discovered_id, discovered_data)
                except Exception as exc:
                    diagnostics["errors"].append({
                        "url": discovered_url,
                        "error": f"Journal persistence failed: {str(exc)[:200]}"
                    })

        except Exception as exc:
            diagnostics["errors"].append({
                "phase": "archive_discovery",
                "error": str(exc)[:300]
            })

        # Deduplicate canonical article URLs and merge discovery sources.
        unique_articles = {}

        for item in articles:
            canonical_url = self.normalize_article_url(
                item.get("article_url", "")
            )

            if not canonical_url:
                continue

            item["article_url"] = canonical_url
            sources = item.get("discovery_sources", [])

            if canonical_url not in unique_articles:
                item["discovery_sources"] = list(dict.fromkeys(sources))
                unique_articles[canonical_url] = item
            else:
                existing = unique_articles[canonical_url]

                existing_sources = existing.setdefault("discovery_sources", [])
                for source in sources:
                    if source not in existing_sources:
                        existing_sources.append(source)

                if not existing.get("journal_id") and item.get("journal_id"):
                    existing["journal_id"] = item["journal_id"]

                if not existing.get("journal_url") and item.get("journal_url"):
                    existing["journal_url"] = item["journal_url"]

        articles = list(unique_articles.values())

        output_dir = Path(settings.local_data_dir) / "pdfs"
        processed = []
        download_attempt_limit = max(0, int(max_pdfs))
        seen_pdf_urls = set()
        seen_article_pdf_pairs = set()

        for item in articles:
            if diagnostics["pdf_download_attempts"] >= download_attempt_limit:
                break

            article_url = item["article_url"]
            try:
                # Optional incremental crawling (disabled by default until verified
                # against historical records; skips ONLY complete verified records).
                if skip_existing and not force_reprocess:
                    try:
                        existing_art = store.get_document("articles", stable_id(article_url))
                    except Exception:
                        existing_art = None
                    should_skip, skip_reason = should_skip_article(
                        existing_article=existing_art,
                        force_reprocess=force_reprocess,
                    )
                    if should_skip:
                        diagnostics["skipped_existing_articles"] += 1
                        continue

                _, article_soup, _ = await self.fetch_soup(article_url)
                diagnostics["article_pages_opened"] += 1
                html_metadata = extract_html_metadata(article_soup, article_url)

                if skip_existing and not force_reprocess:
                    html_doi_val = ((html_metadata.get("fields") or {}).get("doi") or {}).get("value")
                    if html_doi_val:
                        doi_existing = store.find_article_by_doi(html_doi_val)
                        should_skip_doi, _ = should_skip_article(
                            existing_article=None,
                            force_reprocess=force_reprocess,
                            doi_match_article=doi_existing,
                        )
                        if should_skip_doi:
                            diagnostics["skipped_existing_articles"] += 1
                            continue

                candidates = self.collect_pdf_candidates(article_soup, article_url)
                diagnostics["pdf_candidates_found"] += len(candidates)

                for candidate_url in candidates:
                    if diagnostics["pdf_download_attempts"] >= download_attempt_limit:
                        break

                    candidate_path = urlparse(candidate_url).path.lower()
                    if "/article/view/" in candidate_path:
                        diagnostics["galley_pages_opened"] += 1

                    resolved_url = await self.resolve_pdf_url(
                        candidate_url, article_url
                    )
                    if not resolved_url:
                        diagnostics["invalid_or_failed_pdfs"] += 1
                        diagnostics["errors"].append({
                            "phase": "resolve_pdf_url",
                            "article_url": article_url,
                            "candidate_url": candidate_url,
                            "details": self.last_resolver_failure or {
                                "reason": "Could not resolve candidate to a PDF URL"
                            },
                        })
                        continue

                    resolved_url = self.normalize_pdf_url(resolved_url)
                    diagnostics["download_urls_resolved"] += 1

                    if resolved_url in seen_pdf_urls:
                        diagnostics["duplicate_pdf_urls_skipped"] += 1
                        continue

                    seen_pdf_urls.add(resolved_url)
                    diagnostics["pdf_download_attempts"] += 1
                    downloaded = await self.fetch_pdf(resolved_url, output_dir)

                    if not downloaded:
                        diagnostics["invalid_or_failed_pdfs"] += 1
                        diagnostics["errors"].append({
                            "phase": "fetch_pdf",
                            "article_url": article_url,
                            "candidate_url": candidate_url,
                            "resolved_url": resolved_url,
                            "details": self.last_pdf_failure or {
                                "reason": "PDF download failed without additional diagnostics"
                            },
                        })
                        continue

                    diagnostics["pdf_downloaded"] += 1

                    # Normalize the redirect target too, then avoid extracting
                    # and saving the same article/PDF bytes through another URL.
                    downloaded["final_url"] = self.normalize_pdf_url(
                        downloaded["final_url"]
                    )
                    article_pdf_key = (article_url, downloaded["sha256"])
                    if article_pdf_key in seen_article_pdf_pairs:
                        diagnostics["duplicate_pdf_content_skipped"] += 1
                        continue
                    seen_article_pdf_pairs.add(article_pdf_key)

                    try:
                        extracted = await run_pdf_task_async(
                            self.extract_pdf,
                            downloaded["path"],
                            keyword,
                            downloaded["final_url"],
                            timeout=float(settings.pdf_processing_timeout_seconds),
                        )
                    except TimeoutError as exc:
                        diagnostics["failed_extractions"] += 1
                        diagnostics["pdf_timeouts"] = diagnostics.get("pdf_timeouts", 0) + 1
                        diagnostics["errors"].append({
                            "phase": "pdf_extraction",
                            "article_url": article_url,
                            "pdf_url": downloaded["final_url"],
                            "error": f"PDF_PROCESSING_TIMEOUT: {str(exc)[:260]}",
                            "failure_category": "TIMEOUT",
                        })
                        continue
                    except Exception as exc:
                        diagnostics["failed_extractions"] += 1
                        diagnostics["errors"].append({
                            "phase": "pdf_extraction",
                            "article_url": article_url,
                            "pdf_url": downloaded["final_url"],
                            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                        })
                        continue
                    if extracted.get("ocr_pages"):
                        diagnostics["pdfs_using_ocr"] += 1
                        diagnostics["ocr_pages_processed"] += len(extracted["ocr_pages"])

                    html_fields = html_metadata.get("fields", {})
                    html_value = lambda key: (html_fields.get(key) or {}).get("value")
                    html_source = lambda key: (html_fields.get(key) or {}).get("source")

                    pdf_title = extracted.get("title")
                    html_title = repair_mojibake(html_value("title"))
                    pdf_authors = list(extracted.get("authors") or [])
                    raw_html_authors = html_value("authors") or []
                    html_authors = [
                        repair_mojibake(a) if isinstance(a, str) else a
                        for a in raw_html_authors
                    ]

                    # Evidence-based title resolution: prioritize accurate OJS HTML
                    # structured citation metadata; use PDF layout as evidence/fallback.
                    extraction_warnings = list(extracted.get("warnings") or [])
                    title, title_source, title_merge_warnings = select_best_title(
                        html_title=html_title,
                        html_source=html_source("title"),
                        pdf_title=pdf_title,
                        pdf_source=(extracted.get("metadata_sources") or {}).get("title") or "PDF_LAYOUT",
                    )
                    extraction_warnings.extend(title_merge_warnings)

                    doi = html_value("doi") or extracted.get("doi")

                    # Combine HTML and PDF authors via normalized deduplication
                    # without creating duplicate records or losing genuine authors.
                    merged_author_entries, author_source, author_merge_warnings = merge_html_and_pdf_authors(
                        html_authors=html_authors,
                        html_source=html_source("authors"),
                        pdf_authors=pdf_authors,
                        pdf_source=(extracted.get("metadata_sources") or {}).get("authors") or "PDF_LAYOUT",
                    )
                    extraction_warnings.extend(author_merge_warnings)
                    selected_authors = [entry["name"] for entry in merged_author_entries]
                    author_src_by_name = {entry["name"]: entry.get("source") for entry in merged_author_entries}

                    pdf_emails = list(extracted.get("emails") or [])
                    html_emails = [
                        em for em in normalize_emails(html_value("emails"))
                        if not is_editorial_email(em) and not is_suspicious_email(em)
                    ]
                    emails = [
                        em for em in dict.fromkeys(pdf_emails + html_emails)
                        if not is_suspicious_email(em)
                    ]
                    email_source = (
                        (extracted.get("metadata_sources") or {}).get("emails")
                        if pdf_emails
                        else (html_source("emails") if html_emails else None)
                    )
                    publication_year = (
                        extracted.get("publication_year")
                        or html_value("publication_year")
                    )
                    document_type = (
                        extracted.get("document_type")
                        or html_value("document_type")
                    )

                    if not extracted["matched"]:
                        continue

                    diagnostics["keyword_matches"] += 1
                    if extraction_warnings:
                        diagnostics["errors"].extend({
                            "phase": "metadata_extraction",
                            "article_url": article_url,
                            "warning": warning,
                        } for warning in extraction_warnings)

                    email_evidence = list(extracted.get("email_evidence") or [])
                    html_email_field = html_fields.get("emails") or {}
                    if isinstance(html_email_field, dict) and html_emails:
                        for email_value in html_emails:
                            if email_value not in pdf_emails:
                                email_evidence.append({
                                    "email": email_value,
                                    "source": html_email_field.get("source") or "html_metadata",
                                    "page_number": None,
                                    "line_number": None,
                                    "context": "",
                                    "evidence_type": "html_metadata",
                                })

                    journal_domain = urlparse(article_url).netloc
                    built_author_data = build_author_email_records(
                        author_values=selected_authors,
                        email_values=emails,
                        email_evidence=email_evidence,
                        corresponding_author=extracted.get("corresponding_author"),
                        corresponding_email=extracted.get("corresponding_email"),
                        source=author_source or "PDF_LAYOUT",
                        journal_domain=journal_domain,
                    )
                    authors = deduplicate_author_records(built_author_data["authors"])
                    for a_rec in authors:
                        if a_rec.get("name") in author_src_by_name and author_src_by_name[a_rec["name"]]:
                            a_rec["source"] = author_src_by_name[a_rec["name"]]
                    unassigned_emails = built_author_data["unassigned_emails"]
                    editorial_emails = list(dict.fromkeys(
                        list(extracted.get("editorial_emails") or [])
                        + list(built_author_data.get("editorial_emails") or [])
                    ))

                    pdf_id = downloaded["sha256"]
                    article_id = stable_id(article_url)
                    html_doi_value = html_value("doi")
                    pdf_doi_value = extracted.get("doi")
                    verification = verify_cross_source(
                        html_title=html_title,
                        pdf_title=pdf_title,
                        selected_title=title,
                        title_source=title_source,
                        html_authors=html_authors,
                        pdf_authors=pdf_authors,
                        selected_authors=authors,
                        author_source=author_source,
                        html_doi=html_doi_value,
                        pdf_doi=pdf_doi_value,
                        emails=built_author_data["emails"],
                        email_source=email_source,
                    )
                    conf_bundle = {
                        "title_confidence": verification["title_confidence"],
                        "author_confidence": verification["author_confidence"],
                        "email_confidence": verification["email_confidence"],
                        "html_pdf_agreement": verification["html_pdf_agreement"],
                    }
                    if verification.get("review_flags"):
                        diagnostics["review_flagged_articles"] += 1

                    strategy_plan = plan_extraction_strategy(
                        platform=detection.get("platform"),
                        validated_profile=validated_profile,
                        has_usable_native_text=not bool(extracted.get("ocr_pages")),
                    )
                    trace = StrategyTrace(strategy_plan)
                    if html_title:
                        trace.record(html_source("title") or "HTML_CITATION", "succeeded", "html_title")
                    if pdf_title:
                        trace.record((extracted.get("metadata_sources") or {}).get("title") or "PDF_LAYOUT", "succeeded", "pdf_title")
                    if not extracted.get("ocr_pages"):
                        trace.record("PDF_OCR", "skipped", "usable_native_text")
                    else:
                        trace.record("PDF_OCR", "succeeded", f"ocr_pages={extracted['ocr_pages']}")

                    evidence_trace = {
                        "title": {
                            "selected_source": title_source,
                            "html_detail": (html_fields.get("title") or {}).get("evidence_detail"),
                            "pdf": (extracted.get("evidence_trace") or {}).get("title"),
                        },
                        "authors": {
                            "selected_source": author_source,
                            "html_detail": (html_fields.get("authors") or {}).get("evidence_detail"),
                            "pdf": (extracted.get("evidence_trace") or {}).get("authors"),
                        },
                        "doi": {
                            "selected_source": "pdf" if pdf_doi_value else (html_source("doi") if doi else None),
                            "html_detail": (html_fields.get("doi") or {}).get("evidence_detail"),
                            "pdf": (extracted.get("evidence_trace") or {}).get("doi"),
                        },
                        "emails": {
                            "selected_source": email_source,
                            "html_detail": (html_fields.get("emails") or {}).get("evidence_detail"),
                        },
                    }

                    field_confidence = dict(extracted.get("field_confidence") or {})
                    field_confidence["title"] = conf_bundle["title_confidence"]
                    field_confidence["authors"] = conf_bundle["author_confidence"]
                    field_confidence["emails"] = conf_bundle["email_confidence"]

                    pdf_record = {
                        "pdf_id": pdf_id,
                        "article_id": article_id,
                        "source_pdf_url": downloaded["final_url"],
                        "sha256": downloaded["sha256"],
                        "size_bytes": downloaded["size_bytes"],
                        "page_count": extracted["page_count"],
                        "content_start_page": extracted.get("content_start_page", 1),
                        "ocr_pages": extracted.get("ocr_pages", []),
                        "downloaded_at": now(),
                    }
                    article_record = {
                        "article_id": article_id,
                        "journal_id": item.get("journal_id", journal_id),
                        "article_url": article_url,
                        "pdf_id": pdf_id,
                        "title": title,
                        "pdf_title": pdf_title,
                        "html_title": html_title,
                        "title_source": title_source,
                        "doi": doi,
                        "keyword": keyword,
                        "matched_pages": extracted["matched_pages"],
                        "publication_year": publication_year,
                        "document_type": document_type,
                        "pdf_authors": pdf_authors,
                        "html_authors": html_authors,
                        "author_source": author_source,
                        "emails": built_author_data["emails"],
                        "email_source": email_source,
                        "unassigned_emails": unassigned_emails,
                        "editorial_emails": editorial_emails,
                        "corresponding_author": extracted.get("corresponding_author"),
                        "corresponding_email": extracted.get("corresponding_email"),
                        "metadata_sources": {
                            "title": title_source,
                            "authors": author_source,
                            "emails": email_source,
                            "doi": "pdf" if extracted.get("doi") else (html_source("doi") if doi else None),
                        },
                        "field_confidence": field_confidence,
                        "title_confidence": conf_bundle["title_confidence"],
                        "author_confidence": conf_bundle["author_confidence"],
                        "email_confidence": conf_bundle["email_confidence"],
                        "html_pdf_agreement": conf_bundle["html_pdf_agreement"],
                        "cross_source_verification": verification,
                        "review_flags": verification["review_flags"],
                        "extraction_trace": trace.to_dict(),
                        "evidence_trace": evidence_trace,
                        "extraction_warnings": extraction_warnings,
                        "content_start_page": extracted.get("content_start_page", 1),
                        "created_at": now(),
                    }

                    # Retain only evidence relevant to the requested fields.
                    relevant_fields = {
                        "title", "doi", "authors", "emails",
                        "publication_year", "document_type",
                    }
                    evidence = []
                    for email_item in email_evidence:
                        if isinstance(email_item, dict):
                            evidence.append({"field": "email_evidence", **email_item})
                    for field_name, field_evidence in (extracted.get("field_evidence") or {}).items():
                        if field_name in relevant_fields:
                            if isinstance(field_evidence, dict):
                                evidence.append({"field": field_name, **field_evidence})
                            else:
                                evidence.append({"field": field_name, "value": str(field_evidence)})
                    for field_name, field_data in html_fields.items():
                        if field_name in relevant_fields and field_data:
                            evidence.append({
                                "field": field_name,
                                **field_data,
                                "article_url": article_url,
                            })

                    try:
                        store.save_pdf_and_records(
                            downloaded["path"],
                            pdf_record,
                            article_record,
                            authors,
                            evidence,
                        )
                        diagnostics["firebase_saved"] += 1
                    except Exception as exc:
                        diagnostics["errors"].append({
                            "phase": "firebase_save",
                            "article_url": article_url,
                            "pdf_url": downloaded["final_url"],
                            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                        })
                        continue

                    if title and str(title).strip():
                        diagnostics["valid_titles"] += 1
                    for a_rec in authors:
                        if (a_rec.get("name") or "").strip():
                            diagnostics["valid_authors"] += 1
                        else:
                            diagnostics["missing_author_names"] += 1
                        if a_rec.get("email"):
                            diagnostics["emails_matched"] += 1
                    diagnostics["emails_found"] += len(built_author_data["emails"])
                    diagnostics["unassigned_emails"] += len(unassigned_emails)
                    diagnostics["editorial_emails"] += len(editorial_emails)

                    processed.append({
                        "article_title": title,
                        "title_source": title_source,
                        "title_confidence": conf_bundle["title_confidence"],
                        "author_confidence": conf_bundle["author_confidence"],
                        "email_confidence": conf_bundle["email_confidence"],
                        "html_pdf_agreement": conf_bundle["html_pdf_agreement"],
                        "review_flags": verification["review_flags"],
                        "extraction_trace": trace.to_dict(),
                        "doi": doi,
                        "pdf_url": downloaded["final_url"],
                        "matched_pages": extracted["matched_pages"],
                        "authors": [
                            {
                                "name": author["name"],
                                "email": author.get("email"),
                                "email_match_source": author.get("email_match_source"),
                                "email_match_confidence": author.get("email_match_confidence"),
                            }
                            for author in authors
                        ],
                        "author_source": author_source,
                        "emails": built_author_data["emails"],
                        "unassigned_emails": unassigned_emails,
                        "editorial_emails": editorial_emails,
                        "publication_year": publication_year,
                    })

            except Exception as exc:
                diagnostics["errors"].append({
                    "phase": "article_processing",
                    "article_url": article_url,
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                    "failure_category": classify_failure(error=exc),
                })
                continue

        if not articles:
            diagnostics.setdefault("failure_category", "NO_ISSUES_FOUND")
        elif diagnostics["pdf_downloaded"] == 0 and diagnostics["article_pages_opened"] > 0:
            diagnostics.setdefault("failure_category", "NO_PDF_FOUND")

        # Record a candidate-only adapter profile observation (never auto-validated).
        try:
            default_adapter_store.record_observation(
                url=base_url,
                platform=detection.get("platform"),
                ojs_major=detection.get("ojs_major"),
                ojs_version=detection.get("ojs_version"),
                title_source=processed[0].get("title_source") if processed else None,
                author_source=processed[0].get("author_source") if processed else None,
                archive_pattern="issue/archives" if "/issue/archives" in base_url.lower() else ("issue/archive" if "/issue/archive" in base_url.lower() else detection.get("page_type")),
                succeeded=bool(processed or diagnostics["valid_titles"] > 0),
                failure_category=diagnostics.get("failure_category"),
            )
        except Exception:
            pass

        return {
            "journal": journal_data,
            "search": {
                "search_page": search_page,
                "search_status": search_status,
                "search_form": search_form,
                "search_result_url": search_result,
                "discovered_journals": discovered_journals,
            },
            "discovered_article_count": len(articles),
            "matching_pdf_count": len(processed),
            "diagnostics": diagnostics,
            "results": processed
        }
