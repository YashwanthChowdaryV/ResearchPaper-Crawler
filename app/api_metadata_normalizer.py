"""Metadata normalization, cross-API deduplication, and exact 11-column CSV export.

Reuses ``export_clean_csv.CSV_COLUMNS``, ``app.author_merger``, and
``app.repository_metadata`` so outputs remain strictly compatible with ResearchReach.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

from app.author_merger import clean_display_text, is_bad_title
from app.repository_metadata import clean_text, normalize_doi
from export_clean_csv import CSV_COLUMNS


def make_api_record(
    source_name: str,
    source_record_id: str | None = None,
    keyword: str = "",
) -> dict[str, Any]:
    """Create a normalized API-first literature record compatible with ResearchReach."""
    return {
        "article_url": None,
        "title": None,
        "title_source": None,
        "authors": [],  # list[{name, author_order, source, affiliations, email, email_match_confidence, email_match_source}]
        "author_source": None,
        "affiliations": [],
        "doi": None,
        "abstract": None,
        "publication_date": None,
        "source_name": source_name,
        "source_record_id": str(source_record_id) if source_record_id else None,
        "pdf_url": None,
        "fulltext_url": None,
        "xml_url": None,
        "emails": [],
        "unassigned_emails": [],
        "editorial_emails": [],
        "keyword": keyword,
        "metadata_provenance": {},
        "sources_seen": [source_name],
        "ocr_pages": [],
        "extraction_status": "API_METADATA",
    }


def _norm_title_key(title: str | None) -> str:
    txt = re.sub(r"[^a-z0-9]+", " ", (title or "").casefold()).strip()
    return txt


def _year_of(date_str: str | None) -> str:
    m = re.search(r"\b(19|20)\d{2}\b", str(date_str or ""))
    return m.group(0) if m else ""


def _first_author_key(authors: list[dict[str, Any]] | None) -> str:
    if not authors:
        return ""
    nm = str((authors[0] or {}).get("name") or "").casefold()
    toks = re.findall(r"[a-z]+", nm)
    return toks[-1] if toks else ""


def _author_match_key(raw_name: str | None) -> tuple[str, str]:
    toks = re.findall(r"[a-z]+", (raw_name or "").casefold())
    if not toks:
        return ("", "")
    if len(toks) == 1:
        return (toks[0], "")
    # Handle "Surname Initials" (Europe PMC) vs "Given Surname".
    if len(toks) == 2 and len(toks[1]) <= 3 and len(toks[0]) > 2:
        return (toks[0], toks[1][0])
    return (toks[-1], toks[0][0])


def merge_api_records(primary: dict[str, Any], secondary: dict[str, Any]) -> dict[str, Any]:
    """Merge duplicate API records without losing useful metadata or provenance."""
    for fld in ("doi", "article_url", "title", "abstract", "publication_date", "pdf_url", "fulltext_url", "xml_url", "source_record_id"):
        if not primary.get(fld) and secondary.get(fld):
            primary[fld] = secondary[fld]
            if fld == "title" and secondary.get("title_source"):
                primary["title_source"] = secondary["title_source"]
    if not primary.get("authors") and secondary.get("authors"):
        primary["authors"] = list(secondary["authors"])
        primary["author_source"] = secondary.get("author_source")
    else:
        # Match authors strictly by (surname, first_initial) when unambiguous — never blind zip!
        p_aus = primary.get("authors") or []
        s_aus = secondary.get("authors") or []
        for pa in p_aus:
            pk = _author_match_key(pa.get("name"))
            if not pk[0]:
                continue
            hits = [sa for sa in s_aus if _author_match_key(sa.get("name")) == pk]
            if len(hits) != 1:
                continue
            sa = hits[0]
            if not pa.get("email") and sa.get("email"):
                pa["email"] = sa["email"]
                pa["email_match_source"] = sa.get("email_match_source")
                pa["email_match_confidence"] = sa.get("email_match_confidence")
            if not pa.get("affiliations") and sa.get("affiliations"):
                pa["affiliations"] = list(sa["affiliations"])
    for lf in ("affiliations", "emails", "editorial_emails", "sources_seen"):
        primary[lf] = list(dict.fromkeys(list(primary.get(lf) or []) + list(secondary.get(lf) or [])))
    # Recompute unassigned_emails cleanly so newly matched emails are never left stale.
    assigned = {a.get("email") for a in (primary.get("authors") or []) if isinstance(a, dict) and a.get("email")}
    raw_unassigned = list(dict.fromkeys(list(primary.get("unassigned_emails") or []) + list(secondary.get("unassigned_emails") or [])))
    all_em = list(dict.fromkeys(list(primary.get("emails") or []) + raw_unassigned))
    primary["emails"] = all_em
    primary["unassigned_emails"] = [e for e in all_em if e not in assigned]
    prov = dict(primary.get("metadata_provenance") or {})
    for k, v in (secondary.get("metadata_provenance") or {}).items():
        if k not in prov:
            prov[k] = v
    primary["metadata_provenance"] = prov
    return primary


def deduplicate_api_records(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Deduplicate records across APIs by:
    1. DOI
    2. Normalized title + publication year
    3. Normalized title + first author surname
    4. Source name + source record ID
    """
    unique: list[dict[str, Any]] = []
    by_doi: dict[str, dict[str, Any]] = {}
    by_title_year: dict[str, dict[str, Any]] = {}
    by_title_author: dict[str, dict[str, Any]] = {}
    by_src_id: dict[str, dict[str, Any]] = {}
    merged_count = 0

    for rec in records:
        if not rec:
            continue
        doi = normalize_doi(rec.get("doi"))
        if doi:
            rec["doi"] = doi
        tkey = _norm_title_key(rec.get("title"))
        yr = _year_of(rec.get("publication_date"))
        akey = _first_author_key(rec.get("authors"))
        sid = f"{rec.get('source_name')}:{rec.get('source_record_id')}" if rec.get("source_record_id") else ""

        hit: dict[str, Any] | None = None
        if doi and doi in by_doi:
            hit = by_doi[doi]
        elif tkey and len(tkey) >= 12 and yr and f"{tkey}|{yr}" in by_title_year:
            cand = by_title_year[f"{tkey}|{yr}"]
            c_doi = normalize_doi(cand.get("doi"))
            # Never merge two records carrying DIFFERENT non-empty DOIs!
            if not (doi and c_doi and doi != c_doi):
                hit = cand
        elif tkey and len(tkey) >= 12 and akey and f"{tkey}|{akey}" in by_title_author:
            cand = by_title_author[f"{tkey}|{akey}"]
            c_doi = normalize_doi(cand.get("doi"))
            if not (doi and c_doi and doi != c_doi):
                hit = cand
        elif sid and sid in by_src_id:
            hit = by_src_id[sid]

        if hit is not None:
            merge_api_records(hit, rec)
            merged_count += 1
        else:
            unique.append(rec)
            hit = rec

        # Register all available keys onto canonical record.
        h_doi = normalize_doi(hit.get("doi"))
        if h_doi:
            by_doi[h_doi] = hit
        h_tkey = _norm_title_key(hit.get("title"))
        h_yr = _year_of(hit.get("publication_date"))
        h_akey = _first_author_key(hit.get("authors"))
        if h_tkey and len(h_tkey) >= 12 and h_yr:
            by_title_year[f"{h_tkey}|{h_yr}"] = hit
        if h_tkey and len(h_tkey) >= 12 and h_akey:
            by_title_author[f"{h_tkey}|{h_akey}"] = hit
        if sid:
            by_src_id[sid] = hit

    return unique, {"input_count": len(records), "unique_count": len(unique), "duplicates_merged": merged_count}


