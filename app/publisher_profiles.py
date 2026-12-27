"""Lock-safe atomic JSON profile store for publisher platforms.

Windows-safe exclusive locking (``msvcrt.locking`` on a companion ``.lock``
file) + temp-file ``fsync`` + ``os.replace``. All observations start as
``status = "candidate"`` and are never auto-promoted to production rules.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

DEFAULT_PUBLISHER_PROFILE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "publisher_profiles.json"
)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _exclusive_file_lock(lock_path: Path, timeout_seconds: float = 10.0):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+b")
    start = time.monotonic()
    acquired = False
    try:
        while True:
            try:
                if sys.platform == "win32":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if (time.monotonic() - start) >= timeout_seconds:
                    raise TimeoutError(f"Lock timeout on {lock_path}")
                time.sleep(0.05)
        yield
    finally:
        if acquired:
            try:
                if sys.platform == "win32":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


class PublisherProfileStore:
    """Multi-process-safe JSON store for reusable publisher site profiles."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else DEFAULT_PUBLISHER_PROFILE_PATH
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")

    def _read_unlocked(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema_version": 1, "updated_at": _utcnow(), "profiles": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
                return {"schema_version": 1, "updated_at": _utcnow(), "profiles": {}}
            return data
        except (OSError, json.JSONDecodeError):
            return {"schema_version": 1, "updated_at": _utcnow(), "profiles": {}}

    def _write_atomic_unlocked(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data["updated_at"] = _utcnow()
        payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".publisher_profiles_",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def load(self) -> dict[str, Any]:
        with _exclusive_file_lock(self.lock_path):
            return self._read_unlocked()

    def record_observation(
        self,
        url: str,
        platform: str | None,
        title_source: str | None = None,
        author_source: str | None = None,
        email_source: str | None = None,
        succeeded: bool = False,
        failure_category: str | None = None,
    ) -> dict[str, Any]:
        host = urlparse(url or "").netloc.lower().strip()
        if not host:
            return {}
        key = f"host:{host}"
        with _exclusive_file_lock(self.lock_path):
            data = self._read_unlocked()
            entry = data["profiles"].get(key) or {
                "profile_key": key,
                "status": "candidate",
                "platform": (platform or "UNKNOWN").upper(),
                "observations": 0,
                "successes": 0,
                "failures": 0,
                "winning_strategies": {"title_source": {}, "author_source": {}, "email_source": {}},
                "failure_categories": {},
                "created_at": _utcnow(),
            }
            entry["observations"] = int(entry.get("observations", 0)) + 1
            if succeeded:
                entry["successes"] = int(entry.get("successes", 0)) + 1
            else:
                entry["failures"] = int(entry.get("failures", 0)) + 1
            for field, val in (
                ("title_source", title_source),
                ("author_source", author_source),
                ("email_source", email_source),
            ):
                if val:
                    b = entry.setdefault("winning_strategies", {}).setdefault(field, {})
                    b[val] = int(b.get(val, 0)) + 1
            if failure_category:
                fb = entry.setdefault("failure_categories", {})
                fb[failure_category] = int(fb.get(failure_category, 0)) + 1
            entry["last_seen_at"] = _utcnow()
            if entry.get("status") != "validated":
                entry["status"] = "candidate"
            data["profiles"][key] = entry
            self._write_atomic_unlocked(data)
            return dict(entry)

    def get_validated_profile(self, url: str) -> dict[str, Any] | None:
        host = urlparse(url or "").netloc.lower().strip()
        with _exclusive_file_lock(self.lock_path):
            entry = self._read_unlocked().get("profiles", {}).get(f"host:{host}")
            if entry and entry.get("status") == "validated":
                return dict(entry)
            return None

    def validate_profile(self, profile_key: str, validated_by: str = "manual_review") -> dict[str, Any] | None:
        with _exclusive_file_lock(self.lock_path):
            data = self._read_unlocked()
            entry = data["profiles"].get(profile_key)
            if not entry:
                return None
            entry["status"] = "validated"
            entry["validated_at"] = _utcnow()
            entry["validated_by"] = validated_by
            self._write_atomic_unlocked(data)
            return dict(entry)


default_publisher_profile_store = PublisherProfileStore()
