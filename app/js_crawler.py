"""Pattern 6 Orchestrator: JavaScript-Rendered Medical Research Website Crawler.

Supports:
  - Static HTML detection (avoids launching Playwright unnecessarily)
  - Reusable single-browser Playwright rendering via ``JsBrowserEngine``
  - Public JSON/AJAX API preference via ``js_api_discovery``
  - Dynamic DOM article/issue discovery, pagination, and bounded infinite scrolling
  - Shared metadata, email matching, PDF validation, and exact 11-column CSV export
  - Strict status classification & per-article error isolation
  - Optional standalone CLI execution (``python -m app.js_crawler --url ... --keyword ...``)
"""
from __future__ import annotations

import argparse
import asyncio
import csv
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.config import settings
from app.firebase_store import store
from app.js_api_discovery import extract_records_from_json_payload, fetch_public_journal_api_fallback
from app.js_article_discovery import discover_article_links_dom, discover_listing_links_dom
from app.js_browser_engine import DEFAULT_JS_USER_AGENT, JsBrowserEngine

_NON_RESEARCH_TITLE_RE = re.compile(
    r"(?i)(?:^articles\s+about\b|emergency\s+numbers|suicide\s+hotlines|crisis\s+lines|"
    r"licensing\s*&\s*regulation|mutual\s+recognition\s+agreements|worldwide\s+list|"
    r"\bglossary\b|find\s+a\s+therapist)"
)


def _is_non_research_js_page(rec: dict[str, Any]) -> bool:
    """Return True for unauthored directory, emergency, or generic guide pages."""
    if rec.get("pdf_verified") or rec.get("authors"):
        return False
    title = (rec.get("title") or "").strip()
    url = (rec.get("article_url") or "").strip()
    return bool(_NON_RESEARCH_TITLE_RE.search(title) or _NON_RESEARCH_TITLE_RE.search(url.replace("-", " ")))
