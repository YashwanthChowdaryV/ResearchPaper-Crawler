"""Build master deduplicated site inventory CSV with full workbook traceability."""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.bulk_validation.validation_config import INVENTORY_COLUMNS, TEST_KEYWORD


def _host_key(url: str) -> str:
    return (urlparse(url or "").netloc or "").lower().removeprefix("www.")


def build_site_inventory(
    raw_rows: list[dict[str, Any]],
    keyword: str = TEST_KEYWORD,
) -> list[dict[str, Any]]:
    """Assign stable ``site_id`` values and mark duplicates without discarding rows."""
    seen_norm_url: dict[str, str] = {}
    host_counts = Counter(_host_key(r["normalized_url"]) for r in raw_rows if r.get("normalized_url"))
    inventory: list[dict[str, Any]] = []

    for idx, row in enumerate(raw_rows, 1):
        site_id = f"SITE_{idx:03d}"
        norm_url = row.get("normalized_url") or ""
        notes_parts = [row.get("notes", "")] if row.get("notes") else []
        inv_status = row.get("inventory_status") or "ACTIVE"

        if norm_url:
            if norm_url in seen_norm_url:
                inv_status = "DUPLICATE_URL"
                notes_parts.append(f"duplicate_of={seen_norm_url[norm_url]}")
            else:
                seen_norm_url[norm_url] = site_id
            host = _host_key(norm_url)
            if host and host_counts[host] > 1:
                notes_parts.append(f"shared_host={host}({host_counts[host]}_entries)")

        if norm_url.lower().endswith(".pdf"):
            notes_parts.append("direct_pdf_url")
            if inv_status == "ACTIVE":
                inv_status = "DIRECT_PDF_LINK"

        inventory.append({
            "site_id": site_id,
            "source_workbook": row.get("source_workbook", ""),
            "source_sheet": row.get("source_sheet", ""),
            "source_row": row.get("source_row", ""),
            "site_name": row.get("site_name", ""),
            "original_url": row.get("original_url", ""),
            "normalized_url": norm_url,
            "existing_pattern": row.get("existing_pattern", ""),
            "detected_pattern": "",
            "assigned_engine": "",
            "keyword": keyword or row.get("row_keyword", ""),
            "inventory_status": inv_status,
            "notes": "; ".join(p for p in notes_parts if p),
        })
    return inventory


def write_inventory_csv(inventory: list[dict[str, Any]], output_path: Path | str) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=INVENTORY_COLUMNS)
        writer.writeheader()
        writer.writerows(inventory)
    return out
