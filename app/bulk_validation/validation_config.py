"""Central configuration for the 100+ medical research website validation campaign."""
from __future__ import annotations

from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent

TEST_KEYWORD = "mental health"
MAX_PDFS_PER_SITE = 20
MAX_PAGES_PER_SITE = 4

# Approved execution budget & stage timeouts.
SITE_TIMEOUT_SECONDS = 1800.0
CONNECT_TIMEOUT_SECONDS = 180.0
HTTP_REQUEST_TIMEOUT_SECONDS = 180.0
PDF_DOWNLOAD_TIMEOUT_SECONDS = 120.0
PDF_PROCESSING_TIMEOUT_SECONDS = 120.0

DISABLE_FIRESTORE = True
RESUME_ENABLED = True
CLASSIFY_TIMEOUT_SECONDS = 15.0

DEFAULT_EXCEL_DIR = ROOT_DIR / "input_workbooks"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "reports" / "100plus_validation"
DEFAULT_INVENTORY_CSV = ROOT_DIR / "reports" / "100plus_site_inventory.csv"
DEFAULT_CLASSIFICATION_CSV = ROOT_DIR / "reports" / "100plus_pattern_classification.csv"
DEFAULT_PATTERN_SUMMARY_CSV = ROOT_DIR / "reports" / "100plus_pattern_summary.csv"
DEFAULT_PDF_DIR = ROOT_DIR / "data" / "bulk_validation_pdfs"

# Exact canonical order for the six existing crawler engines.
PATTERN_ENGINE_MAP: dict[str, str] = {
    "PATTERN_1_OJS": "ojs",
    "PATTERN_2_PUBLISHER": "publisher",
    "PATTERN_3_CUSTOM_ARCHIVE": "custom_archive",
    "PATTERN_4_MEDICAL_REPOSITORY": "medical_repository",
    "PATTERN_5_API_INDEX": "api_index",
    "PATTERN_6_JAVASCRIPT": "javascript",
}

PATTERN_CSV_FILENAMES: dict[str, str] = {
    "PATTERN_1_OJS": "pattern_1_ojs.csv",
    "PATTERN_2_PUBLISHER": "pattern_2_publisher.csv",
    "PATTERN_3_CUSTOM_ARCHIVE": "pattern_3_custom_archive.csv",
    "PATTERN_4_MEDICAL_REPOSITORY": "pattern_4_medical_repository.csv",
    "PATTERN_5_API_INDEX": "pattern_5_api_index.csv",
    "PATTERN_6_JAVASCRIPT": "pattern_6_javascript.csv",
}

# Transparent validation statuses required by campaign spec.
VALIDATION_STATUSES = (
    "FULL_EXTRACTION",
    "METADATA_ONLY",
    "PARTIAL_EXTRACTION",
    "NO_MATCHING_PAPERS",
    "BLOCKED_OR_RESTRICTED",
    "UNSUPPORTED_PLATFORM",
    "FAILED",
    "NEEDS_REVIEW",
)

# Checkpoint resume state labels.
CHECKPOINT_STATES = (
    "COMPLETED",
    "PARTIAL",
    "TIMED_OUT",
    "FAILED",
    "BLOCKED",
    "NOT_STARTED",
    "NEEDS_REVIEW",
)

# Canonical stage names for per-site timing logs.
STAGE_NAMES = (
    "SITE_START",
    "CLASSIFICATION",
    "INITIAL_REQUEST",
    "ARCHIVE_DISCOVERY",
    "ARTICLE_DISCOVERY",
    "PAGINATION",
    "PDF_SELECTION",
    "PDF_DOWNLOAD",
    "PDF_PROCESSING",
    "METADATA_EXTRACTION",
    "EMAIL_EXTRACTION",
    "CSV_EXPORT",
    "SITE_COMPLETE",
)

INVENTORY_COLUMNS = [
    "site_id",
    "source_workbook",
    "source_sheet",
    "source_row",
    "site_name",
    "original_url",
    "normalized_url",
    "existing_pattern",
    "detected_pattern",
    "assigned_engine",
    "keyword",
    "inventory_status",
    "notes",
]

CLASSIFICATION_COLUMNS = [
    "site_id",
    "source_workbook",
    "source_sheet",
    "source_row",
    "site_name",
    "original_url",
    "normalized_url",
    "detected_pattern",
    "assigned_engine",
    "adapter_or_profile",
    "detection_confidence",
    "detection_source",
    "direct_probe_status",
    "signals",
    "notes",
]

PATTERN_SUMMARY_COLUMNS = [
    "pattern",
    "engine",
    "total_sites",
    "unique_active_sites",
    "notes",
]

SITE_SUMMARY_COLUMNS = [
    "site_id",
    "site_name",
    "site_url",
    "pattern",
    "engine",
    "keyword",
    "discovered_articles",
    "eligible_pdf_count",
    "pdfs_selected",
    "pdfs_downloaded",
    "pdfs_processed",
    "full_extraction",
    "metadata_only",
    "failed_extractions",
    "authors_extracted",
    "matched_author_emails",
    "unassigned_emails",
    "direct_access_status",
    "fallback_used",
    "validation_status",
    "failure_reason",
    "execution_time_seconds",
]

PAPER_DETAIL_COLUMNS = [
    "site_id",
    "article_url",
    "pdf_url",
    "doi",
    "download_status",
    "pdf_processing_status",
    "title_extraction_status",
    "author_extraction_status",
    "email_extraction_status",
    "extraction_method",
    "failure_reason",
]

PATTERN_VALIDATION_SUMMARY_COLUMNS = [
    "pattern_name",
    "total_websites_assigned",
    "websites_tested",
    "websites_with_full_extraction",
    "websites_with_metadata_only",
    "websites_partial_extraction",
    "websites_blocked_or_restricted",
    "websites_no_matching_papers",
    "websites_unsupported",
    "websites_with_errors",
    "total_pdfs_processed",
    "total_authors_extracted",
    "total_matched_author_emails",
]

STAGE_TIMING_COLUMNS = [
    "site_id",
    "stage",
    "started_at",
    "ended_at",
    "duration_seconds",
    "status",
    "items_processed",
    "error_details",
]
