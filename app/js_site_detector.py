"""Detect client-side rendering requirements and anti-bot/WAF gates for Pattern 6.

Classifies any target strictly into one of the six required primary classes:
  - JS_REQUIRED
  - JS_ENHANCED
  - PUBLIC_API_AVAILABLE
  - STATIC_HTML
  - BLOCKED_OR_RESTRICTED
  - UNSUPPORTED_OR_UNAVAILABLE
"""
from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

_ANTI_BOT_RE = re.compile(
    r"just a moment\.\.\.|challenges\.cloudflare\.com|cf-browser-verification|"
    r"making sure you['’]re not a bot|anubis_challenge|"
    r"bm-verify|ak_bmsc|perimeterx|px-captcha|datadome|verify you are human|"
    r"/products/assets/challenge-|access denied|<title[^>]*>\s*client\s+challenge\s*</title>|"
    r"the request could not be satisfied",
    re.I,
)
_CAPTCHA_GATE_RE = re.compile(r"hcaptcha\.com/1/api\.js", re.I)
_SPA_SHELL_RE = re.compile(
    r'<div[^>]+id=["\'](?:root|app|__next|__nuxt|q-app)["\'][^>]*>\s*</div>|'
    r"<app-root[^>]*>\s*</app-root>",
    re.I,
)
_FW_PATTERNS = (
    ("NEXT_JS", re.compile(r"__NEXT_DATA__|/_next/static/", re.I)),
    ("NUXT_SSR", re.compile(r"__NUXT__|data-n-head|/_nuxt/", re.I)),
    ("ANGULAR_SPA", re.compile(r"ng-version=|<app-root|polyfills-[a-z0-9]+\.js", re.I)),
    ("EMBER_SPA", re.compile(r"ember-application|osf-preprints|data-test-ember", re.I)),
    ("VUE_SPA", re.compile(r"data-v-[a-f0-9]{6,}|__vue__", re.I)),
    ("REACT_SPA", re.compile(r"data-reactroot|react-dom|__REACT_DEVTOOLS|__INITIAL_STATE__|data-hydrated", re.I)),
    ("WEB_COMPONENTS", re.compile(r"customElements\.define|<[a-z]+-[a-z]+[^>]*\bshadowrootmode=", re.I)),
)


def detect_access_restriction(
    status_code: int | None,
    html_text: str | None,
) -> str | None:
    """Return a non-null restriction label if the response is gated or blocked."""
    html = html_text or ""
    if status_code in (401, 403, 407, 451):
        if _ANTI_BOT_RE.search(html[:30000]):
            return "CLOUDFLARE_OR_ANTI_BOT_403"
        return f"HTTP_{status_code}_RESTRICTED"
    if status_code == 202 and len(html.strip()) < 3500:
        return "WAF_JS_CHALLENGE_202"
    head = html[:30000]
    m_ab = _ANTI_BOT_RE.search(head)
    if m_ab:
        return f"ANTI_BOT_CHALLENGE:{m_ab.group(0).lower()[:40]}"
    if _CAPTCHA_GATE_RE.search(head):
        return "CAPTCHA_GATE"
    if re.search(r"<title[^>]*>\s*please\s+wait\s*</title>", head, re.I) and "challenge" in head.lower():
        return "JS_BOT_CHALLENGE_PAGE"
    return None


def detect_js_frameworks(html_text: str | None) -> list[str]:
    sample = (html_text or "")[:150000]
    return [name for name, pat in _FW_PATTERNS if pat.search(sample)]


def count_article_signals(html_text: str | None) -> dict[str, int]:
    soup = BeautifulSoup(html_text or "", "lxml")
    hrefs = [a.get("href", "") for a in soup.select("a[href]")]
    art_re = re.compile(
        r"(/article[s]?/[^/?#]+|/content/\d+|/fullarticle/\d+|/articles/view/\d+|"
        r"/doi/(?:full|abs)/10\.\d{4,9}/|/works/W\d+|/preprints/[^/]+/[a-z0-9]{5,})",
        re.I,
    )
    pdf_count = sum(1 for h in hrefs if ".pdf" in h.lower())
    art_count = len({h for h in hrefs if art_re.search(h)})
    text_len = len(soup.get_text(" ", strip=True))
    scripts = len(soup.find_all("script"))
    return {
        "article_links": art_count,
        "pdf_links": pdf_count,
        "text_length": text_len,
        "script_count": scripts,
    }


