"""Sequential, resumable, fault-isolated bulk validation runner with cached classification reuse."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from app.bulk_validation.checkpoint_manager import CheckpointManager
from app.bulk_validation.excel_loader import load_workbooks
from app.bulk_validation.pattern_classifier import classify_inventory, write_classification_csvs
from app.bulk_validation.result_writer import write_all_validation_outputs
from app.bulk_validation.site_inventory import build_site_inventory, write_inventory_csv
from app.bulk_validation.site_test_runner import run_single_site
from app.bulk_validation.validation_config import (
    CONNECT_TIMEOUT_SECONDS,
    DEFAULT_CLASSIFICATION_CSV,
    DEFAULT_EXCEL_DIR,
    DEFAULT_INVENTORY_CSV,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_PATTERN_SUMMARY_CSV,
    DEFAULT_PDF_DIR,
    HTTP_REQUEST_TIMEOUT_SECONDS,
    MAX_PAGES_PER_SITE,
    MAX_PDFS_PER_SITE,
    PDF_DOWNLOAD_TIMEOUT_SECONDS,
    PDF_PROCESSING_TIMEOUT_SECONDS,
    SITE_TIMEOUT_SECONDS,
    TEST_KEYWORD,
)
from app.bulk_validation.validation_report import write_validation_report


def _load_csv_rows(path: Path) -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


async def run_bulk_validation(
    *,
    excel_dir: Path | str = DEFAULT_EXCEL_DIR,
    keyword: str = TEST_KEYWORD,
    max_pdfs_per_site: int = MAX_PDFS_PER_SITE,
    max_pages_per_site: int = MAX_PAGES_PER_SITE,
    site_timeout_seconds: float = SITE_TIMEOUT_SECONDS,
    connect_timeout_seconds: float = CONNECT_TIMEOUT_SECONDS,
    http_request_timeout_seconds: float = HTTP_REQUEST_TIMEOUT_SECONDS,
    pdf_download_timeout_seconds: float = PDF_DOWNLOAD_TIMEOUT_SECONDS,
    pdf_processing_timeout_seconds: float = PDF_PROCESSING_TIMEOUT_SECONDS,
    output_dir: Path | str = DEFAULT_OUTPUT_DIR,
    pdf_dir: Path | str = DEFAULT_PDF_DIR,
    inventory_csv: Path | str = DEFAULT_INVENTORY_CSV,
    classification_csv: Path | str = DEFAULT_CLASSIFICATION_CSV,
    pattern_summary_csv: Path | str = DEFAULT_PATTERN_SUMMARY_CSV,
    live_classify: bool = True,
    reuse_classification: bool = True,
    classify_only: bool = False,
    dry_run: bool = False,
    resume: bool = True,
    retry_failed: bool = False,
    site_ids: set[str] | None = None,
    patterns: set[str] | None = None,
    disable_firestore: bool = True,
) -> dict[str, Any]:
    """Run full inventory -> classify (or reuse cached) -> live extraction -> CSV/report pipeline."""
    if not disable_firestore:
        raise RuntimeError("Validation campaigns are locked to disable_firestore=True to protect production Firestore.")

    out_dir = Path(output_dir)
    inv_path = Path(inventory_csv)
    cls_path = Path(classification_csv)

    if reuse_classification and resume and not classify_only and inv_path.is_file() and cls_path.is_file():
        inventory = _load_csv_rows(inv_path)
        classifications = _load_csv_rows(cls_path)
        print(f"[BULK] Reusing cached inventory ({len(inventory)}) & classification ({len(classifications)})", flush=True)
    else:
        raw_rows = load_workbooks(excel_dir)
        inventory = build_site_inventory(raw_rows, keyword=keyword)
        classifications = await classify_inventory(inventory, live_probe=live_classify)
        write_inventory_csv(inventory, inv_path)
        write_classification_csvs(classifications, cls_path, pattern_summary_csv)

    print(
        f"[BULK] Inventory: {len(inventory)} rows -> "
        f"{sum(1 for c in classifications if c.get('assigned_engine'))} engine-assigned, "
        f"{sum(1 for c in classifications if c.get('detected_pattern') in ('UNCLASSIFIED', 'NEEDS_REVIEW'))} review/unclassified, "
        f"{sum(1 for c in classifications if c.get('detected_pattern') == 'DUPLICATE_SKIPPED')} duplicates",
        flush=True,
    )

    if classify_only:
        return {
            "inventory_count": len(inventory),
            "classified_count": len(classifications),
            "completed_count": 0,
            "mode": "classify_only",
        }

    inv_by_id = {it["site_id"]: it for it in inventory}
    targets: list[dict[str, Any]] = []
    for cls in classifications:
        sid = cls["site_id"]
        if cls.get("detected_pattern") == "DUPLICATE_SKIPPED":
            continue
        if site_ids and sid not in site_ids:
            continue
        if patterns and cls.get("detected_pattern") not in patterns and cls.get("assigned_engine") not in patterns:
            continue
        if not cls.get("assigned_engine"):
            continue
        targets.append(cls)

    if dry_run:
        print(f"[BULK] DRY-RUN: {len(targets)} target websites queued (keyword={keyword!r}, max_pdfs={max_pdfs_per_site}).", flush=True)
        for t in targets:
            print(f"  - {t['site_id']} [{t['detected_pattern']}] {t['normalized_url']}", flush=True)
        return {
            "inventory_count": len(inventory),
            "target_count": len(targets),
            "completed_count": 0,
            "mode": "dry_run",
        }

    ckpt = CheckpointManager(out_dir)
    for idx, cls in enumerate(targets, 1):
        sid = cls["site_id"]
        if resume and ckpt.is_completed(sid, retry_failed=retry_failed):
            print(
                f"[BULK] [{idx}/{len(targets)}] SKIP {sid} "
                f"(state={ckpt.get_checkpoint_state(sid)}, status={ckpt.get_status(sid)})",
                flush=True,
            )
            continue

        item = inv_by_id[sid]
        print(
            f"[BULK] [{idx}/{len(targets)}] RUN {sid} [{cls['detected_pattern']}] "
            f"(budget={int(site_timeout_seconds)}s, max_pdfs={max_pdfs_per_site}) {item['normalized_url']}",
            flush=True,
        )
        payload = await run_single_site(
            item=item,
            classification=cls,
            keyword=keyword,
            max_pdfs_per_site=max_pdfs_per_site,
            max_pages_per_site=max_pages_per_site,
            pdf_root=Path(pdf_dir),
            site_timeout_seconds=site_timeout_seconds,
            connect_timeout_seconds=connect_timeout_seconds,
            http_request_timeout_seconds=http_request_timeout_seconds,
            pdf_download_timeout_seconds=pdf_download_timeout_seconds,
            pdf_processing_timeout_seconds=pdf_processing_timeout_seconds,
            on_partial_milestone=lambda p, _sid=sid: ckpt.save_partial_milestone(_sid, p),
        )
        ckpt.save_site_result(sid, payload)
        s = payload["site_summary"]
        print(
            f"[BULK] [{idx}/{len(targets)}] DONE {sid} status={s['validation_status']} "
            f"state={ckpt.get_checkpoint_state(sid)} "
            f"disc={s['discovered_articles']} dl={s['pdfs_downloaded']} proc={s['pdfs_processed']} "
            f"authors={s['authors_extracted']} emails={s['matched_author_emails']} "
            f"direct={s['direct_access_status']} fb={s['fallback_used']} ({s['execution_time_seconds']}s)"
            + (f" reason={s['failure_reason']}" if s.get("failure_reason") else ""),
            flush=True,
        )
        # Keep CSVs live after every site finishes.
        completed = ckpt.load_all_results()
        write_all_validation_outputs(out_dir, classifications, completed)

    completed = ckpt.load_all_results()
    written_csvs = write_all_validation_outputs(out_dir, classifications, completed)
    report_path = write_validation_report(
        out_dir,
        keyword=keyword,
        max_pdfs_per_site=max_pdfs_per_site,
        inventory=inventory,
        classifications=classifications,
        completed_results=completed,
        written_csvs=written_csvs,
    )
    print(f"[BULK] Wrote {len(written_csvs)} CSVs and report -> {report_path}", flush=True)
    return {
        "inventory_count": len(inventory),
        "target_count": len(targets),
        "completed_count": len(completed),
        "written_csvs": {k: str(v) for k, v in written_csvs.items()},
        "report_path": str(report_path),
    }
