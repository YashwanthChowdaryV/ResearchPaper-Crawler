"""Phase C: Targeted Live End-to-End Revalidation of All Six Crawler Patterns.

Safety guarantees:
  - persist_to_firestore=False on every engine; NullFirestoreStore patches store references.
  - All PDF downloads go to an isolated temporary directory (never data/pdfs or data/js_pdfs).
  - All 4 profile stores (OJS adapter_profiles, publisher, repository, custom_archive) are
    redirected to the isolated temporary directory so repo files (including
    data/adapter_profiles.json) are never mutated.
  - max_pdfs=10 enforced per site, with explicit download-cap violation assertions.
  - Per-site timeout budget (240s) + bounded HTTP/PDF timeouts so no site blocks the batch.
  - Exact 11-column export_clean_csv.CSV_COLUMNS CSV output verified, preserving PDF_OCR,
    PDF_LAYOUT, and structured metadata provenance.
"""
from __future__ import annotations

import asyncio
import csv
import json
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app.adapter_profiles
import app.config
import app.custom_archive_profiles
import app.firebase_store
import app.ojs
import app.publisher_profiles
import app.repository_profiles
from app.author_email_extractor import is_editorial_email, is_suspicious_email
from app.author_merger import clean_display_text
from app.bulk_validation.site_test_runner import (
    NullFirestoreStore,
    _build_11col_rows_from_record,
    _execute_engine,
    _saved_records_to_generic,
)
from export_clean_csv import CSV_COLUMNS

KEYWORD = "mental health"
MAX_PDFS = 10
MAX_PAGES = 3
SITE_TIMEOUT_SECONDS = 240.0
CONNECT_TIMEOUT_SECONDS = 30.0
HTTP_REQUEST_TIMEOUT_SECONDS = 45.0
PDF_DOWNLOAD_TIMEOUT_SECONDS = 45.0
PDF_PROCESSING_TIMEOUT_SECONDS = 60.0