from app.js_metadata_extractor import extract_js_article_metadata
from app.js_pagination_handler import PaginationState, discover_pagination_urls_dom
from app.js_pdf_handler import JsPdfHandler, discover_pdf_links_dom
from app.js_profiles import profile_to_dict, resolve_js_profile, resolve_profile_issn
from app.js_site_detector import classify_site_rendering, detect_access_restriction
from app.publisher_discovery import canonicalize_url, deduplicate_urls
from export_clean_csv import CSV_COLUMNS


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def records_to_11col_csv(records: list[dict[str, Any]], output_path: Path | str, keyword: str = "") -> Path:
    """Export Pattern 6 records in the exact 11-column ResearchReach CSV schema."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for rec in records:
        art_url = str(rec.get("article_url") or "")
        title = str(rec.get("title") or "")
        title_source = str(rec.get("title_source") or "")
        kw = str(rec.get("keyword") or keyword or "")
        art_emails = "; ".join(dict.fromkeys(rec.get("emails") or []))
        unassigned = "; ".join(dict.fromkeys(rec.get("unassigned_emails") or []))
        authors = rec.get("authors") or []
        if not authors:
            rows.append({
                "article_url": art_url,
                "title": title,
                "title_source": title_source,
                "author_order": "",
                "author_name": "",
                "author_source": "",
                "author_email": "",
                "email_match_confidence": "",
                "article_emails": art_emails,
                "unassigned_emails": unassigned,
                "keyword": kw,
            })
            continue
        for idx, au in enumerate(authors, 1):
            conf = au.get("email_match_confidence")
            rows.append({
                "article_url": art_url,
                "title": title,
                "title_source": title_source,
                "author_order": au.get("author_order") or idx,
                "author_name": str(au.get("name") or ""),
                "author_source": str(au.get("source") or rec.get("author_source") or ""),
                "author_email": str(au.get("email") or ""),
                "email_match_confidence": "" if conf is None else str(conf),
                "article_emails": art_emails if idx == 1 else "",
                "unassigned_emails": unassigned if idx == 1 else "",
                "keyword": kw,
            })
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
    return out


class JsRenderedCrawler:
    """Reusable JavaScript-rendered medical research crawler (Pattern 6)."""

    def __init__(
        self,
        timeout_seconds: float = 22.0,
        pdf_dir: Path | str | None = None,
        headless: bool = True,
    ):
        self.timeout = float(timeout_seconds)
        self.pdf_dir = Path(pdf_dir) if pdf_dir else Path(settings.local_data_dir) / "js_pdfs"
        self.pdf_handler = JsPdfHandler(self.pdf_dir, timeout_seconds=self.timeout)
        self.headless = headless
        self.client: httpx.AsyncClient | None = None
        self.browser_engine: JsBrowserEngine | None = None

    async def __aenter__(self) -> "JsRenderedCrawler":
        self.client = httpx.AsyncClient(
            headers={"User-Agent": DEFAULT_JS_USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"},
            timeout=self.timeout,
            follow_redirects=True,
        )
        self.browser_engine = JsBrowserEngine(timeout_seconds=self.timeout, headless=self.headless)
        await self.browser_engine.__aenter__()
        return self

    async def __aexit__(self, *args: Any) -> None:
        if self.browser_engine is not None:
            await self.browser_engine.__aexit__(*args)
        if self.client is not None:
            await self.client.aclose()

    def _compute_support_status(
        self,
        records: list[dict[str, Any]],
        diagnostics: dict[str, Any],
    ) -> str:
        if diagnostics.get("access_restricted"):
            return "BLOCKED_OR_RESTRICTED"
        if not records:
            if diagnostics.get("timed_out"):
                return "TIMEOUT"
            if diagnostics.get("browser_failed"):
                return "EXTRACTION_ERROR"
            return "NO_ARTICLES_FOUND"
        has_full = any(
            r.get("title") and r.get("authors") and (
                r.get("pdf_url") or r.get("emails") or r.get("pdf_verified")
                or r.get("source_strategy") == "EUROPE_PMC_JATS_XML"
            )
            for r in records
        )
        if has_full:
            return "FULL_EXTRACTION"
        if any(r.get("title") and r.get("authors") for r in records):
            return "METADATA_ONLY"
        return "PARTIAL_EXTRACTION"

    async def crawl(
        self,
        start_url: str,
        keyword: str = "",
        job_id: str = "",
        max_pages: int = 2,
        max_articles: int = 5,
        download_pdfs: bool = True,
        persist_to_firestore: bool = False,
        force_browser: bool = False,
        enable_public_api_fallback: bool = True,
    ) -> dict[str, Any]:
        assert self.client is not None and self.browser_engine is not None, "Use JsRenderedCrawler as an async context manager."
        profile = resolve_js_profile(start_url)
        kw_clean = (keyword or "").strip()
        kw_low = kw_clean.casefold()
        query_mode = "keyword_search" if (kw_clean and (profile.search_url_template or profile.public_search_api_template)) else "archive_or_listing"

        diagnostics: dict[str, Any] = {
            "pages_rendered": 0,
            "http_pages_fetched": 0,
            "json_apis_captured": 0,
            "articles_discovered": 0,
            "article_pages_opened": 0,
            "pdf_candidates_found": 0,
            "pdf_downloaded": 0,
            "pdf_failed": 0,
            "valid_titles": 0,
            "valid_authors": 0,
            "emails_found": 0,
            "emails_matched": 0,
            "firebase_saved": 0,
            "access_restricted": False,
            "timed_out": False,
            "browser_failed": False,
            "failure_category": None,
            "errors": [],
        }

        target_url = start_url
        parsed_start = urlparse(start_url)
        base_origin = f"{parsed_start.scheme}://{parsed_start.netloc}"

        # Fast-path: use verified public JSON search API when available for keyword search.
        api_search_records: list[dict[str, Any]] = []
        if kw_clean and profile.public_search_api_template:
            api_rel = profile.public_search_api_template.replace("{keyword}", quote(kw_clean)).replace("{limit}", str(max(10, max_articles * 2)))
            api_url = api_rel if api_rel.startswith(("http://", "https://")) else f"{base_origin}{api_rel}"
            try:
                ar_api = await self.client.get(api_url)
                diagnostics["http_pages_fetched"] += 1
                if ar_api.status_code == 200:
                    payload = ar_api.json()
                    diagnostics["json_apis_captured"] += 1
                    api_search_records = extract_records_from_json_payload(
                        payload,
                        source_url=api_url,
                        base_url=base_origin,
                        max_records=max_articles * 2,
                    )
                    # Build canonical Scholastica article URLs when JSON provides slug/id without url.
                    if not api_search_records and isinstance(payload, dict) and isinstance(payload.get("articles"), list):
                        for item in payload["articles"][: max_articles * 2]:
                            if not isinstance(item, dict) or not item.get("title"):
                                continue
                            aid = item.get("id")
                            slug = item.get("slug") or ""
                            u = item.get("url") or (f"{base_origin}/article/{aid}-{slug}" if aid and slug else None)
                            if not u:
                                continue
                            auths = [
                                {"name": (a.get("full_name") or a.get("name") or f"{a.get('first_name','')} {a.get('last_name','')}".strip()).strip(), "author_order": i + 1, "source": "JS_JSON_API"}
                                for i, a in enumerate(item.get("authors") or [])
                                if isinstance(a, dict) and (a.get("full_name") or a.get("name") or a.get("last_name"))
                            ]
                            api_search_records.append({
                                "article_url": canonicalize_url(u),
                                "title": str(item.get("title")).strip(),
                                "title_source": "JS_JSON_API",
                                "authors": auths,
                                "author_source": "JS_JSON_API" if auths else None,
                                "doi": item.get("doi"),
                                "pdf_url": item.get("pdf_url") or item.get("download_url"),
                                "emails": [],
                                "unassigned_emails": [],
                                "editorial_emails": [],
                                "abstract": item.get("abstract"),
                                "source_api_url": api_url,
                            })
            except Exception as exc:
                diagnostics["errors"].append({"phase": "public_search_api", "url": api_url, "error": f"{type(exc).__name__}: {str(exc)[:150]}"})

        if api_search_records:
            # Scope platform-wide APIs (e.g. Scholastica /api/v1/articles?search=) strictly to this journal host
            # so two different journals on the same platform never pollute each other with identical records.
            start_host = (parsed_start.netloc or "").lower().removeprefix("www.")
            scoped_records = [
                r for r in api_search_records
                if (urlparse(r.get("article_url") or "").netloc or "").lower().removeprefix("www.") == start_host
            ]
            filtered_out = len(api_search_records) - len(scoped_records)
            diagnostics["platform_wide_filtered_out"] = filtered_out
            if scoped_records:
                diagnostics["articles_discovered"] = len(scoped_records)
                results: list[dict[str, Any]] = []
                for rec in scoped_records[:max_articles]:
                    rec["keyword"] = kw_clean
                    rec["platform"] = "javascript"
                    rec["extraction_mode"] = "SCHOLASTICA_PUBLIC_API" if "scholastica" in profile.profile_id else "PUBLIC_JSON_API"
                    results.append(rec)
                    if persist_to_firestore:
                        self._persist_record(rec, None, kw_clean, diagnostics)
                diagnostics["valid_titles"] = sum(1 for r in results if r.get("title"))
                diagnostics["valid_authors"] = sum(len(r.get("authors") or []) for r in results)
                det = {
                    "classification": "PUBLIC_API_AVAILABLE",
                    "reason": f"Journal-scoped public JSON search API returned {len(scoped_records)} matches ({filtered_out} cross-journal records filtered)",
                    "frameworks": [profile.architecture],
                    "requires_browser": False,
                }
                return self._build_response(start_url, base_origin, profile, det, "keyword_search", diagnostics, results)

        if kw_clean and profile.search_url_template:
            tpl = profile.search_url_template.replace("{keyword}", quote(kw_clean))
            if tpl.startswith(("http://", "https://")):
                target_url = tpl
            else:
                target_url = f"{base_origin}{tpl}"

        # Step 1: Non-evasive initial HTTP fetch & access/rendering detection.
        http_status: int | None = None
        http_html = ""
        final_url = target_url
        try:
            hr = await self.client.get(target_url)
            http_status = hr.status_code
            http_html = hr.text or ""
            final_url = str(hr.url)
            diagnostics["http_pages_fetched"] += 1
        except httpx.TimeoutException as exc:
            diagnostics["timed_out"] = True
            diagnostics["failure_category"] = "TIMEOUT"
            diagnostics["errors"].append({"phase": "http_fetch", "url": target_url, "error": f"Timeout: {exc}"})
            return self._build_response(start_url, final_url, profile, None, query_mode, diagnostics, [])
        except Exception as exc:
            diagnostics["failure_category"] = "UNSUPPORTED_OR_UNAVAILABLE"
            diagnostics["errors"].append({"phase": "http_fetch", "url": target_url, "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
            return self._build_response(start_url, final_url, profile, None, query_mode, diagnostics, [])

        restriction = detect_access_restriction(http_status, http_html)
        if restriction or profile.architecture == "WK_MARKETING_SHELL":
            diagnostics["access_restricted"] = True
            diagnostics["failure_category"] = restriction or "EMPTY_MARKETING_SHELL_WK"
            det = classify_site_rendering(http_status, http_html)
            det["direct_access_status"] = "BLOCKED_OR_RESTRICTED"
            if enable_public_api_fallback and profile.public_fallback_source == "epmc_crossref":
                issn = resolve_profile_issn(start_url, profile)
                if issn:
                    try:
                        fb = await asyncio.to_thread(fetch_public_journal_api_fallback, issn, kw_clean, max_articles, True)
                        fb_recs = fb.get("records") or []
                        if fb_recs:
                            diagnostics["access_restricted"] = False
                            diagnostics["articles_discovered"] = fb.get("hit_count", len(fb_recs))
                            diagnostics["valid_titles"] = sum(1 for r in fb_recs if r.get("title"))
                            diagnostics["valid_authors"] = sum(len(r.get("authors") or []) for r in fb_recs)
                            diagnostics["emails_found"] = sum(len(r.get("emails") or []) for r in fb_recs)
                            diagnostics["emails_matched"] = sum(
                                1 for r in fb_recs for a in (r.get("authors") or []) if isinstance(a, dict) and a.get("email")
                            )
                            det["classification"] = "PUBLIC_API_AVAILABLE"
                            det["fallback_mode"] = fb.get("mode")
                            det["issn"] = issn
                            fb_qmode = "keyword_search" if (kw_clean and fb.get("mode") == "europe_pmc") else "archive_or_listing"
                            if persist_to_firestore:
                                for r in fb_recs:
                                    self._persist_record(r, None, kw_clean, diagnostics)
                            return self._build_response(start_url, final_url, profile, det, fb_qmode, diagnostics, fb_recs)
                    except Exception as exc:
                        diagnostics["errors"].append({"phase": "public_api_fallback", "url": start_url, "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
            return self._build_response(start_url, final_url, profile, det, query_mode, diagnostics, [])

        # Step 2: Decide whether Playwright rendering is needed.
        pre_det = classify_site_rendering(http_status, http_html, has_public_api=profile.prefer_json_api)
        use_browser = bool(force_browser or pre_det["requires_browser"] or profile.classification in ("JS_REQUIRED", "JS_ENHANCED"))

        json_records: list[dict[str, Any]] = []
        rendered_html = http_html
        detection = pre_det
        if use_browser:
            rr = await self.browser_engine.render_page(
                final_url,
                wait_selector=profile.wait_selector,
                wait_ms=1500,
                scroll_count=profile.max_scrolls,
                load_more_selector=profile.load_more_selector,
                capture_json=True,
            )
            if rr.restriction:
                diagnostics["access_restricted"] = True
                diagnostics["failure_category"] = rr.restriction
                det = classify_site_rendering(http_status, http_html, rr.html)
                return self._build_response(start_url, rr.final_url, profile, det, query_mode, diagnostics, [])
            if rr.error:
                diagnostics["errors"].append({"phase": "browser_render", "url": final_url, "error": rr.error, "type": rr.error_type})
                if rr.error_type == "TIMEOUT":
                    diagnostics["timed_out"] = True
                else:
                    diagnostics["browser_failed"] = True
                # Fall back to HTTP HTML gracefully if it has any content.
            else:
                diagnostics["pages_rendered"] += 1
                rendered_html = rr.html
                final_url = rr.final_url
                diagnostics["json_apis_captured"] = len(rr.json_payloads)
                for jp in rr.json_payloads:
                    extracted = extract_records_from_json_payload(
                        jp.get("payload"),
                        source_url=jp.get("url") or "",
                        base_url=final_url,
                        max_records=max_articles * 2,
                    )
                    json_records.extend(extracted)
                detection = classify_site_rendering(
                    http_status,
                    http_html,
                    rendered_html=rendered_html,
                    json_api_count=len(json_records),
                    has_public_api=profile.prefer_json_api,
                )

        # Step 3: Prefer structured public JSON records ONLY when they carry title + authors.
        results: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        if json_records:
            for rec in json_records:
                if len(results) >= max_articles:
                    break
                if not rec.get("title") or not rec.get("authors"):
                    continue
                key_url = canonicalize_url(rec.get("article_url") or "")
                if not key_url or key_url in seen_urls:
                    continue
                if kw_low:
                    hay = f"{rec.get('title') or ''} {rec.get('abstract') or ''}".casefold()
                    if kw_low not in hay:
                        continue
                seen_urls.add(key_url)
                rec["article_url"] = key_url
                rec["keyword"] = kw_clean
                rec["platform"] = "javascript"
                rec["extraction_mode"] = "PUBLIC_JSON_API"
                results.append(rec)
            diagnostics["articles_discovered"] = len(results) if results else 0

        # Step 4: DOM article & listing discovery with loop-safe pagination.
        if len(results) < max_articles:
            pag_state = PaginationState(max_pages=max_pages)
            pag_state.mark_visited(final_url)
            article_urls = discover_article_links_dom(rendered_html, final_url, profile, keyword=kw_clean)
            listing_queue = discover_listing_links_dom(rendered_html, final_url, profile)
            listing_queue.extend(discover_pagination_urls_dom(rendered_html, final_url))

            while listing_queue and pag_state.pages_processed < pag_state.max_pages and len(article_urls) < max_articles * 3:
                nxt = listing_queue.pop(0)
                if not pag_state.can_visit(nxt):
                    continue
                pag_state.mark_visited(nxt)
                if use_browser:
                    rr_l = await self.browser_engine.render_page(
                        nxt,
                        wait_selector=profile.wait_selector,
                        wait_ms=1200,
                        scroll_count=min(2, profile.max_scrolls),
                        capture_json=False,
                    )
                    if rr_l.error or rr_l.restriction:
                        diagnostics["errors"].append({"phase": "listing_render", "url": nxt, "error": rr_l.error or rr_l.restriction})
                        continue
                    diagnostics["pages_rendered"] += 1
                    l_html, l_url = rr_l.html, rr_l.final_url
                else:
                    try:
                        lr = await self.client.get(nxt)
                        diagnostics["http_pages_fetched"] += 1
                        if lr.status_code != 200:
                            continue
                        l_html, l_url = lr.text or "", str(lr.url)
                    except Exception as exc:
                        diagnostics["errors"].append({"phase": "listing_fetch", "url": nxt, "error": f"{type(exc).__name__}: {str(exc)[:150]}"})
                        continue
                article_urls.extend(discover_article_links_dom(l_html, l_url, profile, keyword=kw_clean))
                for p_url in discover_pagination_urls_dom(l_html, l_url):
                    if pag_state.can_visit(p_url) and p_url not in listing_queue:
                        listing_queue.append(p_url)

            article_urls = deduplicate_urls(article_urls)
            diagnostics["articles_discovered"] = max(diagnostics["articles_discovered"], len(article_urls))

            # Step 5: Per-article extraction with strict failure isolation.
            for art_url in article_urls:
                if len(results) >= max_articles:
                    break
                canon = canonicalize_url(art_url)
                if not canon or canon in seen_urls:
                    continue
                seen_urls.add(canon)
                try:
                    diagnostics["article_pages_opened"] += 1
                    if use_browser:
                        rr_a = await self.browser_engine.render_page(
                            canon,
                            wait_selector="meta[name='citation_title'], h1",
                            wait_ms=1000,
                            capture_json=False,
                        )
                        if rr_a.restriction:
                            diagnostics["errors"].append({"phase": "article_restricted", "url": canon, "error": rr_a.restriction})
                            continue
                        if rr_a.error:
                            diagnostics["errors"].append({"phase": "article_render", "url": canon, "error": rr_a.error})
                            continue
                        diagnostics["pages_rendered"] += 1
                        a_html, a_final = rr_a.html, rr_a.final_url
                    else:
                        ar = await self.client.get(canon)
                        diagnostics["http_pages_fetched"] += 1
                        if ar.status_code != 200:
                            diagnostics["errors"].append({"phase": "article_fetch", "url": canon, "error": f"HTTP {ar.status_code}"})
                            continue
                        a_html, a_final = ar.text or "", str(ar.url)

                    pdf_cands = discover_pdf_links_dom(a_html, a_final, profile)
                    diagnostics["pdf_candidates_found"] += len(pdf_cands)
                    pdf_info: dict[str, Any] | None = None
                    pdf_meta: dict[str, Any] | None = None
                    if download_pdfs and pdf_cands and diagnostics["pdf_downloaded"] < max_articles:
                        pdf_info = await self.pdf_handler.download_and_extract(
                            self.client,
                            pdf_cands[0],
                            extract_text_meta=True,
                        )
                        if pdf_info.get("pdf_signature_valid") and pdf_info.get("pdf_structure_valid", True):
                            diagnostics["pdf_downloaded"] += 0 if pdf_info.get("duplicate_skipped") else 1
                            pdf_meta = pdf_info.get("pdf_metadata") or {}
                        else:
                            diagnostics["pdf_failed"] += 1
                            diagnostics["errors"].append({
                                "phase": "pdf_download",
                                "url": pdf_cands[0],
                                "error": pdf_info.get("failure_reason") or "PDF_INVALID",
                            })

                    rec = extract_js_article_metadata(
                        a_html,
                        a_final,
                        pdf_meta=pdf_meta,
                        extra_selectors=profile.extra_selectors or None,
                    )
                    # Reject site/brand pseudo-authors (e.g. "TherapyRoute" on therapyroute.com).
                    host_stem = (urlparse(a_final).netloc or "").lower().removeprefix("www.").split(".", 1)[0]
                    if host_stem and rec.get("authors"):
                        filtered_auths = [
                            au for au in rec["authors"]
                            if (au.get("name") or "").strip().lower().replace(" ", "") != host_stem
                        ]
                        if len(filtered_auths) != len(rec["authors"]):
                            rec["authors"] = filtered_auths
                            # Also clear any email that was only attached to the stripped brand pseudo-author.
                            kept_emails = {a.get("email") for a in filtered_auths if a.get("email")}
                            rec["unassigned_emails"] = list(dict.fromkeys(
                                list(rec.get("unassigned_emails") or []) + [e for e in (rec.get("emails") or []) if e not in kept_emails]
                            ))
                    if not rec.get("pdf_url") and pdf_cands:
                        rec["pdf_url"] = pdf_cands[0]
                    rec["pdf_verified"] = bool(pdf_info and pdf_info.get("pdf_signature_valid") and pdf_info.get("pdf_structure_valid", True))
                    rec["pdf_downloaded"] = bool(rec["pdf_verified"])
                    rec["keyword"] = kw_clean
                    rec["platform"] = "javascript"
                    rec["extraction_mode"] = "DIRECT_PDF" if rec["pdf_verified"] else ("PLAYWRIGHT_DOM" if use_browser else "STATIC_HTTP_HTML")

                    if _is_non_research_js_page(rec):
                        diagnostics["skipped_non_research"] = diagnostics.get("skipped_non_research", 0) + 1
                        continue

                    if kw_low and query_mode != "keyword_search":
                        hay = f"{rec.get('title') or ''} {rec.get('abstract') or ''}".casefold()
                        if kw_low not in hay:
                            continue

                    results.append(rec)
                    if persist_to_firestore:
                        self._persist_record(rec, pdf_info, kw_clean, diagnostics)
                except Exception as exc:
                    diagnostics["errors"].append({
                        "phase": "article_processing",
                        "url": canon,
                        "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                    })
                    continue

        diagnostics["valid_titles"] = sum(1 for r in results if r.get("title"))
        diagnostics["valid_authors"] = sum(len(r.get("authors") or []) for r in results)
        diagnostics["emails_found"] = sum(len(r.get("emails") or []) for r in results)
        diagnostics["emails_matched"] = sum(
            1 for r in results for a in (r.get("authors") or []) if isinstance(a, dict) and a.get("email")
        )
        return self._build_response(start_url, final_url, profile, detection, query_mode, diagnostics, results)

    def _build_response(
        self,
        start_url: str,
        resolved_url: str,
        profile: Any,
        detection: dict[str, Any] | None,
        query_mode: str,
        diagnostics: dict[str, Any],
        records: list[dict[str, Any]],
    ) -> dict[str, Any]:
        support_status = self._compute_support_status(records, diagnostics)
        return {
            "platform": "javascript",
            "profile_used": profile.profile_id,
            "profile_info": profile_to_dict(profile),
            "site_detection": detection or {"classification": "UNSUPPORTED_OR_UNAVAILABLE", "frameworks": []},
            "query_mode": query_mode,
            "support_status": support_status,
            "start_url": start_url,
            "resolved_url": resolved_url,
            "discovered_article_count": diagnostics.get("articles_discovered", 0),
            "record_count": len(records),
            "records": records,
            "diagnostics": diagnostics,
            "checked_at": _utcnow(),
        }

    def _persist_record(
        self,
        rec: dict[str, Any],
        pdf_info: dict[str, Any] | None,
        keyword: str,
        diagnostics: dict[str, Any],
    ) -> None:
        try:
            key = rec.get("doi") or rec.get("article_url") or rec.get("title") or ""
            article_id = _stable_id(key)
            journal_id = _stable_id(urlparse(rec.get("article_url") or "").netloc.lower() or "javascript")
            pinfo = pdf_info or {}
            local_pdf = pinfo.get("local_path")
            pdf_id = pinfo.get("sha256") or _stable_id(rec.get("pdf_url") or article_id)
            store.save_pdf_and_records(
                Path(local_pdf) if local_pdf else None,
                {
                    "pdf_id": pdf_id,
                    "article_id": article_id,
                    "source_pdf_url": rec.get("pdf_url"),
                    "sha256": pinfo.get("sha256"),
                    "platform": "javascript",
                    "downloaded_at": _utcnow(),
                },
                {
                    "article_id": article_id,
                    "journal_id": journal_id,
                    "article_url": rec.get("article_url"),
                    "pdf_id": pdf_id,
                    "platform": "javascript",
                    "title": rec.get("title"),
                    "title_source": rec.get("title_source"),
                    "doi": rec.get("doi"),
                    "keyword": keyword,
                    "author_source": rec.get("author_source"),
                    "emails": rec.get("emails") or [],
                    "unassigned_emails": rec.get("unassigned_emails") or [],
                    "editorial_emails": rec.get("editorial_emails") or [],
                    "created_at": _utcnow(),
                },
                rec.get("authors") or [],
                [{"field": "extraction_mode", "value": rec.get("extraction_mode") or "PLAYWRIGHT_DOM"}],
            )
            diagnostics["firebase_saved"] += 1
        except Exception as exc:
            diagnostics["errors"].append({"phase": "firebase_save", "error": f"{type(exc).__name__}: {str(exc)[:180]}"})


async def _cli_main(args: argparse.Namespace) -> None:
    async with JsRenderedCrawler(timeout_seconds=args.timeout) as crawler:
        res = await crawler.crawl(
            start_url=args.url,
            keyword=args.keyword,
            max_pages=args.max_pages,
            max_articles=args.max_articles,
            download_pdfs=not args.no_download_pdfs,
            persist_to_firestore=False,
        )
    d = res["diagnostics"]
    print(
        f"[JS-CRAWLER] profile={res['profile_used']} class={res['site_detection'].get('classification')} "
        f"mode={res['query_mode']} status={res['support_status']} disc={res['discovered_article_count']} "
        f"n={res['record_count']} titles={d['valid_titles']} authors={d['valid_authors']} "
        f"emails_matched={d['emails_matched']}/{d['emails_found']} pdfs={d['pdf_downloaded']}"
    )
    if args.csv and res["records"]:
        out = records_to_11col_csv(res["records"], args.csv, keyword=args.keyword)
        print(f"[JS-CRAWLER] Saved 11-column CSV -> {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description="ResearchReach Pattern 6 JS-Rendered Academic Crawler")
    parser.add_argument("--url", required=True)
    parser.add_argument("--keyword", default="")
    parser.add_argument("--max-pages", type=int, default=2)
    parser.add_argument("--max-articles", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=22.0)
    parser.add_argument("--no-download-pdfs", action="store_true", default=False)
    parser.add_argument("--csv", default="")
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(_cli_main(args))


if __name__ == "__main__":
    main()