def normalize_authors(raw_authors: list[Any], source: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw_authors or []:
        if isinstance(item, dict):
            nm = clean_display_text(item.get("name") or "")
            affs = [clean_text(a) for a in (item.get("affiliations") or []) if clean_text(a)]
            em = item.get("email")
            em_conf = item.get("email_match_confidence")
            em_src = item.get("email_match_source")
            a_src = item.get("source") or source
        else:
            nm = clean_display_text(str(item))
            affs, em, em_conf, em_src, a_src = [], None, None, None, source
        if not nm:
            continue
        out.append({
            "name": nm,
            "author_order": len(out) + 1,
            "source": a_src,
            "affiliations": affs,
            "email": em,
            "email_match_confidence": em_conf,
            "email_match_source": em_src,
        })
    return out


def records_to_11col_rows(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert normalized API-first records into the EXACT 11-column ResearchReach CSV format.

    One row per unique author per article (or one blank-author row if no authors extracted).
    Article-level email lists appear ONLY on the first row of each article.
    """
    rows: list[dict[str, Any]] = []
    sorted_recs = sorted(
        records,
        key=lambda r: (str(r.get("article_url") or ""), str(r.get("title") or "")),
    )
    for rec in sorted_recs:
        article_url = str(rec.get("article_url") or (f"https://doi.org/{rec['doi']}" if rec.get("doi") else ""))
        title = str(rec.get("title") or "")
        if title and is_bad_title(title):
            title = ""
        title_source = str(rec.get("title_source") or "") if title else ""
        keyword = str(rec.get("keyword") or "")
        art_emails = "; ".join(dict.fromkeys(rec.get("emails") or []))
        unassigned = "; ".join(dict.fromkeys(rec.get("unassigned_emails") or []))
        authors = rec.get("authors") or []

        if not authors:
            rows.append({
                "article_url": article_url,
                "title": title,
                "title_source": title_source,
                "author_order": "",
                "author_name": "",
                "author_source": "",
                "author_email": "",
                "email_match_confidence": "",
                "article_emails": art_emails,
                "unassigned_emails": unassigned,
                "keyword": keyword,
            })
            continue

        seen_author_names: set[str] = set()
        row_idx = 0
        for au in authors:
            nm_disp = str(au.get("name") or "").strip()
            nm_key = nm_disp.casefold()
            if nm_key and nm_key in seen_author_names:
                continue
            if nm_key:
                seen_author_names.add(nm_key)
            row_idx += 1
            rows.append({
                "article_url": article_url,
                "title": title,
                "title_source": title_source,
                "author_order": row_idx,
                "author_name": nm_disp,
                "author_source": str(au.get("source") or rec.get("author_source") or ""),
                "author_email": str(au.get("email") or ""),
                "email_match_confidence": "" if au.get("email_match_confidence") is None else str(au.get("email_match_confidence")),
                "article_emails": art_emails if row_idx == 1 else "",
                "unassigned_emails": unassigned if row_idx == 1 else "",
                "keyword": keyword,
            })
    return rows


def write_11col_csv(records: list[dict[str, Any]], output_path: Path | str) -> Path:
    """Write deterministic UTF-8 BOM CSV using the exact 11 columns in ``CSV_COLUMNS``."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = records_to_11col_rows(records)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
    return out
