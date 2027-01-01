
import hashlib
import ipaddress
import os
import time
import requests

from pathlib import Path
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import firebase_admin
from firebase_admin import credentials
from google.auth.transport.requests import Request

from app.config import settings
from app.author_merger import normalize_author_key, is_bad_title


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def resolve_firestore_emulator_base_url(
    emulator_host: str | None,
    project_id: str | None,
) -> str | None:
    """Validate opt-in ``FIRESTORE_EMULATOR_HOST`` and return an emulator REST base URL.

    Strictly restricts emulator routing to loopback hosts (``127.0.0.1``,
    ``localhost``, ``::1``) with an explicit port ``1..65535`` so production
    traffic can never be accidentally redirected. Returns ``None`` when unset.
    """
    raw = (emulator_host or "").strip()
    if not raw:
        return None
    if not project_id or not str(project_id).strip():
        raise ValueError("FIREBASE_PROJECT_ID must be set when FIRESTORE_EMULATOR_HOST is configured.")

    if "://" in raw:
        parsed = urlparse(raw)
        if parsed.scheme.lower() != "http":
            raise ValueError(f"FIRESTORE_EMULATOR_HOST must use plain http:// or host:port, got scheme '{parsed.scheme}'.")
        if parsed.username or parsed.password:
            raise ValueError("FIRESTORE_EMULATOR_HOST must not contain credentials.")
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError("FIRESTORE_EMULATOR_HOST must not contain a path, query, or fragment.")
        host = parsed.hostname
        port = parsed.port
    else:
        parsed = urlparse(f"http://{raw}")
        if parsed.username or parsed.password:
            raise ValueError("FIRESTORE_EMULATOR_HOST must not contain credentials.")
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError("FIRESTORE_EMULATOR_HOST must not contain a path, query, or fragment.")
        host = parsed.hostname
        port = parsed.port

    if not host or port is None or not (1 <= port <= 65535):
        raise ValueError(f"Invalid FIRESTORE_EMULATOR_HOST '{raw}'; expected loopback host:port.")

    host_norm = host.lower().strip("[]")
    is_loopback = host_norm in _LOOPBACK_HOSTS
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(host_norm).is_loopback
        except ValueError:
            is_loopback = False

    if not is_loopback:
        raise ValueError(
            f"Refusing non-loopback FIRESTORE_EMULATOR_HOST '{host}'. "
            "Only loopback emulator hosts (127.0.0.1, localhost, ::1) are allowed."
        )

    formatted_host = f"[{host_norm}]:{port}" if ":" in host_norm else f"{host_norm}:{port}"
    return (
        f"http://{formatted_host}/v1/projects/"
        f"{str(project_id).strip()}/databases/(default)/documents"
    )


