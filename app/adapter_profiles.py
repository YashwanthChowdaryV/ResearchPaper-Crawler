"""Reusable, lock-safe OJS adapter profile store (Automatic Adapter Learning).

Design safeguards:
  - Uses exclusive file locking (``msvcrt.locking`` on Windows) on a companion
    ``.lock`` file so concurrent worker processes cannot corrupt the profile store.
  - Writes atomically via a temporary file in the same directory + ``os.replace``.
  - Every learned observation starts with ``status = "candidate"``.
  - ``get_validated_profile()`` ONLY returns profiles with ``status == "validated"``,
    so unvalidated observations NEVER influence production extraction decisions.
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

DEFAULT_PROFILE_PATH = Path(__file__).resolve().parent.parent / "data" / "adapter_profiles.json"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _host_key(url: str) -> str:
    return urlparse(url or "").netloc.lower().strip()


def _archetype_key(platform: str | None, ojs_major: int | None) -> str:
    plat = (platform or "UNKNOWN").upper()
    maj = str(ojs_major) if ojs_major is not None else "any"
    return f"archetype:{plat}:v{maj}"


def _empty_store() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": _utcnow(),
        "profiles": {},
    }


@contextmanager
def _exclusive_file_lock(lock_path: Path, timeout_seconds: float = 10.0):
    """Acquire an exclusive OS file lock on ``lock_path`` with bounded retries."""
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
                    raise TimeoutError(f"Could not acquire lock on {lock_path} within {timeout_seconds}s")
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


class AdapterProfileStore:
    """Thread- and multi-process-safe JSON store for OJS site-pattern profiles."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else DEFAULT_PROFILE_PATH
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")

    def _read_unlocked(self) -> dict[str, Any]:
        if not self.path.is_file():
            return _empty_store()
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw) if raw.strip() else _empty_store()
            if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
                return _empty_store()
            return data
        except (OSError, json.JSONDecodeError):
            return _empty_store()

    def _write_atomic_unlocked(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data["updated_at"] = _utcnow()
        payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".adapter_profiles_",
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
        ojs_major: int | None = None,
        ojs_version: str | None = None,
        title_source: str | None = None,
        author_source: str | None = None,
        email_source: str | None = None,
        archive_pattern: str | None = None,
        pdf_strategy: str | None = None,
        succeeded: bool = False,
        failure_category: str | None = None,
    ) -> dict[str, Any]:
        """Record an extraction observation without auto-promoting to validated."""
        host = _host_key(url)
        if not host:
            return {}
        arch_key = _archetype_key(platform, ojs_major)

        with _exclusive_file_lock(self.lock_path):
            data = self._read_unlocked()
            profiles = data["profiles"]

            def _update_entry(key: str, is_host: bool) -> dict[str, Any]:
                entry = profiles.get(key) or {
                    "profile_key": key,
                    "scope": "host" if is_host else "archetype",
                    "status": "candidate",  # Never auto-promoted to "validated".
                    "platform": (platform or "UNKNOWN").upper(),
                    "ojs_major": ojs_major,
                    "ojs_version": ojs_version,
                    "observations": 0,
                    "successes": 0,
                    "failures": 0,
                    "winning_strategies": {
                        "title_source": {},
                        "author_source": {},
                        "email_source": {},
                        "archive_pattern": {},
                        "pdf_strategy": {},
                    },
                    "failure_categories": {},
                    "created_at": _utcnow(),
                }
                entry["platform"] = (platform or entry.get("platform") or "UNKNOWN").upper()
                if ojs_major is not None:
                    entry["ojs_major"] = ojs_major
                if ojs_version:
                    entry["ojs_version"] = ojs_version
                entry["observations"] = int(entry.get("observations", 0)) + 1
                if succeeded:
                    entry["successes"] = int(entry.get("successes", 0)) + 1
                else:
                    entry["failures"] = int(entry.get("failures", 0)) + 1

                strats = entry.setdefault("winning_strategies", {})
                for field, value in (
                    ("title_source", title_source),
                    ("author_source", author_source),
                    ("email_source", email_source),
                    ("archive_pattern", archive_pattern),
                    ("pdf_strategy", pdf_strategy),
                ):
                    if value:
                        bucket = strats.setdefault(field, {})
                        bucket[value] = int(bucket.get(value, 0)) + 1

                if failure_category:
                    fc_bucket = entry.setdefault("failure_categories", {})
                    fc_bucket[failure_category] = int(fc_bucket.get(failure_category, 0)) + 1

                entry["last_seen_at"] = _utcnow()
                # Preserve existing status if explicitly validated; otherwise keep candidate.
                if entry.get("status") != "validated":
                    entry["status"] = "candidate"
                profiles[key] = entry
                return entry

            host_entry = _update_entry(f"host:{host}", is_host=True)
            _update_entry(arch_key, is_host=False)
            self._write_atomic_unlocked(data)
            return dict(host_entry)

    def validate_profile(self, profile_key: str, validated_by: str = "manual_review") -> dict[str, Any] | None:
        """Explicitly promote a candidate profile to ``validated`` status."""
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

    def get_validated_profile(
        self,
        url: str,
        platform: str | None = None,
        ojs_major: int | None = None,
    ) -> dict[str, Any] | None:
        """Return a validated profile ONLY; candidate profiles always return None."""
        host = _host_key(url)
        arch_key = _archetype_key(platform, ojs_major)
        with _exclusive_file_lock(self.lock_path):
            profiles = self._read_unlocked().get("profiles", {})
            for key in (f"host:{host}", arch_key):
                entry = profiles.get(key)
                if entry and entry.get("status") == "validated":
                    return dict(entry)
            return None

    def get_profile_stats(self) -> dict[str, Any]:
        with _exclusive_file_lock(self.lock_path):
            profiles = self._read_unlocked().get("profiles", {})
            return {
                "total_profiles": len(profiles),
                "validated_profiles": sum(1 for p in profiles.values() if p.get("status") == "validated"),
                "candidate_profiles": sum(1 for p in profiles.values() if p.get("status") != "validated"),
            }


default_adapter_store = AdapterProfileStore()
