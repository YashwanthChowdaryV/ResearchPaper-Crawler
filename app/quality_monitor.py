"""Crawl quality monitoring (separate diagnostics CSV) and candidate
regression fixture generation.

Design safeguards:
  - Never modifies ``exports/cleaned_titles_authors_emails.csv`` or its 11-column format.
  - Writes quality diagnostics to a separate file (``exports/crawl_quality_diagnostics.csv``).
  - Generated regression fixtures are ALWAYS marked ``status = "candidate"`` and
    ``validated = False`` in ``tests/generated_fixtures.json``; existing trusted
    golden datasets and test files are never modified.
"""
from __future__ import annotations

import csv
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIAGNOSTICS_CSV = ROOT / "exports" / "crawl_quality_diagnostics.csv"
DEFAULT_GENERATED_FIXTURES = ROOT / "tests" / "generated_fixtures.json"

DIAGNOSTICS_CSV_COLUMNS = [
    "scope",
    "key",
    "platform",
    "status",
    "articles_discovered",
    "pdfs_downloaded",
    "keyword_matches",
    "valid_titles",
    "authors_extracted",
    "emails_found",
    "emails_matched",
    "avg_title_confidence",
    "avg_author_confidence",
    "avg_email_confidence",
    "skipped_existing_articles",
    "review_flagged_articles",
    "failure_categories",
]


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_int(val: Any) -> int:
    try:
        return int(val or 0)
    except (TypeError, ValueError):
        return 0


def _avg(values: list[float]) -> str:
    if not values:
        return ""
    return f"{sum(values) / len(values):.3f}"


