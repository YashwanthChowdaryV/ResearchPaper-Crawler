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
    user_agent: str = "AcademicPDFResearchCrawler/0.1"
    local_data_dir: str = "./data"


settings = Settings()