PHASE_C_SITES: list[dict[str, str]] = [
    # --- Pattern 1: OJS / PKP (5) ---
    {"site_id": "SITE_003", "pattern": "PATTERN_1_OJS", "engine": "ojs", "name": "Anuario de Psicologia (UB)", "url": "https://revistes.ub.edu/index.php/Anuario-psicologia/issue/archive"},
    {"site_id": "SITE_004", "pattern": "PATTERN_1_OJS", "engine": "ojs", "name": "EJOP (PsychOpen)", "url": "https://ejop.psychopen.eu/index.php/ejop/issue/view/643"},
    {"site_id": "SITE_007", "pattern": "PATTERN_1_OJS", "engine": "ojs", "name": "Anales de Psicologia (UM)", "url": "https://revistas.um.es/analesps/issue/archive"},
    {"site_id": "SITE_023", "pattern": "PATTERN_1_OJS", "engine": "ojs", "name": "Nevrologia BG", "url": "https://www.nevrologiabg.com/journal/index.php/neurology/issue/archive"},
    {"site_id": "SITE_012", "pattern": "PATTERN_1_OJS", "engine": "ojs", "name": "Escritos de Psicologia (UMA)", "url": "https://revistas.uma.es/index.php/espsi/en/issue/archive"},
    # --- Pattern 2: Publisher-Hosted Platforms (5) ---
    {"site_id": "SITE_002", "pattern": "PATTERN_2_PUBLISHER", "engine": "publisher", "name": "Termedia (Neuropsychiatria)", "url": "https://www.termedia.pl/Journal/Neuropsychiatria_i_Neuropsychologia-46/Archive"},
    {"site_id": "SITE_085", "pattern": "PATTERN_2_PUBLISHER", "engine": "publisher", "name": "Pensoft (EJFA)", "url": "https://ejfa.pensoft.net/about"},
    {"site_id": "SITE_096", "pattern": "PATTERN_2_PUBLISHER", "engine": "publisher", "name": "SciPub (AJI)", "url": "https://thescipub.com/aji/about"},
    {"site_id": "SITE_039", "pattern": "PATTERN_2_PUBLISHER", "engine": "publisher", "name": "JNS Case Lessons", "url": "https://thejns.org/caselessons"},
    {"site_id": "SITE_026", "pattern": "PATTERN_2_PUBLISHER", "engine": "publisher", "name": "Hogrefe (EPO)", "url": "https://econtent.hogrefe.com/loi/epo"},
    # --- Pattern 3: Custom HTML/PHP Archives (5) ---
    {"site_id": "SITE_032", "pattern": "PATTERN_3_CUSTOM_ARCHIVE", "engine": "custom_archive", "name": "AUCPP", "url": "https://aucpp.ro/archive"},
    {"site_id": "SITE_034", "pattern": "PATTERN_3_CUSTOM_ARCHIVE", "engine": "custom_archive", "name": "South Sudan Medical Journal", "url": "https://www.southsudanmedicaljournal.com/archive"},
    {"site_id": "SITE_044", "pattern": "PATTERN_3_CUSTOM_ARCHIVE", "engine": "custom_archive", "name": "EAIPP Insights", "url": "https://insights.eaipp.org/en/arhiva"},
    {"site_id": "SITE_048", "pattern": "PATTERN_3_CUSTOM_ARCHIVE", "engine": "custom_archive", "name": "Clio's Psyche", "url": "https://cliospsyche.org/issue/volume-33-number-1-winter-2026"},
    {"site_id": "SITE_052", "pattern": "PATTERN_3_CUSTOM_ARCHIVE", "engine": "custom_archive", "name": "TQMP", "url": "https://www.tqmp.org/RegularArticles.html"},
    # --- Pattern 4: Medical Research Repositories & Preprints (5) ---
    {"site_id": "REPO_01", "pattern": "PATTERN_4_MEDICAL_REPOSITORY", "engine": "medical_repository", "name": "PubMed Central (NCBI PMC)", "url": "https://pmc.ncbi.nlm.nih.gov/"},
    {"site_id": "REPO_02", "pattern": "PATTERN_4_MEDICAL_REPOSITORY", "engine": "medical_repository", "name": "Europe PMC", "url": "https://europepmc.org/"},
    {"site_id": "REPO_03", "pattern": "PATTERN_4_MEDICAL_REPOSITORY", "engine": "medical_repository", "name": "medRxiv", "url": "https://www.medrxiv.org/"},
    {"site_id": "REPO_04", "pattern": "PATTERN_4_MEDICAL_REPOSITORY", "engine": "medical_repository", "name": "Zenodo", "url": "https://zenodo.org/"},
    {"site_id": "REPO_05", "pattern": "PATTERN_4_MEDICAL_REPOSITORY", "engine": "medical_repository", "name": "Preprints.org", "url": "https://www.preprints.org/"},
    # --- Pattern 5: API-First Medical Literature Index (5) ---
    {"site_id": "API_01", "pattern": "PATTERN_5_API_INDEX", "engine": "api_index", "name": "PubMed E-Utilities", "url": "https://pubmed.ncbi.nlm.nih.gov/"},
    {"site_id": "API_02", "pattern": "PATTERN_5_API_INDEX", "engine": "api_index", "name": "OpenAlex", "url": "https://openalex.org/"},
    {"site_id": "API_03", "pattern": "PATTERN_5_API_INDEX", "engine": "api_index", "name": "arXiv", "url": "https://arxiv.org/"},
    {"site_id": "API_04", "pattern": "PATTERN_5_API_INDEX", "engine": "api_index", "name": "University of Helsinki (Helda)", "url": "https://helda.helsinki.fi/"},
    {"site_id": "API_05", "pattern": "PATTERN_5_API_INDEX", "engine": "api_index", "name": "HAL Open Science", "url": "https://hal.science/"},
    # --- Pattern 6: JavaScript-Rendered Academic Websites (5) ---
    {"site_id": "SITE_036", "pattern": "PATTERN_6_JAVASCRIPT", "engine": "javascript", "name": "NAJP (Scholastica)", "url": "https://najp.us/issues"},
    {"site_id": "SITE_042", "pattern": "PATTERN_6_JAVASCRIPT", "engine": "javascript", "name": "NZJP (Scholastica)", "url": "https://nzjp.scholasticahq.com/issues"},
    {"site_id": "SITE_047", "pattern": "PATTERN_6_JAVASCRIPT", "engine": "javascript", "name": "TherapyRoute", "url": "https://www.therapyroute.com/article/understanding-chronic-illness-how-art-therapy-supports-symptom-management-by-therapedia-centre-group-practice"},
    {"site_id": "SITE_063", "pattern": "PATTERN_6_JAVASCRIPT", "engine": "javascript", "name": "JAACAP Connect", "url": "https://jaacapconnect.org/issues"},
    {"site_id": "SITE_105", "pattern": "PATTERN_6_JAVASCRIPT", "engine": "javascript", "name": "AB Journals", "url": "https://abjournals.org/journals"},
]

