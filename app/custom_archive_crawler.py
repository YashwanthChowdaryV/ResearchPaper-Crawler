"""Independent async Custom HTML/PHP Archive Crawler.

Reuses existing project infrastructure:
  - ``app.ojs.classify_failure``, ``detect_anti_bot_challenge``, ``_retry_after_seconds``
  - ``app.publisher_parser.parse_publisher_article`` (HTML + JATS + PDF/OCR + email matching)
  - ``app.metadata_extractor.extract_pdf_metadata`` (for direct-PDF archives without HTML pages)
  - ``app.firebase_store.store`` (records tagged ``platform = "custom_archive"``)
  - ``app.custom_archive_profiles.default_custom_archive_profile_store``

Strictly respects access restrictions: never bypasses Cloudflare, CAPTCHA, Sucuri, or WAF gates.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from app.author_email_extractor import (
    build_author_email_records,
    classify_email,
    is_editorial_email,
)
from app.author_merger import is_valid_author_display_name
from app.config import settings
from app.custom_archive_adapters import get_custom_adapter, identify_custom_archive
from app.custom_archive_discovery import (
    canonicalize_url,
    deduplicate_urls,
    discover_direct_pdf_entries,
    is_full_issue_pdf,
)
from app.custom_archive_profiles import default_custom_archive_profile_store
from app.firebase_store import store
from app.metadata_extractor import extract_pdf_metadata
from app.ojs import _retry_after_seconds, classify_failure, detect_anti_bot_challenge
from app.pdf_affiliation_extractor import extract_pdf_affiliations
from app.pdf_guard import PdfTooLargeError, run_pdf_task_async, stream_download_pdf_bytes
from app.publisher_parser import parse_publisher_article

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def _select_direct_pdf_candidates(
    entries: list[dict[str, Any]],
    kw_low: str,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Pre-filter direct-PDF listing entries using grounded row/title/caption text.

    Returns ``(ordered_candidates, unmatched_rich_count, rich_listing_no_match)``.
    When most entries carry rich title/row hints (>=20 chars) and zero match ``kw_low``,
    we avoid blindly downloading unrelated PDFs while reporting a keyword mismatch.
    """
    if not kw_low or not entries:
        return entries, 0, False

    matched: list[dict[str, Any]] = []
    empty_hint: list[dict[str, Any]] = []
    unmatched_rich: list[dict[str, Any]] = []
    for entry in entries:
        hint = (entry.get("title_hint") or "").strip()
        ctx = (entry.get("row_context") or "").strip()
        hay = f"{hint} {ctx} {entry.get('pdf_url') or ''}".casefold()
        if kw_low in hay:
            matched.append(entry)
        elif len(ctx or hint) >= 20:
            unmatched_rich.append(entry)
        else:
            empty_hint.append(entry)

    if matched:
        return matched, len(unmatched_rich), False

    rich_ratio = len(unmatched_rich) / max(1, len(entries))
    if rich_ratio >= 0.70:
        return [], len(unmatched_rich), True
    return empty_hint + unmatched_rich, len(unmatched_rich), False


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


_PRETITLE_STOP_RE = re.compile(
    r"(?i)(?:corresponding\s+author|abstract\b|keywords?\b|university|universitet|instytut|"
    r"department|faculty|school\s+of|college|hospital|institute|poland|dubai|usa|germany|uk)"
)
_PRETITLE_CORR_RE = re.compile(
    r"(?i)corresponding\s+author\s*[:–—-]?\s*([A-ZÀ-ÖØ-Þ][^\n,@;]{2,60}?)\s*[,;]?\s*([\w.+-]+@[\w.-]+\.\w+)"
)


_PREPOSITIONAL_PHRASE_AUTHOR_RE = re.compile(
    r"^(?i:in|on|at|to|of|by|for|from|with|into|upon|under|over|since|after|before|"
    r"during|through|between|against|about|without|within|among|around|"
    r"the|this|that|these|those|our|its)\s+[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+$"
)

# Real names/surnames legitimately ending in "and" that must never be split.
_PROTECTED_AND_NAMES = {
    "roland", "ferdinand", "bertrand", "armand", "raymond", "edmond", "normand",
    "fernand", "chand", "anand", "wieland", "durand", "marchand", "brand",
    "holland", "ireland", "scotland", "england", "poland", "finland", "strand",
    "grand", "bland", "gland", "reuland", "siegland", "weinland", "noland",
    "boland", "conland", "morland", "farland", "harland", "garland", "marland",
    "alexand", "aleksand", "sunderland", "cumberland", "moreland",
}

_GLUED_AND_RE = re.compile(
    r"^([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'-]+(?:\s+[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'-]+)*)\s+"
    r"([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'-]{3,})and\s+"
    r"([A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'-]+(?:\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'-]+)+)$"
)


def _is_false_positive_author_phrase(name: str) -> bool:
    """Conservatively reject obvious editorial/prepositional phrases (e.g. 'In Sudan').

    Does not affect legitimate particles such as Van, Von, De, Da, Del, Di, Du, La, Le.
    """
    cleaned = re.sub(r"\s+", " ", (name or "")).strip()
    if not cleaned:
        return True
    return bool(_PREPOSITIONAL_PHRASE_AUTHOR_RE.match(cleaned))


def _split_glued_conjunction_name(name: str) -> list[str]:
    """Split glued '<Given> <Surname>and <Given> <Surname>' strings conservatively.

    Only splits when:
      1. There is at least one capitalized name word before the glued token.
      2. The glued token is NOT a protected real name ending in '-and'.
      3. At least two capitalized name words follow 'and '.
    """
    cleaned = re.sub(r"\s+", " ", (name or "")).strip()
    m = _GLUED_AND_RE.match(cleaned)
    if not m:
        return [cleaned] if cleaned else []
    prefix_given, glued_stem, right_full = m.group(1), m.group(2), m.group(3)
    full_tok_low = f"{glued_stem}and".casefold()
    if full_tok_low in _PROTECTED_AND_NAMES:
        return [cleaned]
    left_name = f"{prefix_given} {glued_stem}".strip()
    return [left_name, right_full.strip()]


# Trailing academic/clinical credentials (case-sensitive for short tokens like RN/MD/DO/PT
# so surnames such as "Do" are never stripped). Credentials are preserved in record["credentials"].
_CREDENTIAL_TOKENS = {
    "RN", "MD", "PhD", "Ph.D.", "MSc", "M.Sc.", "BSc", "BSN", "MSN", "NP", "DO",
    "DNP", "DrPH", "MPH", "MBA", "JD", "EdD", "PsyD", "PharmD", "DDS", "DVM",
    "FRCP", "FACS", "FAAN", "LPN", "PA-C", "OTR", "PT", "LCSW", "LMFT", "LPC",
}


