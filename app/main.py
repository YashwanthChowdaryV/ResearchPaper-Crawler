import uuid
import subprocess
import sys

from pathlib import Path
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException

from app.schemas import (
    ApiIndexCrawlRequest,
    CrawlRequest,
    CustomArchiveCrawlRequest,
    HealthResponse,
    JavaScriptCrawlRequest,
    MedicalRepositoryCrawlRequest,
    PublisherCrawlRequest,
)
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
def crawl_publisher(request: PublisherCrawlRequest):
    """Launch a multi-publisher crawl inside the independent Windows worker."""
    job_id = str(uuid.uuid4())
    journal_url = str(request.journal_url)
    keyword = request.keyword or ""
    max_pages = request.max_pages or 2
    max_pdfs = request.max_pdfs or 5

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"job_{job_id}.log"

    job = {
        "job_id": job_id,
        "engine": "publisher",
        "platform": "publisher",
        "status": "QUEUED",
        "journal_url": journal_url,
        "keyword": keyword,
        "max_pages": max_pages,
        "max_pdfs": max_pdfs,
        "download_pdfs": bool(request.download_pdfs),
        "persist_to_firestore": bool(request.persist_to_firestore),
        "enable_public_api_fallback": bool(getattr(request, "enable_public_api_fallback", True)),
        "worker_log": str(log_path),
        "created_at": utcnow(),
    }

    try:
        # Persist the job before launching the independent subprocess.
        store.save_job(job)

        command = [
            sys.executable,
            "-m",
            "app.worker",
            "--engine", "publisher",
            "--job-id", job_id,
            "--journal-url", journal_url,
            "--keyword", keyword,
            "--max-pages", str(max_pages),
            "--max-pdfs", str(max_pdfs),
        ]
        if not request.download_pdfs:
            command.append("--no-download-pdfs")
        if not request.persist_to_firestore:
            command.append("--dry-run")
        if not bool(getattr(request, "enable_public_api_fallback", True)):
            command.append("--no-public-api-fallback")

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
            f"[API] Started publisher worker PID {process.pid} for job {job_id}",
            flush=True,
        )

        return {
            "job_id": job_id,
            "engine": "publisher",
            "platform": "publisher",
            "status": "QUEUED",
            "worker_pid": process.pid,
            "message": "Publisher crawl started in an independent worker process.",
        }

    except Exception as exc:
        try:
            current_job = store.get_job(job_id)
            if current_job:
                current_job.update({
                    "status": "FAILED",
                    "engine": "publisher",
                    "completed_at": utcnow(),
                    "failure_category": "SUBPROCESS_LAUNCH_ERROR",
                    "error": f"{type(exc).__name__}: {exc}"[:1000],
                })
                store.save_job(current_job)
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail=f"Could not launch publisher worker: {type(exc).__name__}: {exc}",
        )


@app.post("/api/v1/crawl/custom-archive")
def crawl_custom_archive(request: CustomArchiveCrawlRequest):
    """Launch a custom HTML/PHP archive crawl inside the independent Windows worker."""
    job_id = str(uuid.uuid4())
    journal_url = str(request.journal_url)
    keyword = request.keyword or ""
    max_pages = request.max_pages or 3
    max_pdfs = request.max_pdfs or 3

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"job_{job_id}.log"

    job = {
        "job_id": job_id,
        "engine": "custom_archive",
        "platform": "custom_archive",
        "status": "QUEUED",
        "journal_url": journal_url,
        "keyword": keyword,
        "max_pages": max_pages,
        "max_pdfs": max_pdfs,
        "download_pdfs": bool(request.download_pdfs),
        "persist_to_firestore": bool(request.persist_to_firestore),
        "worker_log": str(log_path),
        "created_at": utcnow(),
    }

    try:
        store.save_job(job)

        command = [
            sys.executable,
            "-m",
            "app.worker",
            "--engine", "custom_archive",
            "--job-id", job_id,
            "--journal-url", journal_url,
            "--keyword", keyword,
            "--max-pages", str(max_pages),
            "--max-pdfs", str(max_pdfs),
        ]
        if not request.download_pdfs:
            command.append("--no-download-pdfs")
        if not request.persist_to_firestore:
            command.append("--dry-run")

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

        return {
            "job_id": job_id,
            "engine": "custom_archive",
            "platform": "custom_archive",
            "status": "QUEUED",
            "worker_pid": process.pid,
            "message": "Custom archive crawl started in an independent worker process.",
        }
    except Exception as exc:
        try:
            current_job = store.get_job(job_id)
            if current_job:
                current_job.update({
                    "status": "FAILED",
                    "engine": "custom_archive",
                    "completed_at": utcnow(),
                    "failure_category": "SUBPROCESS_LAUNCH_ERROR",
                    "error": f"{type(exc).__name__}: {exc}"[:1000],
                })
                store.save_job(current_job)
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail=f"Could not launch custom archive worker: {type(exc).__name__}: {exc}",
        )


