import argparse
import asyncio
import sys
from datetime import datetime, timezone

from app.firebase_store import store
from app.ojs import OJSCrawler


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def persist_job_update(job_id: str, updates: dict):
    current_job = store.get_job(job_id)

    if current_job is None:
        raise RuntimeError(f"Job {job_id} not found in Firestore")

    current_job.update(updates)
    store.save_job(current_job)


async def run_job(args):
    job_id = args.job_id

    try:
        engine = getattr(args, "engine", "ojs")
        persist_job_update(job_id, {
            "status": "RUNNING",
            "engine": engine,
            "started_at": utcnow(),
        })

        print(f"[WORKER] Starting job: {job_id} (engine={engine})", flush=True)
        print(f"[WORKER] Journal: {args.journal_url}", flush=True)
        print(f"[WORKER] Keyword: {args.keyword}", flush=True)

        if engine == "publisher":
            from app.publisher_crawler import PublisherCrawler

            persist_to_firestore = not bool(getattr(args, "dry_run", False))
            download_pdfs = not bool(getattr(args, "no_download_pdfs", False))
            enable_fallback = not bool(getattr(args, "no_public_api_fallback", False))

            async with PublisherCrawler() as pub_crawler:
                result = await pub_crawler.crawl(
                    start_url=args.journal_url,
                    keyword=args.keyword,
                    job_id=job_id,
                    max_pages=args.max_pages,
                    max_pdfs=args.max_pdfs,
                    persist_to_firestore=persist_to_firestore,
                    download_pdfs=download_pdfs,
                    enable_public_api_fallback=enable_fallback,
                )

            diag = result.get("diagnostics") or {}
            platform_info = (result.get("journal") or {}).get("platform_detection") or {}
            persist_job_update(job_id, {
                "status": "COMPLETED",
                "engine": "publisher",
                "platform": "publisher",
                "publisher_platform": platform_info.get("platform"),
                "adapter_used": result.get("adapter_used"),
                "support_status": result.get("support_status"),
                "source_strategy": result.get("source_strategy"),
                "completed_at": utcnow(),
                "discovered_article_count": result["discovered_article_count"],
                "matching_pdf_count": result["matching_pdf_count"],
                "pdf_downloaded_count": diag.get("pdf_downloaded", 0),
                "valid_titles_count": diag.get("valid_titles", 0),
                "valid_authors_count": diag.get("valid_authors", 0),
                "emails_found_count": diag.get("emails_found", 0),
                "emails_matched_count": diag.get("emails_matched", 0),
                "firebase_saved_count": diag.get("firebase_saved", 0),
                "failure_category": diag.get("failure_category"),
                "error_count": len(diag.get("errors") or []),
            })

            print(
                f"[WORKER] Completed publisher {job_id}: "
                f"{result['discovered_article_count']} articles, "
                f"{diag.get('valid_titles', 0)} valid titles, "
                f"{diag.get('valid_authors', 0)} authors, "
                f"adapter={result.get('adapter_used')}, "
                f"support_status={result.get('support_status')}, "
                f"source_strategy={result.get('source_strategy')}",
                flush=True,
            )
            return

        if engine == "custom_archive":
            from app.custom_archive_crawler import CustomArchiveCrawler

            persist_to_firestore = not bool(getattr(args, "dry_run", False))
            download_pdfs = not bool(getattr(args, "no_download_pdfs", False))

            async with CustomArchiveCrawler() as ca_crawler:
                result = await ca_crawler.crawl(
                    start_url=args.journal_url,
                    keyword=args.keyword,
                    job_id=job_id,
                    max_pages=args.max_pages,
                    max_pdfs=args.max_pdfs,
                    persist_to_firestore=persist_to_firestore,
                    download_pdfs=download_pdfs,
                )

            diag = result.get("diagnostics") or {}
            platform_info = (result.get("journal") or {}).get("platform_detection") or {}
            persist_job_update(job_id, {
                "status": "COMPLETED",
                "engine": "custom_archive",
                "platform": "custom_archive",
                "detected_technology": platform_info.get("technology"),
                "archive_pattern": platform_info.get("archive_pattern"),
                "adapter_used": result.get("adapter_used"),
                "support_status": result.get("support_status"),
                "completed_at": utcnow(),
                "discovered_article_count": result["discovered_article_count"],
                "matching_pdf_count": result["matching_pdf_count"],
                "pdf_downloaded_count": diag.get("pdf_downloaded", 0),
                "valid_titles_count": diag.get("valid_titles", 0),
                "valid_authors_count": diag.get("valid_authors", 0),
                "emails_found_count": diag.get("emails_found", 0),
                "emails_matched_count": diag.get("emails_matched", 0),
                "firebase_saved_count": diag.get("firebase_saved", 0),
                "failure_category": diag.get("failure_category"),
                "error_count": len(diag.get("errors") or []),
            })

            print(
                f"[WORKER] Completed custom_archive {job_id}: "
                f"{result['discovered_article_count']} articles, "
                f"{diag.get('valid_titles', 0)} valid titles, "
                f"{diag.get('valid_authors', 0)} authors, "
                f"adapter={result.get('adapter_used')}, "
                f"support_status={result.get('support_status')}",
                flush=True,
            )
            return

        if engine == "medical_repository":
            from app.repository_crawler import MedicalRepositoryCrawler

            persist_to_firestore = not bool(getattr(args, "dry_run", False))
            download_pdfs = not bool(getattr(args, "no_download_pdfs", False))

            async with MedicalRepositoryCrawler() as repo_crawler:
                result = await repo_crawler.crawl(
                    repository_url=args.journal_url,
                    keyword=args.keyword,
                    date_from=getattr(args, "date_from", None),
                    date_to=getattr(args, "date_to", None),
                    subject=getattr(args, "subject", None),
                    max_articles=args.max_pdfs,
                    download_pdfs=download_pdfs,
                    extract_metadata=True,
                    persist_to_firestore=persist_to_firestore,
                )

            diag = result.get("diagnostics") or {}
            records = result.get("records") or []
            persist_job_update(job_id, {
                "status": "COMPLETED",
                "engine": "medical_repository",
                "platform": "medical_repository",
                "repository_id": result.get("repository_id"),
                "repository_name": result.get("repository_name"),
                "adapter_used": result.get("adapter_used"),
                "support_status": result.get("support_status"),
                "source_strategy": result.get("strategy_used"),
                "completed_at": utcnow(),
                "discovered_article_count": result.get("total_available", 0),
                "matching_pdf_count": result.get("article_count", 0),
                "pdf_downloaded_count": diag.get("pdf_downloaded", 0),
                "pdf_validated_count": diag.get("pdf_validated", 0),
                "valid_titles_count": sum(1 for r in records if r.get("title")),
                "valid_authors_count": sum(1 for r in records if r.get("authors")),
                "emails_found_count": sum(len(r.get("emails") or []) for r in records),
                "emails_matched_count": sum(
                    1 for r in records for a in (r.get("authors") or []) if isinstance(a, dict) and a.get("email")
                ),
                "firebase_saved_count": diag.get("firebase_saved", 0),
                "failure_category": diag.get("failure_category"),
                "error_count": len(diag.get("errors") or []),
            })

            print(
                f"[WORKER] Completed medical_repository {job_id}: "
                f"{result.get('article_count', 0)} records, "
                f"adapter={result.get('adapter_used')}, "
                f"support_status={result.get('support_status')}, "
                f"strategy={result.get('strategy_used')}",
                flush=True,
            )
            return

        if engine == "api_index":
            from app.api_index_crawler import ApiIndexCrawler

            persist_to_firestore = not bool(getattr(args, "dry_run", False))
            download_pdfs = not bool(getattr(args, "no_download_pdfs", False))

            async with ApiIndexCrawler() as api_crawler:
                result = await api_crawler.crawl(
                    website_url=args.journal_url,
                    keyword=args.keyword,
                    max_results=args.max_pdfs,
                    download_pdfs=download_pdfs,
                    enable_ocr=True,
                    persist_to_firestore=persist_to_firestore,
                )

            diag = result.get("diagnostics") or {}
            ext_status = result.get("status")
            is_degraded = bool(ext_status and ext_status != "OK")
            persist_job_update(job_id, {
                "status": "COMPLETED",
                "degraded": is_degraded,
                "failure_category": ext_status if is_degraded else None,
                "engine": "api_index",
                "platform": "api_literature_index",
                "source_id": result.get("source_id"),
                "display_name": result.get("display_name"),
                "support_class": result.get("support_class"),
                "adapter_used": result.get("adapter_used"),
                "extraction_status": ext_status,
                "completed_at": utcnow(),
                "discovered_article_count": result.get("total_available", 0),
                "matching_pdf_count": result.get("record_count", 0),
                "unique_record_count": (result.get("dedup_stats") or {}).get("unique_count", result.get("record_count", 0)),
                "valid_titles_count": diag.get("valid_titles", 0),
                "valid_authors_count": diag.get("valid_authors", 0),
                "emails_found_count": diag.get("emails_found", 0),
                "emails_matched_count": diag.get("emails_matched", 0),
                "ocr_records_count": diag.get("ocr_records", 0),
                "firebase_saved_count": diag.get("firebase_saved", 0),
                "error_count": len(diag.get("errors") or []) + (1 if result.get("error") else 0),
                "error": result.get("error"),
            })

            print(
                f"[WORKER] Completed api_index {job_id}: "
                f"source={result.get('source_id')}, "
                f"{result.get('record_count', 0)} records, "
                f"status={result.get('status')}, "
                f"adapter={result.get('adapter_used')}",
                flush=True,
            )
            return

        if engine == "javascript":
            from app.js_crawler import JsRenderedCrawler

            persist_to_firestore = not bool(getattr(args, "dry_run", False))
            download_pdfs = not bool(getattr(args, "no_download_pdfs", False))

            async with JsRenderedCrawler() as js_crawler:
                result = await js_crawler.crawl(
                    start_url=args.journal_url,
                    keyword=args.keyword,
                    job_id=job_id,
                    max_pages=args.max_pages,
                    max_articles=args.max_pdfs,
                    download_pdfs=download_pdfs,
                    persist_to_firestore=persist_to_firestore,
                )

            diag = result.get("diagnostics") or {}
            persist_job_update(job_id, {
                "status": "COMPLETED",
                "degraded": result.get("support_status") in ("TIMEOUT", "BLOCKED_OR_RESTRICTED", "EXTRACTION_ERROR"),
                "engine": "javascript",
                "platform": "javascript",
                "profile_used": result.get("profile_used"),
                "site_classification": (result.get("site_detection") or {}).get("classification"),
                "query_mode": result.get("query_mode"),
                "support_status": result.get("support_status"),
                "completed_at": utcnow(),
                "discovered_article_count": result.get("discovered_article_count", 0),
                "matching_pdf_count": result.get("record_count", 0),
                "pdf_downloaded_count": diag.get("pdf_downloaded", 0),
                "valid_titles_count": diag.get("valid_titles", 0),
                "valid_authors_count": diag.get("valid_authors", 0),
                "emails_found_count": diag.get("emails_found", 0),
                "emails_matched_count": diag.get("emails_matched", 0),
                "firebase_saved_count": diag.get("firebase_saved", 0),
                "failure_category": diag.get("failure_category"),
                "error_count": len(diag.get("errors") or []),
            })

            print(
                f"[WORKER] Completed javascript {job_id}: "
                f"profile={result.get('profile_used')}, "
                f"{result.get('record_count', 0)} records, "
                f"status={result.get('support_status')}",
                flush=True,
            )
            return

        async with OJSCrawler() as crawler:
            result = await crawler.crawl(
                journal_url=args.journal_url,
                keyword=args.keyword,
                job_id=job_id,
                max_pages=args.max_pages,
                max_pdfs=args.max_pdfs,
                force_reprocess=bool(getattr(args, "force_reprocess", False)),
                skip_existing=bool(getattr(args, "skip_existing", False)),
            )

        diag = result.get("diagnostics") or {}
        platform_info = (result.get("journal") or {}).get("platform_detection") or {}
        persist_job_update(job_id, {
            "status": "COMPLETED",
            "completed_at": utcnow(),
            "discovered_article_count": result["discovered_article_count"],
            "matching_pdf_count": result["matching_pdf_count"],
            "pdf_downloaded_count": diag.get("pdf_downloaded", 0),
            "valid_titles_count": diag.get("valid_titles", 0),
            "valid_authors_count": diag.get("valid_authors", 0),
            "missing_author_names_count": diag.get("missing_author_names", 0),
            "emails_found_count": diag.get("emails_found", 0),
            "emails_matched_count": diag.get("emails_matched", 0),
            "unassigned_emails_count": diag.get("unassigned_emails", 0),
            "editorial_emails_count": diag.get("editorial_emails", 0),
            "failed_extractions_count": diag.get("failed_extractions", 0),
            "ocr_pages_processed": diag.get("ocr_pages_processed", 0),
            "pdfs_using_ocr": diag.get("pdfs_using_ocr", 0),
            "firebase_saved_count": diag.get("firebase_saved", 0),
            "skipped_existing_count": diag.get("skipped_existing_articles", 0),
            "platform": platform_info.get("platform"),
            "failure_category": diag.get("failure_category"),
            "error_count": len(diag.get("errors") or []),
            "search_status": result["search"]["search_status"],
        })

        print(
            f"[WORKER] Completed {job_id}: "
            f"{result['discovered_article_count']} articles, "
            f"{diag.get('pdf_downloaded', 0)} downloaded PDFs, "
            f"{result['matching_pdf_count']} matching PDFs, "
            f"{diag.get('valid_titles', 0)} valid titles, "
            f"{diag.get('valid_authors', 0)} authors, "
            f"{diag.get('emails_matched', 0)}/{diag.get('emails_found', 0)} emails matched, "
            f"{diag.get('ocr_pages_processed', 0)} OCR pages",
            flush=True,
        )

    except Exception as exc:
        error_message = f"{type(exc).__name__}: {exc}"[:1000]

        print(f"[WORKER ERROR] {job_id}: {error_message}", flush=True)

        try:
            persist_job_update(job_id, {
                "status": "FAILED",
                "engine": getattr(args, "engine", "ojs"),
                "completed_at": utcnow(),
                "error": error_message,
                "failure_category": "TIMEOUT" if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) else "WORKER_EXCEPTION",
            })
        except Exception as update_error:
            print(
                f"[WORKER ERROR] Could not update Firestore: {update_error}",
                flush=True,
            )

        raise


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--job-id", required=True)
    parser.add_argument("--journal-url", required=True)
    parser.add_argument("--keyword", required=True)
    parser.add_argument("--max-pages", type=int, required=True)
    parser.add_argument("--max-pdfs", type=int, required=True)
    parser.add_argument("--force-reprocess", action="store_true", default=False)
    parser.add_argument("--skip-existing", action="store_true", default=False)
    parser.add_argument("--engine", choices=["ojs", "publisher", "custom_archive", "medical_repository", "api_index", "javascript"], default="ojs")
    parser.add_argument("--subject", default=None)
    parser.add_argument("--date-from", default=None)
    parser.add_argument("--date-to", default=None)
    parser.add_argument("--no-download-pdfs", action="store_true", default=False)
    parser.add_argument("--no-public-api-fallback", action="store_true", default=False)
    parser.add_argument("--dry-run", action="store_true", default=False)

    args = parser.parse_args()

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(
            asyncio.WindowsProactorEventLoopPolicy()
        )

    asyncio.run(run_job(args))


if __name__ == "__main__":
    main()