def _strip_author_credentials(name: str) -> tuple[str, list[str]]:
    """Strip recognized trailing credentials while returning them to preserve on the record."""
    cleaned = re.sub(r"\s+", " ", (name or "")).strip(" ,;")
    creds: list[str] = []
    while cleaned:
        parts = cleaned.rsplit(" ", 1)
        if len(parts) < 2:
            break
        left, tail = parts[0].rstrip(",").strip(), parts[1].strip(" ,;")
        if tail in _CREDENTIAL_TOKENS and left:
            creds.insert(0, tail)
            cleaned = left
        else:
            break
    return cleaned, creds


def _fold_name_token(token: str) -> str:
    nfkd = unicodedata.normalize("NFKD", token or "")
    ascii_low = "".join(ch for ch in nfkd if not unicodedata.combining(ch)).casefold()
    return ascii_low.strip(".,; ")


def _authors_likely_same_person(name_a: str, name_b: str) -> float:
    """Return identity-match confidence in [0.0, 1.0] for two author names.

    Conservative policy:
      - Exact folded surname match is mandatory.
      - Given/middle token count must match.
      - Each paired given/middle token must be identical OR a single-letter initial match.
      - At least one FULL (len >= 2) given/middle token must match identically when
        initials are used (avoids recklessly merging 'J. Smith' with 'John Smith').
    """
    base_a, _ = _strip_author_credentials(name_a)
    base_b, _ = _strip_author_credentials(name_b)
    toks_a = [_fold_name_token(t) for t in base_a.split() if _fold_name_token(t)]
    toks_b = [_fold_name_token(t) for t in base_b.split() if _fold_name_token(t)]
    if len(toks_a) < 2 or len(toks_b) < 2:
        return 0.0
    # Mandatory identical folded surname.
    if toks_a[-1] != toks_b[-1]:
        return 0.0
    given_a, given_b = toks_a[:-1], toks_b[:-1]
    if len(given_a) != len(given_b):
        return 0.0
    if given_a == given_b:
        return 0.99
    full_matches = 0
    initial_matches = 0
    for ga, gb in zip(given_a, given_b):
        if ga == gb:
            if len(ga) >= 2:
                full_matches += 1
        elif (len(ga) == 1 and gb.startswith(ga)) or (len(gb) == 1 and ga.startswith(gb)):
            initial_matches += 1
        else:
            return 0.0
    if initial_matches > 0 and full_matches >= 1:
        return 0.92
    return 0.0


def _prefer_richer_display_name(name_a: str, name_b: str) -> str:
    """Pick the more complete, accent-preserving display name (without credentials)."""
    base_a, _ = _strip_author_credentials(name_a)
    base_b, _ = _strip_author_credentials(name_b)
    score_a = (sum(len(t.rstrip(".")) for t in base_a.split()), sum(1 for c in base_a if ord(c) > 127))
    score_b = (sum(len(t.rstrip(".")) for t in base_b.split()), sum(1 for c in base_b if ord(c) > 127))
    return base_a if score_a >= score_b else base_b


def _merge_duplicate_authors(authors: list[dict[str, Any]], threshold: float = 0.90) -> list[dict[str, Any]]:
    """Conservatively merge high-confidence duplicate author records while preserving order and credentials."""
    merged: list[dict[str, Any]] = []
    for rec in authors:
        base_name, rec_creds = _strip_author_credentials(rec.get("name") or "")
        all_rec_creds = list(dict.fromkeys(list(rec.get("credentials") or []) + rec_creds))
        matched_idx = None
        best_conf = 0.0
        for idx, existing in enumerate(merged):
            conf = _authors_likely_same_person(existing.get("name") or "", base_name)
            if conf >= threshold and conf > best_conf:
                best_conf = conf
                matched_idx = idx
        if matched_idx is None:
            entry = dict(rec)
            entry["name"] = base_name or (rec.get("name") or "")
            if all_rec_creds:
                entry["credentials"] = all_rec_creds
            merged.append(entry)
        else:
            existing = merged[matched_idx]
            existing["name"] = _prefer_richer_display_name(existing.get("name") or "", base_name)
            combined_creds = list(dict.fromkeys(list(existing.get("credentials") or []) + all_rec_creds))
            if combined_creds:
                existing["credentials"] = combined_creds
            # Preserve email & affiliations from whichever record carries them.
            if not existing.get("email") and rec.get("email"):
                existing["email"] = rec.get("email")
                existing["email_match_source"] = rec.get("email_match_source")
                existing["email_match_confidence"] = rec.get("email_match_confidence")
                existing["published_emails"] = list(rec.get("published_emails") or [rec["email"]])
            if rec.get("affiliations"):
                existing["affiliations"] = list(dict.fromkeys(list(existing.get("affiliations") or []) + list(rec["affiliations"])))
            existing["merged_identity_confidence"] = round(best_conf, 3)
    return merged