@app.post("/api/v1/crawl/repository")
def crawl_medical_repository(request: MedicalRepositoryCrawlRequest):
    """Launch a medical repository / preprint server crawl inside the independent Windows worker."""
    job_id = str(uuid.uuid4())
    journal_url = str(request.journal_url)
    keyword = request.keyword
    max_pages = request.max_pages or 1
    max_pdfs = request.max_pdfs or 5

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"job_{job_id}.log"

    job = {
        "job_id": job_id,
        "engine": "medical_repository",
        "platform": "medical_repository",
        "status": "QUEUED",
        "journal_url": journal_url,
        "keyword": keyword,
        "max_pages": max_pages,
        "max_pdfs": max_pdfs,
        "subject": request.subject,
        "date_from": request.date_from,
        "date_to": request.date_to,
        "download_pdfs": bool(request.download_pdfs),
        "persist_to_firestore": bool(request.persist_to_firestore),
        "worker_log": str(log_path),
        "created_at": utcnow(),
    }

    try:
        store.save_job(job)

        command = [
            sys.executable,
            "-m",
            "app.worker",
            "--engine", "medical_repository",
            "--job-id", job_id,
            "--journal-url", journal_url,
            "--keyword", keyword,
            "--max-pages", str(max_pages),
            "--max-pdfs", str(max_pdfs),
        ]
        if request.subject:
            command.extend(["--subject", request.subject])
        if request.date_from:
            command.extend(["--date-from", request.date_from])
        if request.date_to:
            command.extend(["--date-to", request.date_to])
        if not request.download_pdfs:
            command.append("--no-download-pdfs")
        if not request.persist_to_firestore:
            command.append("--dry-run")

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

        return {
            "job_id": job_id,
            "engine": "medical_repository",
            "platform": "medical_repository",
            "status": "QUEUED",
            "worker_pid": process.pid,
            "message": "Medical repository crawl started in an independent worker process.",
        }
    except Exception as exc:
        try:
            current_job = store.get_job(job_id)
            if current_job:
                current_job.update({
                    "status": "FAILED",
                    "engine": "medical_repository",
                    "completed_at": utcnow(),
                    "failure_category": "SUBPROCESS_LAUNCH_ERROR",
                    "error": f"{type(exc).__name__}: {exc}"[:1000],
                })
                store.save_job(current_job)
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail=f"Could not launch medical repository worker: {type(exc).__name__}: {exc}",
        )


