import uuid
import subprocess
import sys

from pathlib import Path
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException

from app.schemas import CrawlRequest, HealthResponse, PublisherCrawlRequest
from app.config import settings
from app.firebase_store import store


app = FastAPI(
    title="Academic PDF Crawler - OJS Engine",
    version="0.1.0",
    description="Search-first OJS crawler with archive fallback and PDF-first metadata extraction."
)

BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def health():
    firebase_ok = bool(
        settings.firebase_project_id and settings.firebase_storage_bucket
    )

    return HealthResponse(
        status="ok",
        firebase_configured=firebase_ok,
        grobid_configured=bool(settings.grobid_url)
    )


@app.get("/health", response_model=HealthResponse)
def health_endpoint():
    return health()


@app.post("/api/v1/crawl/ojs")
def crawl_ojs(request: CrawlRequest):
    job_id = str(uuid.uuid4())

    journal_url = str(request.journal_url)
    keyword = request.keyword
    max_pages = request.max_pages or settings.max_pages_per_crawl
    max_pdfs = request.max_pdfs or settings.max_pdfs_per_crawl
    force_reprocess = bool(getattr(request, "force_reprocess", False))
    skip_existing = bool(getattr(request, "skip_existing", False))

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"job_{job_id}.log"

    job = {
        "job_id": job_id,
        "status": "QUEUED",
        "journal_url": journal_url,
        "keyword": keyword,
        "max_pages": max_pages,
        "max_pdfs": max_pdfs,
        "force_reprocess": force_reprocess,
        "skip_existing": skip_existing,
        "worker_log": str(log_path),
        "created_at": utcnow(),
    }

    try:
        # Persist the job before starting the worker.
        store.save_job(job)

        command = [
            sys.executable,
            "-m",
            "app.worker",
            "--job-id", job_id,
            "--journal-url", journal_url,
            "--keyword", keyword,
            "--max-pages", str(max_pages),
            "--max-pdfs", str(max_pdfs),
        ]
        if force_reprocess:
            command.append("--force-reprocess")
        if skip_existing:
            command.append("--skip-existing")

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        with open(log_path, "a", encoding="utf-8") as log_file:
            process = subprocess.Popen(
                command,
                cwd=str(BASE_DIR),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=creation_flags,
                close_fds=True,
            )

        print(
            f"[API] Started worker PID {process.pid} for job {job_id}",
            flush=True,
        )

        return {
            "job_id": job_id,
            "status": "QUEUED",
            "worker_pid": process.pid,
            "message": "Crawl started in an independent worker process.",
        }

    except Exception as exc:
        try:
            current_job = store.get_job(job_id)

            if current_job:
                current_job.update({
                    "status": "FAILED",
                    "completed_at": utcnow(),
                    "error": f"{type(exc).__name__}: {exc}"[:1000],
                })
                store.save_job(current_job)
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail=f"Could not launch worker: {type(exc).__name__}: {exc}"
        )


@app.get("/api/v1/jobs/{job_id}")
def get_crawl_job(job_id: str):
    try:
        job = store.get_job(job_id)

        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")

        return job

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not retrieve job: {type(exc).__name__}: {exc}"
        )


@app.post("/api/v1/crawl/publisher")
async def crawl_publisher(request: PublisherCrawlRequest):
    """Multi-publisher crawl route isolated from existing OJS behavior."""
    from app.publisher_crawler import PublisherCrawler

    job_id = str(uuid.uuid4())
    job = {
        "job_id": job_id,
        "platform": "publisher",
        "status": "RUNNING",
        "journal_url": str(request.journal_url),
        "keyword": request.keyword or "",
        "created_at": utcnow(),
    }
    try:
        store.save_job(job)
        async with PublisherCrawler() as crawler:
            result = await crawler.crawl(
                start_url=str(request.journal_url),
                keyword=request.keyword or "",
                job_id=job_id,
                max_pages=request.max_pages or 2,
                max_pdfs=request.max_pdfs or 5,
                persist_to_firestore=request.persist_to_firestore,
                download_pdfs=request.download_pdfs,
            )
        diag = result.get("diagnostics") or {}
        store.update_job(job_id, {
            "status": "COMPLETED",
            "platform": "publisher",
            "adapter_used": result.get("adapter_used"),
            "support_status": result.get("support_status"),
            "source_strategy": result.get("source_strategy"),
            "completed_at": utcnow(),
            "discovered_article_count": result["discovered_article_count"],
            "matching_pdf_count": result["matching_pdf_count"],
            "failure_category": diag.get("failure_category"),
        })
        return {"job_id": job_id, "status": "COMPLETED", **result}
    except Exception as exc:
        try:
            store.update_job(job_id, {"status": "FAILED", "error": str(exc)[:1000]})
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail=f"Publisher crawl failed: {type(exc).__name__}: {exc}",
        )