class FirebaseStore:
    """Firestore stores article, author, PDF and evidence metadata; PDFs stay local."""

    def __init__(self):
        self.app = None
        self.initialized = False
        self.credentials = None
        self.project_id = None
        self.base_url = None
        self.session = None
        self.emulator_mode = False

    def initialize(self):
        if self.initialized:
            return

        if not settings.firebase_project_id:
            raise RuntimeError("Set FIREBASE_PROJECT_ID in .env.")

        emulator_url = resolve_firestore_emulator_base_url(
            os.environ.get("FIRESTORE_EMULATOR_HOST"),
            settings.firebase_project_id,
        )
        if emulator_url is not None:
            self.session = requests.Session()
            self.credentials = None
            self.project_id = settings.firebase_project_id
            self.base_url = emulator_url
            self.emulator_mode = True
            self.initialized = True
            return

        self.session = requests.Session()
        self.emulator_mode = False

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
        if self.emulator_mode:
            return {"Content-Type": "application/json"}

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

        retryable_statuses = {429, 500, 502, 503, 504}
        auth_refreshed = False

        for attempt in range(4):
            try:
                response = self.session.patch(
                    url,
                    headers=self._headers(),
                    json={"fields": fields},
                    timeout=30,
                )

                # Refresh authentication once if the token is rejected.
                if response.status_code == 401 and not auth_refreshed and not self.emulator_mode:
                    self.credentials.refresh(Request())
                    auth_refreshed = True
                    continue

                # Retry temporary Firestore/server errors.
                if response.status_code in retryable_statuses:
                    if attempt < 3:
                        time.sleep(2 ** attempt)
                        continue

                response.raise_for_status()
                return response.json()

            except (
                requests.exceptions.Timeout,
                requests.exceptions.ConnectionError,
            ):
                if attempt >= 3:
                    raise

                time.sleep(2 ** attempt)

        raise RuntimeError(
            f"Firestore write failed after retries: "
            f"{collection}/{document_id}"
        )

    def save_job(self, job: dict[str, Any]):
        self._save_document("crawl_jobs", job["job_id"], job)

    def save_journal(self, journal_id: str, data: dict[str, Any]):
        self._save_document("journals", journal_id, data)

    @staticmethod
    def _make_author_id(author: dict, article_id: str, index: int) -> str:
        """Deterministic author ID keyed ONLY on (article_id, normalized_name).

        Excludes email and author_order so re-crawls update the same author
        document idempotently instead of creating duplicate records.
        """
        name = str(
            author.get("name") or author.get("author_name") or ""
        ).strip()
        norm_key = normalize_author_key(name) or name.casefold()
        identity = f"{article_id}|{norm_key}"
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def get_document(self, collection: str, document_id: str):
        self.initialize()
        url = f"{self.base_url}/{collection}/{document_id}"
        retryable_statuses = {429, 500, 502, 503, 504}
        auth_refreshed = False
        for attempt in range(3):
            try:
                response = self.session.get(url, headers=self._headers(), timeout=30)
                if response.status_code == 404:
                    return None
                if response.status_code == 401 and not auth_refreshed and not self.emulator_mode:
                    self.credentials.refresh(Request())
                    auth_refreshed = True
                    continue
                if response.status_code in retryable_statuses and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                response.raise_for_status()
                fields = response.json().get("fields", {})
                return {
                    key: self._decode_firestore_value(value)
                    for key, value in fields.items()
                }
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                if attempt >= 2:
                    raise
                time.sleep(2 ** attempt)
        return None

    def find_article_by_doi(self, doi: str | None) -> dict[str, Any] | None:
        """Read-only lookup for an existing article matching a normalized DOI.

        Uses Firestore REST ``runQuery``. Gracefully returns ``None`` if no
        match exists or if the query fails so callers can proceed safely.
        """
        if not doi:
            return None
        normalized = str(doi).strip().lower()
        if not normalized.startswith("10."):
            return None
        try:
            self.initialize()
            query_url = f"{self.base_url}:runQuery"
            payload = {
                "structuredQuery": {
                    "from": [{"collectionId": "articles"}],
                    "where": {
                        "fieldFilter": {
                            "field": {"fieldPath": "doi"},
                            "op": "EQUAL",
                            "value": {"stringValue": normalized},
                        }
                    },
                    "limit": 1,
                }
            }
            response = self.session.post(
                query_url,
                headers=self._headers(),
                json=payload,
                timeout=15,
            )
            if response.status_code != 200:
                return None
            for row in response.json() or []:
                doc = row.get("document")
                if not doc:
                    continue
                fields = doc.get("fields", {})
                decoded = {
                    key: self._decode_firestore_value(value)
                    for key, value in fields.items()
                }
                decoded.setdefault("article_id", doc["name"].rsplit("/", 1)[-1])
                return decoded
        except Exception:
            return None
        return None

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

        # PDFs remain on the local machine; metadata-only records carry null local_path.
        if pdf_path is None:
            pdf_record["storage_status"] = "METADATA_ONLY"
            pdf_record["local_path"] = None
        else:
            pdf_record["storage_status"] = "LOCAL_ONLY"
            pdf_record["local_path"] = str(pdf_path)
        pdf_record["storage_path"] = None
        pdf_record["storage_uri"] = None

        # Save PDF metadata.
        self._save_document(
            "pdf_documents",
            pdf_record["pdf_id"],
            pdf_record,
        )

        # Save article metadata without clobbering good existing fields with
        # empty/weaker values.
        try:
            existing_article = self.get_document("articles", article["article_id"])
        except Exception:
            existing_article = None

        if existing_article:
            for field_name in (
                "title",
                "title_source",
                "author_source",
                "doi",
                "keyword",
                "publication_year",
                "document_type",
                "corresponding_author",
                "corresponding_email",
            ):
                new_val = article.get(field_name)
                old_val = existing_article.get(field_name)
                if (new_val is None or new_val == "") and old_val:
                    article[field_name] = old_val
                elif field_name == "title" and new_val and old_val and is_bad_title(new_val) and not is_bad_title(old_val):
                    article["title"] = old_val
                    article["title_source"] = existing_article.get("title_source")

        # Save authors and article-author relationships idempotently.
        author_ids: list[str] = []
        seen_author_ids: set[str] = set()
        for index, original_author in enumerate(authors or []):
            author = dict(original_author)

            author_id = author.get("author_id") or self._make_author_id(
                author,
                article["article_id"],
                index,
            )
            author_id = str(author_id)
            if author_id in seen_author_ids:
                continue
            seen_author_ids.add(author_id)
            author_ids.append(author_id)

            author["author_id"] = author_id

            if not author.get("article_id"):
                author["article_id"] = article["article_id"]
            if not author.get("author_order"):
                author["author_order"] = index + 1

            self._save_document(
                "authors",
                author["author_id"],
                author,
            )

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

        article["author_ids"] = author_ids
        self._save_document(
            "articles",
            article["article_id"],
            article,
        )

        # Save extracted evidence.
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
                "evidence",
                evidence_id,
                evidence_data,
            )

    def update_job(self, job_id: str, updates: dict):
        updates = dict(updates)

        updates["updated_at"] = datetime.now(
            timezone.utc
        ).isoformat()

        self._save_document(
            "crawl_jobs",
            job_id,
            updates,
        )


    @staticmethod
    def _decode_firestore_value(value):
        if "stringValue" in value:
            return value["stringValue"]
        if "integerValue" in value:
            return int(value["integerValue"])
        if "doubleValue" in value:
            return float(value["doubleValue"])
        if "booleanValue" in value:
            return value["booleanValue"]
        if "nullValue" in value:
            return None
        if "timestampValue" in value:
            return value["timestampValue"]
        if "mapValue" in value:
            return {
                key: FirebaseStore._decode_firestore_value(item)
                for key, item in value["mapValue"].get("fields", {}).items()
            }
        if "arrayValue" in value:
            return [
                FirebaseStore._decode_firestore_value(item)
                for item in value["arrayValue"].get("values", [])
            ]
        return None

    def get_job(self, job_id: str):
        self.initialize()

        url = f"{self.base_url}/crawl_jobs/{job_id}"
        response = self.session.get(
            url,
            headers=self._headers(),
            timeout=30,
        )

        if response.status_code == 404:
            return None

        response.raise_for_status()
        fields = response.json().get("fields", {})

        return {
            key: self._decode_firestore_value(value)
            for key, value in fields.items()
        }
store = FirebaseStore()
