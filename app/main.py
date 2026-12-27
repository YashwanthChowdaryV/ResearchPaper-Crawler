import uuid
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException
from app.schemas import CrawlRequest, CrawlResponse, HealthResponse, PublisherCrawlRequest
from app.config import settings
from app.firebase_store import store
from app.ojs import OJSCrawler

app = FastAPI(
    title="Academic PDF Crawler - OJS Engine",
    version="0.1.0",
    description="Search-first OJS crawler with archive fallback and PDF-first metadata extraction."
)

def utcnow():
    return datetime.now(timezone.utc).isoformat()

@app.get("/health", response_model=HealthResponse)
def health():
    firebase_ok = bool(settings.firebase_project_id and settings.firebase_storage_bucket)
    return HealthResponse(
        status="ok",
        firebase_configured=firebase_ok,
        grobid_configured=bool(settings.grobid_url)
    )

@app.post("/api/v1/crawl/ojs")
async def crawl_ojs(request: CrawlRequest):
    job_id = str(uuid.uuid4())
    job = {
        "job_id": job_id,
        "status": "RUNNING",
        "journal_url": str(request.journal_url),
        "keyword": request.keyword,
        "created_at": utcnow(),
    }
    try:
        store.save_job(job)
        async with OJSCrawler() as crawler:
            result = await crawler.crawl(
                journal_url=str(request.journal_url),
                keyword=request.keyword,
                job_id=job_id,
                max_pages=request.max_pages or settings.max_pages_per_crawl,
                max_pdfs=request.max_pdfs or settings.max_pdfs_per_crawl,
            )
        store.update_job(job_id, {
            "status": "COMPLETED",
            "completed_at": utcnow(),
            "discovered_article_count": result["discovered_article_count"],
            "matching_pdf_count": result["matching_pdf_count"],
            "search_status": result["search"]["search_status"],
        })
        return {"job_id": job_id, "status": "COMPLETED", **result}
    except Exception as exc:
        try:
            store.update_job(job_id, {"status": "FAILED", "error": str(exc)[:1000]})
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Crawl failed: {type(exc).__name__}: {exc}")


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
        raise HTTPException(status_code=500, detail=f"Publisher crawl failed: {type(exc).__name__}: {exc}")
