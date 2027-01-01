"""Independent async Medical Repository & Preprint Server Crawler.

Isolated from existing OJS, Multi-Publisher, and Custom Archive engines.
Supports:
  - Official API / JATS XML discovery across all 15 target platforms
  - Optional open-access PDF download, signature validation, and metadata extraction
  - Cross-repository deduplication preserving multi-repository provenance
  - Dry-run mode (``persist_to_firestore=False`` by default)
  - Optional standalone FastAPI router factory (``create_repository_router()``)
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.firebase_store import store
from app.ojs import classify_failure
from app.repository_adapters import get_repository_adapter
from app.repository_deduplication import deduplicate_repository_records
from app.repository_discovery import RepositoryQuery
from app.repository_metadata import classify_record_completeness
from app.repository_parser import enrich_record_with_pdf_metadata
from app.repository_pdf_handler import RepositoryPdfHandler
from app.repository_profiles import (
    REPOSITORY_SPECS,
    default_repository_profile_store,
    resolve_repository_spec,
)
from app.repository_public_sources import DEFAULT_REPO_HEADERS


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _classify_site_support(records: list[dict[str, Any]], failure_category: str | None) -> str:
    if not records:
        return "BLOCKED" if failure_category else "METADATA_ONLY"
    statuses = {classify_record_completeness(r) for r in records}
    if "FULL_EXTRACTION" in statuses:
        return "FULL_EXTRACTION"
    if "PARTIAL_EXTRACTION" in statuses:
        return "PARTIAL_EXTRACTION"
    return "METADATA_ONLY"


class MedicalRepositoryCrawler:
    """Reusable crawler for medical repositories and preprint servers."""

    def __init__(
        self,
        timeout_seconds: float | None = None,
        pdf_dir: Path | str | None = None,
    ):
        self.timeout = timeout_seconds if timeout_seconds is not None else settings.request_timeout_seconds
        self.pdf_dir = Path(pdf_dir) if pdf_dir else Path(settings.local_data_dir) / "repository_pdfs"
        self.pdf_handler = RepositoryPdfHandler(self.pdf_dir)
        self.client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(
            headers=DEFAULT_REPO_HEADERS,
            timeout=self.timeout,
            follow_redirects=True,
        )
        return self

    async def __aexit__(self, *args):
        if self.client:
            await self.client.aclose()

    async def crawl(
        self,
        repository_url: str,
        keyword: str,
        date_from: str | None = None,
        date_to: str | None = None,
        subject: str | None = None,
        max_articles: int = 5,
        download_pdfs: bool = False,
        extract_metadata: bool = True,
        persist_to_firestore: bool = False,
    ) -> dict[str, Any]:
        """Run a controlled crawl against one target repository or preprint server."""
        assert self.client is not None, "Use MedicalRepositoryCrawler as an async context manager."
        spec = resolve_repository_spec(repository_url)
        if spec is None:
            return {
                "platform": "medical_repository",
                "repository_id": "unknown",
                "repository_url": repository_url,
                "support_status": "NOT_IMPLEMENTED",
                "strategy_used": None,
                "total_available": 0,
                "article_count": 0,
                "records": [],
                "diagnostics": {"failure_category": "UNSUPPORTED_REPOSITORY", "errors": [], "firebase_saved": 0},
            }

        query = RepositoryQuery(
            keyword=keyword,
            date_from=date_from,
            date_to=date_to,
            subject=subject,
            max_articles=max(1, int(max_articles)),
            download_pdfs=download_pdfs,
            extract_metadata=extract_metadata,
            repository=spec.repository_id,
            persist_to_firestore=persist_to_firestore,
        )
        adapter = get_repository_adapter(spec)
        diagnostics: dict[str, Any] = {
            "pdf_candidates": 0,
            "pdf_downloaded": 0,
            "pdf_validated": 0,
            "pdf_failed": 0,
            "duplicates_merged": 0,
            "firebase_saved": 0,
            "failure_category": None,
            "errors": [],
        }

        try:
            search_res = await adapter.search(self.client, spec, query)
        except Exception as exc:
            fcat = classify_failure(error=exc)
            diagnostics["failure_category"] = fcat
            diagnostics["errors"].append({"phase": "search", "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
            return {
                "platform": "medical_repository",
                "repository_id": spec.repository_id,
                "repository_name": spec.display_name,
                "repository_url": repository_url,
                "adapter_used": adapter.name,
                "support_status": "BLOCKED",
                "strategy_used": None,
                "total_available": 0,
                "article_count": 0,
                "records": [],
                "diagnostics": diagnostics,
            }

        raw_records = list(search_res.get("records") or [])
        strategy_used = search_res.get("strategy_used") or spec.primary_strategy
        if not raw_records and search_res.get("status_code") in (401, 403, 429, 500, 503):
            diagnostics["failure_category"] = classify_failure(status_code=search_res["status_code"])

        # Optional open-access PDF download, signature validation & metadata enrichment.
        for rec in raw_records:
            pdf_url = rec.get("pdf_url")
            if pdf_url:
                diagnostics["pdf_candidates"] += 1
            if download_pdfs and pdf_url:
                pdf_info = await self.pdf_handler.download_and_validate(
                    self.client,
                    pdf_url,
                    extract_text_meta=extract_metadata,
                )
                rec.setdefault("pdf_download_attempts", []).append({
                    k: pdf_info.get(k)
                    for k in ("original_url", "resolved_url", "http_status", "content_type", "file_size", "sha256", "pdf_signature_valid", "download_result", "failure_reason")
                })
                if pdf_info.get("pdf_signature_valid"):
                    diagnostics["pdf_downloaded"] += 0 if pdf_info.get("duplicate_skipped") else 1
                    diagnostics["pdf_validated"] += 1
                    enrich_record_with_pdf_metadata(rec, pdf_info)
                    if "preprint_pdf_download_status" in rec:
                        rec["preprint_pdf_download_status"] = "DUPLICATE_SKIPPED" if pdf_info.get("duplicate_skipped") else "VALID_PDF"
                else:
                    diagnostics["pdf_failed"] += 1
                    if "preprint_pdf_download_status" in rec:
                        rec["preprint_pdf_download_status"] = f"FAILED:{pdf_info.get('failure_reason') or 'FAILED'}"
                    diagnostics["errors"].append({
                        "phase": "pdf_download",
                        "url": pdf_url,
                        "error": pdf_info.get("failure_reason") or pdf_info.get("error"),
                    })

        deduped, dedup_stats = deduplicate_repository_records(raw_records)
        diagnostics["duplicates_merged"] = dedup_stats["duplicates_merged"]

        if persist_to_firestore:
            for rec in deduped:
                self._persist_record(rec, keyword, diagnostics)

        support_status = _classify_site_support(deduped, diagnostics["failure_category"])
        email_source_obs = None
        for r in deduped:
            if not r.get("emails"):
                continue
            fs = r.get("field_sources") or {}
            email_source_obs = (
                fs.get("emails")
                or ("JATS_XML" if r.get("extraction_status") == "FULL_JATS_XML" else None)
                or ("PDF_CONTEXT" if (r.get("pdf_info") or {}).get("pdf_signature_valid") else "METADATA")
            )
            break
        try:
            default_repository_profile_store.record_observation(
                url=spec.canonical_url,
                platform=spec.category,
                title_source=(deduped[0].get("field_sources") or {}).get("title") if deduped else None,
                author_source=(deduped[0].get("field_sources") or {}).get("authors") if deduped else None,
                email_source=email_source_obs,
                archive_pattern=strategy_used,
                succeeded=bool(deduped),
                failure_category=diagnostics["failure_category"],
            )
        except Exception:
            pass

        return {
            "platform": "medical_repository",
            "repository_id": spec.repository_id,
            "repository_name": spec.display_name,
            "repository_url": repository_url,
            "adapter_used": adapter.name,
            "support_status": support_status,
            "strategy_used": strategy_used,
            "total_available": int(search_res.get("total_available") or 0),
            "article_count": len(deduped),
            "dedup_stats": dedup_stats,
            "records": deduped,
            "diagnostics": diagnostics,
            "checked_at": _utcnow(),
        }

    async def crawl_multiple(
        self,
        repository_urls: list[str],
        keyword: str,
        max_articles_per_repo: int = 3,
        download_pdfs: bool = False,
        persist_to_firestore: bool = False,
    ) -> dict[str, Any]:
        """Crawl multiple repositories and deduplicate records across them."""
        per_repo: list[dict[str, Any]] = []
        all_records: list[dict[str, Any]] = []
        for url in repository_urls:
            res = await self.crawl(
                repository_url=url,
                keyword=keyword,
                max_articles=max_articles_per_repo,
                download_pdfs=download_pdfs,
                persist_to_firestore=persist_to_firestore,
            )
            per_repo.append(res)
            all_records.extend(res.get("records") or [])
        unique_records, cross_dedup = deduplicate_repository_records(all_records)
        return {
            "keyword": keyword,
            "repositories_checked": len(per_repo),
            "per_repository": per_repo,
            "cross_repository_dedup": cross_dedup,
            "unique_records": unique_records,
        }

    def _persist_record(self, rec: dict[str, Any], keyword: str, diagnostics: dict[str, Any]) -> None:
        """Optional Firebase Firestore write using existing ``app.firebase_store.store``."""
        try:
            key = rec.get("doi") or rec.get("article_url") or rec.get("title") or ""
            article_id = _stable_id(key)
            journal_id = _stable_id(rec.get("repository_id") or "medical_repository")
            pdf_info = rec.get("pdf_info") or {}
            local_pdf = pdf_info.get("local_path")
            pdf_id = pdf_info.get("sha256") or _stable_id(rec.get("pdf_url") or article_id)
            store.save_pdf_and_records(
                Path(local_pdf) if local_pdf else None,
                {
                    "pdf_id": pdf_id,
                    "article_id": article_id,
                    "source_pdf_url": rec.get("pdf_url"),
                    "sha256": pdf_info.get("sha256"),
                    "size_bytes": pdf_info.get("size_bytes"),
                    "platform": "medical_repository",
                    "downloaded_at": _utcnow(),
                },
                {
                    "article_id": article_id,
                    "journal_id": journal_id,
                    "article_url": rec.get("article_url"),
                    "pdf_id": pdf_id,
                    "platform": "medical_repository",
                    "repository_id": rec.get("repository_id"),
                    "repositories": rec.get("repositories") or [rec.get("repository_id")],
                    "source_strategy": rec.get("source_strategy"),
                    "title": rec.get("title"),
                    "title_source": rec.get("title_source") or (rec.get("field_sources") or {}).get("title"),
                    "author_source": rec.get("author_source") or (rec.get("field_sources") or {}).get("authors"),
                    "doi": rec.get("doi"),
                    "keyword": keyword,
                    "abstract": rec.get("abstract"),
                    "publication_date": rec.get("publication_date"),
                    "is_open_access": rec.get("is_open_access"),
                    "external_ids": rec.get("external_ids") or {},
                    "emails": rec.get("emails") or [],
                    "editorial_emails": rec.get("editorial_emails") or [],
                    "unassigned_emails": rec.get("unassigned_emails") or [],
                    "created_at": _utcnow(),
                },
                rec.get("authors") or [],
                [{"field": "source_strategy", "value": rec.get("source_strategy") or ""}],
            )
            diagnostics["firebase_saved"] += 1
        except Exception as exc:
            diagnostics["errors"].append({"phase": "firebase_save", "error": f"{type(exc).__name__}: {str(exc)[:200]}"})


class RepositoryCrawlRequest(BaseModel):
    repository_url: str
    keyword: str = Field(..., min_length=1)
    date_from: str | None = None
    date_to: str | None = None
    subject: str | None = None
    max_articles: int = Field(default=5, ge=1, le=50)
    download_pdfs: bool = False
    persist_to_firestore: bool = False


def create_repository_router() -> APIRouter:
    """Standalone FastAPI router (not mounted in ``app/main.py`` until unified integration)."""
    router = APIRouter(prefix="/api/v1/crawl", tags=["medical-repository"])

    @router.post("/repository")
    async def crawl_repository(req: RepositoryCrawlRequest) -> dict[str, Any]:
        if resolve_repository_spec(req.repository_url) is None:
            raise HTTPException(status_code=400, detail=f"Unsupported repository URL: {req.repository_url}")
        async with MedicalRepositoryCrawler() as crawler:
            return await crawler.crawl(
                repository_url=req.repository_url,
                keyword=req.keyword,
                date_from=req.date_from,
                date_to=req.date_to,
                subject=req.subject,
                max_articles=req.max_articles,
                download_pdfs=req.download_pdfs,
                persist_to_firestore=req.persist_to_firestore,
            )

    @router.get("/repositories")
    def list_supported_repositories() -> list[dict[str, Any]]:
        return [
            {
                "repository_id": s.repository_id,
                "display_name": s.display_name,
                "category": s.category,
                "canonical_url": s.canonical_url,
                "adapter_key": s.adapter_key,
                "primary_strategy": s.primary_strategy,
            }
            for s in REPOSITORY_SPECS.values()
        ]

    return router
