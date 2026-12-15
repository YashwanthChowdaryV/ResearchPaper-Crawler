import asyncio
import hashlib
import json
import re
import uuid
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse, urlencode, parse_qsl
from typing import Any

import fitz
import httpx
from playwright.async_api import async_playwright
from bs4 import BeautifulSoup
from app.config import settings
from app.firebase_store import store
from app.metadata_extractor import extract_pdf_metadata
from app.html_metadata_extractor import extract_html_metadata
from app.author_email_extractor import (
    extract_pdf_email_evidence,
    extract_emails_from_text,
    extract_email_evidence_from_text,
    build_author_email_records,
)

from app.ocr_extractor import ocr_page

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.I)
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
ARTICLE_PATH_RE = re.compile(r"/article/view/\d+", re.I)
ISSUE_PATH_RE = re.compile(r"/issue/view/\d+", re.I)

def now():
    return datetime.now(timezone.utc).isoformat()

def stable_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def normalize_emails(*values) -> list[str]:
    """Accept strings, lists, and simple email dictionaries; return unique emails."""
    found = []
    for value in values:
        if value is None:
            continue
        if isinstance(value, dict):
            value = value.get("email") or value.get("value") or []
        if isinstance(value, str):
            candidates = EMAIL_RE.findall(value)
        elif isinstance(value, (list, tuple, set)):
            candidates = []
            for item in value:
                if isinstance(item, dict):
                    item = item.get("email") or item.get("value") or ""
                if isinstance(item, str):
                    candidates.extend(EMAIL_RE.findall(item))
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
    """Raised when both HTTP and normal browser navigation are denied."""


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
                        await asyncio.sleep(2 ** attempt)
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
        return str(response.url), BeautifulSoup(response.text, "lxml"), response

    def detect_ojs(self, soup: BeautifulSoup, url: str) -> dict:
        html = str(soup).lower()
        signals = []
        if "pkp" in html or "ojs" in html or "open journal systems" in html:
            signals.append("PKP/OJS text or assets")
        if soup.select_one('a[href*="/issue/archive"], a[href*="/issue/view/"]'):
            signals.append("OJS issue route")
        if soup.select_one('a[href*="/article/view/"]'):
            signals.append("OJS article route")
        if soup.select_one('meta[name="generator"][content*="Open Journal Systems" i]'):
            signals.append("OJS generator metadata")
        return {
            "platform": "OJS_CANDIDATE" if signals else "UNKNOWN",
            "signals": signals,
            "confidence": min(0.99, 0.45 + 0.18 * len(signals)) if signals else 0.0,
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
        if form_info["method"] == "post":
            response = await self.client.post(form_info["action"], data=data)
        else:
            response = await self.client.get(form_info["action"], params=data)
        response.raise_for_status()
        return str(response.url), BeautifulSoup(response.text, "lxml"), response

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
                    await browser.close()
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
                result = {"url": page.url, "html": await page.content()}
                await browser.close()
                return result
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
        if re.search(r"/article/download/\d+/\d+(?:/\d+)?/?$", path, re.I):
            path = path.rstrip("/")
        return urlunparse((
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            parsed.params,
            parsed.query,
            "",
        ))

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

    def discover_archive_urls(self, soup: BeautifulSoup, page_url: str) -> list[str]:
        """Find explicit archive links, then derive journal-specific OJS archive routes."""
        archives = []
        for anchor in soup.select("a[href]"):
            href = urljoin(page_url, anchor.get("href", ""))
            if self.same_site(page_url, href) and re.search(r"/issue/archive/?$", urlparse(href).path, re.I):
                archives.append(href.split("#", 1)[0])

        journal_urls = self.discover_journal_urls(soup, page_url)
        for journal_url in journal_urls:
            archives.append(urljoin(journal_url.rstrip("/") + "/", "issue/archive"))

        # A supplied archive URL can itself be the starting page.
        if re.search(r"/issue/archive/?$", urlparse(page_url).path, re.I):
            archives.append(page_url)
        return list(dict.fromkeys(archives)), journal_urls

    def collect_pagination(self, soup: BeautifulSoup, page_url: str, base_url: str):
        urls = []
        for a in soup.select("a[href]"):
            href = urljoin(page_url, a.get("href", ""))
            text = clean_text(a.get_text(" ", strip=True)).lower()
            rel = " ".join(a.get("rel", [])).lower()
            if not self.same_site(base_url, href):
                continue
            if "next" in rel or text in {"next", "›", "»", "next page"}:
                urls.append(href)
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
        """Collect direct PDF links and OJS galley pages for later resolution."""
        candidates = []
        article_parsed = urlparse(article_url)
        context_match = re.match(
            r"^(.*?/index\.php/[^/]+)(?:/|$)", article_parsed.path, re.I
        )
        context_prefix = context_match.group(1) if context_match else ""

        for element in soup.select(
            "a[href], iframe[src], embed[src], object[data], "
            'meta[name="citation_pdf_url"]'
        ):
            href = (
                element.get("href") or element.get("src")
                or element.get("data") or element.get("content")
            )
            if not href:
                continue

            url = urljoin(article_url, href.strip())
            parsed = urlparse(url)
            if parsed.netloc.lower() == article_parsed.netloc.lower():
                if context_prefix and re.match(
                    r"^/article/(?:view|download)/\d+", parsed.path, re.I
                ):
                    url = urlunparse((
                        parsed.scheme, parsed.netloc,
                        context_prefix + parsed.path,
                        parsed.params, parsed.query, parsed.fragment,
                    ))
                    parsed = urlparse(url)

            label = " ".join([
                element.get_text(" ", strip=True)
                if hasattr(element, "get_text") else "",
                element.get("title", ""),
                element.get("aria-label", ""),
                " ".join(element.get("class", []))
                if isinstance(element.get("class"), list) else "",
            ]).lower()
            path = parsed.path.lower()

            if (
                path.endswith(".pdf")
                or "pdf" in label
                or "galley" in label
                or re.search(
                    r"/article/(?:view|download)/\d+/\d+(?:/\d+)?/?$",
                    path, re.I
                )
            ):
                # Keep crawling within the journal host. External references
                # (for example APA coverage-list PDFs) are not article galleys.
                if not self.same_site(article_url, url):
                    continue
                candidates.append(self.normalize_pdf_url(url))

        return list(dict.fromkeys(candidates))

    async def resolve_pdf_url(self, candidate_url: str, article_url: str):
        """Resolve an OJS galley HTML page to its actual PDF download endpoint."""
        self.last_resolver_failure = None
        candidate = urljoin(article_url, candidate_url)
        parsed = urlparse(candidate)
        path = parsed.path.lower()

        if not self.same_site(article_url, candidate):
            self.last_resolver_failure = {
                "url": candidate, "reason": "Candidate is outside the article host"
            }
            return None

        if (
            path.endswith(".pdf")
            or re.search(
                r"/article/download/\d+/\d+(?:/\d+)?/?$", path, re.I
            )
        ):
            return candidate

        try:
            response = await self.get(candidate)
        except Exception as exc:
            self.last_resolver_failure = {
                "url": candidate,
                "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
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
            "a[href], iframe[src], embed[src], object[data], "
            'meta[name="citation_pdf_url"]'
        ):
            href = (
                element.get("href") or element.get("src")
                or element.get("data") or element.get("content")
            )
            if not href:
                continue

            target = urljoin(page_url, href.strip())
            target_parsed = urlparse(target)
            if target_parsed.netloc.lower() == page_parsed.netloc.lower():
                if context_prefix and re.match(
                    r"^/article/(?:view|download)/\d+",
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

            is_download = bool(re.search(
                r"/article/download/\d+/\d+(?:/\d+)?/?$",
                target_path, re.I
            ))
            is_pdf_file = target_path.endswith(".pdf")
            has_download_label = any(
                token in label for token in ("download", "transferir", "pdf")
            )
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
        }
        return None

    async def fetch_pdf(self, url: str, output_dir: Path):
        assert self.client
        self.last_pdf_failure = None

        try:
            response = await self.get(url)
        except Exception as exc:
            self.last_pdf_failure = {
                "url": url,
                "reason": f"Request failed: {type(exc).__name__}: {str(exc)[:200]}",
            }
            return None

        content = response.content or b""
        if response.status_code != 200:
            self.last_pdf_failure = {
                "url": url,
                "final_url": str(response.url),
                "status_code": response.status_code,
                "content_type": response.headers.get("content-type"),
                "content_length": len(content),
                "reason": "Download endpoint returned a non-200 status",
            }
            return None

        if b"%PDF-" not in content[:1024]:
            self.last_pdf_failure = {
                "url": url,
                "final_url": str(response.url),
                "status_code": response.status_code,
                "content_type": response.headers.get("content-type"),
                "content_length": len(content),
                "content_disposition": response.headers.get("content-disposition"),
                "first_bytes": repr(content[:40]),
                "reason": "Response did not contain a PDF signature in the first 1024 bytes",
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
            "final_url": str(response.url),
            "size_bytes": len(content),
            "content_type": response.headers.get("content-type"),
        }


    def extract_pdf(self, pdf_path: Path, keyword: str, pdf_url: str):
        """Extract metadata and match keywords using native text or OCR text."""
        metadata = extract_pdf_metadata(pdf_path, pdf_url=pdf_url)
    
        page_texts = metadata.get("page_texts") or []
    
        if not page_texts:
            # Backward-compatible fallback if an older metadata extractor is used.
            with fitz.open(pdf_path) as document:
                page_texts = [
                    {
                        "page": page_no,
                        "text": page.get_text("text", sort=True) or "",
                        "text_source": "pymupdf",
                    }
                    for page_no, page in enumerate(document, start=1)
                ]
    
        # IMPORTANT: Pass OCR/native page text to the dedicated email extractor.

        # Email-aware OCR fallback:
        # OCR pages whose native text does not expose an email address.
        # Pages already processed by OCR are not processed a second time.
        email_ocr_pages = []
        email_ocr_warnings = []
        supplemental_email_evidence = []
        supplemental_emails = []

        page_text_by_number = {
            item.get("page"): item
            for item in page_texts
            if isinstance(item, dict)
        }

        try:
            with fitz.open(pdf_path) as document:
                for page_number, page in enumerate(document, start=1):
                    page_item = page_text_by_number.get(page_number, {})
                    page_text = page_item.get("text") or ""

                    # Native text or the existing OCR fallback already found
                    # an email. No additional OCR is needed for this page.
                    if extract_emails_from_text(page_text):
                        continue

                    if page_item.get("text_source") == "rapidocr":
                        continue

                    try:
                        ocr_text = ocr_page(page)

                        email_ocr_pages.append(page_number)

                        if not ocr_text.strip():
                            continue

                        found_emails = extract_emails_from_text(ocr_text)

                        if not found_emails:
                            continue

                        supplemental_emails.extend(found_emails)

                        supplemental_email_evidence.extend(
                            extract_email_evidence_from_text(
                                ocr_text,
                                source="rapidocr",
                                page_number=page_number,
                            )
                        )

                    except Exception as exc:
                        email_ocr_warnings.append(
                            f"Email OCR failed on page {page_number}: "
                            f"{type(exc).__name__}: {str(exc)[:180]}"
                        )

        except Exception as exc:
            email_ocr_warnings.append(
                f"Email OCR document processing failed: "
                f"{type(exc).__name__}: {str(exc)[:180]}"
            )

        # Preserve the existing native-text and OCR evidence extraction.
        email_data = extract_pdf_email_evidence(
            pdf_path,
            page_texts=page_texts,
        )

        # Merge newly recovered OCR email evidence.
        email_evidence = list(
            email_data.get("email_evidence") or []
        )

        email_evidence.extend(supplemental_email_evidence)

        all_emails = list(dict.fromkeys(
            list(email_data.get("emails") or [])
            + supplemental_emails
        ))

    
        def normalize_for_match(value: str) -> str:
            value = unicodedata.normalize("NFKD", value or "")
            value = "".join(ch for ch in value if not unicodedata.combining(ch))
            value = value.casefold().replace("-\n", "").replace("-\r\n", "")
            value = re.sub(r"[\s\u00ad]+", " ", value)
            return value.strip()
    
        normalized_keyword = normalize_for_match(keyword)
        matched_pages = []
    
        for item in page_texts:
            page_number = item.get("page")
            page_text = item.get("text") or ""
            normalized_page = normalize_for_match(page_text)
    
            if normalized_keyword and normalized_keyword in normalized_page:
                matched_pages.append(page_number)
    
        ocr_emails = []
    
        for page_item in page_texts:
            if page_item.get("text_source") == "rapidocr":
                ocr_emails.extend(EMAIL_RE.findall(page_item.get("text") or ""))
    
        emails = list(dict.fromkeys(
            list(metadata.get("emails") or [])
            + list(email_data.get("emails") or [])
            + [email.strip().lower() for email in ocr_emails]
            + all_emails
        ))
    
        email_evidence = list(email_data.get("email_evidence") or [])
    
        evidenced = {
            str(item.get("email", "")).strip().lower()
            for item in email_evidence if isinstance(item, dict)
        }
    
        for page_item in page_texts:
            if page_item.get("text_source") != "rapidocr":
                continue
    
            page_text = page_item.get("text") or ""
    
            for email in EMAIL_RE.findall(page_text):
                normalized_email = email.strip().lower()
    
                if normalized_email not in evidenced:
                    email_evidence.append({
                        "email": normalized_email,
                        "source": "rapidocr",
                        "page_number": page_item.get("page"),
                        "line_number": None,
                        "context": page_text[:1200],
                        "evidence_type": "ocr_text",
                    })
                    evidenced.add(normalized_email)
    
        return {
            "matched": bool(matched_pages),
            "matched_pages": matched_pages,
            "page_count": metadata.get("page_count", len(page_texts)),
            "title": metadata.get("title"),
            "doi": metadata.get("doi"),
            "authors": metadata.get("authors", []),
            "emails": emails,
            "email_evidence": email_evidence,
            "corresponding_author": metadata.get("corresponding_author"),
            "corresponding_email": metadata.get("corresponding_email"),
            "publication_year": metadata.get("publication_year"),
            "document_type": metadata.get("document_type"),
            "metadata_sources": metadata.get("metadata_sources", {}),
            "field_evidence": metadata.get("field_evidence", {}),
                        "warnings": (
                list(metadata.get("warnings") or [])
                + email_ocr_warnings
            ),
            "suspicious_author_candidates": metadata.get("suspicious_author_candidates", []),
            "pdf_metadata": metadata.get("pdf_metadata", {}),
            "pdf_metadata_author": (metadata.get("pdf_metadata") or {}).get("author"),
            "ocr_pages": sorted(set(
                list(metadata.get("ocr_pages") or [])
                + email_ocr_pages
            )),
            "ocr_attempted": bool(
                metadata.get("ocr_attempted", False)
                or email_ocr_pages
                or email_ocr_warnings
            ),
            "ocr_available": metadata.get("ocr_available"),
            "email_ocr_pages": email_ocr_pages,
            "email_ocr_warnings": email_ocr_warnings,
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
                    max_pages: int, max_pdfs: int):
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
            "pdfs_using_ocr": 0,
            "ocr_pages_processed": 0,
            "errors": []
        }
        try:
            base_url, home_soup, _ = await self.fetch_soup(journal_url)
        except JournalAccessBlocked as exc:
            blocked_detection = {
                "platform": "BLOCKED",
                "signals": [],
                "confidence": 0.0,
                "checked_url": journal_url,
                "reason": str(exc),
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
                    "search_status": "BLOCKED",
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
                    "errors": [{"url": journal_url, "error": str(exc)}],
                },
                "results": [],
            }

        detection = self.detect_ojs(home_soup, base_url)
        journal_id = stable_id(urlparse(base_url).netloc + urlparse(base_url).path.split("/")[1])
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

        if search_page:
            try:
                _, search_soup, _ = await self.fetch_soup(search_page)
                search_form = self.inspect_search_form(search_soup, search_page)
                if search_form:
                    result_url, result_soup, _ = await self.submit_search(search_form, keyword)
                    search_result = result_url
                    articles.extend(self.collect_article_links(result_soup, result_url, base_url))
                    search_status = "SUBMITTED"
                    queue = self.collect_pagination(result_soup, result_url, base_url)
                    page_count = 1
                    while queue and page_count < max_pages:
                        next_url = queue.pop(0)
                        if next_url in self.visited_pages:
                            continue
                        self.visited_pages.add(next_url)
                        _, next_soup, _ = await self.fetch_soup(next_url)
                        articles.extend(self.collect_article_links(next_soup, next_url, base_url))
                        queue.extend(self.collect_pagination(next_soup, next_url, base_url))
                        page_count += 1
                else:
                    search_status = "PAGE_FOUND_FORM_NOT_IDENTIFIED"
            except Exception as exc:
                search_status = f"FAILED: {type(exc).__name__}: {str(exc)[:180]}"

        # Browser-based search investigation: catches collapsed menus and JS-rendered search.
        # It is attempted if static inspection did not produce article results.
        if not articles:
            browser_result = await self.browser_search(base_url, keyword)
            if browser_result:
                browser_soup = BeautifulSoup(browser_result["html"], "lxml")
                articles.extend(self.collect_article_links(
                    browser_soup, browser_result["url"], base_url
                ))
                if articles:
                    search_status = "BROWSER_SEARCH_SUBMITTED"
                    search_result = browser_result["url"]
                elif search_status in {"NOT_FOUND", "PAGE_FOUND_FORM_NOT_IDENTIFIED"}:
                    search_status = "BROWSER_SEARCH_NO_ARTICLE_LINKS"

        # Archive fallback: discover journal contexts and their journal-specific archives.
        discovered_journals = []
        if not articles:
            archive_links, journal_urls = self.discover_archive_urls(home_soup, base_url)
            if not journal_urls:
                journal_urls = [base_url.rstrip("/")]
            discovered_journals = journal_urls

            issue_pages_opened = 0
            for archive_url in archive_links:
                if issue_pages_opened >= max_pages:
                    break
                try:
                    _, archive_soup, _ = await self.fetch_soup(archive_url)
                    issue_links = self.collect_issue_links(archive_soup, archive_url, base_url)
                    if not issue_links:
                        diagnostics["errors"].append({
                            "url": archive_url,
                            "error": "Archive page loaded but no OJS issue links were found",
                        })
                    for issue_url in issue_links:
                        if issue_pages_opened >= max_pages:
                            break
                        if issue_url in self.visited_pages:
                            continue
                        self.visited_pages.add(issue_url)
                        try:
                            _, issue_soup, _ = await self.fetch_soup(issue_url)
                            issue_pages_opened += 1
                            issue_articles = self.collect_article_links(issue_soup, issue_url, base_url)
                            journal_match = next(
                                (j for j in journal_urls if urlparse(issue_url).path.startswith(urlparse(j).path.rstrip("/") + "/")),
                                journal_urls[0] if journal_urls else base_url,
                            )
                            issue_journal_id = stable_id(urlparse(journal_match).netloc + urlparse(journal_match).path.rstrip("/"))
                            for article in issue_articles:
                                article["journal_id"] = issue_journal_id
                                article["journal_url"] = journal_match
                            articles.extend(issue_articles)
                        except Exception as exc:
                            diagnostics["errors"].append({"url": issue_url, "error": str(exc)[:300]})
                            continue
                except Exception as exc:
                    diagnostics["errors"].append({"url": archive_url, "error": str(exc)[:300]})
                    continue

            # Persist discovered journal contexts separately when a portal exposes multiple journals.
            for discovered_url in discovered_journals:
                discovered_id = stable_id(urlparse(discovered_url).netloc + urlparse(discovered_url).path.rstrip("/"))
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
                    diagnostics["errors"].append({"url": discovered_url, "error": f"Journal persistence failed: {str(exc)[:200]}"})

        # Deduplicate canonical article landing pages within this crawl only.
        # Do not reuse self.result_articles: one OJSCrawler instance may run
        # multiple jobs, and results from an earlier job must not leak forward.
        unique_articles = {}
        for item in articles:
            canonical_url = self.normalize_article_url(item.get("article_url", ""))
            if not canonical_url:
                continue
            item["article_url"] = canonical_url
            if canonical_url not in unique_articles:
                unique_articles[canonical_url] = item
            elif not unique_articles[canonical_url].get("journal_id") and item.get("journal_id"):
                unique_articles[canonical_url]["journal_id"] = item["journal_id"]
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
                _, article_soup, _ = await self.fetch_soup(article_url)
                diagnostics["article_pages_opened"] += 1
                html_metadata = extract_html_metadata(article_soup, article_url)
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

                    extracted = self.extract_pdf(
                        downloaded["path"], keyword, downloaded["final_url"]
                    )
                    if extracted.get("ocr_pages"):
                        diagnostics["pdfs_using_ocr"] += 1
                        diagnostics["ocr_pages_processed"] += len(extracted["ocr_pages"])

                    html_fields = html_metadata.get("fields", {})
                    html_value = lambda key: (html_fields.get(key) or {}).get("value")
                    html_source = lambda key: (html_fields.get(key) or {}).get("source")

                    title = html_value("title") or extracted.get("title")
                    doi = html_value("doi") or extracted.get("doi")
                    selected_authors = (
                        html_value("authors") or extracted.get("authors", [])
                    )
                    emails = normalize_emails(
                        html_value("emails"), extracted.get("emails")
                    )
                    publication_year = (
                        html_value("publication_year")
                        or extracted.get("publication_year")
                    )
                    document_type = (
                        html_value("document_type") or extracted.get("document_type")
                    )

                    if not extracted["matched"]:
                        continue

                    diagnostics["keyword_matches"] += 1
                    if extracted.get("warnings"):
                        diagnostics["errors"].extend({
                            "phase": "metadata_extraction",
                            "article_url": article_url,
                            "warning": warning,
                        } for warning in extracted["warnings"])

                    pdf_id = downloaded["sha256"]
                    article_id = stable_id(article_url)
                    pdf_record = {
                        "pdf_id": pdf_id,
                        "article_id": article_id,
                        "source_pdf_url": downloaded["final_url"],
                        "sha256": downloaded["sha256"],
                        "size_bytes": downloaded["size_bytes"],
                        "page_count": extracted["page_count"],
                        "downloaded_at": now(),
                    }
                    article_record = {
                        "article_id": article_id,
                        "journal_id": item.get("journal_id", journal_id),
                        "article_url": article_url,
                        "pdf_id": pdf_id,
                        "title": title,
                        "doi": doi,
                        "keyword": keyword,
                        "matched_pages": extracted["matched_pages"],
                        "publication_year": publication_year,
                        "document_type": document_type,
                        # Keep article-level emails as a fallback when the source
                        # does not identify which author owns a correspondence email.
                        "emails": emails,
                        "corresponding_author": extracted.get("corresponding_author"),
                        "corresponding_email": extracted.get("corresponding_email"),
                        "created_at": now(),
                    }

                    author_source = (
                        html_source("authors")
                        or extracted.get("metadata_sources", {}).get("authors")
                        or "PDF_TEXT"
                    )
                    email_evidence = list(extracted.get("email_evidence") or [])
                    html_email_field = html_fields.get("emails") or {}
                    if isinstance(html_email_field, dict):
                        html_email_values = html_email_field.get("value") or []
                        if isinstance(html_email_values, str):
                            html_email_values = [html_email_values]
                        html_context = html_email_field.get("evidence") or ""
                        for email_value in html_email_values:
                            if isinstance(email_value, str):
                                email_evidence.append({
                                    "email": email_value,
                                    "source": html_email_field.get("source") or "html_metadata",
                                    "page_number": None,
                                    "line_number": None,
                                    "context": str(html_context),
                                    "evidence_type": "html_metadata",
                                })

                    authors = self.build_author_records(
                        selected_authors,
                        emails,
                        source=author_source,
                        corresponding_author=extracted.get("corresponding_author"),
                        corresponding_email=extracted.get("corresponding_email"),
                        email_evidence=email_evidence,
                    )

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

                    processed.append({
                        "article_title": title,
                        "doi": doi,
                        "pdf_url": downloaded["final_url"],
                        "matched_pages": extracted["matched_pages"],
                        "authors": [
                            {"name": author["name"], "email": author.get("email")}
                            for author in authors
                        ],
                        "emails": emails,
                        "publication_year": publication_year,
                    })

            except Exception as exc:
                diagnostics["errors"].append({
                    "phase": "article_processing",
                    "article_url": article_url,
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                })
                continue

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