def _clean_author_records(authors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply conservative prepositional-phrase filtering, glued-conjunction splitting,
    and high-confidence duplicate-author merging (preserving credentials & order)."""
    cleaned: list[dict[str, Any]] = []
    for rec in authors or []:
        raw_name = rec.get("name") or ""
        parts = _split_glued_conjunction_name(raw_name)
        for idx, part in enumerate(parts):
            if _is_false_positive_author_phrase(part):
                continue
            item = dict(rec)
            item["name"] = part
            if idx > 0 and item.get("email"):
                # Do not copy the left author's matched email onto the newly split right author.
                item["email"] = None
                item["email_match_source"] = None
                item["email_match_confidence"] = None
                item["published_emails"] = []
            cleaned.append(item)
    deduped = _merge_duplicate_authors(cleaned)
    for order, item in enumerate(deduped, 1):
        item["author_order"] = order
    return deduped


def _extract_pretitle_authors_fallback(pdf_meta: dict[str, Any], title: str | None) -> tuple[list[str], str | None, str | None]:
    """Recover ordered authors placed *above* the title on page 1 (e.g., PPB/dLibra PDFs).

    Only invoked inside CustomArchiveCrawler direct-PDF mode when ``extract_pdf_metadata``
    returned an empty author list. Does not modify OJS extraction behavior.
    """
    page_texts = pdf_meta.get("page_texts") or []
    first_entry = page_texts[0] if page_texts else ""
    first_page = first_entry.get("text", "") if isinstance(first_entry, dict) else str(first_entry or "")
    if not first_page:
        return [], None, None

    # Look only at lines before the title (or first 10 lines if title spans differently).
    raw_lines = [ln.strip() for ln in first_page.splitlines() if ln.strip()]
    head_lines: list[str] = []
    title_head = re.sub(r"\s+", " ", (title or "")).strip().lower()[:35]
    for ln in raw_lines[:14]:
        low = re.sub(r"\s+", " ", ln).lower()
        if title_head and title_head in low:
            break
        if _PRETITLE_STOP_RE.search(ln):
            if "corresponding author" in low:
                continue
            break
        head_lines.append(ln)

    block = " ".join(head_lines)
    # Remove superscript affiliation digits attached to names.
    block = re.sub(r"(?<=[A-Za-zÀ-ÖØ-öø-ÿ])\d+(?:\s*,\s*\d+)*(?=\s|,|$)", "", block)
    block = re.sub(r"\s*,\s*", ", ", block)
    block = re.sub(r"\s+", " ", block).strip(" ,;*†")

    authors: list[str] = []
    for part in re.split(r"\s*,\s*|\s+and\s+", block):
        cand = part.strip(" ,;*†0123456789")
        if is_valid_author_display_name(cand) and cand not in authors:
            authors.append(cand)

    corr_author = None
    corr_email = None
    m_corr = _PRETITLE_CORR_RE.search(first_page[:2000])
    if m_corr:
        cand_corr = re.sub(r"\s+", " ", m_corr.group(1)).strip(" ,;–—-")
        if is_valid_author_display_name(cand_corr):
            corr_author = cand_corr
        corr_email = m_corr.group(2).strip().lower()

    return authors, corr_author, corr_email


class CustomArchiveCrawler:
    """Reusable crawler for custom HTML, PHP, WordPress, table, card, and SPA archives."""

    def __init__(self, timeout_seconds: float | None = None, delay_seconds: float | None = None):
        self.timeout = timeout_seconds if timeout_seconds is not None else settings.request_timeout_seconds
        self.delay = delay_seconds if delay_seconds is not None else max(0.8, settings.request_delay_seconds)
        self.client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=self.timeout, follow_redirects=True)
        return self

    async def __aexit__(self, *args):
        if self.client:
            await self.client.aclose()

    async def _get(self, url: str) -> httpx.Response:
        assert self.client is not None
        for attempt in range(3):
            try:
                await asyncio.sleep(self.delay)
                if attempt == 0:
                    resp = await self.client.get(url)
                else:
                    # Retry with honest crawler User-Agent + Connection: close when a
                    # server drops persistent keep-alive connections or rejects the default
                    # header set (e.g. SITE_048 cliospsyche.org). Never bypasses anti-bot gates.
                    async with httpx.AsyncClient(
                        headers={"User-Agent": settings.user_agent, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Connection": "close"},
                        timeout=self.timeout,
                        follow_redirects=True,
                    ) as fallback_client:
                        resp = await fallback_client.get(url)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    wait_s = _retry_after_seconds(resp, float(2 ** attempt)) if resp.status_code in (429, 503) else float(2 ** attempt)
                    await asyncio.sleep(wait_s)
                    continue
                return resp
            except (httpx.RemoteProtocolError, httpx.TransportError, httpx.TimeoutException):
                if attempt == 2:
                    raise
                await asyncio.sleep(2 ** attempt)
        raise RuntimeError(f"Failed after retries: {url}")

    async def _render_js_page(self, url: str, diagnostics: dict[str, Any] | None = None) -> str | None:
        """Render pure client-side SPAs (e.g. Scholastica/NAJP) after HTTP 200 without challenges."""
        try:
            from playwright.async_api import async_playwright

            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page(user_agent=DEFAULT_HEADERS["User-Agent"])
                    await page.goto(url, wait_until="domcontentloaded", timeout=int(self.timeout * 1000))
                    await page.wait_for_timeout(1500)
                    return await page.content()
                finally:
                    await browser.close()
        except Exception as exc:
            if diagnostics is not None:
                diagnostics["errors"].append({
                    "phase": "js_render",
                    "url": url,
                    "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                })
            return None

    async def _download_pdf(self, pdf_url: str, output_dir: Path) -> dict[str, Any] | None:
        assert self.client is not None
        content, status_code, final_url, _headers = await stream_download_pdf_bytes(
            self.client,
            pdf_url,
            max_bytes=int(settings.max_pdf_bytes),
            timeout=self.timeout,
            retries=0,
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

    async def crawl(
        self,
        start_url: str,
        keyword: str = "",
        job_id: str = "",
        max_pages: int = 3,
        max_pdfs: int = 3,
        persist_to_firestore: bool = True,
        download_pdfs: bool = True,
    ) -> dict[str, Any]:
        diagnostics: dict[str, Any] = {
            "pages_fetched": 0,
            "article_pages_opened": 0,
            "pdf_candidates_found": 0,
            "pdf_downloaded": 0,
            "invalid_or_failed_pdfs": 0,
            "pdf_timeouts": 0,
            "pdf_too_large": 0,
            "keyword_matches": 0,
            "pdfs_checked_no_keyword_match": 0,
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
            fcat = "TRANSIENT_DISCONNECT" if isinstance(exc, httpx.RemoteProtocolError) else classify_failure(error=exc)
            diagnostics["failure_category"] = fcat
            diagnostics["errors"].append({"url": start_url, "error": str(exc)[:250], "failure_category": fcat})
            return self._empty_result(start_url, diagnostics)

        home_html = home_resp.text or ""
        home_url = str(home_resp.url)
        home_soup = BeautifulSoup(home_html, "lxml")
        identification = identify_custom_archive(home_url, home_html, dict(home_resp.headers), home_soup)
        adapter = get_custom_adapter(identification)

        challenge = detect_anti_bot_challenge(home_html)
        redirect_location = (home_resp.headers.get("location") or "").strip()
        is_sucuri_307 = home_resp.status_code == 307 and "sucuri" in (home_resp.headers.get("server") or "").lower()
        is_gate_redirect = (
            home_resp.status_code in (301, 302, 303, 307, 308)
            and any(
                tok in redirect_location.lower()
                for tok in ("challenge", "captcha", "sucuri", "cloudflare", "cdn-cgi", "verify", "blocked", "access-denied")
            )
        )
        if challenge or is_sucuri_307 or is_gate_redirect or home_resp.status_code in (401, 403, 503):
            fcat = (
                "HTTP_307_REDIRECT_GATE"
                if (is_sucuri_307 or (home_resp.status_code == 307 and is_gate_redirect))
                else ("HTTP_REDIRECT_GATE" if is_gate_redirect else ("ANTI_BOT_CHALLENGE" if challenge else classify_failure(status_code=home_resp.status_code)))
            )
            diagnostics["failure_category"] = fcat
            diagnostics["http_status"] = home_resp.status_code
            if redirect_location:
                diagnostics["redirect_location"] = redirect_location
            err_entry: dict[str, Any] = {
                "url": home_url,
                "status_code": home_resp.status_code,
                "challenge": challenge,
                "failure_category": fcat,
            }
            if redirect_location:
                err_entry["redirect_location"] = redirect_location
            diagnostics["errors"].append(err_entry)
            return self._empty_result(start_url, diagnostics, identification, adapter.name)

        if adapter.requires_js_rendering:
            rendered = await self._render_js_page(home_url, diagnostics=diagnostics)
            if rendered and not detect_anti_bot_challenge(rendered):
                home_html = rendered
                home_soup = BeautifulSoup(home_html, "lxml")

        output_dir = Path(settings.local_data_dir) / "pdfs"
        results: list[dict[str, Any]] = []
        kw_low = (keyword or "").strip().casefold()
        max_pdf_limit = max(0, int(max_pdfs))
        seen_pdf_urls: set[str] = set()
        diagnostics.setdefault("pdfs_checked_no_keyword_match", 0)

        # ---------------------------------------------------------
        # Mode A: Direct-PDF archives (dLibra/PAN, TQMP, Joomla/OJAFR)
        # ---------------------------------------------------------
        if adapter.direct_pdf_mode:
            all_pdf_entries = adapter.discover_direct_pdfs(home_soup, home_url)
            diagnostics["pdf_candidates_found"] = len(all_pdf_entries)
            pdf_entries, unmatched_rich_cnt, rich_no_match = _select_direct_pdf_candidates(all_pdf_entries, kw_low)
            if rich_no_match:
                diagnostics["pdfs_checked_no_keyword_match"] += unmatched_rich_cnt
                diagnostics["failure_category"] = diagnostics["failure_category"] or "NO_KEYWORD_MATCH_IN_LISTING"
            max_pdf_attempts = max(max_pdf_limit * 2, max_pdf_limit)
            attempts = 0
            for entry in pdf_entries:
                if len(results) >= max_pdf_limit:
                    break
                if download_pdfs and (diagnostics["pdf_downloaded"] >= max_pdf_limit or attempts >= max_pdf_attempts):
                    break
                pdf_url = entry["pdf_url"]
                canon_pdf = canonicalize_url(pdf_url)
                if canon_pdf in seen_pdf_urls:
                    continue
                seen_pdf_urls.add(canon_pdf)
                attempts += 1
                title_hint = entry.get("title_hint") or None
                pdf_info = None
                pdf_meta: dict[str, Any] = {}
                if download_pdfs:
                    try:
                        pdf_info = await self._download_pdf(pdf_url, output_dir)
                        if pdf_info:
                            diagnostics["pdf_downloaded"] += 1
                            pdf_meta = await run_pdf_task_async(
                                extract_pdf_metadata,
                                pdf_info["path"],
                                pdf_info["final_url"],
                                timeout=float(settings.pdf_processing_timeout_seconds),
                            )
                        else:
                            diagnostics["invalid_or_failed_pdfs"] += 1
                    except TimeoutError:
                        diagnostics["pdf_timeouts"] += 1
                        diagnostics["errors"].append({
                            "phase": "pdf_processing",
                            "url": pdf_url,
                            "error": f"PDF_PROCESSING_TIMEOUT after {settings.pdf_processing_timeout_seconds:.1f}s",
                            "failure_category": "TIMEOUT",
                        })
                        continue
                    except ValueError as exc:
                        if "PDF_TOO_LARGE" in str(exc):
                            diagnostics["pdf_too_large"] += 1
                        else:
                            diagnostics["invalid_or_failed_pdfs"] += 1
                        diagnostics["errors"].append({"phase": "pdf_download", "url": pdf_url, "error": str(exc)[:200]})
                        continue
                    except Exception as exc:
                        diagnostics["invalid_or_failed_pdfs"] += 1
                        diagnostics["errors"].append({"phase": "pdf_download", "url": pdf_url, "error": str(exc)[:200]})
                        continue

                pdf_title = (pdf_meta.get("title") or "").strip() or None
                # Avoid clearly truncated PDF titles when the archive row carries a much fuller title.
                use_row_hint = bool(
                    title_hint
                    and (
                        not pdf_title
                        or (len(pdf_title.split()) < 4 and len(title_hint.split()) >= 6 and pdf_title.lower() in title_hint.lower())
                    )
                )
                title = title_hint if use_row_hint else pdf_title
                title_source = "ARCHIVE_ROW_HINT" if (use_row_hint and title_hint) else ("PDF_LAYOUT" if pdf_title else None)

                # Preserve detailed author-email associations from extract_pdf_metadata.
                journal_domain = urlparse(pdf_url).netloc.lower().lstrip("www.") or None
                authors_detailed = list(pdf_meta.get("authors_detailed") or [])
                author_source = (pdf_meta.get("metadata_sources") or {}).get("authors") or ("PDF_LAYOUT" if authors_detailed else None)
                editorial_emails = [em for em in (pdf_meta.get("editorial_emails") or [])]
                emails: list[str] = []
                for em in (pdf_meta.get("emails") or []):
                    low_em = em.strip().lower()
                    if is_editorial_email(low_em, journal_domain=journal_domain):
                        if low_em not in editorial_emails:
                            editorial_emails.append(low_em)
                    elif low_em not in emails:
                        emails.append(low_em)
                unassigned_emails = [em for em in (pdf_meta.get("unassigned_emails") or []) if em.strip().lower() not in editorial_emails]

                # Fallback for PDFs placing authors above the title (e.g., PPB/dLibra).
                if not authors_detailed and not (pdf_meta.get("authors") or []):
                    pre_authors, corr_author, corr_email = _extract_pretitle_authors_fallback(pdf_meta, title)
                    if pre_authors:
                        rebuilt = build_author_email_records(
                            author_values=pre_authors,
                            email_values=emails or ([corr_email] if corr_email else []),
                            email_evidence=pdf_meta.get("email_evidence") or [],
                            corresponding_author=corr_author or pdf_meta.get("corresponding_author"),
                            corresponding_email=corr_email or pdf_meta.get("corresponding_email"),
                            source="PDF_PRETITLE_LAYOUT",
                            journal_domain=journal_domain,
                        )
                        authors_detailed = rebuilt["authors"]
                        emails = rebuilt["emails"]
                        unassigned_emails = rebuilt["unassigned_emails"]
                        for ed_em in (rebuilt.get("editorial_emails") or []):
                            if ed_em not in editorial_emails:
                                editorial_emails.append(ed_em)
                        author_source = "PDF_PRETITLE_LAYOUT"

                authors = _clean_author_records(
                    authors_detailed or [
                        {"name": nm, "author_order": i + 1, "source": "PDF_LAYOUT"}
                        for i, nm in enumerate(pdf_meta.get("authors") or [])
                    ]
                )

                # Additive evidence-based PDF affiliation extraction (leaves metadata_extractor untouched).
                affiliations = list(pdf_meta.get("affiliations") or [])
                affiliation_source = None
                if pdf_info:
                    try:
                        aff_info = await run_pdf_task_async(
                            extract_pdf_affiliations,
                            pdf_info["path"],
                            authors=[a.get("name", "") for a in authors],
                            page_texts=pdf_meta.get("page_texts"),
                            title=title,
                            timeout=float(settings.pdf_processing_timeout_seconds),
                        )
                    except TimeoutError:
                        diagnostics["pdf_timeouts"] += 1
                        aff_info = {"affiliations": [], "affiliation_source": None, "author_affiliations": {}}
                    if aff_info["affiliations"]:
                        affiliations = aff_info["affiliations"]
                        affiliation_source = aff_info["affiliation_source"]
                        for a in authors:
                            aa = aff_info["author_affiliations"].get(a.get("name", ""))
                            if aa:
                                a["affiliations"] = aa["affiliations"]
                                a["affiliation_source"] = aa["source"]
                                a["affiliation_confidence"] = aa["confidence"]

                matched_em_set = {a["email"].lower() for a in authors if a.get("email")}
                email_classifications: dict[str, str] = {em: "editorial" for em in editorial_emails}
                for em in emails:
                    if em.lower() in matched_em_set:
                        email_classifications[em] = "author"
                    elif classify_email(em, journal_domain=journal_domain) == "editorial":
                        email_classifications[em] = "editorial"
                    else:
                        email_classifications[em] = "unassigned"

                parsed = {
                    "platform": "custom_archive",
                    "technology": identification["technology"],
                    "archive_pattern": identification["archive_pattern"],
                    "adapter_used": adapter.name,
                    "article_url": pdf_url,
                    "pdf_url": pdf_url,
                    "title": title,
                    "title_source": title_source,
                    "authors": authors,
                    "author_source": author_source if authors else None,
                    "affiliations": affiliations,
                    "affiliation_source": affiliation_source,
                    "doi": pdf_meta.get("doi"),
                    "emails": emails,
                    "email_source": "PDF_CONTEXT" if (emails or editorial_emails) else None,
                    "unassigned_emails": unassigned_emails,
                    "editorial_emails": editorial_emails,
                    "email_classifications": email_classifications,
                    "pdf_downloaded": bool(pdf_info),
                }
                if kw_low:
                    page_blob = " ".join(
                        (t.get("text", "") if isinstance(t, dict) else str(t))
                        for t in (pdf_meta.get("page_texts") or [])[:3]
                    )
                    hay = " ".join([
                        title or "",
                        title_hint or "",
                        pdf_meta.get("abstract") or "",
                        page_blob[:20000],
                    ]).casefold()
                    if kw_low not in hay:
                        diagnostics["pdfs_checked_no_keyword_match"] += 1
                        continue
                if kw_low:
                    diagnostics["keyword_matches"] += 1
                if parsed["title"]:
                    diagnostics["valid_titles"] += 1
                diagnostics["valid_authors"] += len(authors)
                diagnostics["emails_found"] += len(emails)
                diagnostics["emails_matched"] += sum(1 for a in authors if a.get("email"))
                results.append(parsed)

                if persist_to_firestore and pdf_info:
                    self._persist_record(start_url, pdf_info, parsed, keyword, diagnostics)

            discovered_count = len(pdf_entries)
        else:
            # ---------------------------------------------------------
            # Mode B: HTML / PHP / WordPress / Card / SSR / SPA archives
            # ---------------------------------------------------------
            article_urls: list[str] = []
            inline_cards: list[dict[str, Any]] = []
            fallback_pdfs: list[dict[str, str]] = []
            if adapter.is_article_url(home_url):
                article_urls.append(canonicalize_url(home_url))
            else:
                article_urls.extend(adapter.discover_articles(home_soup, home_url))
                if not article_urls:
                    inline_cards.extend(adapter.extract_inline_cards(home_soup, home_url))

            listing_queue = adapter.seed_listing_urls(home_url, home_soup)
            seen_listings: set[str] = {canonicalize_url(home_url)}
            pages_opened = 1
            pages_budget = max(1, int(max_pages))

            while listing_queue and pages_opened < pages_budget and (len(article_urls) + len(inline_cards) + len(fallback_pdfs)) < max(1, max_pdfs) * 4:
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
                        rendered_l = await self._render_js_page(str(l_resp.url), diagnostics=diagnostics)
                        if rendered_l and not detect_anti_bot_challenge(rendered_l):
                            l_html = rendered_l
                    l_soup = BeautifulSoup(l_html, "lxml")
                    found_arts = adapter.discover_articles(l_soup, str(l_resp.url))
                    article_urls.extend(found_arts)
                    if not found_arts:
                        found_cards = adapter.extract_inline_cards(l_soup, str(l_resp.url))
                        inline_cards.extend(found_cards)
                        if not found_cards:
                            for entry in discover_direct_pdf_entries(l_soup, str(l_resp.url), adapter.pdf_patterns):
                                if not is_full_issue_pdf(entry["pdf_url"], entry.get("title_hint", "")):
                                    fallback_pdfs.append(entry)
                    for nxt in adapter.discover_listings(l_soup, str(l_resp.url)):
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
            # Deduplicate inline cards by pdf_url.
            seen_card_pdfs: set[str] = set()
            dedup_cards: list[dict[str, Any]] = []
            for card in inline_cards:
                if card["pdf_url"] not in seen_card_pdfs:
                    seen_card_pdfs.add(card["pdf_url"])
                    dedup_cards.append(card)
            inline_cards = dedup_cards

            # Use direct-PDF listing fallback ONLY when no HTML article URLs or inline cards were discovered.
            dedup_fb_pdfs: list[dict[str, str]] = []
            if not article_urls and not inline_cards and fallback_pdfs:
                seen_fb: set[str] = set()
                for entry in fallback_pdfs:
                    if entry["pdf_url"] not in seen_fb:
                        seen_fb.add(entry["pdf_url"])
                        dedup_fb_pdfs.append(entry)

            discovered_count = len(article_urls) + len(inline_cards) + len(dedup_fb_pdfs)
            if discovered_count == 0:
                diagnostics["failure_category"] = diagnostics["failure_category"] or "NO_ARTICLES_FOUND"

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
                    if detect_anti_bot_challenge(art_html) or art_resp.status_code != 200:
                        fcat = "ANTI_BOT_CHALLENGE" if detect_anti_bot_challenge(art_html) else classify_failure(status_code=art_resp.status_code)
                        diagnostics["failure_category"] = diagnostics["failure_category"] or fcat
                        diagnostics["errors"].append({"phase": "article_fetch", "url": art_url, "status_code": art_resp.status_code, "failure_category": fcat})
                        continue
                    if adapter.requires_js_rendering:
                        rendered_a = await self._render_js_page(art_final_url, diagnostics=diagnostics)
                        if rendered_a and not detect_anti_bot_challenge(rendered_a):
                            art_html = rendered_a
                    art_soup = BeautifulSoup(art_html, "lxml")

                    xml_text = None
                    xml_cands = adapter.discover_xmls(art_soup, art_final_url)
                    if xml_cands:
                        try:
                            xr = await self._get(xml_cands[0])
                            if xr.status_code == 200 and "<article" in (xr.text or "")[:1000]:
                                xml_text = xr.text
                        except Exception:
                            xml_text = None

                    # Pre-filter using HTML/JATS metadata BEFORE downloading PDF.
                    html_preview = parse_publisher_article(
                        article_url=canonicalize_url(art_final_url),
                        html_text=art_html,
                        jats_xml_text=xml_text,
                        pdf_path=None,
                        pdf_url=None,
                        dom_selectors=adapter.dom_selectors,
                        adapter_name=adapter.name,
                        platform_name=identification["technology"],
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
                        if not has_rich_preview:
                            # Check substantial visible article HTML body before downloading PDF (e.g. SSMJ).
                            body_node = art_soup.select_one("main, article, #content, .content, .entry-content") or art_soup.body
                            body_txt = re.sub(r"\s+", " ", body_node.get_text(" ", strip=True)).strip() if body_node else ""
                            if len(body_txt) >= 400 and kw_low not in f"{preview_hay} {body_txt}".casefold():
                                diagnostics["pdfs_checked_no_keyword_match"] += 1
                                continue

                    pdf_info = None
                    pdf_cands = adapter.discover_pdfs(art_soup, art_final_url)
                    diagnostics["pdf_candidates_found"] += len(pdf_cands)
                    if download_pdfs and pdf_cands and diagnostics["pdf_downloaded"] < max_pdf_limit:
                        cand_pdf = canonicalize_url(pdf_cands[0])
                        if cand_pdf not in seen_pdf_urls:
                            seen_pdf_urls.add(cand_pdf)
                            try:
                                pdf_info = await self._download_pdf(pdf_cands[0], output_dir)
                                if pdf_info:
                                    diagnostics["pdf_downloaded"] += 1
                                else:
                                    diagnostics["invalid_or_failed_pdfs"] += 1
                            except Exception as exc:
                                diagnostics["invalid_or_failed_pdfs"] += 1
                                diagnostics["errors"].append({"phase": "pdf_download", "url": pdf_cands[0], "error": str(exc)[:200]})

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
                                platform_name=identification["technology"],
                                timeout=float(settings.pdf_processing_timeout_seconds),
                            )
                        except TimeoutError:
                            diagnostics["pdf_timeouts"] += 1
                            diagnostics["errors"].append({"phase": "pdf_processing", "url": pdf_info["final_url"], "error": f"PDF_PROCESSING_TIMEOUT after {settings.pdf_processing_timeout_seconds:.1f}s", "failure_category": "TIMEOUT"})
                            parsed = html_preview
                    else:
                        parsed = html_preview
                    parsed["platform"] = "custom_archive"
                    parsed["archive_pattern"] = identification["archive_pattern"]
                    parsed["pdf_downloaded"] = bool(pdf_info)

                    # Apply conservative author guards (editorial phrases + glued conjunctions).
                    if parsed.get("authors"):
                        parsed["authors"] = _clean_author_records(parsed["authors"])

                    # Enrich PDF affiliations when HTML/JATS did not provide any.
                    if pdf_info and not parsed.get("affiliations"):
                        try:
                            aff_info = await run_pdf_task_async(
                                extract_pdf_affiliations,
                                pdf_info["path"],
                                authors=[a.get("name", "") for a in (parsed.get("authors") or [])],
                                title=parsed.get("title"),
                                timeout=float(settings.pdf_processing_timeout_seconds),
                            )
                        except TimeoutError:
                            diagnostics["pdf_timeouts"] += 1
                            aff_info = {"affiliations": [], "affiliation_source": None, "author_affiliations": {}}
                        if aff_info["affiliations"]:
                            parsed["affiliations"] = aff_info["affiliations"]
                            parsed["affiliation_source"] = aff_info["affiliation_source"]
                            for a in (parsed.get("authors") or []):
                                aa = aff_info["author_affiliations"].get(a.get("name", ""))
                                if aa:
                                    a["affiliations"] = aa["affiliations"]
                                    a["affiliation_source"] = aa["source"]
                                    a["affiliation_confidence"] = aa["confidence"]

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
                        self._persist_record(start_url, pdf_info, parsed, keyword, diagnostics)

                except Exception as exc:
                    diagnostics["errors"].append({"phase": "article_processing", "url": art_url, "error": str(exc)[:200]})

            # Process structured inline <article> cards linking directly to PDFs (e.g., AUCPP).
            for card in inline_cards:
                if len(results) >= max_pdf_limit:
                    break
                if download_pdfs and diagnostics["pdf_downloaded"] >= max_pdf_limit:
                    break
                # Pre-filter inline card metadata BEFORE downloading PDF.
                if kw_low:
                    card_hay = " ".join([
                        card.get("title") or "",
                        card.get("abstract") or "",
                        " ".join(card.get("keywords") or []),
                    ]).casefold()
                    if card_hay.strip() and kw_low not in card_hay:
                        diagnostics["pdfs_checked_no_keyword_match"] += 1
                        continue
                pdf_url = card["pdf_url"]
                canon_pdf = canonicalize_url(pdf_url)
                if canon_pdf in seen_pdf_urls:
                    continue
                seen_pdf_urls.add(canon_pdf)
                diagnostics["pdf_candidates_found"] += 1
                pdf_info = None
                pdf_meta: dict[str, Any] = {}
                if download_pdfs:
                    try:
                        pdf_info = await self._download_pdf(pdf_url, output_dir)
                        if pdf_info:
                            diagnostics["pdf_downloaded"] += 1
                            pdf_meta = await run_pdf_task_async(
                                extract_pdf_metadata,
                                pdf_info["path"],
                                pdf_url=pdf_info["final_url"],
                                timeout=float(settings.pdf_processing_timeout_seconds),
                            )
                        else:
                            diagnostics["invalid_or_failed_pdfs"] += 1
                    except TimeoutError:
                        diagnostics["pdf_timeouts"] += 1
                        diagnostics["errors"].append({"phase": "pdf_processing", "url": pdf_url, "error": f"PDF_PROCESSING_TIMEOUT after {settings.pdf_processing_timeout_seconds:.1f}s", "failure_category": "TIMEOUT"})
                    except PdfTooLargeError as exc:
                        diagnostics["pdf_too_large"] += 1
                        diagnostics["errors"].append({"phase": "pdf_download", "url": pdf_url, "error": str(exc)[:200], "failure_category": "PDF_TOO_LARGE"})
                    except Exception as exc:
                        diagnostics["invalid_or_failed_pdfs"] += 1
                        diagnostics["errors"].append({"phase": "pdf_download", "url": pdf_url, "error": str(exc)[:200]})

                authors = _clean_author_records(list(card.get("authors") or []))
                journal_domain = urlparse(pdf_url).netloc.lower().lstrip("www.") or None
                editorial_emails = [em for em in (pdf_meta.get("editorial_emails") or [])]
                emails: list[str] = []
                for em in (pdf_meta.get("emails") or []):
                    low_em = em.strip().lower()
                    if is_editorial_email(low_em, journal_domain=journal_domain):
                        if low_em not in editorial_emails:
                            editorial_emails.append(low_em)
                    elif low_em not in emails:
                        emails.append(low_em)
                unassigned_emails = [em for em in (pdf_meta.get("unassigned_emails") or []) if em.strip().lower() not in editorial_emails]
                if emails and authors:
                    rebuilt = build_author_email_records(
                        author_values=[a["name"] for a in authors],
                        email_values=emails,
                        email_evidence=pdf_meta.get("email_evidence") or [],
                        corresponding_author=pdf_meta.get("corresponding_author"),
                        corresponding_email=pdf_meta.get("corresponding_email"),
                        source="HTML_CARD",
                        journal_domain=journal_domain,
                    )
                    authors = rebuilt["authors"]
                    emails = rebuilt["emails"]
                    unassigned_emails = rebuilt["unassigned_emails"]
                    for ed_em in (rebuilt.get("editorial_emails") or []):
                        if ed_em not in editorial_emails:
                            editorial_emails.append(ed_em)

                affiliations = list(pdf_meta.get("affiliations") or [])
                affiliation_source = None
                if pdf_info:
                    try:
                        aff_info = await run_pdf_task_async(
                            extract_pdf_affiliations,
                            pdf_info["path"],
                            authors=[a.get("name", "") for a in authors],
                            page_texts=pdf_meta.get("page_texts"),
                            title=card.get("title"),
                            timeout=float(settings.pdf_processing_timeout_seconds),
                        )
                    except TimeoutError:
                        diagnostics["pdf_timeouts"] += 1
                        aff_info = {"affiliations": [], "affiliation_source": None, "author_affiliations": {}}
                    if aff_info["affiliations"]:
                        affiliations = aff_info["affiliations"]
                        affiliation_source = aff_info["affiliation_source"]
                        for a in authors:
                            aa = aff_info["author_affiliations"].get(a.get("name", ""))
                            if aa:
                                a["affiliations"] = aa["affiliations"]
                                a["affiliation_source"] = aa["source"]
                                a["affiliation_confidence"] = aa["confidence"]

                parsed = {
                    "platform": "custom_archive",
                    "technology": identification["technology"],
                    "archive_pattern": identification["archive_pattern"],
                    "adapter_used": adapter.name,
                    "article_url": card["article_url"],
                    "pdf_url": pdf_url,
                    "title": card.get("title"),
                    "title_source": card.get("title_source"),
                    "authors": authors,
                    "author_source": card.get("author_source"),
                    "affiliations": affiliations,
                    "affiliation_source": affiliation_source,
                    "doi": card.get("doi") or pdf_meta.get("doi"),
                    "keywords": list(card.get("keywords") or []),
                    "abstract": card.get("abstract"),
                    "emails": emails,
                    "email_source": "PDF_CONTEXT" if (emails or editorial_emails) else None,
                    "unassigned_emails": unassigned_emails,
                    "editorial_emails": editorial_emails,
                    "pdf_downloaded": bool(pdf_info),
                }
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
                diagnostics["valid_authors"] += len(authors)
                diagnostics["emails_found"] += len(emails)
                diagnostics["emails_matched"] += sum(1 for a in authors if a.get("email"))
                results.append(parsed)

                if persist_to_firestore and pdf_info:
                    self._persist_record(start_url, pdf_info, parsed, keyword, diagnostics)

            # Direct-PDF fallback for issue pages with zero HTML article links (e.g., MPPT, Hippocampus).
            fb_entries, fb_unmatched, fb_rich_no_match = _select_direct_pdf_candidates(dedup_fb_pdfs, kw_low)
            if fb_rich_no_match:
                diagnostics["pdfs_checked_no_keyword_match"] += fb_unmatched
                diagnostics["failure_category"] = diagnostics["failure_category"] or "NO_KEYWORD_MATCH_IN_LISTING"
            for entry in fb_entries:
                if len(results) >= max_pdf_limit:
                    break
                if download_pdfs and diagnostics["pdf_downloaded"] >= max_pdf_limit:
                    break
                pdf_url = entry["pdf_url"]
                canon_pdf = canonicalize_url(pdf_url)
                if canon_pdf in seen_pdf_urls:
                    continue
                seen_pdf_urls.add(canon_pdf)
                title_hint = entry.get("title_hint") or None
                diagnostics["pdf_candidates_found"] += 1
                pdf_info = None
                pdf_meta = {}
                if download_pdfs:
                    try:
                        pdf_info = await self._download_pdf(pdf_url, output_dir)
                        if pdf_info:
                            diagnostics["pdf_downloaded"] += 1
                            pdf_meta = await run_pdf_task_async(
                                extract_pdf_metadata,
                                pdf_info["path"],
                                pdf_url=pdf_info["final_url"],
                                timeout=float(settings.pdf_processing_timeout_seconds),
                            )
                        else:
                            diagnostics["invalid_or_failed_pdfs"] += 1
                    except TimeoutError:
                        diagnostics["pdf_timeouts"] += 1
                        diagnostics["errors"].append({"phase": "pdf_processing", "url": pdf_url, "error": f"PDF_PROCESSING_TIMEOUT after {settings.pdf_processing_timeout_seconds:.1f}s", "failure_category": "TIMEOUT"})
                    except PdfTooLargeError as exc:
                        diagnostics["pdf_too_large"] += 1
                        diagnostics["errors"].append({"phase": "pdf_download", "url": pdf_url, "error": str(exc)[:200], "failure_category": "PDF_TOO_LARGE"})
                    except Exception as exc:
                        diagnostics["invalid_or_failed_pdfs"] += 1
                        diagnostics["errors"].append({"phase": "pdf_download", "url": pdf_url, "error": str(exc)[:200]})

                pdf_title = (pdf_meta.get("title") or "").strip() or None
                use_row_hint = bool(
                    title_hint
                    and (
                        not pdf_title
                        or (len(pdf_title.split()) < 4 and len(title_hint.split()) >= 6 and pdf_title.lower() in title_hint.lower())
                    )
                )
                title = title_hint if use_row_hint else pdf_title
                title_source = "ARCHIVE_ROW_HINT" if (use_row_hint and title_hint) else ("PDF_LAYOUT" if pdf_title else None)
                journal_domain = urlparse(pdf_url).netloc.lower().lstrip("www.") or None
                editorial_emails = list(pdf_meta.get("editorial_emails") or [])
                emails = []
                for em in (pdf_meta.get("emails") or []):
                    low_em = em.strip().lower()
                    if is_editorial_email(low_em, journal_domain=journal_domain):
                        if low_em not in editorial_emails:
                            editorial_emails.append(low_em)
                    elif low_em not in emails:
                        emails.append(low_em)
                unassigned_emails = [em for em in (pdf_meta.get("unassigned_emails") or []) if em.strip().lower() not in editorial_emails]
                authors = _clean_author_records(
                    list(pdf_meta.get("authors_detailed") or [])
                    or [{"name": nm, "author_order": i + 1, "source": "PDF_LAYOUT"} for i, nm in enumerate(pdf_meta.get("authors") or [])]
                )
                affiliations = list(pdf_meta.get("affiliations") or [])
                affiliation_source = None
                if pdf_info:
                    try:
                        aff_info = await run_pdf_task_async(
                            extract_pdf_affiliations,
                            pdf_info["path"],
                            authors=[a.get("name", "") for a in authors],
                            page_texts=pdf_meta.get("page_texts"),
                            title=title,
                            timeout=float(settings.pdf_processing_timeout_seconds),
                        )
                    except TimeoutError:
                        diagnostics["pdf_timeouts"] += 1
                        aff_info = {"affiliations": [], "affiliation_source": None, "author_affiliations": {}}
                    if aff_info["affiliations"]:
                        affiliations = aff_info["affiliations"]
                        affiliation_source = aff_info["affiliation_source"]
                        for a in authors:
                            aa = aff_info["author_affiliations"].get(a.get("name", ""))
                            if aa:
                                a["affiliations"] = aa["affiliations"]
                                a["affiliation_source"] = aa["source"]
                                a["affiliation_confidence"] = aa["confidence"]

                parsed = {
                    "platform": "custom_archive",
                    "technology": identification["technology"],
                    "archive_pattern": identification["archive_pattern"],
                    "adapter_used": adapter.name,
                    "article_url": pdf_url,
                    "pdf_url": pdf_url,
                    "title": title,
                    "title_source": title_source,
                    "authors": authors,
                    "author_source": ((pdf_meta.get("metadata_sources") or {}).get("authors") or "PDF_LAYOUT") if authors else None,
                    "affiliations": affiliations,
                    "affiliation_source": affiliation_source,
                    "doi": pdf_meta.get("doi"),
                    "emails": emails,
                    "email_source": "PDF_CONTEXT" if (emails or editorial_emails) else None,
                    "unassigned_emails": unassigned_emails,
                    "editorial_emails": editorial_emails,
                    "pdf_downloaded": bool(pdf_info),
                }
                if kw_low:
                    page_blob = " ".join(
                        (t.get("text", "") if isinstance(t, dict) else str(t))
                        for t in (pdf_meta.get("page_texts") or [])[:3]
                    )
                    hay = " ".join([
                        title or "",
                        title_hint or "",
                        pdf_meta.get("abstract") or "",
                        page_blob[:20000],
                    ]).casefold()
                    if kw_low not in hay:
                        diagnostics["pdfs_checked_no_keyword_match"] += 1
                        continue
                if kw_low:
                    diagnostics["keyword_matches"] += 1
                if parsed["title"]:
                    diagnostics["valid_titles"] += 1
                diagnostics["valid_authors"] += len(authors)
                diagnostics["emails_found"] += len(emails)
                diagnostics["emails_matched"] += sum(1 for a in authors if a.get("email"))
                results.append(parsed)
                if persist_to_firestore and pdf_info:
                    self._persist_record(start_url, pdf_info, parsed, keyword, diagnostics)

        try:
            default_custom_archive_profile_store.record_observation(
                url=home_url,
                platform=identification["technology"],
                title_source=results[0].get("title_source") if results else None,
                author_source=results[0].get("author_source") if results else None,
                email_source=results[0].get("email_source") if results else None,
                archive_pattern=identification["archive_pattern"],
                succeeded=bool(results and any(r.get("title") for r in results)),
                failure_category=diagnostics.get("failure_category"),
            )
        except Exception:
            pass

        support_status = (
            "FULL_EXTRACTION" if (results and any(r.get("title") and r.get("authors") for r in results))
            else ("PARTIAL_EXTRACTION" if (results and any(r.get("title") for r in results)) else ("BLOCKED" if diagnostics.get("failure_category") else "NO_ARTICLES"))
        )
        return {
            "platform": "custom_archive",
            "support_status": support_status,
            "adapter_used": adapter.name,
            "journal": {
                "start_url": start_url,
                "resolved_url": home_url,
                "platform_detection": identification,
                "updated_at": _utcnow(),
            },
            "discovered_article_count": discovered_count,
            "matching_pdf_count": len(results),
            "diagnostics": diagnostics,
            "results": results,
        }

    def _persist_record(self, start_url: str, pdf_info: dict[str, Any], parsed: dict[str, Any], keyword: str, diagnostics: dict[str, Any]) -> None:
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
                    "platform": "custom_archive",
                    "downloaded_at": _utcnow(),
                },
                {
                    "article_id": article_id,
                    "journal_id": journal_id,
                    "article_url": parsed["article_url"],
                    "pdf_id": pdf_info["sha256"],
                    "platform": "custom_archive",
                    "adapter_used": parsed.get("adapter_used"),
                    "archive_pattern": parsed.get("archive_pattern"),
                    "title": parsed.get("title"),
                    "title_source": parsed.get("title_source"),
                    "doi": parsed.get("doi"),
                    "keyword": keyword,
                    "author_source": parsed.get("author_source"),
                    "emails": parsed.get("emails") or [],
                    "email_source": parsed.get("email_source"),
                    "unassigned_emails": parsed.get("unassigned_emails") or [],
                    "created_at": _utcnow(),
                },
                parsed.get("authors") or [],
                [{"field": "archive_pattern", "value": parsed.get("archive_pattern") or ""}],
            )
            diagnostics["firebase_saved"] += 1
        except Exception as exc:
            diagnostics["errors"].append({"phase": "firebase_save", "url": parsed["article_url"], "error": str(exc)[:200]})

    @staticmethod
    def _empty_result(
        start_url: str,
        diagnostics: dict[str, Any],
        identification: dict[str, Any] | None = None,
        adapter_name: str = "generic_custom",
    ) -> dict[str, Any]:
        return {
            "platform": "custom_archive",
            "support_status": "BLOCKED",
            "adapter_used": adapter_name,
            "journal": {
                "start_url": start_url,
                "resolved_url": start_url,
                "platform_detection": identification or {
                    "technology": "UNKNOWN",
                    "adapter": adapter_name,
                    "archive_pattern": "GENERIC_ARCHIVE",
                    "confidence": 0.0,
                    "signals": [],
                },
                "updated_at": _utcnow(),
            },
            "discovered_article_count": 0,
            "matching_pdf_count": 0,
            "diagnostics": diagnostics,
            "results": [],
        }
