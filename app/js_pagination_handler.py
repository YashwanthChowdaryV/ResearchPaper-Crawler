"""Client-side pagination, Load More clicking, and bounded infinite scrolling for Pattern 6."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.publisher_discovery import canonicalize_url, deduplicate_urls, same_host

_NEXT_LABEL_RE = re.compile(r"^\s*(?:next|older|more|next\s+page|›|»)\s*$", re.I)


def discover_pagination_urls_dom(html_or_soup: str | BeautifulSoup, page_url: str) -> list[str]:
    """Find next-page URLs from rendered DOM pagination anchors."""
    soup = html_or_soup if isinstance(html_or_soup, BeautifulSoup) else BeautifulSoup(html_or_soup or "", "lxml")
    out: list[str] = []
    for a in soup.select("a[href]"):
        raw = (a.get("href") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        rel = " ".join(a.get("rel") or []).lower()
        aria = (a.get("aria-label") or "").lower()
        text = a.get_text(" ", strip=True)
        if "next" in rel or "next page" in aria or _NEXT_LABEL_RE.match(text):
            full = urljoin(page_url, raw)
            if same_host(page_url, full):
                out.append(canonicalize_url(full))
    return deduplicate_urls(out)


class PaginationState:
    """Prevents repeated page processing and infinite pagination loops."""

    def __init__(self, max_pages: int = 3):
        self.max_pages = max(1, int(max_pages))
        self.visited: set[str] = set()
        self.pages_processed: int = 0

    def can_visit(self, url: str) -> bool:
        canon = canonicalize_url(url)
        return bool(canon) and canon not in self.visited and self.pages_processed < self.max_pages

    def mark_visited(self, url: str) -> None:
        canon = canonicalize_url(url)
        if canon and canon not in self.visited:
            self.visited.add(canon)
            self.pages_processed += 1


async def scroll_bounded(
    page: Any,
    max_scrolls: int = 3,
    wait_ms: int = 900,
    load_more_selector: str | None = None,
) -> dict[str, int]:
    """Perform bounded infinite scrolling and optional 'Load more' clicks safely."""
    scrolls_done = 0
    clicks_done = 0
    prev_height = 0
    for _ in range(max(0, int(max_scrolls))):
        try:
            cur_height = int(await page.evaluate("document.body ? document.body.scrollHeight : 0"))
        except Exception:
            break
        if cur_height <= prev_height and scrolls_done > 0:
            if load_more_selector:
                try:
                    btn = page.locator(load_more_selector).first
                    if await btn.count() > 0 and await btn.is_visible():
                        await btn.click(timeout=3000)
                        clicks_done += 1
                        await page.wait_for_timeout(wait_ms)
                        continue
                except Exception:
                    pass
            break
        prev_height = cur_height
        try:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            scrolls_done += 1
            await page.wait_for_timeout(wait_ms)
        except Exception:
            break
    return {"scrolls_done": scrolls_done, "load_more_clicks": clicks_done}
