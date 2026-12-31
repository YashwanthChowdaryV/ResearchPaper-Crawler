"""Independent 5th Pattern: API-First Medical Literature Index Crawler.

Accepts only ``(website_url, keyword)`` (+ optional safe limits) and:
  1. Discovers matching papers through verified unauthenticated public search APIs.
  2. Normalizes metadata & deduplicates across APIs.
  3. Enriches missing titles, authors, and author emails via JATS/XML, HTML, PDF, and selective OCR.
  4. Exports the EXACT 11-column ResearchReach CSV (``export_clean_csv.CSV_COLUMNS``).

Standalone — does NOT modify or couple into the existing 4 crawler engines.
Usage (Windows PowerShell):
  .venv\\Scripts\\python.exe -m app.api_index_crawler --url https://europepmc.org/ --keyword "brain tumor" --max-results 5 --csv exports\\api_index_sample.csv
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import sys
from pathlib import Path
from typing import Any

import httpx

from app.api_fulltext_resolver import ApiFullTextResolver
from app.api_index_adapters import DEFAULT_API_HEADERS
from app.api_index_discovery import discover_via_api
from app.api_metadata_normalizer import deduplicate_api_records, write_11col_csv
from app.config import settings
from app.firebase_store import store


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


class ApiIndexCrawler:
    """Generic API-first crawler supporting all 19 verified unauthenticated targets."""

    def __init__(
        self,
        timeout_seconds: float = 25.0,
        pdf_dir: Path | str | None = None,
    ):
        self.timeout = float(timeout_seconds)
        self.pdf_dir = Path(pdf_dir) if pdf_dir else Path(settings.local_data_dir) / "api_index_pdfs"
        self.resolver = ApiFullTextResolver(self.pdf_dir, timeout_seconds=self.timeout)
        self.client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(
            headers=DEFAULT_API_HEADERS,
            timeout=self.timeout,
            follow_redirects=True,
        )
        return self

    async def __aexit__(self, *args):
        if self.client:
            await self.client.aclose()

    async def crawl(
        self,
        website_url: str,
        keyword: str,
        max_results: int = 5,
        download_pdfs: bool = True,
        enable_ocr: bool = True,
        enrich_fulltext: bool = True,
        persist_to_firestore: bool = False,
    ) -> dict[str, Any]:
        """Run API-first discovery + full-text/OCR enrichment + deduplication."""
        assert self.client is not None, "Use ApiIndexCrawler as an async context manager."
        disc = await discover_via_api(self.client, website_url, keyword, max_results=max_results)
        raw_records = list(disc.get("records") or [])

        if enrich_fulltext and raw_records:
            for rec in raw_records:
                await self.resolver.enrich(
                    self.client,
                    rec,
                    download_pdfs=download_pdfs,
                    enable_ocr=enable_ocr,
                )

        deduped, dedup_stats = deduplicate_api_records(raw_records)
        written_paths = {
            str(r.get("local_pdf_path") or (r.get("pdf_info") or {}).get("local_path"))
            for r in raw_records
            if (r.get("local_pdf_path") or (r.get("pdf_info") or {}).get("local_path"))
            and Path(str(r.get("local_pdf_path") or (r.get("pdf_info") or {}).get("local_path"))).is_file()
        }
        diagnostics: dict[str, Any] = {
            "valid_titles": sum(1 for r in deduped if r.get("title")),
            "valid_authors": sum(len(r.get("authors") or []) for r in deduped),
            "articles_with_authors": sum(1 for r in deduped if r.get("authors")),
            "pdf_downloaded": len(written_paths),
            "pdf_files_written": len(written_paths),
            "pdf_timeouts": sum(1 for r in raw_records if r.get("pdf_processing_timed_out") or r.get("ocr_timed_out")),
            "emails_found": sum(len(r.get("emails") or []) for r in deduped),
            "emails_matched": sum(
                1 for r in deduped for a in (r.get("authors") or []) if isinstance(a, dict) and a.get("email")
            ),
            "ocr_records": sum(1 for r in deduped if r.get("ocr_pages")),
            "firebase_saved": 0,
            "errors": [],
        }

        if persist_to_firestore:
            seen_article_ids: set[str] = set()
            for rec in deduped:
                self._persist_record(rec, keyword, diagnostics, seen_article_ids)

        return {
            "platform": "api_literature_index",
            "website_url": website_url,
            "keyword": keyword,
            "source_id": disc.get("source_id"),
            "display_name": disc.get("display_name"),
            "support_class": disc.get("support_class"),
            "adapter_used": disc.get("adapter_used"),
            "status": disc.get("status"),
            "error": disc.get("error"),
            "total_available": disc.get("total_available", 0),
            "record_count": len(deduped),
            "dedup_stats": dedup_stats,
            "records": deduped,
            "diagnostics": diagnostics,
        }

    def _persist_record(
        self,
        rec: dict[str, Any],
        keyword: str,
        diagnostics: dict[str, Any],
        seen_article_ids: set[str],
    ) -> None:
        """Persist one normalized API-index record via existing ``app.firebase_store.store``.

        Uses idempotent SHA-256 IDs and skips duplicates within the same run.
        Storage errors are recorded in ``diagnostics['errors']`` without corrupting results.
        """
        try:
            key = rec.get("doi") or rec.get("article_url") or rec.get("title") or ""
            article_id = _stable_id(key)
            if not key or article_id in seen_article_ids:
                return
            seen_article_ids.add(article_id)
            journal_id = _stable_id(rec.get("source_name") or "api_literature_index")
            pdf_info = rec.get("pdf_info") or {}
            local_pdf = rec.get("local_pdf_path") or pdf_info.get("local_path")
            pdf_path_obj = Path(local_pdf) if local_pdf else None
            sha256_val = pdf_info.get("sha256")
            size_bytes = pdf_info.get("size_bytes")
            if pdf_path_obj is not None and pdf_path_obj.is_file():
                if size_bytes is None:
                    size_bytes = pdf_path_obj.stat().st_size
                if not sha256_val:
                    sha256_val = hashlib.sha256(pdf_path_obj.read_bytes()).hexdigest()
            pdf_id = sha256_val or _stable_id(rec.get("pdf_url") or article_id)
            store.save_pdf_and_records(
                pdf_path_obj,
                {
                    "pdf_id": pdf_id,
                    "article_id": article_id,
                    "source_pdf_url": rec.get("pdf_url"),
                    "sha256": sha256_val,
                    "size_bytes": size_bytes,
                    "platform": "api_literature_index",
                    "downloaded_at": _utcnow(),
                },
                {
                    "article_id": article_id,
                    "journal_id": journal_id,
                    "article_url": rec.get("article_url"),
                    "pdf_id": pdf_id,
                    "platform": "api_literature_index",
                    "source_name": rec.get("source_name"),
                    "sources_seen": rec.get("sources_seen") or [rec.get("source_name")],
                    "title": rec.get("title"),
                    "title_source": rec.get("title_source"),
                    "doi": rec.get("doi"),
                    "keyword": keyword,
                    "emails": rec.get("emails") or [],
                    "editorial_emails": rec.get("editorial_emails") or [],
                    "unassigned_emails": rec.get("unassigned_emails") or [],
                    "extraction_status": rec.get("extraction_status"),
                    "created_at": _utcnow(),
                },
                rec.get("authors") or [],
                [{"field": "source_name", "value": rec.get("source_name") or ""}],
            )
            diagnostics["firebase_saved"] += 1
        except Exception as exc:
            diagnostics["errors"].append({
                "phase": "firebase_save",
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            })


async def _cli_main(args: argparse.Namespace) -> None:
    async with ApiIndexCrawler(timeout_seconds=args.timeout) as crawler:
        res = await crawler.crawl(
            website_url=args.url,
            keyword=args.keyword,
            max_results=args.max_results,
            download_pdfs=not args.no_download_pdfs,
            enable_ocr=not args.no_ocr,
            persist_to_firestore=False,
        )
    d = res["diagnostics"]
    print(
        f"[API-INDEX] source={res['source_id']} adapter={res['adapter_used']} status={res['status']} "
        f"total={res['total_available']} n={res['record_count']} "
        f"titles={d['valid_titles']} authors={d['valid_authors']} "
        f"emails_matched={d['emails_matched']}/{d['emails_found']} ocr={d['ocr_records']} fb={d['firebase_saved']}"
    )
    if res.get("error"):
        print(f"[API-INDEX] note: {res['error']}")
    if args.csv and res["records"]:
        out = write_11col_csv(res["records"], args.csv)
        print(f"[API-INDEX] Saved 11-column CSV -> {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description="ResearchReach API-First Medical Literature Index Crawler")
    parser.add_argument("--url", required=True, help="Target website URL (e.g. https://europepmc.org/)")
    parser.add_argument("--keyword", required=True, help='Search keyword (e.g. "brain tumor")')
    parser.add_argument("--max-results", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=25.0)
    parser.add_argument("--no-download-pdfs", action="store_true", default=False)
    parser.add_argument("--no-ocr", action="store_true", default=False)
    parser.add_argument("--csv", default="", help="Optional output path for exact 11-column CSV")
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(_cli_main(args))


if __name__ == "__main__":
    main()