@app.post("/api/v1/crawl/api-index")
def crawl_api_index(request: ApiIndexCrawlRequest):
    """Launch an API-first medical literature index crawl inside the independent Windows worker."""
    from app.api_index_profiles import get_exclusion_reason, resolve_api_index_spec

    target_url = str(request.url)
    keyword = (request.keyword or "").strip()
    if not keyword:
        raise HTTPException(status_code=422, detail="Keyword must not be empty.")

    spec = resolve_api_index_spec(target_url)
    if spec is None:
        excl = get_exclusion_reason(target_url)
        reason = excl["reason"] if excl else f"Unsupported API-first domain: {target_url}"
        raise HTTPException(status_code=400, detail=reason)

    job_id = str(uuid.uuid4())
    max_results = request.max_results or 5

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"job_{job_id}.log"

    job = {
        "job_id": job_id,
        "engine": "api_index",
        "platform": "api_literature_index",
        "source_id": spec.source_id,
        "adapter_used": spec.adapter_key,
        "status": "QUEUED",
        "journal_url": target_url,
        "keyword": keyword,
        "max_pages": 1,
        "max_pdfs": max_results,
        "max_results": max_results,
        "persist_to_firestore": bool(request.persist_to_firestore),
        "worker_log": str(log_path),
        "created_at": utcnow(),
    }

    try:
        store.save_job(job)

        command = [
            sys.executable,
            "-m",
            "app.worker",
            "--engine", "api_index",
            "--job-id", job_id,
            "--journal-url", target_url,
            "--keyword", keyword,
            "--max-pages", "1",
            "--max-pdfs", str(max_results),
        ]
        if not request.persist_to_firestore:
            command.append("--dry-run")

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

        return {
            "job_id": job_id,
            "engine": "api_index",
            "platform": "api_literature_index",
            "source_id": spec.source_id,
            "adapter_used": spec.adapter_key,
            "keyword": keyword,
            "max_results": max_results,
            "persist_to_firestore": bool(request.persist_to_firestore),
            "status": "QUEUED",
            "worker_pid": process.pid,
            "message": "API-first literature crawl started in an independent worker process.",
        }
    except Exception as exc:
        try:
            current_job = store.get_job(job_id)
            if current_job:
                current_job.update({
                    "status": "FAILED",
                    "engine": "api_index",
                    "completed_at": utcnow(),
                    "failure_category": "SUBPROCESS_LAUNCH_ERROR",
                    "error": f"{type(exc).__name__}: {exc}"[:1000],
                })
                store.save_job(current_job)
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail=f"Could not launch api_index worker: {type(exc).__name__}: {exc}",
        )


@app.post("/api/v1/crawl/javascript")
def crawl_javascript(request: JavaScriptCrawlRequest):
    """Launch a Pattern 6 JavaScript-rendered academic crawl in the independent Windows worker."""
    job_id = str(uuid.uuid4())
    target_url = str(request.url)
    keyword = (request.keyword or "").strip()
    max_pages = request.max_pages or 2
    max_articles = request.max_articles or 5

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"job_{job_id}.log"

    job = {
        "job_id": job_id,
        "engine": "javascript",
        "platform": "javascript",
        "status": "QUEUED",
        "journal_url": target_url,
        "keyword": keyword,
        "max_pages": max_pages,
        "max_pdfs": max_articles,
        "download_pdfs": bool(request.download_pdfs),
        "persist_to_firestore": bool(request.persist_to_firestore),
        "worker_log": str(log_path),
        "created_at": utcnow(),
    }

    try:
        store.save_job(job)

        command = [
            sys.executable,
            "-m",
            "app.worker",
            "--engine", "javascript",
            "--job-id", job_id,
            "--journal-url", target_url,
            "--keyword", keyword,
            "--max-pages", str(max_pages),
            "--max-pdfs", str(max_articles),
        ]
        if not request.download_pdfs:
            command.append("--no-download-pdfs")
        if not request.persist_to_firestore:
            command.append("--dry-run")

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

        return {
            "job_id": job_id,
            "engine": "javascript",
            "platform": "javascript",
            "status": "QUEUED",
            "worker_pid": process.pid,
            "message": "JavaScript-rendered crawl started in an independent worker process.",
        }
    except Exception as exc:
        try:
            current_job = store.get_job(job_id)
            if current_job:
                current_job.update({
                    "status": "FAILED",
                    "engine": "javascript",
                    "completed_at": utcnow(),
                    "failure_category": "SUBPROCESS_LAUNCH_ERROR",
                    "error": f"{type(exc).__name__}: {exc}"[:1000],
                })
                store.save_job(current_job)
        except Exception:
            pass
        raise HTTPException(
            status_code=500,
            detail=f"Could not launch javascript worker: {type(exc).__name__}: {exc}",
        )
