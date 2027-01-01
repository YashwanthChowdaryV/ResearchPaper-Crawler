"""Write exact 11-column author CSVs, summary CSVs, and stage timing logs."""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

from app.bulk_validation.validation_config import (
    PAPER_DETAIL_COLUMNS,
    PATTERN_CSV_FILENAMES,
    PATTERN_ENGINE_MAP,
    PATTERN_VALIDATION_SUMMARY_COLUMNS,
    SITE_SUMMARY_COLUMNS,
    STAGE_TIMING_COLUMNS,
)
from export_clean_csv import CSV_COLUMNS


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_all_validation_outputs(
    output_dir: Path | str,
    classifications: list[dict[str, Any]],
    completed_results: list[dict[str, Any]],
) -> dict[str, Path]:
    """Write master CSV, 6 pattern CSVs, site summary, paper details, pattern summary, and stage timings."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    all_author_rows: list[dict[str, Any]] = []
    pattern_author_rows: dict[str, list[dict[str, Any]]] = {k: [] for k in PATTERN_ENGINE_MAP}
    site_summaries: list[dict[str, Any]] = []
    paper_details: list[dict[str, Any]] = []
    stage_events: list[dict[str, Any]] = []

    for res in sorted(completed_results, key=lambda r: (r.get("site_summary") or {}).get("site_id", "")):
        summary = res.get("site_summary") or {}
        pat = summary.get("pattern", "")
        site_summaries.append(summary)
        paper_details.extend(res.get("paper_details") or [])
        stage_events.extend(res.get("stage_events") or [])
        a_rows = res.get("author_rows") or []
        all_author_rows.extend(a_rows)
        if pat in pattern_author_rows:
            pattern_author_rows[pat].extend(a_rows)

    written: dict[str, Path] = {}
    written["all_sites_extracted_authors"] = _write_csv(
        out / "all_sites_extracted_authors.csv",
        list(CSV_COLUMNS),
        all_author_rows,
    )
    for pat, fname in PATTERN_CSV_FILENAMES.items():
        written[pat] = _write_csv(out / fname, list(CSV_COLUMNS), pattern_author_rows[pat])

    written["site_validation_summary"] = _write_csv(
        out / "site_validation_summary.csv",
        SITE_SUMMARY_COLUMNS,
        site_summaries,
    )
    written["paper_validation_details"] = _write_csv(
        out / "paper_validation_details.csv",
        PAPER_DETAIL_COLUMNS,
        paper_details,
    )
    written["stage_timings"] = _write_csv(
        out / "stage_timings.csv",
        STAGE_TIMING_COLUMNS,
        stage_events,
    )
    events_jsonl = out / "stage_events.jsonl"
    with open(events_jsonl, "w", encoding="utf-8") as fh:
        for ev in stage_events:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    written["stage_events_jsonl"] = events_jsonl

    assigned_counts = Counter(
        c["detected_pattern"] for c in classifications if c.get("detected_pattern") in PATTERN_ENGINE_MAP
    )
    pat_summary_rows: list[dict[str, Any]] = []
    for pat in PATTERN_ENGINE_MAP:
        tested = [s for s in site_summaries if s.get("pattern") == pat]
        pat_summary_rows.append({
            "pattern_name": pat,
            "total_websites_assigned": assigned_counts.get(pat, 0),
            "websites_tested": len(tested),
            "websites_with_full_extraction": sum(1 for s in tested if s.get("validation_status") == "FULL_EXTRACTION"),
            "websites_with_metadata_only": sum(1 for s in tested if s.get("validation_status") == "METADATA_ONLY"),
            "websites_partial_extraction": sum(1 for s in tested if s.get("validation_status") == "PARTIAL_EXTRACTION"),
            "websites_blocked_or_restricted": sum(1 for s in tested if s.get("validation_status") == "BLOCKED_OR_RESTRICTED"),
            "websites_no_matching_papers": sum(1 for s in tested if s.get("validation_status") == "NO_MATCHING_PAPERS"),
            "websites_unsupported": sum(1 for s in tested if s.get("validation_status") == "UNSUPPORTED_PLATFORM"),
            "websites_with_errors": sum(1 for s in tested if s.get("validation_status") == "FAILED"),
            "total_pdfs_processed": sum(int(s.get("pdfs_processed") or 0) for s in tested),
            "total_authors_extracted": sum(int(s.get("authors_extracted") or 0) for s in tested),
            "total_matched_author_emails": sum(int(s.get("matched_author_emails") or 0) for s in tested),
        })
    written["pattern_validation_summary"] = _write_csv(
        out / "pattern_validation_summary.csv",
        PATTERN_VALIDATION_SUMMARY_COLUMNS,
        pat_summary_rows,
    )
    return written
