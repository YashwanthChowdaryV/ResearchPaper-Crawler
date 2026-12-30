"""Reusable, crash-isolated Playwright browser engine for Pattern 6.

Key reliability guarantees:
  - Reuses ONE Chromium browser and context across all pages in a crawl.
  - Strict ``try/finally`` cleanup of pages, context, browser, and Playwright.
  - Uses ``domcontentloaded`` + targeted selector waits (never relies solely on ``networkidle``).
  - Recovers cleanly from ``TargetClosedError`` / transient browser crashes.
  - Captures public XHR/Fetch JSON responses for ``js_api_discovery``.
  - Never attempts to bypass CAPTCHA, Cloudflare, WAF, or authentication gates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.js_api_discovery import is_candidate_json_endpoint
from app.js_pagination_handler import scroll_bounded
from app.js_site_detector import detect_access_restriction

DEFAULT_JS_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)


@dataclass
class RenderResult:
    url: str
    final_url: str
    status: int | None = None
    html: str = ""
    json_payloads: list[dict[str, Any]] = field(default_factory=list)
    restriction: str | None = None
    error: str | None = None
    error_type: str | None = None
    scroll_stats: dict[str, int] = field(default_factory=dict)


class JsBrowserEngine:
    """Async context manager managing a single reused headless Chromium instance."""

    def __init__(
        self,
        timeout_seconds: float = 20.0,
        user_agent: str = DEFAULT_JS_USER_AGENT,
        headless: bool = True,
    ):
        self.timeout_ms = int(max(5.0, float(timeout_seconds)) * 1000)
        self.user_agent = user_agent
        self.headless = headless
        self._pw_cm: Any = None
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None

    async def __aenter__(self) -> "JsBrowserEngine":
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()

    async def _ensure_context(self) -> Any:
        if self._context is not None:
            return self._context
        from playwright.async_api import async_playwright

        if self._pw is None:
            self._pw_cm = async_playwright()
            self._pw = await self._pw_cm.__aenter__()
        if self._browser is None:
            self._browser = await self._pw.chromium.launch(headless=self.headless)
        self._context = await self._browser.new_context(user_agent=self.user_agent)
        return self._context

    async def _reset_context(self) -> None:
        for obj, meth in ((self._context, "close"), (self._browser, "close")):
            if obj is not None:
                try:
                    await getattr(obj, meth)()
                except Exception:
                    pass
        self._context = None
        self._browser = None

    async def close(self) -> None:
        """Close context, browser, and Playwright runtime safely (idempotent)."""
        await self._reset_context()
        if self._pw_cm is not None:
            try:
                await self._pw_cm.__aexit__(None, None, None)
            except Exception:
                pass
            self._pw_cm = None
            self._pw = None

    async def render_page(
        self,
        url: str,
        wait_selector: str | None = None,
        wait_ms: int = 1200,
        scroll_count: int = 0,
        load_more_selector: str | None = None,
        capture_json: bool = True,
        max_json_payloads: int = 5,
    ) -> RenderResult:
        """Render one URL in the reused browser context with TargetClosedError recovery."""
        last_err: Exception | None = None
        for attempt in range(2):
            page = None
            captured: list[dict[str, Any]] = []
            pending_tasks: list[tuple[str, Any]] = []
            try:
                ctx = await self._ensure_context()
                page = await ctx.new_page()

                if capture_json:
                    def _on_response(resp: Any) -> None:
                        try:
                            if len(pending_tasks) >= max_json_payloads:
                                return
                            ct = (resp.headers.get("content-type") or "").lower()
                            if resp.status == 200 and is_candidate_json_endpoint(resp.url, ct):
                                pending_tasks.append((resp.url, resp))
                        except Exception:
                            pass

                    page.on("response", _on_response)

                resp = await page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                status = resp.status if resp else None

                if wait_selector:
                    try:
                        await page.wait_for_selector(wait_selector, timeout=min(5000, self.timeout_ms))
                    except Exception:
                        pass
                if wait_ms > 0:
                    await page.wait_for_timeout(wait_ms)

                scroll_stats: dict[str, int] = {}
                html = await page.content()
                restriction = detect_access_restriction(status, html)
                if restriction:
                    return RenderResult(
                        url=url,
                        final_url=page.url,
                        status=status,
                        html=html,
                        restriction=restriction,
                    )

                if scroll_count > 0:
                    scroll_stats = await scroll_bounded(
                        page,
                        max_scrolls=scroll_count,
                        wait_ms=min(900, max(300, wait_ms)),
                        load_more_selector=load_more_selector,
                    )
                    html = await page.content()

                for r_url, r_obj in pending_tasks:
                    try:
                        body = await r_obj.json()
                        captured.append({"url": r_url, "payload": body})
                    except Exception:
                        continue

                return RenderResult(
                    url=url,
                    final_url=page.url,
                    status=status,
                    html=html,
                    json_payloads=captured,
                    scroll_stats=scroll_stats,
                )
            except Exception as exc:
                last_err = exc
                err_name = type(exc).__name__
                is_closed = "TargetClosed" in err_name or "target closed" in str(exc).lower() or "browser has been closed" in str(exc).lower()
                if is_closed and attempt == 0:
                    await self._reset_context()
                    continue
                return RenderResult(
                    url=url,
                    final_url=url,
                    error=f"{err_name}: {str(exc)[:220]}",
                    error_type="TARGET_CLOSED" if is_closed else ("TIMEOUT" if "timeout" in str(exc).lower() or "Timeout" in err_name else "BROWSER_ERROR"),
                )
            finally:
                if page is not None:
                    try:
                        await page.close()
                    except Exception:
                        pass
        return RenderResult(
            url=url,
            final_url=url,
            error=f"{type(last_err).__name__}: {str(last_err)[:220]}" if last_err else "UNKNOWN_BROWSER_ERROR",
            error_type="TARGET_CLOSED",
        )
