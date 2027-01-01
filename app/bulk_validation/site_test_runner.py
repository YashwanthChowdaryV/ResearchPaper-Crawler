"""Single-site validation runner with stage-level timing, partial salvage, and zero DB writes.

Guarantees:
  - Zero Firestore reads or writes (in-memory ``NullFirestoreStore`` + ``persist_to_firestore=False``).
  - Isolated PDF storage directory (never modifies existing ``data/pdfs`` or ``data/js_pdfs``).
  - Approved 30-minute site budget with bounded connect/HTTP/PDF stage timeouts.
  - Real-time salvage of already-processed OJS papers if a site hits its 30-minute limit.
  - Exact 11-column ``export_clean_csv.CSV_COLUMNS`` author rows.
"""
from __future__ import annotations

import asyncio
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import app.config
import app.firebase_store
import app.ojs
from app.author_email_extractor import is_editorial_email, is_suspicious_email
from app.author_merger import clean_display_text
from app.bulk_validation.extraction_validator import (
    classify_paper_status,
    classify_site_status,
    detect_extraction_method,
)
from app.bulk_validation.pdf_selection import deduplicate_and_cap_records
from app.bulk_validation.validation_config import (
    CONNECT_TIMEOUT_SECONDS,
    HTTP_REQUEST_TIMEOUT_SECONDS,
    PDF_DOWNLOAD_TIMEOUT_SECONDS,
    PDF_PROCESSING_TIMEOUT_SECONDS,
    SITE_TIMEOUT_SECONDS,
)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class StageRecorder:
    """Records start/end/duration/status/items/error for every campaign stage."""

    def __init__(self, site_id: str):
        self.site_id = site_id
        self.events: list[dict[str, Any]] = []

    def record(
        self,
        stage: str,
        *,
        started_at: str,
        ended_at: str,
        duration_seconds: float,
        status: str,
        items_processed: int = 0,
        error_details: str = "",
    ) -> None:
        self.events.append({
            "site_id": self.site_id,
            "stage": stage,
            "started_at": started_at,
            "ended_at": ended_at,
            "duration_seconds": round(max(0.0, duration_seconds), 3),
            "status": status,
            "items_processed": int(items_processed),
            "error_details": str(error_details or "")[:300],
        })

    def instant(self, stage: str, status: str = "OK", items_processed: int = 0, error_details: str = "") -> None:
        ts = _utcnow()
        self.record(
            stage,
            started_at=ts,
            ended_at=ts,
            duration_seconds=0.0,
            status=status,
            items_processed=items_processed,
            error_details=error_details,
        )


class NullFirestoreStore:
    """In-memory capture stub guaranteeing zero production Firestore access."""

    def __init__(self, on_record_saved: Callable[[list[dict[str, Any]]], None] | None = None):
        self.saved_records: list[dict[str, Any]] = []
        self.saved_journals: list[dict[str, Any]] = []
        self.saved_jobs: list[dict[str, Any]] = []
        self._on_record_saved = on_record_saved

    def initialize(self) -> None:
        return None

    def save_journal(self, journal_id: str, journal_data: dict[str, Any]) -> None:
        self.saved_journals.append({"journal_id": journal_id, "data": journal_data})

    def get_document(self, collection: str, doc_id: str) -> dict[str, Any] | None:
        return None

    def find_article_by_doi(self, doi: str) -> dict[str, Any] | None:
        return None

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return None

    def save_job(self, job_data: dict[str, Any]) -> None:
        self.saved_jobs.append(job_data)

    def save_pdf_and_records(
        self,
        pdf_path: Path | None,
        pdf_record: dict[str, Any],
        article_record: dict[str, Any],
        authors: list[dict[str, Any]],
        evidence: list[dict[str, Any]],
    ) -> None:
        self.saved_records.append({
            "pdf_path": str(pdf_path) if pdf_path else None,
            "pdf_record": dict(pdf_record or {}),
            "article_record": dict(article_record or {}),
            "authors": [dict(a) for a in (authors or [])],
            "evidence": list(evidence or []),
        })
        if self._on_record_saved:
            try:
                self._on_record_saved(self.saved_records)
            except Exception:
                pass


