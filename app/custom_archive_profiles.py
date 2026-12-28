"""Custom HTML/PHP archive profile store.

Reuses ``app.adapter_profiles.AdapterProfileStore`` so Windows file locking
(``msvcrt.locking``) and atomic temp-file replacement are never duplicated.
All learned observations remain ``status = "candidate"`` until explicitly promoted.
"""
from __future__ import annotations

from pathlib import Path

from app.adapter_profiles import AdapterProfileStore

DEFAULT_CUSTOM_ARCHIVE_PROFILE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "custom_archive_profiles.json"
)

default_custom_archive_profile_store = AdapterProfileStore(DEFAULT_CUSTOM_ARCHIVE_PROFILE_PATH)