def build_quality_report(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build per-journal and per-platform monitoring rows from job/crawl records."""
    journal_rows: list[dict[str, Any]] = []
    platform_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for rec in records or []:
        diag = rec.get("diagnostics") or {}
        journal_info = rec.get("journal") or {}
        plat_info = journal_info.get("platform_detection") or {}

        journal_url = str(
            rec.get("journal_url")
            or journal_info.get("start_url")
            or journal_info.get("resolved_url")
            or "unknown"
        )
        platform = str(
            rec.get("platform")
            or plat_info.get("platform")
            or "UNKNOWN"
        ).upper()
        status = str(rec.get("status") or "UNKNOWN")

        results = rec.get("results") or []
        t_confs = [float(r["title_confidence"]) for r in results if r.get("title_confidence") is not None]
        a_confs = [float(r["author_confidence"]) for r in results if r.get("author_confidence") is not None]
        e_confs = [float(r["email_confidence"]) for r in results if r.get("email_confidence") is not None]

        # Accept pre-computed averages on flat job dicts as well.
        if not t_confs and rec.get("avg_title_confidence") is not None:
            t_confs = [float(rec["avg_title_confidence"])]
        if not a_confs and rec.get("avg_author_confidence") is not None:
            a_confs = [float(rec["avg_author_confidence"])]
        if not e_confs and rec.get("avg_email_confidence") is not None:
            e_confs = [float(rec["avg_email_confidence"])]

        failure_cats: set[str] = set()
        if rec.get("failure_category"):
            failure_cats.add(str(rec["failure_category"]))
        if diag.get("failure_category"):
            failure_cats.add(str(diag["failure_category"]))
        for err in diag.get("errors") or []:
            if isinstance(err, dict) and err.get("failure_category"):
                failure_cats.add(str(err["failure_category"]))

        row_data = {
            "scope": "journal",
            "key": journal_url,
            "platform": platform,
            "status": status,
            "articles_discovered": _safe_int(rec.get("discovered_article_count")),
            "pdfs_downloaded": _safe_int(rec.get("pdf_downloaded_count", diag.get("pdf_downloaded"))),
            "keyword_matches": _safe_int(rec.get("matching_pdf_count", diag.get("keyword_matches"))),
            "valid_titles": _safe_int(rec.get("valid_titles_count", diag.get("valid_titles"))),
            "authors_extracted": _safe_int(rec.get("valid_authors_count", diag.get("valid_authors"))),
            "emails_found": _safe_int(rec.get("emails_found_count", diag.get("emails_found"))),
            "emails_matched": _safe_int(rec.get("emails_matched_count", diag.get("emails_matched"))),
            "avg_title_confidence": _avg(t_confs),
            "avg_author_confidence": _avg(a_confs),
            "avg_email_confidence": _avg(e_confs),
            "skipped_existing_articles": _safe_int(rec.get("skipped_existing_count", diag.get("skipped_existing_articles"))),
            "review_flagged_articles": _safe_int(rec.get("review_flagged_count", diag.get("review_flagged_articles"))),
            "failure_categories": "; ".join(sorted(failure_cats)),
            "_t_confs": t_confs,
            "_a_confs": a_confs,
            "_e_confs": e_confs,
            "_fail_set": failure_cats,
        }
        journal_rows.append(row_data)
        platform_buckets[platform].append(row_data)

    # Sort deterministically, then append per-platform rollup rows.
    journal_rows.sort(key=lambda r: (r["platform"], r["key"]))

    output: list[dict[str, Any]] = []
    for r in journal_rows:
        output.append({col: r[col] for col in DIAGNOSTICS_CSV_COLUMNS})

    for platform in sorted(platform_buckets.keys()):
        items = platform_buckets[platform]
        all_t = [v for i in items for v in i["_t_confs"]]
        all_a = [v for i in items for v in i["_a_confs"]]
        all_e = [v for i in items for v in i["_e_confs"]]
        all_f = sorted({f for i in items for f in i["_fail_set"]})
        output.append({
            "scope": "platform_summary",
            "key": platform,
            "platform": platform,
            "status": f"{sum(1 for i in items if i['status'] == 'COMPLETED')}/{len(items)}_COMPLETED",
            "articles_discovered": sum(i["articles_discovered"] for i in items),
            "pdfs_downloaded": sum(i["pdfs_downloaded"] for i in items),
            "keyword_matches": sum(i["keyword_matches"] for i in items),
            "valid_titles": sum(i["valid_titles"] for i in items),
            "authors_extracted": sum(i["authors_extracted"] for i in items),
            "emails_found": sum(i["emails_found"] for i in items),
            "emails_matched": sum(i["emails_matched"] for i in items),
            "avg_title_confidence": _avg(all_t),
            "avg_author_confidence": _avg(all_a),
            "avg_email_confidence": _avg(all_e),
            "skipped_existing_articles": sum(i["skipped_existing_articles"] for i in items),
            "review_flagged_articles": sum(i["review_flagged_articles"] for i in items),
            "failure_categories": "; ".join(all_f),
        })

    return output


def write_quality_report_csv(
    rows: list[dict[str, Any]],
    output_path: Path | str | None = None,
) -> Path:
    target = Path(output_path) if output_path else DEFAULT_DIAGNOSTICS_CSV
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=DIAGNOSTICS_CSV_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in DIAGNOSTICS_CSV_COLUMNS})
    return target


# ---------------------------------------------------------------------
# 8. Candidate Regression Fixture Generator
# ---------------------------------------------------------------------

def generate_regression_fixture(
    url: str,
    category: str,
    platform: str = "UNKNOWN",
    language: str = "unknown",
    failure_reason: str = "",
    observed: dict[str, Any] | None = None,
    html_snippet: str | None = None,
    expected: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a candidate regression fixture for manual review/promotion.

    Always starts as ``status = "candidate"`` and ``validated = False`` so
    unreviewed observations never become trusted golden expectations.
    """
    raw_id = f"{url}|{category}|{failure_reason[:80]}"
    fixture_id = "cand_" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:12]
    return {
        "fixture_id": fixture_id,
        "status": "candidate",
        "validated": False,
        "created_at": _utcnow(),
        "url": url,
        "category": category,
        "platform": platform,
        "language": language,
        "failure_reason": failure_reason,
        "observed": dict(observed or {}),
        "html_snippet": (html_snippet or "")[:4000],
        "expected": dict(expected or {}),  # Blank until human-verified.
    }


def append_candidate_fixture(
    fixture: dict[str, Any],
    fixtures_path: Path | str | None = None,
) -> Path:
    """Append a candidate fixture deduplicated by ``fixture_id``."""
    target = Path(fixtures_path) if fixtures_path else DEFAULT_GENERATED_FIXTURES
    target.parent.mkdir(parents=True, exist_ok=True)
    existing: list[dict[str, Any]] = []
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = []

    fid = fixture.get("fixture_id")
    if not any(item.get("fixture_id") == fid for item in existing):
        safe_fixture = dict(fixture)
        safe_fixture["status"] = "candidate"
        safe_fixture["validated"] = False
        existing.append(safe_fixture)

    target.write_text(
        json.dumps(existing, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return target
