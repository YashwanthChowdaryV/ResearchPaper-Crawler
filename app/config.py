from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    firebase_project_id: str | None = None
    firebase_storage_bucket: str | None = None
    google_application_credentials: str | None = None
    firebase_database_url: str | None = None
    grobid_url: str | None = None

    request_timeout_seconds: int = 30
    request_delay_seconds: float = 1.0
    max_pages_per_crawl: int = 100
    max_pdfs_per_crawl: int = 500
    max_pdf_bytes: int = 50 * 1024 * 1024
    pdf_processing_timeout_seconds: float = 60.0
    pdf_max_concurrent_extractions: int = 2
    worker_job_timeout_seconds: float | None = None
    ocr_dpi: int = 240
    ocr_max_raster_dimension: int = 2400
    ocr_max_pixels: int = 4_500_000
    ocr_page_timeout_seconds: float = 20.0
    ocr_pdf_timeout_seconds: float = 45.0
    user_agent: str = "AcademicPDFResearchCrawler/0.1"
    local_data_dir: str = "./data"


settings = Settings()