@contextmanager
def _isolated_runtime(
    pdf_dir: Path,
    *,
    http_request_timeout_seconds: float = HTTP_REQUEST_TIMEOUT_SECONDS,
    on_record_saved: Callable[[list[dict[str, Any]]], None] | None = None,
):
    """Redirect ``store`` and ``settings`` safely for one isolated site run."""
    null_store = NullFirestoreStore(on_record_saved=on_record_saved)
    orig_fb_store = app.firebase_store.store
    orig_ojs_store = app.ojs.store
    orig_data_dir = app.config.settings.local_data_dir
    orig_timeout = app.config.settings.request_timeout_seconds
    pdf_dir.mkdir(parents=True, exist_ok=True)
    app.firebase_store.store = null_store
    app.ojs.store = null_store
    app.config.settings.local_data_dir = str(pdf_dir)
    app.config.settings.request_timeout_seconds = max(10, int(http_request_timeout_seconds))
    try:
        yield null_store
    finally:
        app.firebase_store.store = orig_fb_store
        app.ojs.store = orig_ojs_store
        app.config.settings.local_data_dir = orig_data_dir
        app.config.settings.request_timeout_seconds = orig_timeout


def _saved_records_to_generic(saved_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    for saved in saved_records:
        ar = saved["article_record"]
        pr = saved["pdf_record"]
        recs.append({
            "article_url": ar.get("article_url"),
            "title": ar.get("title"),
            "title_source": ar.get("title_source"),
            "author_source": ar.get("author_source"),
            "doi": ar.get("doi"),
            "pdf_url": pr.get("source_pdf_url"),
            "pdf_downloaded": bool(saved.get("pdf_path")),
            "authors": saved["authors"],
            "emails": ar.get("emails") or [],
            "unassigned_emails": ar.get("unassigned_emails") or [],
        })
    return recs


def _build_11col_rows_from_record(
    *,
    article_url: str,
    title: str,
    title_source: str,
    authors: list[dict[str, Any]],
    author_source_default: str,
    article_emails: list[str],
    unassigned_emails: list[str],
    keyword: str,
) -> list[dict[str, Any]]:
    journal_domain = urlparse(article_url or "").netloc.lower().removeprefix("www.") or None
    clean_art_emails = list(dict.fromkeys(
        em.strip().lower()
        for em in (article_emails or [])
        if em and not is_suspicious_email(em) and not is_editorial_email(em, journal_domain=journal_domain)
    ))
    clean_unassigned = list(dict.fromkeys(
        em.strip().lower()
        for em in (unassigned_emails or [])
        if em and not is_suspicious_email(em) and not is_editorial_email(em, journal_domain=journal_domain)
    ))
    art_emails_str = "; ".join(clean_art_emails)
    unassigned_str = "; ".join(clean_unassigned)

    if not authors:
        return [{
            "article_url": article_url,
            "title": title,
            "title_source": title_source,
            "author_order": "",
            "author_name": "",
            "author_source": "",
            "author_email": "",
            "email_match_confidence": "",
            "article_emails": art_emails_str,
            "unassigned_emails": unassigned_str,
            "keyword": keyword,
        }]

    rows: list[dict[str, Any]] = []
    for idx, au in enumerate(authors, 1):
        name = clean_display_text(au.get("name")) if isinstance(au, dict) else clean_display_text(str(au))
        src = (au.get("source") if isinstance(au, dict) else None) or author_source_default or ""
        em = ((au.get("email") if isinstance(au, dict) else None) or "").strip().lower()
        if em and (is_suspicious_email(em) or is_editorial_email(em, journal_domain=journal_domain)):
            em = ""
        conf = au.get("email_match_confidence") if (isinstance(au, dict) and em) else ""
        order = (au.get("author_order") if isinstance(au, dict) else None) or idx
        rows.append({
            "article_url": article_url,
            "title": title,
            "title_source": title_source,
            "author_order": order,
            "author_name": name,
            "author_source": src,
            "author_email": em,
            "email_match_confidence": "" if conf in (None, "") else conf,
            "article_emails": art_emails_str if idx == 1 else "",
            "unassigned_emails": unassigned_str if idx == 1 else "",
            "keyword": keyword,
        })
    return rows


def _normalize_generic_record(
    rec: dict[str, Any],
    *,
    site_id: str,
    engine: str,
    keyword: str,
    fallback_used: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], int, int, int, str]:
    art_url = clean_display_text(rec.get("article_url") or "")
    title = clean_display_text(rec.get("title") or rec.get("article_title") or "")
    field_sources = rec.get("field_sources") or {}
    title_source = str(rec.get("title_source") or field_sources.get("title") or "")
    author_source = str(rec.get("author_source") or field_sources.get("authors") or "")
    pdf_url = str(rec.get("pdf_url") or rec.get("source_pdf_url") or "")
    doi = str(rec.get("doi") or "")
    raw_authors = rec.get("authors") or []
    authors: list[dict[str, Any]] = []
    for idx, au in enumerate(raw_authors, 1):
        if isinstance(au, dict):
            authors.append(au)
        else:
            authors.append({"name": str(au), "author_order": idx, "source": author_source})

    journal_domain = urlparse(art_url).netloc.lower().removeprefix("www.") or None
    art_emails = [
        e for e in (rec.get("emails") or [])
        if e and not is_suspicious_email(e) and not is_editorial_email(e, journal_domain=journal_domain)
    ]
    unassigned = [
        e for e in (rec.get("unassigned_emails") or [])
        if e and not is_suspicious_email(e) and not is_editorial_email(e, journal_domain=journal_domain)
    ]
    matched_emails = sum(
        1 for a in authors
        if (a.get("email") or "").strip()
        and not is_suspicious_email(a.get("email") or "")
        and not is_editorial_email(a.get("email") or "", journal_domain=journal_domain)
    )
    if not unassigned and art_emails:
        assigned_set = {(a.get("email") or "").strip().lower() for a in authors if a.get("email")}
        unassigned = [e for e in art_emails if e.strip().lower() not in assigned_set]

    pdf_info = rec.get("pdf_info") or {}
    has_pdf_downloaded = bool(rec.get("pdf_downloaded") or pdf_info.get("local_path") or rec.get("local_pdf_path"))
    if has_pdf_downloaded:
        dl_status = "DOWNLOADED"
        pdf_proc = "PROCESSED"
    elif pdf_url:
        dl_status = "METADATA_OR_UNFETCHED"
        pdf_proc = "NOT_PROCESSED"
    else:
        dl_status = "NO_PDF_URL"
        pdf_proc = "NOT_APPLICABLE"

    failure_reason = str(rec.get("failure_reason") or rec.get("error") or "")
    paper_status = classify_paper_status(title, authors, matched_emails, dl_status, failure_reason)
    method = detect_extraction_method(
        engine=engine,
        title_source=title_source,
        author_source=author_source,
        fallback_used=fallback_used,
        raw_method=str(rec.get("extraction_mode") or rec.get("source_strategy") or ""),
        pdf_downloaded=has_pdf_downloaded,
    )

    detail = {
        "site_id": site_id,
        "article_url": art_url,
        "pdf_url": pdf_url,
        "doi": doi,
        "download_status": dl_status,
        "pdf_processing_status": pdf_proc,
        "title_extraction_status": "OK" if title else "MISSING",
        "author_extraction_status": "OK" if authors else "MISSING",
        "email_extraction_status": "MATCHED" if matched_emails > 0 else ("UNASSIGNED_ONLY" if unassigned else "NONE"),
        "extraction_method": method,
        "failure_reason": failure_reason,
    }
    author_rows = _build_11col_rows_from_record(
        article_url=art_url,
        title=title,
        title_source=title_source,
        authors=authors,
        author_source_default=author_source,
        article_emails=art_emails,
        unassigned_emails=unassigned,
        keyword=keyword,
    )
    return detail, author_rows, len(authors), matched_emails, len(unassigned), paper_status


