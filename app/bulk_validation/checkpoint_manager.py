"""Atomic Windows-safe checkpoint manager for resumable bulk validation campaigns."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(prefix=".ckpt_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def derive_checkpoint_state(summary: dict[str, Any]) -> str:
    """Map site validation summary into an explicit resumable checkpoint state."""
    vstatus = str(summary.get("validation_status") or "").upper()
    reason = str(summary.get("failure_reason") or "").upper()
    proc = int(summary.get("pdfs_processed") or 0)
    if "TIMEOUT" in reason:
        return "PARTIAL" if proc > 0 else "TIMED_OUT"
    if vstatus == "BLOCKED_OR_RESTRICTED":
        return "BLOCKED"
    if vstatus == "FAILED":
        return "FAILED"
    if vstatus == "NEEDS_REVIEW":
        return "NEEDS_REVIEW"
    if vstatus == "PARTIAL_EXTRACTION":
        return "PARTIAL"
    if vstatus in ("FULL_EXTRACTION", "METADATA_ONLY", "NO_MATCHING_PAPERS", "UNSUPPORTED_PLATFORM"):
        return "COMPLETED"
    return "FAILED"


class CheckpointManager:
    """Stores compact index in ``checkpoint.json`` and full payloads per site."""

    def __init__(self, output_dir: Path | str):
        self.output_dir = Path(output_dir)
        self.sites_dir = self.output_dir / "sites"
        self.index_path = self.output_dir / "checkpoint.json"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.sites_dir.mkdir(parents=True, exist_ok=True)
        self.index: dict[str, Any] = self._load_index()

    def _load_index(self) -> dict[str, Any]:
        if not self.index_path.is_file():
            return {"schema_version": 2, "updated_at": _utcnow(), "completed": {}}
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8") or "{}")
            if not isinstance(data.get("completed"), dict):
                data["completed"] = {}
            return data
        except (OSError, json.JSONDecodeError):
            return {"schema_version": 2, "updated_at": _utcnow(), "completed": {}}

    def get_status(self, site_id: str) -> str | None:
        entry = self.index["completed"].get(site_id)
        return entry.get("validation_status") if isinstance(entry, dict) else None

    def get_checkpoint_state(self, site_id: str) -> str:
        entry = self.index["completed"].get(site_id)
        if not isinstance(entry, dict):
            return "NOT_STARTED"
        return entry.get("checkpoint_state") or derive_checkpoint_state(entry)

    def is_completed(self, site_id: str, retry_failed: bool = False) -> bool:
        entry = self.index["completed"].get(site_id)
        if not entry:
            return False
        state = self.get_checkpoint_state(site_id)
        if retry_failed and state in ("FAILED", "TIMED_OUT"):
            return False
        return (self.sites_dir / f"{site_id}.json").is_file()

    def save_partial_milestone(self, site_id: str, partial_payload: dict[str, Any]) -> None:
        """Persist mid-site milestone atomically so timeouts never lose processed papers."""
        partial_file = self.sites_dir / f"{site_id}.partial.json"
        _atomic_write_json(partial_file, partial_payload)

    def save_site_result(self, site_id: str, payload: dict[str, Any]) -> None:
        site_file = self.sites_dir / f"{site_id}.json"
        _atomic_write_json(site_file, payload)
        partial_file = self.sites_dir / f"{site_id}.partial.json"
        if partial_file.is_file():
            try:
                partial_file.unlink()
            except OSError:
                pass
        summary = payload.get("site_summary") or {}
        ckpt_state = derive_checkpoint_state(summary)
        self.index["schema_version"] = 2
        self.index["completed"][site_id] = {
            "validation_status": summary.get("validation_status", "FAILED"),
            "checkpoint_state": ckpt_state,
            "pattern": summary.get("pattern", ""),
            "engine": summary.get("engine", ""),
            "pdfs_processed": summary.get("pdfs_processed", 0),
            "failure_reason": summary.get("failure_reason", ""),
            "completed_at": _utcnow(),
        }
        self.index["updated_at"] = _utcnow()
        _atomic_write_json(self.index_path, self.index)

    def load_all_results(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for site_id in sorted(self.index["completed"].keys()):
            site_file = self.sites_dir / f"{site_id}.json"
            if not site_file.is_file():
                continue
            try:
                results.append(json.loads(site_file.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return results
