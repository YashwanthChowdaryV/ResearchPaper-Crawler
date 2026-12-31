"""Phase F1 tests: Firestore persistence & CSV integrity round-trip across all six patterns.

Uses an in-memory Firestore-compatible store that executes the REAL
``FirebaseStore.save_pdf_and_records`` logic (zero production credentials or writes).
"""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from bs4 import BeautifulSoup

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app.api_index_crawler as aic
import app.repository_crawler as rc
import export_clean_csv as ecc
from app.custom_archive_discovery import discover_direct_pdf_entries
from app.firebase_store import FirebaseStore


class _InMemoryFirebaseStore(FirebaseStore):
    """Real ``FirebaseStore.save_pdf_and_records`` backed by in-memory dicts."""

    def __init__(self):
        super().__init__()
        self.collections: dict[str, dict[str, dict]] = {}

    def initialize(self):
        return None

    def _save_document(self, collection, document_id, data):
        self.collections.setdefault(collection, {})[str(document_id)] = dict(data)

    def get_document(self, collection, document_id):
        doc = self.collections.get(collection, {}).get(str(document_id))
        return dict(doc) if doc is not None else None


def _make_pdf(path: Path, text: str) -> str:
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), text)
        doc.save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PhaseFPersistenceTests(unittest.TestCase):
    def test_01_metadata_only_vs_local_pdf_storage_fields(self):
        mem = _InMemoryFirebaseStore()
        # Metadata-only record: local_path must be actual None (never "None").
        mem.save_pdf_and_records(
            None,
            {"pdf_id": "meta-1", "article_id": "a1", "source_pdf_url": None, "platform": "api_literature_index"},
            {"article_id": "a1", "article_url": "https://example.org/a1", "pdf_id": "meta-1", "title": "Meta Paper", "title_source": "PUBMED_EFETCH_XML", "keyword": "mental health"},
            [{"name": "Alice Smith", "author_order": 1, "source": "PUBMED_EFETCH_XML"}],
            [],
        )
        pdf_meta_doc = mem.get_document("pdf_documents", "meta-1")
        self.assertIsNone(pdf_meta_doc["local_path"])
        self.assertNotEqual(pdf_meta_doc["local_path"], "None")
        self.assertEqual(pdf_meta_doc["storage_status"], "METADATA_ONLY")

        # Real local PDF record: preserves LOCAL_ONLY and exact path.
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "real.pdf"
            sha = _make_pdf(p, "Real Paper Text")
            mem.save_pdf_and_records(
                p,
                {"pdf_id": sha, "article_id": "a2", "source_pdf_url": "https://example.org/real.pdf", "sha256": sha, "size_bytes": p.stat().st_size},
                {"article_id": "a2", "article_url": "https://example.org/a2", "pdf_id": sha, "title": "Real Paper", "title_source": "PDF_LAYOUT", "keyword": "mental health"},
                [{"name": "Bob Jones", "author_order": 1, "source": "PDF_LAYOUT"}],
                [],
            )
            pdf_real_doc = mem.get_document("pdf_documents", sha)
            self.assertEqual(pdf_real_doc["local_path"], str(p))
            self.assertEqual(pdf_real_doc["storage_status"], "LOCAL_ONLY")

    def test_02_pattern5_api_index_persists_local_pdf_sha_and_size(self):
        mem = _InMemoryFirebaseStore()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "arxiv.pdf"
            expected_sha = _make_pdf(p, "Arxiv Paper Content")
            expected_size = p.stat().st_size

            crawler = aic.ApiIndexCrawler(pdf_dir=tmp)
            diag = {"firebase_saved": 0, "errors": []}
            rec = {
                "title": "ML for Mental Health",
                "title_source": "ARXIV_ATOM",
                "article_url": "https://arxiv.org/abs/2501.00001",
                "pdf_url": "https://arxiv.org/pdf/2501.00001",
                "source_name": "arXiv",
                "doi": "10.48550/arXiv.2501.00001",
                "local_pdf_path": str(p),
                "pdf_info": {"local_path": str(p)},
                "authors": [{"name": "Jane Doe", "author_order": 1, "source": "ARXIV_ATOM", "email": "jane@uni.edu"}],
                "emails": ["jane@uni.edu"],
            }
            with patch.object(aic, "store", mem):
                crawler._persist_record(rec, "mental health", diag, set())

            self.assertEqual(diag["firebase_saved"], 1)
            saved_pdf = mem.get_document("pdf_documents", expected_sha)
            self.assertIsNotNone(saved_pdf)
            self.assertEqual(saved_pdf["local_path"], str(p))
            self.assertEqual(saved_pdf["storage_status"], "LOCAL_ONLY")
            self.assertEqual(saved_pdf["sha256"], expected_sha)
            self.assertEqual(saved_pdf["size_bytes"], expected_size)

    def test_03_pattern4_repository_preserves_title_and_author_provenance(self):
        mem = _InMemoryFirebaseStore()
        crawler = rc.MedicalRepositoryCrawler()
        diag = {"firebase_saved": 0, "errors": []}
        rec = {
            "repository_id": "pmc",
            "title": "Post-conflict Adolescent Mental Health",
            "title_source": "JATS_XML",
            "author_source": "JATS_XML",
            "article_url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC123456/",
            "doi": "10.1000/pmc123",
            "authors": [
                {"name": "YA Hared", "author_order": 1, "source": "JATS_XML", "email": "yhr@du.se", "email_match_source": "JATS_XML"},
                {"name": "ND Durbeej", "author_order": 2, "source": "JATS_XML"},
            ],
            "emails": ["yhr@du.se"],
            "source_strategy": "NCBI_EUTILS_JATS_XML",
        }
        with patch.object(rc, "store", mem):
            crawler._persist_record(rec, "mental health", diag)

        self.assertEqual(diag["firebase_saved"], 1)
        art = next(iter(mem.collections["articles"].values()))
        self.assertEqual(art["title_source"], "JATS_XML")
        self.assertEqual(art["author_source"], "JATS_XML")

        rows = ecc.build_clean_rows(
            list(mem.collections["articles"].values()),
            list(mem.collections["authors"].values()),
            list(mem.collections["article_authors"].values()),
            use_local_pdfs=False,
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title_source"], "JATS_XML")
        self.assertNotEqual(rows[0]["title_source"], "LEGACY_RECORD")
        self.assertEqual(rows[0]["author_source"], "JATS_XML")
        self.assertEqual([r["author_order"] for r in rows], [1, 2])
        self.assertEqual(rows[0]["author_email"], "yhr@du.se")

    def test_04_structured_emails_protected_while_legacy_pdf_emails_pruned(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_dir = Path(tmp)
            # PDF contains ONLY pdf_real@uni.edu (does NOT contain jats@uni.edu or bogus@old.edu).
            pdf_jats = pdf_dir / "jats_art.pdf"
            _make_pdf(pdf_jats, "Title Here\nContact: pdf_real@uni.edu")
            pdf_legacy = pdf_dir / "legacy_art.pdf"
            _make_pdf(pdf_legacy, "Legacy Title\nContact: pdf_real@uni.edu")

            articles = [
                {
                    "article_id": "art-jats",
                    "article_url": "https://example.org/jats",
                    "pdf_id": "jats_art",
                    "title": "Structured JATS Article",
                    "title_source": "JATS_XML",
                    "keyword": "mental health",
                    "emails": ["jats@uni.edu", "pdf_real@uni.edu"],
                },
                {
                    "article_id": "art-legacy",
                    "article_url": "https://example.org/legacy",
                    "pdf_id": "legacy_art",
                    "title": "Legacy PDF Article",
                    "title_source": "PDF_LAYOUT",
                    "keyword": "mental health",
                    "emails": ["bogus@old.edu", "pdf_real@uni.edu"],
                },
            ]
            authors = [
                {
                    "author_id": "u1", "article_id": "art-jats", "name": "Alice Jats",
                    "author_order": 1, "source": "JATS_XML", "email": "jats@uni.edu",
                    "email_match_source": "JATS_XML", "email_match_confidence": 0.99,
                },
                {
                    "author_id": "u2", "article_id": "art-legacy", "name": "Bob Legacy",
                    "author_order": 1, "source": "PDF_LAYOUT", "email": "bogus@old.edu",
                    "email_match_source": "PDF_CONTEXT", "email_match_confidence": 0.7,
                },
            ]
            with patch.object(ecc, "PDF_DIR", pdf_dir):
                rows = ecc.build_clean_rows(articles, authors, [], use_local_pdfs=True)

            by_url = {r["article_url"]: r for r in rows}
            # Structured JATS email MUST survive even though absent from PDF text!
            self.assertEqual(by_url["https://example.org/jats"]["author_email"], "jats@uni.edu")
            self.assertIn("jats@uni.edu", by_url["https://example.org/jats"]["article_emails"])
            # Legacy PDF email absent from clean PDF extraction MUST still be replaced/pruned!
            self.assertNotEqual(by_url["https://example.org/legacy"]["author_email"], "bogus@old.edu")
            self.assertIn("pdf_real@uni.edu", by_url["https://example.org/legacy"]["article_emails"])

    def test_05_six_pattern_round_trip_idempotency_and_partial_record_guard(self):
        mem = _InMemoryFirebaseStore()
        patterns = [
            ("ojs", "HTML_CITATION", "HTML_CITATION", "p1@uni.edu"),
            ("publisher", "CROSSREF_API", "CROSSREF_API", "p2@uni.edu"),
            ("custom_archive", "HTML_CARD", "HTML_CARD", "p3@uni.edu"),
            ("medical_repository", "JATS_XML", "JATS_XML", "p4@uni.edu"),
            ("api_literature_index", "ARXIV_ATOM", "ARXIV_ATOM", "p5@uni.edu"),
            ("javascript", "PDF_OCR", "PDF_OCR", "p6@uni.edu"),
        ]
        for idx, (plat, t_src, a_src, em) in enumerate(patterns, 1):
            aid = f"art-{idx}"
            pid = f"pdf-{idx}"
            mem.save_pdf_and_records(
                None,
                {"pdf_id": pid, "article_id": aid, "platform": plat},
                {
                    "article_id": aid,
                    "article_url": f"https://example.org/{plat}/{idx}",
                    "pdf_id": pid,
                    "platform": plat,
                    "title": f"Valid Paper {idx} on Mental Health",
                    "title_source": t_src,
                    "doi": f"10.1000/{plat}.{idx}",
                    "keyword": "mental health",
                    "emails": [em],
                },
                [
                    {"name": f"First Author {idx}", "author_order": 1, "source": a_src, "email": em, "email_match_source": a_src, "email_match_confidence": 0.95},
                    {"name": f"Second Author {idx}", "author_order": 2, "source": a_src},
                ],
                [{"source": t_src, "field": "title"}],
            )

        # Duplicate re-save with empty partial fields must NOT overwrite valid title/doi/keyword or duplicate authors.
        mem.save_pdf_and_records(
            None,
            {"pdf_id": "pdf-4", "article_id": "art-4", "platform": "medical_repository"},
            {"article_id": "art-4", "article_url": "https://example.org/medical_repository/4", "pdf_id": "pdf-4", "title": "", "doi": "", "keyword": ""},
            [
                {"name": "First Author 4", "author_order": 1, "source": "JATS_XML", "email": "p4@uni.edu"},
                {"name": "Second Author 4", "author_order": 2, "source": "JATS_XML"},
            ],
            [],
        )
        art4 = mem.get_document("articles", "art-4")
        self.assertEqual(art4["title"], "Valid Paper 4 on Mental Health")
        self.assertEqual(art4["doi"], "10.1000/medical_repository.4")
        self.assertEqual(art4["keyword"], "mental health")
        self.assertEqual(len(art4["author_ids"]), 2)

        rows = ecc.build_clean_rows(
            list(mem.collections["articles"].values()),
            list(mem.collections["authors"].values()),
            list(mem.collections["article_authors"].values()),
            use_local_pdfs=False,
        )
        self.assertEqual(len(rows), 12)  # 6 patterns x 2 authors each
        for row in rows:
            self.assertEqual(list(row.keys()), ecc.CSV_COLUMNS)
        self.assertEqual(len(ecc.CSV_COLUMNS), 11)
        by_url = {r["article_url"]: r for r in rows if r["author_order"] == 1}
        self.assertEqual(by_url["https://example.org/javascript/6"]["title_source"], "PDF_OCR")
        self.assertEqual(by_url["https://example.org/medical_repository/4"]["title_source"], "JATS_XML")
        self.assertEqual(by_url["https://example.org/api_literature_index/5"]["title_source"], "ARXIV_ATOM")

    def test_06_direct_pdf_skip_excludes_appendix(self):
        html = """
        <html><body><ul>
          <li>Main Research Article <a href="/vol1/p100.pdf">Full text PDF</a></li>
          <li>Appendix <a href="/vol1/p100-appendix.pdf">Appendix PDF</a></li>
        </ul></body></html>
        """
        entries = discover_direct_pdf_entries(BeautifulSoup(html, "lxml"), "https://example.org/archive.html")
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["pdf_url"].endswith("/p100.pdf"))


if __name__ == "__main__":
    unittest.main()