def _make_stage_timeout(connect_s: float, request_s: float):
    import httpx

    return httpx.Timeout(
        timeout=float(request_s),
        connect=float(connect_s),
        read=float(request_s),
        write=float(min(request_s, 60.0)),
        pool=float(min(connect_s, 60.0)),
    )


async def _execute_engine(
    *,
    engine: str,
    url: str,
    keyword: str,
    site_id: str,
    max_pdfs_per_site: int,
    max_pages_per_site: int,
    pdf_root: Path,
    null_store: NullFirestoreStore,
    connect_timeout_seconds: float,
    http_request_timeout_seconds: float,
    pdf_download_timeout_seconds: float,
    pdf_processing_timeout_seconds: float,
) -> dict[str, Any]:
    job_id = f"bulk_{site_id}_{engine}"
    engine_pdf_dir = pdf_root / engine
    req_timeout = _make_stage_timeout(connect_timeout_seconds, http_request_timeout_seconds)

    if engine == "ojs":
        from app.ojs import OJSCrawler

        async with OJSCrawler() as crawler:
            if getattr(crawler, "client", None) is not None:
                crawler.client.timeout = req_timeout
            raw = await crawler.crawl(
                journal_url=url,
                keyword=keyword,
                job_id=job_id,
                max_pages=max_pages_per_site,
                max_pdfs=max_pdfs_per_site,
                force_reprocess=True,
                skip_existing=False,
            )
        diag = raw.get("diagnostics") or {}
        det = (raw.get("journal") or {}).get("platform_detection") or {}
        recs = _saved_records_to_generic(null_store.saved_records)
        return {
            "discovered_articles": int(raw.get("discovered_article_count") or 0),
            "eligible_pdf_count": int(diag.get("pdf_candidates_found") or raw.get("matching_pdf_count") or len(recs)),
            "pdfs_downloaded": int(diag.get("pdf_downloaded") or 0),
            "records": recs,
            "direct_access_status": "BLOCKED_OR_RESTRICTED" if det.get("platform") in ("ANTI_BOT_CHALLENGE", "BLOCKED") else "ACCESSIBLE",
            "fallback_used": "NONE",
            "failure_reason": str(diag.get("failure_category") or det.get("failure_category") or ""),
            "stage_hint": {
                "article_pages_opened": int(diag.get("article_pages_opened") or 0),
                "pdf_download_attempts": int(diag.get("pdf_download_attempts") or 0),
                "ocr_pages_processed": int(diag.get("ocr_pages_processed") or 0),
            },
        }

    if engine == "publisher":
        from app.publisher_crawler import PublisherCrawler

        async with PublisherCrawler(timeout_seconds=http_request_timeout_seconds) as crawler:
            if getattr(crawler, "client", None) is not None:
                crawler.client.timeout = req_timeout
            raw = await crawler.crawl(
                start_url=url,
                keyword=keyword,
                job_id=job_id,
                max_pages=max_pages_per_site,
                max_pdfs=max_pdfs_per_site,
                persist_to_firestore=False,
                download_pdfs=True,
                enable_public_api_fallback=True,
            )
        diag = raw.get("diagnostics") or {}
        strat = str(raw.get("source_strategy") or "")
        fc = str(diag.get("failure_category") or "")
        fb = strat if any(k in strat.upper() for k in ("EUROPE_PMC", "CROSSREF", "OAI", "PLOS")) else "NONE"
        direct = "BLOCKED_OR_RESTRICTED" if fc in ("ANTI_BOT_CHALLENGE", "HTTP_403_BLOCKED", "BROWSER_VERIFICATION_GATE", "HTTP_307_REDIRECT_GATE", "HTTP_REDIRECT_GATE") else "ACCESSIBLE"
        recs = list(raw.get("results") or [])
        return {
            "discovered_articles": int(raw.get("discovered_article_count") or len(recs)),
            "eligible_pdf_count": int(raw.get("matching_pdf_count") or len(recs)),
            "pdfs_downloaded": int(diag.get("pdf_downloaded") or 0),
            "pdfs_checked_no_keyword_match": int(diag.get("pdfs_checked_no_keyword_match") or 0),
            "invalid_or_failed_pdfs": int(diag.get("invalid_or_failed_pdfs") or 0),
            "records": recs,
            "direct_access_status": direct,
            "fallback_used": fb,
            "failure_reason": fc,
            "stage_hint": {"pages_opened": int(diag.get("pages_opened") or 0)},
        }

    if engine == "custom_archive":
        from app.custom_archive_crawler import CustomArchiveCrawler

        async with CustomArchiveCrawler(timeout_seconds=http_request_timeout_seconds) as crawler:
            if getattr(crawler, "client", None) is not None:
                crawler.client.timeout = req_timeout
            raw = await crawler.crawl(
                start_url=url,
                keyword=keyword,
                job_id=job_id,
                max_pages=max_pages_per_site,
                max_pdfs=max_pdfs_per_site,
                persist_to_firestore=False,
                download_pdfs=True,
            )
        diag = raw.get("diagnostics") or {}
        fc = str(diag.get("failure_category") or "")
        direct = "BLOCKED_OR_RESTRICTED" if fc in ("ANTI_BOT_CHALLENGE", "HTTP_403_BLOCKED", "BROWSER_VERIFICATION_GATE", "HTTP_307_REDIRECT_GATE", "HTTP_REDIRECT_GATE") else "ACCESSIBLE"
        recs = list(raw.get("results") or [])
        return {
            "discovered_articles": int(raw.get("discovered_article_count") or len(recs)),
            "eligible_pdf_count": int(raw.get("matching_pdf_count") or len(recs)),
            "pdfs_downloaded": int(diag.get("pdf_downloaded") or 0),
            "pdfs_checked_no_keyword_match": int(diag.get("pdfs_checked_no_keyword_match") or 0),
            "invalid_or_failed_pdfs": int(diag.get("invalid_or_failed_pdfs") or 0),
            "records": recs,
            "direct_access_status": direct,
            "fallback_used": "NONE",
            "failure_reason": fc,
            "stage_hint": {"pages_opened": int(diag.get("pages_opened") or 0)},
        }

    if engine == "medical_repository":
        from app.repository_crawler import MedicalRepositoryCrawler

        async with MedicalRepositoryCrawler(timeout_seconds=pdf_download_timeout_seconds, pdf_dir=engine_pdf_dir) as crawler:
            if getattr(crawler, "client", None) is not None:
                crawler.client.timeout = req_timeout
            raw = await crawler.crawl(
                repository_url=url,
                keyword=keyword,
                max_articles=max_pdfs_per_site,
                download_pdfs=True,
                extract_metadata=True,
                persist_to_firestore=False,
            )
        diag = raw.get("diagnostics") or {}
        return {
            "discovered_articles": int(raw.get("total_available") or raw.get("article_count") or 0),
            "eligible_pdf_count": int(raw.get("article_count") or 0),
            "pdfs_downloaded": int(diag.get("pdf_downloaded") or 0),
            "records": list(raw.get("records") or []),
            "direct_access_status": "API_ACCESSIBLE",
            "fallback_used": str(raw.get("strategy_used") or "OFFICIAL_REPOSITORY_API"),
            "failure_reason": str(diag.get("failure_category") or ""),
            "stage_hint": {},
        }

    if engine == "api_index":
        from app.api_index_crawler import ApiIndexCrawler

        async with ApiIndexCrawler(timeout_seconds=pdf_download_timeout_seconds, pdf_dir=engine_pdf_dir) as crawler:
            if getattr(crawler, "client", None) is not None:
                crawler.client.timeout = req_timeout
            raw = await crawler.crawl(
                website_url=url,
                keyword=keyword,
                max_results=max_pdfs_per_site,
                download_pdfs=True,
                enable_ocr=True,
                persist_to_firestore=False,
            )
        recs = list(raw.get("records") or [])
        dl_count = sum(1 for r in recs if r.get("pdf_downloaded") or r.get("local_pdf_path") or (r.get("pdf_info") or {}).get("local_path"))
        return {
            "discovered_articles": int(raw.get("total_available") or len(recs)),
            "eligible_pdf_count": len(recs),
            "pdfs_downloaded": dl_count,
            "records": recs,
            "direct_access_status": "API_ACCESSIBLE",
            "fallback_used": str(raw.get("adapter_used") or "OFFICIAL_API"),
            "failure_reason": str(raw.get("error") or ("" if raw.get("status") == "OK" else raw.get("status") or "")),
            "stage_hint": {},
        }

    if engine == "javascript":
        from app.js_crawler import JsRenderedCrawler

        async with JsRenderedCrawler(timeout_seconds=min(pdf_download_timeout_seconds, pdf_processing_timeout_seconds), pdf_dir=engine_pdf_dir) as crawler:
            if getattr(crawler, "client", None) is not None:
                crawler.client.timeout = req_timeout
            raw = await crawler.crawl(
                start_url=url,
                keyword=keyword,
                job_id=job_id,
                max_pages=max_pages_per_site,
                max_articles=max_pdfs_per_site,
                download_pdfs=True,
                persist_to_firestore=False,
            )
        diag = raw.get("diagnostics") or {}
        det = raw.get("site_detection") or {}
        qmode = str(raw.get("query_mode") or "")
        direct = (
            "BLOCKED_OR_RESTRICTED"
            if det.get("classification") == "BLOCKED_OR_RESTRICTED" or diag.get("direct_access_status") == "BLOCKED_OR_RESTRICTED"
            else "ACCESSIBLE"
        )
        fb = qmode if ("FALLBACK" in qmode.upper() or "API" in qmode.upper()) else "NONE"
        recs = list(raw.get("records") or [])
        return {
            "discovered_articles": int(raw.get("discovered_article_count") or len(recs)),
            "eligible_pdf_count": int(raw.get("record_count") or len(recs)),
            "pdfs_downloaded": int(diag.get("pdf_downloaded") or 0),
            "records": recs,
            "direct_access_status": direct,
            "fallback_used": fb,
            "failure_reason": str(diag.get("failure_category") or ""),
            "stage_hint": {},
        }

    raise ValueError(f"Unknown engine: {engine!r}")


