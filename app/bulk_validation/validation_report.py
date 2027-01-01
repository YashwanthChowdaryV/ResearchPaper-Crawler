"""Generate honest Markdown validation report strictly from actual campaign outputs."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.bulk_validation.validation_config import PATTERN_ENGINE_MAP


def write_validation_report(
    output_dir: Path | str,
    keyword: str,
    max_pdfs_per_site: int,
    inventory: list[dict[str, Any]],
    classifications: list[dict[str, Any]],
    completed_results: list[dict[str, Any]],
    written_csvs: dict[str, Path],
) -> Path:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "100plus_medical_sites_validation_report.md"

    summaries = [r.get("site_summary") or {} for r in completed_results]
    paper_details = [p for r in completed_results for p in (r.get("paper_details") or [])]
    author_rows = [a for r in completed_results for a in (r.get("author_rows") or [])]

    unique_urls = {i["normalized_url"] for i in inventory if i.get("normalized_url")}
    dupes = sum(1 for i in inventory if i.get("inventory_status") == "DUPLICATE_URL")
    assigned_counts = Counter(c["detected_pattern"] for c in classifications)
    tested_ids = {s.get("site_id") for s in summaries}
    eligible_ids = {
        c["site_id"] for c in classifications if c.get("assigned_engine")
    }
    untested_eligible = sorted(eligible_ids - tested_ids)

    total_eligible_pdfs = sum(int(s.get("eligible_pdf_count") or 0) for s in summaries)
    total_selected = sum(int(s.get("pdfs_selected") or 0) for s in summaries)
    total_downloaded = sum(int(s.get("pdfs_downloaded") or 0) for s in summaries)
    total_processed = sum(int(s.get("pdfs_processed") or 0) for s in summaries)
    avg_processed = (total_processed / len(summaries)) if summaries else 0.0

    total_titles = sum(1 for p in paper_details if p.get("title_extraction_status") == "OK")
    total_authors = sum(int(s.get("authors_extracted") or 0) for s in summaries)
    total_matched_emails = sum(int(s.get("matched_author_emails") or 0) for s in summaries)
    total_unassigned_emails = sum(int(s.get("unassigned_emails") or 0) for s in summaries)
    status_counts = Counter(s.get("validation_status") or "UNKNOWN" for s in summaries)
    method_counts = Counter(p.get("extraction_method") or "NONE" for p in paper_details)

    lines: list[str] = [
        "# 100+ Medical Research Website Live Validation Report",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).isoformat()}",
        f"- **Keyword:** `{keyword}`",
        f"- **Max PDFs per site:** `{max_pdfs_per_site}`",
        "- **Firestore writes:** `0` (`NullFirestoreStore` + `persist_to_firestore=False`)",
        "- **Primary CSV schema:** Exact 11-column `export_clean_csv.CSV_COLUMNS` preserved across master and pattern CSVs.",
        "",
        "## 1. Overall Website Coverage",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Total rows found across Excel workbooks | {len(inventory)} |",
        f"| Unique normalized URLs | {len(unique_urls)} |",
        f"| Duplicate URLs preserved in inventory | {dupes} |",
        f"| Sites classified into the 6 engines | {len(eligible_ids)} |",
        f"| Sites unclassified / needs review | {assigned_counts.get('UNCLASSIFIED', 0) + assigned_counts.get('NEEDS_REVIEW', 0)} |",
        f"| Websites tested live | {len(summaries)} |",
        f"| Eligible websites remaining untested | {len(untested_eligible)} |",
        "",
        "## 2. PDF & Extraction Quality Totals",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Total eligible PDFs discovered | {total_eligible_pdfs} |",
        f"| Total PDFs selected (capped at {max_pdfs_per_site}/site) | {total_selected} |",
        f"| Total PDFs downloaded | {total_downloaded} |",
        f"| Total papers/PDFs processed | {total_processed} |",
        f"| Average processed per tested website | {avg_processed:.2f} |",
        f"| Papers with valid title | {total_titles} |",
        f"| Author-level CSV rows | {len(author_rows)} |",
        f"| Authors extracted | {total_authors} |",
        f"| Matched author emails | {total_matched_emails} |",
        f"| Unassigned article emails | {total_unassigned_emails} |",
        "",
        "### Site Validation Status Breakdown",
        "",
        "| Status | Websites |",
        "|---|---:|",
    ]
    for st in (
        "FULL_EXTRACTION",
        "METADATA_ONLY",
        "PARTIAL_EXTRACTION",
        "NO_MATCHING_PAPERS",
        "BLOCKED_OR_RESTRICTED",
        "UNSUPPORTED_PLATFORM",
        "FAILED",
        "NEEDS_REVIEW",
    ):
        lines.append(f"| `{st}` | {status_counts.get(st, 0)} |")

    lines.extend([
        "",
        "### Extraction Method Breakdown (Direct vs Official Fallbacks)",
        "",
        "| Method | Papers |",
        "|---|---:|",
    ])
    for meth, cnt in sorted(method_counts.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f"| `{meth}` | {cnt} |")

    lines.extend([
        "",
        "## 3. Pattern-by-Pattern Summary",
        "",
        "| Pattern | Assigned | Tested | Full | Metadata-Only | Partial | Blocked | No Match | Failed | PDFs Proc. | Authors | Matched Emails |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for pat in PATTERN_ENGINE_MAP:
        ps = [s for s in summaries if s.get("pattern") == pat]
        lines.append(
            f"| `{pat}` | {assigned_counts.get(pat, 0)} | {len(ps)} | "
            f"{sum(1 for s in ps if s.get('validation_status') == 'FULL_EXTRACTION')} | "
            f"{sum(1 for s in ps if s.get('validation_status') == 'METADATA_ONLY')} | "
            f"{sum(1 for s in ps if s.get('validation_status') == 'PARTIAL_EXTRACTION')} | "
            f"{sum(1 for s in ps if s.get('validation_status') == 'BLOCKED_OR_RESTRICTED')} | "
            f"{sum(1 for s in ps if s.get('validation_status') == 'NO_MATCHING_PAPERS')} | "
            f"{sum(1 for s in ps if s.get('validation_status') == 'FAILED')} | "
            f"{sum(int(s.get('pdfs_processed') or 0) for s in ps)} | "
            f"{sum(int(s.get('authors_extracted') or 0) for s in ps)} | "
            f"{sum(int(s.get('matched_author_emails') or 0) for s in ps)} |"
        )

    lines.extend([
        "",
        "## 4. Website-Level Results",
        "",
        "| Site ID | Site | Pattern | Status | Disc. | DL | Proc. | Authors | Matched Emails | Direct Access | Fallback | Time (s) | Reason |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---|---|---:|---|",
    ])
    for s in sorted(summaries, key=lambda x: x.get("site_id", "")):
        reason = str(s.get("failure_reason") or "").replace("|", "/")[:80]
        lines.append(
            f"| {s.get('site_id')} | {s.get('site_name')} | `{s.get('pattern')}` | "
            f"`{s.get('validation_status')}` | {s.get('discovered_articles', 0)} | "
            f"{s.get('pdfs_downloaded', 0)} | {s.get('pdfs_processed', 0)} | "
            f"{s.get('authors_extracted', 0)} | {s.get('matched_author_emails', 0)} | "
            f"`{s.get('direct_access_status')}` | `{s.get('fallback_used')}` | "
            f"{s.get('execution_time_seconds', 0)} | {reason} |"
        )

    if untested_eligible:
        lines.extend([
            "",
            "### Eligible Websites Not Yet Tested",
            "",
            ", ".join(untested_eligible[:60]) + (" ..." if len(untested_eligible) > 60 else ""),
        ])

    lines.extend([
        "",
        "## 5. Generated Output Artifacts",
        "",
    ])
    for label, p in written_csvs.items():
        lines.append(f"- `{label}`: `{p}`")
    lines.append(f"- `validation_report`: `{report_path}`")
    lines.append("")

    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path
