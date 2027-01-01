"""Unit tests for the reusable 100+ medical site bulk validation framework."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.bulk_validation.checkpoint_manager import CheckpointManager
from app.bulk_validation.excel_loader import load_workbooks, normalize_url
from app.bulk_validation.extraction_validator import (
    classify_paper_status,
    classify_site_status,
    detect_extraction_method,
)
from app.bulk_validation.pattern_classifier import classify_from_html, classify_site_offline
from app.bulk_validation.pdf_selection import deduplicate_and_cap_records, matches_keyword
from app.bulk_validation.result_writer import write_all_validation_outputs
from app.bulk_validation.site_inventory import build_site_inventory
from app.bulk_validation.site_test_runner import _build_11col_rows_from_record, _isolated_runtime
from app.bulk_validation.validation_config import PATTERN_CSV_FILENAMES
import app.firebase_store
import app.ojs
from export_clean_csv import CSV_COLUMNS


class TestBulkValidationFramework(unittest.TestCase):
    def test_01_excel_loader_accounts_for_all_rows(self):
        excel_dir = ROOT / "input_workbooks"
        if not excel_dir.is_dir():
            self.skipTest("input_workbooks not present")
        rows = load_workbooks(excel_dir)
        self.assertEqual(len(rows), 107)
        self.assertTrue(all(r["source_workbook"] and r["source_sheet"] and r["source_row"] for r in rows))
        inv = build_site_inventory(rows, keyword="mental health")
        self.assertEqual(len(inv), 107)
        self.assertEqual(inv[0]["site_id"], "SITE_001")
        self.assertEqual(inv[-1]["site_id"], "SITE_107")
        # Direct PDF link is flagged instead of forced as active journal.
        pdf_items = [i for i in inv if i["original_url"].lower().endswith(".pdf")]
        self.assertEqual(len(pdf_items), 1)
        self.assertEqual(pdf_items[0]["inventory_status"], "DIRECT_PDF_LINK")

    def test_02_url_normalization_preserves_original(self):
        raw = "https://revistas.um.es/analesps/issue/archive?utm_source=chatgpt.com"
        self.assertEqual(normalize_url(raw), "https://revistas.um.es/analesps/issue/archive")
        phpsess = "https://www.hippocampus.de/Archiv.12256.html&PHPSESSID=abc123"
        self.assertEqual(normalize_url(phpsess), "https://www.hippocampus.de/Archiv.12256.html")

    def test_03_offline_pattern_classification_all_six_patterns(self):
        self.assertEqual(
            classify_site_offline("https://revistas.um.es/analesps/issue/archive")["detected_pattern"],
            "PATTERN_1_OJS",
        )
        self.assertEqual(
            classify_site_offline("https://www.termedia.pl/Journal/Neuropsychiatria_i_Neuropsychologia-46/Archive")["detected_pattern"],
            "PATTERN_2_PUBLISHER",
        )
        self.assertEqual(
            classify_site_offline("https://czasopisma.pan.pl/ppb/150350#tabs")["detected_pattern"],
            "PATTERN_3_CUSTOM_ARCHIVE",
        )
        self.assertEqual(
            classify_site_offline("https://www.medrxiv.org/")["detected_pattern"],
            "PATTERN_4_MEDICAL_REPOSITORY",
        )
        self.assertEqual(
            classify_site_offline("https://openalex.org/")["detected_pattern"],
            "PATTERN_5_API_INDEX",
        )
        self.assertEqual(
            classify_site_offline("https://nzjp.scholasticahq.com/issues")["detected_pattern"],
            "PATTERN_6_JAVASCRIPT",
        )
        # Direct PDF stays unclassified rather than forced into an engine.
        self.assertEqual(
            classify_site_offline("https://example.org/paper.pdf")["detected_pattern"],
            "UNCLASSIFIED",
        )
        # Blocked OJS '/index.php/.../issue/archive' must NOT become generic PHP custom_archive.
        blocked_ojs = classify_from_html(
            "https://revistas.uma.es/index.php/espsi/en/issue/archive",
            403,
            "<html><title>Just a moment...</title></html>",
            "https://revistas.uma.es/index.php/espsi/en/issue/archive",
            {"x-powered-by": "PHP/8.1"},
        )
        self.assertEqual(blocked_ojs["detected_pattern"], "PATTERN_1_OJS")
        self.assertEqual(blocked_ojs["direct_probe_status"], "CLOUDFLARE_OR_ANTI_BOT_403")

    def test_04_deduplicate_and_cap_20(self):
        recs = [
            {"doi": f"10.1000/test.{i}", "article_url": f"https://ex.org/{i}", "title": f"T{i}"}
            for i in range(30)
        ]
        # Add duplicates.
        recs.insert(2, {"doi": "https://doi.org/10.1000/TEST.0", "article_url": "https://ex.org/dup"})
        capped = deduplicate_and_cap_records(recs, max_pdfs=20)
        self.assertEqual(len(capped), 20)
        self.assertTrue(matches_keyword("Mental Health in Youth", "mental health"))
        self.assertFalse(matches_keyword("Cardiology stent outcomes", "mental health"))

    def test_05_checkpoint_resume_and_retry_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ckpt = CheckpointManager(tmp)
            ckpt.save_site_result("SITE_001", {"site_summary": {"site_id": "SITE_001", "validation_status": "FULL_EXTRACTION"}})
            ckpt.save_site_result("SITE_002", {"site_summary": {"site_id": "SITE_002", "validation_status": "FAILED"}})
            self.assertTrue(ckpt.is_completed("SITE_001", retry_failed=False))
            self.assertTrue(ckpt.is_completed("SITE_002", retry_failed=False))
            self.assertFalse(ckpt.is_completed("SITE_002", retry_failed=True))
            self.assertEqual(len(ckpt.load_all_results()), 2)

    def test_06_zero_firestore_isolation_and_exact_11col_csv(self):
        orig_fb = app.firebase_store.store
        orig_ojs = app.ojs.store
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_runtime(Path(tmp) / "pdfs") as null_store:
                self.assertIs(app.firebase_store.store, null_store)
                self.assertIs(app.ojs.store, null_store)
                null_store.save_pdf_and_records(
                    None,
                    {"source_pdf_url": "https://ex.org/a.pdf"},
                    {"article_url": "https://ex.org/a", "title": "Paper A"},
                    [{"name": "Alice Smith", "email": "alice@univ.edu", "author_order": 1, "email_match_confidence": 0.9}],
                    [],
                )
                self.assertEqual(len(null_store.saved_records), 1)
            self.assertIs(app.firebase_store.store, orig_fb)
            self.assertIs(app.ojs.store, orig_ojs)

            author_rows = _build_11col_rows_from_record(
                article_url="https://ex.org/a",
                title="Paper A",
                title_source="HTML_CITATION",
                authors=[
                    {"name": "Alice Smith", "author_order": 1, "email": "alice@univ.edu", "email_match_confidence": 0.9},
                    {"name": "Bob Jones", "author_order": 2, "email": "editorial@ex.org"},
                ],
                author_source_default="HTML_CITATION",
                article_emails=["alice@univ.edu", "editor@ex.org"],
                unassigned_emails=[],
                keyword="mental health",
            )
            self.assertEqual(list(author_rows[0].keys()), list(CSV_COLUMNS))
            self.assertEqual(author_rows[1]["author_email"], "")  # editorial email rejected
            written = write_all_validation_outputs(
                Path(tmp) / "out",
                [{"site_id": "SITE_001", "detected_pattern": "PATTERN_1_OJS"}],
                [{
                    "site_summary": {
                        "site_id": "SITE_001",
                        "site_name": "ex",
                        "site_url": "https://ex.org",
                        "pattern": "PATTERN_1_OJS",
                        "engine": "ojs",
                        "keyword": "mental health",
                        "validation_status": "FULL_EXTRACTION",
                        "pdfs_processed": 1,
                        "authors_extracted": 2,
                        "matched_author_emails": 1,
                    },
                    "paper_details": [],
                    "author_rows": author_rows,
                }],
            )
            header = written["all_sites_extracted_authors"].read_text(encoding="utf-8-sig").splitlines()[0].split(",")
            self.assertEqual(header, list(CSV_COLUMNS))
            for pat in PATTERN_CSV_FILENAMES:
                ph = written[pat].read_text(encoding="utf-8-sig").splitlines()[0].split(",")
                self.assertEqual(ph, list(CSV_COLUMNS))

    def test_07_validation_status_scoring(self):
        self.assertEqual(classify_paper_status("Title", [{"name": "A"}], 1, "DOWNLOADED"), "FULL_EXTRACTION")
        self.assertEqual(classify_paper_status("Title", [{"name": "A"}], 0, "DOWNLOADED"), "METADATA_ONLY")
        self.assertEqual(
            classify_site_status(
                engine="javascript",
                paper_statuses=[],
                discovered_articles=0,
                direct_access_status="BLOCKED_OR_RESTRICTED",
                fallback_used="NONE",
                failure_reason="CLOUDFLARE_OR_ANTI_BOT_403",
            ),
            "BLOCKED_OR_RESTRICTED",
        )
        self.assertEqual(
            detect_extraction_method("javascript", title_source="EUROPE_PMC_JATS_XML", fallback_used="NCBI_EFETCH"),
            "NCBI_EFETCH_FALLBACK",
        )

    def test_08_approved_timeouts_and_checkpoint_states(self):
        from app.bulk_validation.validation_config import (
            CONNECT_TIMEOUT_SECONDS,
            HTTP_REQUEST_TIMEOUT_SECONDS,
            MAX_PAGES_PER_SITE,
            MAX_PDFS_PER_SITE,
            PDF_DOWNLOAD_TIMEOUT_SECONDS,
            PDF_PROCESSING_TIMEOUT_SECONDS,
            SITE_TIMEOUT_SECONDS,
        )
        from app.bulk_validation.checkpoint_manager import derive_checkpoint_state
        from app.bulk_validation.site_test_runner import StageRecorder

        self.assertEqual(MAX_PDFS_PER_SITE, 20)
        self.assertEqual(MAX_PAGES_PER_SITE, 4)
        self.assertEqual(SITE_TIMEOUT_SECONDS, 1800.0)
        self.assertEqual(CONNECT_TIMEOUT_SECONDS, 180.0)
        self.assertEqual(HTTP_REQUEST_TIMEOUT_SECONDS, 180.0)
        self.assertEqual(PDF_DOWNLOAD_TIMEOUT_SECONDS, 120.0)
        self.assertEqual(PDF_PROCESSING_TIMEOUT_SECONDS, 120.0)

        self.assertEqual(derive_checkpoint_state({"validation_status": "FULL_EXTRACTION", "pdfs_processed": 5}), "COMPLETED")
        self.assertEqual(derive_checkpoint_state({"validation_status": "FAILED", "failure_reason": "SITE_TIMEOUT", "pdfs_processed": 0}), "TIMED_OUT")
        self.assertEqual(derive_checkpoint_state({"validation_status": "FULL_EXTRACTION", "failure_reason": "SITE_TIMEOUT_PARTIAL_SAVED (3 papers)", "pdfs_processed": 3}), "PARTIAL")
        self.assertEqual(derive_checkpoint_state({"validation_status": "BLOCKED_OR_RESTRICTED", "pdfs_processed": 0}), "BLOCKED")

        sr = StageRecorder("SITE_001")
        sr.instant("SITE_START", status="OK", items_processed=1)
        self.assertEqual(len(sr.events), 1)
        self.assertEqual(sr.events[0]["stage"], "SITE_START")


if __name__ == "__main__":
    unittest.main()
