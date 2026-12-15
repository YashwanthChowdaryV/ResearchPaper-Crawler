
import hashlib
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

import firebase_admin
from firebase_admin import credentials
from google.auth.transport.requests import Request

from app.config import settings


class FirebaseStore:
    """Firestore stores article, author, PDF and evidence metadata; PDFs stay local."""

    def __init__(self):
        self.app = None
        self.initialized = False
        self.credentials = None
        self.project_id = None
        self.base_url = None
        self.session = None

    def initialize(self):
        if self.initialized:
            return

        if not settings.firebase_project_id:
            raise RuntimeError("Set FIREBASE_PROJECT_ID in .env.")

        import requests

        self.session = requests.Session()

        try:
            self.app = firebase_admin.get_app()
        except ValueError:
            if settings.google_application_credentials:
                cred = credentials.Certificate(
                    settings.google_application_credentials
                )
            else:
                cred = credentials.ApplicationDefault()

            options = {"projectId": settings.firebase_project_id}
            if settings.firebase_database_url:
                options["databaseURL"] = settings.firebase_database_url

            self.app = firebase_admin.initialize_app(cred, options)

        self.credentials = self.app.credential.get_credential()
        self.credentials.refresh(Request())

        self.project_id = settings.firebase_project_id
        self.base_url = (
            f"https://firestore.googleapis.com/v1/projects/"
            f"{self.project_id}/databases/(default)/documents"
        )
        self.initialized = True

    def _headers(self):
        if not self.credentials.valid:
            self.credentials.refresh(Request())

        return {
            "Authorization": f"Bearer {self.credentials.token}",
            "Content-Type": "application/json",
        }

    def _encode(self, value):
        if value is None:
            return {"nullValue": None}
        if isinstance(value, bool):
            return {"booleanValue": value}
        if isinstance(value, int):
            return {"integerValue": str(value)}
        if isinstance(value, float):
            return {"doubleValue": value}
        if isinstance(value, str):
            return {"stringValue": value}
        if isinstance(value, dict):
            return {
                "mapValue": {
                    "fields": {
                        str(key): self._encode(item)
                        for key, item in value.items()
                    }
                }
            }
        if isinstance(value, list):
            return {
                "arrayValue": {
                    "values": [self._encode(item) for item in value]
                }
            }
        return {"stringValue": str(value)}

    def _save_document(self, collection, document_id, data):
        self.initialize()

        url = f"{self.base_url}/{collection}/{document_id}"
        fields = {
            key: self._encode(value)
            for key, value in data.items()
        }

        response = self.session.patch(
            url,
            headers=self._headers(),
            json={"fields": fields},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    def save_job(self, job: dict[str, Any]):
        self._save_document("crawl_jobs", job["job_id"], job)

    def save_journal(self, journal_id: str, data: dict[str, Any]):
        self._save_document("journals", journal_id, data)

    @staticmethod
    def _make_author_id(author: dict, article_id: str, index: int) -> str:
        name = str(author.get("name") or author.get("author_name") or "").strip()
        email = str(author.get("email") or "").strip().lower()
        order = author.get("author_order", index + 1)

        identity = f"{article_id}|{email or name.casefold()}|{order}"

        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def save_pdf_and_records(
        self,
        pdf_path: Path,
        pdf_record: dict,
        article: dict,
        authors: list[dict],
        evidence: list[dict],
    ):
        """Persist PDF, article, author-name/email and evidence records."""
        self.initialize()

        pdf_record = dict(pdf_record)
        article = dict(article)

        pdf_record["storage_status"] = "LOCAL_ONLY"
        pdf_record["local_path"] = str(pdf_path)
        pdf_record["storage_path"] = None
        pdf_record["storage_uri"] = None

        self._save_document(
            "pdf_documents", pdf_record["pdf_id"], pdf_record
        )

        self._save_document(
            "articles", article["article_id"], article
        )

        for index, original_author in enumerate(authors or []):
            author = dict(original_author)

            author_id = author.get("author_id") or self._make_author_id(
                author, article["article_id"], index
            )
            author["author_id"] = str(author_id)

            author.setdefault("article_id", article["article_id"])
            author.setdefault("author_order", index + 1)

            self._save_document("authors", author["author_id"], author)

            link_id = (
                f"{article['article_id']}_{author['author_id']}"
            )

            self._save_document(
                "article_authors",
                link_id,
                {
                    "article_id": article["article_id"],
                    "author_id": author["author_id"],
                    "author_order": author.get("author_order"),
                    "email": author.get("email"),
                },
            )

        for index, item in enumerate(evidence or []):
            evidence_id = f"{pdf_record['pdf_id']}_{index}"

            if isinstance(item, dict):
                evidence_data = dict(item)
            else:
                evidence_data = {
                    "content": str(item),
                    "source": "unknown",
                }

            evidence_data["evidence_id"] = evidence_id

            self._save_document(
                "evidence", evidence_id, evidence_data
            )

    def update_job(self, job_id: str, updates: dict):
        updates = dict(updates)
        updates["updated_at"] = datetime.now(timezone.utc).isoformat()

        self._save_document("crawl_jobs", job_id, updates)


store = FirebaseStore()