def classify_site_rendering(
    http_status: int | None,
    http_html: str | None,
    rendered_html: str | None = None,
    json_api_count: int = 0,
    has_public_api: bool = False,
) -> dict[str, Any]:
    """Compare raw HTTP HTML against optional Playwright-rendered DOM and classify."""
    restriction = detect_access_restriction(http_status, http_html)
    if restriction:
        return {
            "classification": "BLOCKED_OR_RESTRICTED",
            "reason": restriction,
            "frameworks": detect_js_frameworks(http_html),
            "requires_browser": False,
        }
    if http_status is None or http_status >= 400:
        return {
            "classification": "UNSUPPORTED_OR_UNAVAILABLE",
            "reason": f"HTTP_{http_status}" if http_status else "UNREACHABLE",
            "frameworks": [],
            "requires_browser": False,
        }

    frameworks = detect_js_frameworks(http_html)
    spa_shell = bool(_SPA_SHELL_RE.search(http_html or ""))
    http_sig = count_article_signals(http_html)

    if has_public_api or json_api_count > 0:
        if spa_shell or http_sig["article_links"] == 0:
            return {
                "classification": "PUBLIC_API_AVAILABLE",
                "reason": "Structured public JSON/REST API serves article data behind dynamic UI",
                "frameworks": frameworks,
                "http_signals": http_sig,
                "requires_browser": False,
            }

    if rendered_html:
        ren_restriction = detect_access_restriction(200, rendered_html)
        if ren_restriction:
            return {
                "classification": "BLOCKED_OR_RESTRICTED",
                "reason": f"RENDERED_{ren_restriction}",
                "frameworks": frameworks,
                "requires_browser": False,
            }
        ren_sig = count_article_signals(rendered_html)
        delta = ren_sig["article_links"] - http_sig["article_links"]
        if (http_sig["article_links"] == 0 and ren_sig["article_links"] > 0) or spa_shell or (
            http_sig["text_length"] < 400 and ren_sig["text_length"] > 1200
        ):
            return {
                "classification": "JS_REQUIRED",
                "reason": f"Article links {http_sig['article_links']} -> {ren_sig['article_links']} after JS execution",
                "frameworks": frameworks or detect_js_frameworks(rendered_html),
                "http_signals": http_sig,
                "rendered_signals": ren_sig,
                "article_delta": delta,
                "requires_browser": True,
            }
        if delta > 0 or frameworks:
            return {
                "classification": "JS_ENHANCED",
                "reason": f"Initial HTML exposes {http_sig['article_links']} links; JS delta={delta:+d}",
                "frameworks": frameworks or detect_js_frameworks(rendered_html),
                "http_signals": http_sig,
                "rendered_signals": ren_sig,
                "article_delta": delta,
                "requires_browser": delta > 0,
            }
        return {
            "classification": "STATIC_HTML",
            "reason": f"No article delta after JS ({http_sig['article_links']} links static)",
            "frameworks": frameworks,
            "http_signals": http_sig,
            "rendered_signals": ren_sig,
            "article_delta": 0,
            "requires_browser": False,
        }

    # Pre-render heuristic before Playwright runs.
    if spa_shell or (http_sig["article_links"] == 0 and http_sig["text_length"] < 600 and http_sig["script_count"] >= 3):
        return {
            "classification": "JS_REQUIRED",
            "reason": "Empty SPA shell / low initial text with multiple JS bundles",
            "frameworks": frameworks,
            "http_signals": http_sig,
            "requires_browser": True,
        }
    if frameworks:
        return {
            "classification": "JS_ENHANCED",
            "reason": "JS framework detected with server-rendered HTML content",
            "frameworks": frameworks,
            "http_signals": http_sig,
            "requires_browser": False,
        }
    return {
        "classification": "STATIC_HTML",
        "reason": "Initial HTML contains usable content without SPA shell",
        "frameworks": [],
        "http_signals": http_sig,
        "requires_browser": False,
    }
