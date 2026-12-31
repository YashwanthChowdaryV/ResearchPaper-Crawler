"""CLI runner for the 100+ Medical Research Website Live Validation Campaign."""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.bulk_validation.bulk_runner import run_bulk_validation
from app.bulk_validation.validation_config import (
    CONNECT_TIMEOUT_SECONDS,
    DEFAULT_EXCEL_DIR,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_PDF_DIR,
    HTTP_REQUEST_TIMEOUT_SECONDS,
    MAX_PAGES_PER_SITE,
    MAX_PDFS_PER_SITE,
    PDF_DOWNLOAD_TIMEOUT_SECONDS,
    PDF_PROCESSING_TIMEOUT_SECONDS,
    SITE_TIMEOUT_SECONDS,
    TEST_KEYWORD,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="ResearchReach 100+ Medical Sites Bulk Validation")
    parser.add_argument("--excel-dir", default=str(DEFAULT_EXCEL_DIR))
    parser.add_argument("--keyword", default=TEST_KEYWORD)
    parser.add_argument("--max-pdfs-per-site", type=int, default=MAX_PDFS_PER_SITE)
    parser.add_argument("--max-pages-per-site", type=int, default=MAX_PAGES_PER_SITE)
    parser.add_argument("--site-timeout", type=float, default=SITE_TIMEOUT_SECONDS)
    parser.add_argument("--connect-timeout", type=float, default=CONNECT_TIMEOUT_SECONDS)
    parser.add_argument("--http-timeout", type=float, default=HTTP_REQUEST_TIMEOUT_SECONDS)
    parser.add_argument("--pdf-download-timeout", type=float, default=PDF_DOWNLOAD_TIMEOUT_SECONDS)
    parser.add_argument("--pdf-processing-timeout", type=float, default=PDF_PROCESSING_TIMEOUT_SECONDS)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--pdf-dir", default=str(DEFAULT_PDF_DIR))
    parser.add_argument("--site-id", action="append", default=None, help="Run specific site_id(s), e.g. SITE_001")
    parser.add_argument("--pattern", action="append", default=None, help="Filter by pattern or engine name")
    parser.add_argument("--resume", action="store_true", default=False)
    parser.add_argument("--no-resume", action="store_true", default=False)
    parser.add_argument("--retry-failed", action="store_true", default=False)
    parser.add_argument("--refresh-classification", action="store_true", default=False)
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--classify-only", action="store_true", default=False)
    parser.add_argument("--skip-live-classify", action="store_true", default=False)
    parser.add_argument("--disable-firestore", action="store_true", default=True)
    args = parser.parse_args()

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    resume = False if args.no_resume else True
    site_ids = {s.strip() for s in args.site_id} if args.site_id else None
    patterns = {p.strip() for p in args.pattern} if args.pattern else None

    asyncio.run(
        run_bulk_validation(
            excel_dir=args.excel_dir,
            keyword=args.keyword,
            max_pdfs_per_site=args.max_pdfs_per_site,
            max_pages_per_site=args.max_pages_per_site,
            site_timeout_seconds=args.site_timeout,
            connect_timeout_seconds=args.connect_timeout,
            http_request_timeout_seconds=args.http_timeout,
            pdf_download_timeout_seconds=args.pdf_download_timeout,
            pdf_processing_timeout_seconds=args.pdf_processing_timeout,
            output_dir=args.output_dir,
            pdf_dir=args.pdf_dir,
            live_classify=not args.skip_live_classify,
            reuse_classification=not args.refresh_classification,
            classify_only=args.classify_only,
            dry_run=args.dry_run,
            resume=resume,
            retry_failed=args.retry_failed,
            site_ids=site_ids,
            patterns=patterns,
            disable_firestore=True,
        )
    )


if __name__ == "__main__":
    main()