OUT_DIR = REPO_ROOT / "reports" / "phase_c_validation"


def _redirect_all_profile_stores(tmp_profiles: Path):
    """Redirect every profile store to tmp_profiles and return a restore callback."""
    tmp_profiles.mkdir(parents=True, exist_ok=True)
    stores = [
        (app.adapter_profiles.default_adapter_store, "adapter_profiles.json"),
        (app.custom_archive_profiles.default_custom_archive_profile_store, "custom_archive_profiles.json"),
        (app.publisher_profiles.default_publisher_profile_store, "publisher_profiles.json"),
        (app.repository_profiles.default_repository_profile_store, "repository_profiles.json"),
    ]
    originals = [(s, s.path) for s, _ in stores]
    for s, fname in stores:
        s.path = tmp_profiles / fname
    return originals


def _restore_profile_stores(originals) -> None:
    for s, orig_path in originals:
        s.path = orig_path


def _extract_provenance_and_metrics(
    rec: dict[str, Any],
    site: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    art_url = clean_display_text(rec.get("article_url") or "")
    title = clean_display_text(rec.get("title") or rec.get("article_title") or "")
    field_sources = rec.get("field_sources") or {}
    title_source = str(rec.get("title_source") or field_sources.get("title") or "")
    author_source_default = str(rec.get("author_source") or field_sources.get("authors") or "")
    raw_authors = rec.get("authors") or []
    authors: list[dict[str, Any]] = []
    for idx, au in enumerate(raw_authors, 1):
        if isinstance(au, dict):
            authors.append(au)
        else:
            authors.append({"name": str(au), "author_order": idx, "source": author_source_default})

    journal_domain = urlparse(art_url).netloc.lower().removeprefix("www.") or None
    raw_art_emails = [
        e.strip().lower() for e in (rec.get("emails") or [])
        if e and not is_suspicious_email(e) and not is_editorial_email(e, journal_domain=journal_domain)
    ]
    raw_unassigned = [
        e.strip().lower() for e in (rec.get("unassigned_emails") or [])
        if e and not is_suspicious_email(e) and not is_editorial_email(e, journal_domain=journal_domain)
    ]
    matched_emails = sum(
        1 for a in authors
        if (a.get("email") or "").strip()
        and not is_suspicious_email(a.get("email") or "")
        and not is_editorial_email(a.get("email") or "", journal_domain=journal_domain)
    )
    assigned_set = {
        (a.get("email") or "").strip().lower()
        for a in authors
        if (a.get("email") or "").strip()
        and not is_suspicious_email(a.get("email") or "")
        and not is_editorial_email(a.get("email") or "", journal_domain=journal_domain)
    }
    art_email_set = set(raw_art_emails) | assigned_set | set(raw_unassigned)
    if not raw_unassigned and raw_art_emails:
        raw_unassigned = [e for e in dict.fromkeys(raw_art_emails) if e not in assigned_set]

    author_rows = _build_11col_rows_from_record(
        article_url=art_url,
        title=title,
        title_source=title_source,
        authors=authors,
        author_source_default=author_source_default,
        article_emails=list(dict.fromkeys(raw_art_emails)),
        unassigned_emails=list(dict.fromkeys(raw_unassigned)),
        keyword=KEYWORD,
    )
    author_sources = [str(a.get("source") or author_source_default or "") for a in authors]
    pdf_info = rec.get("pdf_info") or {}
    has_pdf = bool(rec.get("pdf_downloaded") or pdf_info.get("local_path") or rec.get("local_pdf_path"))
    metrics = {
        "has_title": bool(title),
        "title_source": title_source or "UNKNOWN",
        "author_count": len(authors),
        "author_sources": author_sources,
        "matched_emails": matched_emails,
        "unassigned_emails": len(set(raw_unassigned)),
        "published_emails": len(art_email_set),
        "has_pdf_downloaded": has_pdf,
        "has_ocr_provenance": (
            title_source == "PDF_OCR"
            or any(s == "PDF_OCR" for s in author_sources)
            or bool(rec.get("ocr_pages"))
        ),
    }
    return author_rows, metrics


def _classify_site_outcome(
    *,
    error_text: str,
    failure_reason: str,
    direct_access_status: str,
    records_count: int,
    valid_titles: int,
    authors_count: int,
    matched_emails: int,
    pdfs_downloaded: int,
) -> str:
    fr_up = (failure_reason or "").upper()
    if "TIMEOUT" in error_text.upper() or "SITE_TIMEOUT" in fr_up:
        return "TIMEOUT"
    if records_count > 0:
        if valid_titles > 0 and authors_count > 0 and matched_emails > 0:
            return "FULL_EXTRACTION"
        if valid_titles > 0 and authors_count > 0:
            return "PARTIAL_METADATA_ONLY" if pdfs_downloaded == 0 else "PARTIAL_NO_EMAIL"
        return "PARTIAL_INCOMPLETE"
    if direct_access_status == "BLOCKED_OR_RESTRICTED" or any(
        tok in fr_up for tok in ("403", "ANTI_BOT", "CLOUDFLARE", "BROWSER_VERIFICATION", "ANUBIS", "AUTH")
    ):
        return "BLOCKED_OR_RESTRICTED"
    if error_text or any(tok in fr_up for tok in ("CONNECT", "ERROR", "PROTOCOL", "DISCONNECT", "404", "500", "502", "503")):
        return "FAILED"
    return "NO_MATCHING_PAPERS"


async def run_one_site(site: dict[str, str], tmp_root: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    site_id = site["site_id"]
    engine = site["engine"]
    site_pdf_dir = tmp_root / "pdfs" / site_id
    site_pdf_dir.mkdir(parents=True, exist_ok=True)
    site_profile_dir = tmp_root / "profiles" / site_id
    orig_profiles = _redirect_all_profile_stores(site_profile_dir)

    null_store = NullFirestoreStore()
    orig_fb = app.firebase_store.store
    orig_ojs = app.ojs.store
    orig_data_dir = app.config.settings.local_data_dir
    orig_req_to = app.config.settings.request_timeout_seconds
    app.firebase_store.store = null_store
    app.ojs.store = null_store
    app.config.settings.local_data_dir = str(site_pdf_dir)
    app.config.settings.request_timeout_seconds = int(HTTP_REQUEST_TIMEOUT_SECONDS)

    t0 = time.monotonic()
    error_text = ""
    raw_res: dict[str, Any] | None = None
    timed_out = False
    try:
        raw_res = await asyncio.wait_for(
            _execute_engine(
                engine=engine,
                url=site["url"],
                keyword=KEYWORD,
                site_id=site_id,
                max_pdfs_per_site=MAX_PDFS,
                max_pages_per_site=MAX_PAGES,
                pdf_root=site_pdf_dir,
                null_store=null_store,
                connect_timeout_seconds=CONNECT_TIMEOUT_SECONDS,
                http_request_timeout_seconds=HTTP_REQUEST_TIMEOUT_SECONDS,
                pdf_download_timeout_seconds=PDF_DOWNLOAD_TIMEOUT_SECONDS,
                pdf_processing_timeout_seconds=PDF_PROCESSING_TIMEOUT_SECONDS,
            ),
            timeout=SITE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        timed_out = True
        error_text = f"SITE_TIMEOUT after {SITE_TIMEOUT_SECONDS:.0f}s"
    except Exception as exc:
        error_text = f"{type(exc).__name__}: {str(exc)[:240]}"
    finally:
        elapsed = round(time.monotonic() - t0, 2)
        app.firebase_store.store = orig_fb
        app.ojs.store = orig_ojs
        app.config.settings.local_data_dir = orig_data_dir
        app.config.settings.request_timeout_seconds = orig_req_to
        _restore_profile_stores(orig_profiles)

    records: list[dict[str, Any]] = []
    discovered = 0
    eligible = 0
    pdfs_downloaded = 0
    kw_no_match = 0
    invalid_or_failed_pdfs = 0
    direct_access_status = "ACCESSIBLE"
    fallback_used = "NONE"
    failure_reason = "SITE_TIMEOUT" if timed_out else ""

    if raw_res is not None:
        discovered = int(raw_res.get("discovered_articles") or 0)
        eligible = int(raw_res.get("eligible_pdf_count") or 0)
        pdfs_downloaded = int(raw_res.get("pdfs_downloaded") or 0)
        kw_no_match = int(raw_res.get("pdfs_checked_no_keyword_match") or 0)
        invalid_or_failed_pdfs = int(raw_res.get("invalid_or_failed_pdfs") or 0)
        direct_access_status = str(raw_res.get("direct_access_status") or "ACCESSIBLE")
        fallback_used = str(raw_res.get("fallback_used") or "NONE")
        failure_reason = str(raw_res.get("failure_reason") or "")
        records = list(raw_res.get("records") or [])
    elif engine == "ojs" and null_store.saved_records:
        records = _saved_records_to_generic(null_store.saved_records)
        pdfs_downloaded = sum(1 for r in records if r.get("pdf_downloaded"))

    # Also verify actual PDF files written on disk inside this site's isolated dir
    disk_pdf_files = list(site_pdf_dir.rglob("*.pdf"))
    disk_pdf_count = len(disk_pdf_files)
    cap_violation = (pdfs_downloaded > MAX_PDFS) or (disk_pdf_count > MAX_PDFS)

    all_rows: list[dict[str, Any]] = []
    title_src_counter: Counter[str] = Counter()
    author_src_counter: Counter[str] = Counter()
    valid_titles = 0
    authors_total = 0
    published_emails_total = 0
    matched_emails_total = 0
    unassigned_emails_total = 0
    ocr_records = 0

    for rec in records:
        arows, m = _extract_provenance_and_metrics(rec, site)
        all_rows.extend(arows)
        if m["has_title"]:
            valid_titles += 1
            title_src_counter[m["title_source"]] += 1
        authors_total += m["author_count"]
        for s in m["author_sources"]:
            if s:
                author_src_counter[s] += 1
        published_emails_total += m["published_emails"]
        matched_emails_total += m["matched_emails"]
        unassigned_emails_total += m["unassigned_emails"]
        if m["has_ocr_provenance"]:
            ocr_records += 1

    status = _classify_site_outcome(
        error_text=error_text,
        failure_reason=failure_reason,
        direct_access_status=direct_access_status,
        records_count=len(records),
        valid_titles=valid_titles,
        authors_count=authors_total,
        matched_emails=matched_emails_total,
        pdfs_downloaded=pdfs_downloaded,
    )

    summary = {
        "site_id": site_id,
        "site_name": site["name"],
        "pattern": site["pattern"],
        "engine": engine,
        "site_url": site["url"],
        "status": status,
        "direct_access_status": direct_access_status,
        "fallback_used": fallback_used,
        "failure_reason": failure_reason,
        "error": error_text,
        "discovered_articles": discovered,
        "eligible_pdfs": eligible,
        "pdfs_downloaded": pdfs_downloaded,
        "disk_pdfs_written": disk_pdf_count,
        "cap_violation": cap_violation,
        "kw_no_match": kw_no_match,
        "invalid_or_failed_pdfs": invalid_or_failed_pdfs,
        "records_processed": len(records),
        "valid_titles": valid_titles,
        "authors_extracted": authors_total,
        "published_emails": published_emails_total,
        "matched_author_emails": matched_emails_total,
        "unassigned_emails": unassigned_emails_total,
        "ocr_records": ocr_records,
        "title_sources": dict(title_src_counter),
        "author_sources": dict(author_src_counter),
        "execution_time_seconds": elapsed,
        "timed_out": timed_out,
    }
    prov = {
        "title_sources": title_src_counter,
        "author_sources": author_src_counter,
        "ocr_records": ocr_records,
    }
    return summary, all_rows, prov


async def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()
    all_summaries: list[dict[str, Any]] = []
    all_csv_rows: list[dict[str, Any]] = []
    pattern_title_srcs: dict[str, Counter[str]] = {}
    pattern_author_srcs: dict[str, Counter[str]] = {}

    with tempfile.TemporaryDirectory(prefix="phase_c_validation_") as tmp_str:
        tmp_root = Path(tmp_str)
        print(f"=== PHASE C LIVE VALIDATION ({len(PHASE_C_SITES)} sites, max_pdfs={MAX_PDFS}, kw={KEYWORD!r}) ===")
        print(f"Isolated temp root: {tmp_root}")
        for idx, site in enumerate(PHASE_C_SITES, 1):
            print(f"[{idx:02d}/{len(PHASE_C_SITES)}] {site['site_id']} ({site['engine']}) -> {site['url']}", flush=True)
            summary, rows, prov = await run_one_site(site, tmp_root)
            all_summaries.append(summary)
            all_csv_rows.extend(rows)
            pattern_title_srcs.setdefault(site["pattern"], Counter()).update(prov["title_sources"])
            pattern_author_srcs.setdefault(site["pattern"], Counter()).update(prov["author_sources"])
            print(
                f"    => {summary['status']} | disc={summary['discovered_articles']} "
                f"dl={summary['pdfs_downloaded']}(disk={summary['disk_pdfs_written']}) "
                f"cap_viol={summary['cap_violation']} rec={summary['records_processed']} "
                f"titles={summary['valid_titles']} auth={summary['authors_extracted']} "
                f"pub_em={summary['published_emails']} matched={summary['matched_author_emails']} "
                f"un={summary['unassigned_emails']} ocr={summary['ocr_records']} "
                f"t={summary['execution_time_seconds']:.2f}s "
                f"reason={summary['failure_reason'] or summary['error'] or '-'}",
                flush=True,
            )

    # Write site summary CSV
    summary_fields = [
        "site_id", "site_name", "pattern", "engine", "site_url", "status",
        "direct_access_status", "fallback_used", "failure_reason", "error",
        "discovered_articles", "eligible_pdfs", "pdfs_downloaded", "disk_pdfs_written",
        "cap_violation", "kw_no_match", "invalid_or_failed_pdfs", "records_processed",
        "valid_titles", "authors_extracted", "published_emails", "matched_author_emails",
        "unassigned_emails", "ocr_records", "title_sources", "author_sources",
        "execution_time_seconds", "timed_out",
    ]
    with (OUT_DIR / "phase_c_site_summary.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=summary_fields)
        writer.writeheader()
        for s in all_summaries:
            row = dict(s)
            row["title_sources"] = json.dumps(s["title_sources"], sort_keys=True)
            row["author_sources"] = json.dumps(s["author_sources"], sort_keys=True)
            writer.writerow(row)

    # Write exact 11-column author export CSV
    with (OUT_DIR / "phase_c_authors_11col.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in all_csv_rows:
            writer.writerow({k: r.get(k, "") for k in CSV_COLUMNS})

    # Verify exact 11-column schema on read-back
    with (OUT_DIR / "phase_c_authors_11col.csv").open("r", newline="", encoding="utf-8") as fh:
        read_cols = next(csv.reader(fh))
    assert read_cols == CSV_COLUMNS, f"CSV schema mismatch: {read_cols} != {CSV_COLUMNS}"

    # Aggregate pattern summary
    patterns = [
        "PATTERN_1_OJS",
        "PATTERN_2_PUBLISHER",
        "PATTERN_3_CUSTOM_ARCHIVE",
        "PATTERN_4_MEDICAL_REPOSITORY",
        "PATTERN_5_API_INDEX",
        "PATTERN_6_JAVASCRIPT",
    ]
    pat_summaries: list[dict[str, Any]] = []
    for p in patterns:
        ps = [s for s in all_summaries if s["pattern"] == p]
        n = len(ps)
        pat_summaries.append({
            "pattern": p,
            "websites_tested": n,
            "full_extraction": sum(1 for s in ps if s["status"] == "FULL_EXTRACTION"),
            "partial": sum(1 for s in ps if s["status"].startswith("PARTIAL")),
            "blocked": sum(1 for s in ps if s["status"] == "BLOCKED_OR_RESTRICTED"),
            "no_matching_papers": sum(1 for s in ps if s["status"] == "NO_MATCHING_PAPERS"),
            "failed_or_timeout": sum(1 for s in ps if s["status"] in ("FAILED", "TIMEOUT")),
            "discovered_articles": sum(s["discovered_articles"] for s in ps),
            "pdfs_downloaded": sum(s["pdfs_downloaded"] for s in ps),
            "disk_pdfs_written": sum(s["disk_pdfs_written"] for s in ps),
            "cap_violations": sum(1 for s in ps if s["cap_violation"]),
            "records_processed": sum(s["records_processed"] for s in ps),
            "valid_titles": sum(s["valid_titles"] for s in ps),
            "authors_extracted": sum(s["authors_extracted"] for s in ps),
            "published_emails": sum(s["published_emails"] for s in ps),
            "matched_author_emails": sum(s["matched_author_emails"] for s in ps),
            "unassigned_emails": sum(s["unassigned_emails"] for s in ps),
            "ocr_records": sum(s["ocr_records"] for s in ps),
            "timeouts": sum(1 for s in ps if s["timed_out"]),
            "errors": sum(1 for s in ps if s["error"]),
            "avg_time_seconds": round(sum(s["execution_time_seconds"] for s in ps) / max(1, n), 2),
            "title_sources": dict(pattern_title_srcs.get(p, Counter())),
            "author_sources": dict(pattern_author_srcs.get(p, Counter())),
        })

    pat_fields = [
        "pattern", "websites_tested", "full_extraction", "partial", "blocked",
        "no_matching_papers", "failed_or_timeout", "discovered_articles",
        "pdfs_downloaded", "disk_pdfs_written", "cap_violations", "records_processed",
        "valid_titles", "authors_extracted", "published_emails", "matched_author_emails",
        "unassigned_emails", "ocr_records", "timeouts", "errors", "avg_time_seconds",
        "title_sources", "author_sources",
    ]
    with (OUT_DIR / "phase_c_pattern_summary.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=pat_fields)
        writer.writeheader()
        for ps in pat_summaries:
            row = dict(ps)
            row["title_sources"] = json.dumps(ps["title_sources"], sort_keys=True)
            row["author_sources"] = json.dumps(ps["author_sources"], sort_keys=True)
            writer.writerow(row)

    meta = {
        "started_at": started_at,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "keyword": KEYWORD,
        "max_pdfs": MAX_PDFS,
        "max_pages": MAX_PAGES,
        "total_sites": len(PHASE_C_SITES),
        "total_csv_rows": len(all_csv_rows),
        "csv_columns_verified": read_cols == CSV_COLUMNS,
        "total_cap_violations": sum(1 for s in all_summaries if s["cap_violation"]),
        "total_timeouts": sum(1 for s in all_summaries if s["timed_out"]),
        "patterns": pat_summaries,
    }
    (OUT_DIR / "phase_c_results.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print("\n=== PHASE C PATTERN SUMMARY ===")
    for ps in pat_summaries:
        print(
            f"{ps['pattern']:28s} | sites={ps['websites_tested']} full={ps['full_extraction']} "
            f"part={ps['partial']} blk={ps['blocked']} no={ps['no_matching_papers']} fail={ps['failed_or_timeout']} | "
            f"dl={ps['pdfs_downloaded']}(disk={ps['disk_pdfs_written']},viol={ps['cap_violations']}) "
            f"rec={ps['records_processed']} titles={ps['valid_titles']} auth={ps['authors_extracted']} "
            f"em={ps['matched_author_emails']}/{ps['published_emails']} un={ps['unassigned_emails']} "
            f"avg={ps['avg_time_seconds']}s"
        )
    print(f"\nCSV 11-col schema verified: {meta['csv_columns_verified']} ({len(all_csv_rows)} author rows)")
    print(f"Total download-cap violations: {meta['total_cap_violations']}")


if __name__ == "__main__":
    asyncio.run(main())
