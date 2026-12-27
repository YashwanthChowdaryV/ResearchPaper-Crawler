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
        persist_job_update(job_id, {
            "status": "RUNNING",
            "started_at": utcnow(),
        })

        print(f"[WORKER] Starting job: {job_id}", flush=True)
        print(f"[WORKER] Journal: {args.journal_url}", flush=True)
        print(f"[WORKER] Keyword: {args.keyword}", flush=True)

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
                "completed_at": utcnow(),
                "error": error_message,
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

    args = parser.parse_args()

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(
            asyncio.WindowsProactorEventLoopPolicy()
        )

    asyncio.run(run_job(args))


if __name__ == "__main__":
    main()