async def run_single_site(
    *,
    item: dict[str, Any],
    classification: dict[str, Any],
    keyword: str,
    max_pdfs_per_site: int,
    max_pages_per_site: int,
    pdf_root: Path,
    site_timeout_seconds: float = SITE_TIMEOUT_SECONDS,
    connect_timeout_seconds: float = CONNECT_TIMEOUT_SECONDS,
    http_request_timeout_seconds: float = HTTP_REQUEST_TIMEOUT_SECONDS,
    pdf_download_timeout_seconds: float = PDF_DOWNLOAD_TIMEOUT_SECONDS,
    pdf_processing_timeout_seconds: float = PDF_PROCESSING_TIMEOUT_SECONDS,
    on_partial_milestone: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute validation for one website with 30-min budget, stage logging, and partial salvage."""
    site_id = item["site_id"]
    site_name = item["site_name"]
    url = item["normalized_url"] or item["original_url"]
    pattern = classification["detected_pattern"]
    engine = classification["assigned_engine"]

    stages = StageRecorder(site_id)
    site_started_at = _utcnow()
    t0 = time.monotonic()
    stages.instant("SITE_START", status="OK", items_processed=1)
    stages.instant(
        "CLASSIFICATION",
        status="OK" if engine else "SKIPPED",
        items_processed=1 if engine else 0,
        error_details="" if engine else "No matching supported engine",
    )

    paper_details: list[dict[str, Any]] = []
    author_rows: list[dict[str, Any]] = []
    paper_statuses: list[str] = []
    discovered = 0
    eligible = 0
    selected = 0
    downloaded = 0
    direct_access = str(classification.get("direct_probe_status") or "UNKNOWN")
    fallback_used = "NONE"
    failure_reason = ""

    def _finalize(validation_status: str, elapsed: float) -> dict[str, Any]:
        stages.instant("SITE_COMPLETE", status=validation_status, items_processed=len(paper_details), error_details=failure_reason)
        return {
            "site_summary": {
                "site_id": site_id,
                "site_name": site_name,
                "site_url": url,
                "pattern": pattern,
                "engine": engine,
                "keyword": keyword,
                "discovered_articles": discovered,
                "eligible_pdf_count": eligible,
                "pdfs_selected": selected,
                "pdfs_downloaded": downloaded,
                "pdfs_processed": len(paper_details),
                "full_extraction": sum(1 for st in paper_statuses if st == "FULL_EXTRACTION"),
                "metadata_only": sum(1 for st in paper_statuses if st == "METADATA_ONLY"),
                "failed_extractions": sum(1 for st in paper_statuses if st == "FAILED"),
                "authors_extracted": total_authors,
                "matched_author_emails": total_matched_emails,
                "unassigned_emails": total_unassigned,
                "direct_access_status": direct_access,
                "fallback_used": fallback_used,
                "validation_status": validation_status,
                "failure_reason": failure_reason,
                "execution_time_seconds": round(elapsed, 2),
            },
            "paper_details": paper_details,
            "author_rows": author_rows,
            "stage_events": stages.events,
        }

    total_authors = 0
    total_matched_emails = 0
    total_unassigned = 0

    if not engine:
        return _finalize("UNSUPPORTED_PLATFORM", time.monotonic() - t0)

    # Avoid repeatedly hammering OJS sites already confirmed gated during live probe.
    # (Publisher & JavaScript engines are NOT short-circuited because they have official public API fallbacks.)
    blocked_probe = (
        direct_access.startswith("CLOUDFLARE")
        or direct_access.startswith("ANTI_BOT")
        or direct_access in ("HTTP_403_RESTRICTED", "HTTP_401_RESTRICTED", "WAF_JS_CHALLENGE_202")
    )
    if engine == "ojs" and blocked_probe:
        failure_reason = f"Confirmed during live probe: {direct_access}"
        stages.instant("INITIAL_REQUEST", status="BLOCKED", error_details=failure_reason)
        return _finalize("BLOCKED_OR_RESTRICTED", time.monotonic() - t0)

    salvaged_records: list[dict[str, Any]] = []

    def _on_saved(saved_list: list[dict[str, Any]]) -> None:
        if on_partial_milestone:
            recs = _saved_records_to_generic(saved_list)
            on_partial_milestone({
                "site_id": site_id,
                "updated_at": _utcnow(),
                "saved_count": len(recs),
                "records": recs,
            })

    eng_start_iso = _utcnow()
    eng_t0 = time.monotonic()
    exec_res: dict[str, Any] | None = None

    try:
        with _isolated_runtime(
            pdf_root,
            http_request_timeout_seconds=http_request_timeout_seconds,
            on_record_saved=_on_saved,
        ) as null_store:
            try:
                exec_res = await asyncio.wait_for(
                    _execute_engine(
                        engine=engine,
                        url=url,
                        keyword=keyword,
                        site_id=site_id,
                        max_pdfs_per_site=max_pdfs_per_site,
                        max_pages_per_site=max_pages_per_site,
                        pdf_root=pdf_root,
                        null_store=null_store,
                        connect_timeout_seconds=connect_timeout_seconds,
                        http_request_timeout_seconds=http_request_timeout_seconds,
                        pdf_download_timeout_seconds=pdf_download_timeout_seconds,
                        pdf_processing_timeout_seconds=pdf_processing_timeout_seconds,
                    ),
                    timeout=site_timeout_seconds,
                )
            except asyncio.TimeoutError:
                salvaged_records = _saved_records_to_generic(null_store.saved_records)
                failure_reason = (
                    f"SITE_TIMEOUT_PARTIAL_SAVED ({len(salvaged_records)} papers)"
                    if salvaged_records
                    else "SITE_TIMEOUT"
                )
            except Exception as exc:
                salvaged_records = _saved_records_to_generic(null_store.saved_records)
                failure_reason = f"{type(exc).__name__}: {str(exc)[:180]}"

    except Exception as exc:
        failure_reason = f"{type(exc).__name__}: {str(exc)[:180]}"

    eng_dur = time.monotonic() - eng_t0
    eng_end_iso = _utcnow()

    if exec_res is not None:
        discovered = exec_res["discovered_articles"]
        eligible = exec_res["eligible_pdf_count"]
        downloaded = exec_res["pdfs_downloaded"]
        direct_access = exec_res["direct_access_status"]
        fallback_used = exec_res["fallback_used"]
        if not failure_reason:
            failure_reason = exec_res["failure_reason"]
        raw_records = exec_res["records"]
        checked_no_match = int(exec_res.get("pdfs_checked_no_keyword_match") or 0)
        invalid_pdfs = int(exec_res.get("invalid_or_failed_pdfs") or 0)
        if downloaded > 0 and not raw_records and not failure_reason:
            if checked_no_match > 0:
                failure_reason = f"CHECKED_{downloaded}_PDFS_NO_KEYWORD_MATCH ({checked_no_match} skipped/unmatched)"
            elif invalid_pdfs >= downloaded:
                failure_reason = "PDF_DOWNLOADED_PROCESSING_FAILED"
            else:
                failure_reason = f"CHECKED_{downloaded}_PDFS_NO_KEYWORD_MATCH"
        stage_status = "BLOCKED" if direct_access == "BLOCKED_OR_RESTRICTED" and not raw_records else ("OK" if raw_records else "EMPTY")
    else:
        raw_records = salvaged_records
        discovered = len(salvaged_records)
        eligible = len(salvaged_records)
        downloaded = sum(1 for r in salvaged_records if r.get("pdf_downloaded"))
        stage_status = "TIMED_OUT" if "TIMEOUT" in failure_reason else "FAILED"

    stages.record("INITIAL_REQUEST", started_at=eng_start_iso, ended_at=eng_end_iso, duration_seconds=eng_dur, status=stage_status, items_processed=1, error_details=failure_reason if stage_status in ("FAILED", "TIMED_OUT", "BLOCKED") else "")
    stages.record("ARCHIVE_DISCOVERY", started_at=eng_start_iso, ended_at=eng_end_iso, duration_seconds=eng_dur, status=stage_status, items_processed=discovered)
    stages.record("ARTICLE_DISCOVERY", started_at=eng_start_iso, ended_at=eng_end_iso, duration_seconds=eng_dur, status=stage_status, items_processed=discovered)
    stages.instant("PAGINATION", status=stage_status, items_processed=max_pages_per_site if discovered else 0)

    sel_t0 = time.monotonic()
    sel_start = _utcnow()
    capped_records = deduplicate_and_cap_records(raw_records, max_pdfs=max_pdfs_per_site)
    selected = len(capped_records)
    stages.record("PDF_SELECTION", started_at=sel_start, ended_at=_utcnow(), duration_seconds=time.monotonic() - sel_t0, status="OK" if selected else "EMPTY", items_processed=selected)
    stages.instant("PDF_DOWNLOAD", status="OK" if downloaded else ("EMPTY" if not selected else "NOT_DOWNLOADED"), items_processed=downloaded)

    proc_t0 = time.monotonic()
    proc_start = _utcnow()
    for rec in capped_records:
        detail, a_rows, n_auth, n_match, n_unass, p_status = _normalize_generic_record(
            rec,
            site_id=site_id,
            engine=engine,
            keyword=keyword,
            fallback_used=fallback_used,
        )
        paper_details.append(detail)
        author_rows.extend(a_rows)
        paper_statuses.append(p_status)
        total_authors += n_auth
        total_matched_emails += n_match
        total_unassigned += n_unass

    proc_dur = time.monotonic() - proc_t0
    proc_end = _utcnow()
    stages.record("PDF_PROCESSING", started_at=proc_start, ended_at=proc_end, duration_seconds=proc_dur, status="OK" if paper_details else "EMPTY", items_processed=len(paper_details))
    stages.record("METADATA_EXTRACTION", started_at=proc_start, ended_at=proc_end, duration_seconds=proc_dur, status="OK" if total_authors else "EMPTY", items_processed=total_authors)
    stages.record("EMAIL_EXTRACTION", started_at=proc_start, ended_at=proc_end, duration_seconds=proc_dur, status="OK" if total_matched_emails else "EMPTY", items_processed=total_matched_emails)

    elapsed = time.monotonic() - t0
    site_status = classify_site_status(
        engine=engine,
        paper_statuses=paper_statuses,
        discovered_articles=discovered,
        direct_access_status=direct_access,
        fallback_used=fallback_used,
        failure_reason=failure_reason if ("SITE_TIMEOUT_PARTIAL_SAVED" in failure_reason or not paper_details) else "",
        pdfs_downloaded=downloaded,
    )
    return _finalize(site_status, elapsed)
