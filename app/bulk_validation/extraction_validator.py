"""Transparent paper-level and site-level validation quality scoring."""
from __future__ import annotations

from typing import Any


def detect_extraction_method(
    engine: str,
    title_source: str = "",
    author_source: str = "",
    fallback_used: str = "",
    raw_method: str = "",
    pdf_downloaded: bool = False,
) -> str:
    """Distinguish direct PDF extraction from HTML, embedded JS, and official API fallbacks."""
    joined = " ".join([title_source, author_source, fallback_used, raw_method]).upper()
    if "NCBI_EFETCH" in joined or "NCBI_PMC_JATS" in joined or "EFETCH" in joined:
        return "NCBI_EFETCH_FALLBACK"
    if "EUROPE_PMC_JATS" in joined or "EPMC_JATS" in joined:
        return "EUROPE_PMC_JATS_XML"
    if "EUROPE_PMC" in joined or "EPMC" in joined:
        return "EUROPE_PMC_FALLBACK"
    if "CROSSREF" in joined:
        return "CROSSREF_FALLBACK"
    if "OAI_PMH" in joined or "OAI-PMH" in joined:
        return "OAI_PMH_DC"
    if "SCHOLASTICA_PUBLIC_API" in joined:
        return "SCHOLASTICA_PUBLIC_API"
    if "PUBLIC_JSON_API" in joined or "JS_JSON_API" in joined:
        return "EMBEDDED_JS_JSON"
    if "JATS" in joined:
        return "JATS_XML"
    if engine in ("api_index", "medical_repository"):
        return "DIRECT_PDF" if pdf_downloaded else "OFFICIAL_PUBLISHER_API"
    if pdf_downloaded or "DIRECT_PDF" in joined:
        return "DIRECT_PDF"
    if "HTML" in joined or "PLAYWRIGHT_DOM" in joined:
        return "DIRECT_HTML"
    if fallback_used and fallback_used not in ("NONE", ""):
        return fallback_used
    return "METADATA_ONLY_FALLBACK" if title_source else "NONE"


def classify_paper_status(
    title: str,
    authors: list[dict[str, Any]],
    matched_emails: int,
    download_status: str,
    failure_reason: str = "",
) -> str:
    has_title = bool((title or "").strip())
    has_authors = any(bool((a.get("name") or "").strip()) for a in (authors or []))
    if failure_reason and not has_title:
        return "FAILED"
    if has_title and has_authors and matched_emails > 0:
        return "FULL_EXTRACTION"
    if has_title and has_authors:
        return "METADATA_ONLY"
    if has_title or has_authors or matched_emails > 0:
        return "PARTIAL_EXTRACTION"
    if download_status == "FAILED":
        return "FAILED"
    return "PARTIAL_EXTRACTION"


def classify_site_status(
    *,
    engine: str,
    paper_statuses: list[str],
    discovered_articles: int,
    direct_access_status: str,
    fallback_used: str,
    failure_reason: str,
    pdfs_downloaded: int = 0,
) -> str:
    if not engine:
        return "UNSUPPORTED_PLATFORM"
    reason_up = (failure_reason or "").upper()
    if "SITE_TIMEOUT_PARTIAL_SAVED" in reason_up and paper_statuses:
        return "PARTIAL_EXTRACTION"
    if reason_up in ("SITE_TIMEOUT", "UNHANDLED_EXCEPTION", "WORKER_ERROR"):
        return "FAILED"
    if "FULL_EXTRACTION" in paper_statuses:
        return "FULL_EXTRACTION"
    if "METADATA_ONLY" in paper_statuses:
        return "METADATA_ONLY"
    if "PARTIAL_EXTRACTION" in paper_statuses:
        return "PARTIAL_EXTRACTION"
    if direct_access_status in (
        "BLOCKED_OR_RESTRICTED", "HTTP_403_BLOCKED", "ANTI_BOT_CHALLENGE",
        "BROWSER_VERIFICATION_GATE", "HTTP_307_REDIRECT_GATE", "HTTP_REDIRECT_GATE",
    ):
        return "BLOCKED_OR_RESTRICTED"
    if any(
        tok in reason_up
        for tok in (
            "ANTI_BOT_CHALLENGE", "HTTP_403_BLOCKED", "BROWSER_VERIFICATION_GATE",
            "CLOUDFLARE_OR_ANTI_BOT_403", "HTTP_307_REDIRECT_GATE", "HTTP_REDIRECT_GATE",
            "REDIRECT_GATE", "SUCURI", "ACCESS_GATE",
        )
    ):
        return "BLOCKED_OR_RESTRICTED"
    if "PDF_DOWNLOADED_PROCESSING_FAILED" in reason_up:
        return "FAILED"
    if pdfs_downloaded > 0 and not paper_statuses:
        return "NO_MATCHING_PAPERS"
    if failure_reason and discovered_articles == 0:
        if any(k in reason_up for k in ("NO_ISSUE", "NO_ARTICLE", "NO_MATCH", "NO_PDF")):
            return "NO_MATCHING_PAPERS"
        if any(k in reason_up for k in ("TIMEOUT", "DNS", "SSL", "CONNECT", "ERROR", "EXCEPTION")):
            return "FAILED"
    if discovered_articles == 0:
        return "NO_MATCHING_PAPERS"
    if not paper_statuses:
        return "NO_MATCHING_PAPERS"
    return "FAILED"
