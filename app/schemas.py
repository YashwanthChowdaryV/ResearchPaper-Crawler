from pydantic import BaseModel, Field, HttpUrl
from typing import Any

class CrawlRequest(BaseModel):
    journal_url: HttpUrl
    keyword: str = Field(min_length=1, max_length=200)
    max_pages: int | None = Field(default=None, ge=1, le=1000)
    max_pdfs: int | None = Field(default=None, ge=1, le=2000)
    use_browser_fallback: bool = True
    force_reprocess: bool = False
    skip_existing: bool = False

class CrawlResponse(BaseModel):
    job_id: str
    status: str
    message: str

class Evidence(BaseModel):
    field: str
    value: str
    pdf_url: str
    page: int | None = None
    evidence_text: str | None = None
    detection_method: str
    confidence: float

class HealthResponse(BaseModel):
    status: str
    firebase_configured: bool
    grobid_configured: bool


class PublisherCrawlRequest(BaseModel):
    journal_url: HttpUrl
    keyword: str = Field(default="", max_length=200)
    max_pages: int | None = Field(default=2, ge=1, le=200)
    max_pdfs: int | None = Field(default=5, ge=1, le=500)
    download_pdfs: bool = True
    persist_to_firestore: bool = True
    enable_public_api_fallback: bool = True


class CustomArchiveCrawlRequest(BaseModel):
    journal_url: HttpUrl
    keyword: str = Field(default="", max_length=200)
    max_pages: int | None = Field(default=3, ge=1, le=200)
    max_pdfs: int | None = Field(default=3, ge=1, le=500)
    download_pdfs: bool = True
    persist_to_firestore: bool = True


class MedicalRepositoryCrawlRequest(BaseModel):
    journal_url: HttpUrl
    keyword: str = Field(min_length=1, max_length=200)
    max_pages: int | None = Field(default=1, ge=1, le=200)
    max_pdfs: int | None = Field(default=5, ge=1, le=500)
    subject: str | None = Field(default=None, max_length=120)
    date_from: str | None = Field(default=None, max_length=20)
    date_to: str | None = Field(default=None, max_length=20)
    download_pdfs: bool = True
    extract_metadata: bool = True
    persist_to_firestore: bool = False


class ApiIndexCrawlRequest(BaseModel):
    url: HttpUrl
    keyword: str = Field(min_length=1, max_length=200)
    max_results: int | None = Field(default=5, ge=1, le=200)
    persist_to_firestore: bool = False


class JavaScriptCrawlRequest(BaseModel):
    url: HttpUrl
    keyword: str = Field(default="", max_length=200)
    max_pages: int | None = Field(default=2, ge=1, le=100)
    max_articles: int | None = Field(default=5, ge=1, le=200)
    download_pdfs: bool = True
    persist_to_firestore: bool = False
