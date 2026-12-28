"""Version-aware cross-repository deduplication preserving multi-repository provenance.

Rules:
  - Computes ``(canonical_article_id, version_tag)`` for every record.
  - Records with **distinct explicit versions** (e.g. ``v1`` vs ``v2``) are NEVER merged;
    they stay separate version-level records sharing ``canonical_article_id``.
  - Same-version duplicates match by: DOI -> PMID -> PMCID -> repo_id -> canonical URL ->
    normalized title + matching first-author surname (never merges on title alone!).
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

from app.repository_discovery import canonicalize_repository_url
from app.repository_metadata import extract_version_info, normalize_doi


def _norm_title(title: str | None) -> str:
    if not title:
        return ""
    nfkd = unicodedata.normalize("NFKD", str(title))
    ascii_low = "".join(ch for ch in nfkd if not unicodedata.combining(ch)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", ascii_low).strip()


def _first_author_surname(record: dict[str, Any]) -> str:
    authors = record.get("authors") or []
    if not authors:
        return ""
    raw = str(authors[0].get("name") or "").strip()
    if not raw:
        return ""
    nfkd = unicodedata.normalize("NFKD", raw)
    ascii_low = "".join(ch for ch in nfkd if not unicodedata.combining(ch)).casefold()
    parts = re.findall(r"[a-z]+", ascii_low)
    return parts[-1] if parts else ""


def _ensure_version_identity(record: dict[str, Any]) -> tuple[str | None, str | None]:
    canon_id, vtag = extract_version_info(
        doi=record.get("doi"),
        article_url=record.get("article_url"),
        explicit_version=record.get("version"),
    )
    if canon_id and not record.get("canonical_article_id"):
        record["canonical_article_id"] = canon_id
    if vtag and not record.get("version"):
        record["version"] = vtag
    return record.get("canonical_article_id"), record.get("version")


def _record_keys(record: dict[str, Any]) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    doi = normalize_doi(record.get("doi"))
    canon_id, vtag = _ensure_version_identity(record)
    if doi:
        keys.append(("doi", doi))
    ext = record.get("external_ids") or {}
    if ext.get("pmid"):
        keys.append(("pmid", str(ext["pmid"]).strip().lower()))
    if ext.get("pmcid"):
        pmcid = str(ext["pmcid"]).strip().upper()
        if not pmcid.startswith("PMC"):
            pmcid = f"PMC{pmcid}"
        keys.append(("pmcid", pmcid))
    repo_id = record.get("repository_id") or "unknown"
    if ext.get("repository_record_id"):
        keys.append(("repo_id", f"{repo_id}:{str(ext['repository_record_id']).strip().lower()}"))
    canon_url = canonicalize_repository_url(record.get("article_url"))
    if canon_url:
        keys.append(("url", canon_url))
    return keys


def _versions_conflict(rec_a: dict[str, Any], rec_b: dict[str, Any]) -> bool:
    """Return True if both records carry DIFFERENT explicit version tags (e.g. v1 vs v2)."""
    va = (rec_a.get("version") or "").strip().lower()
    vb = (rec_b.get("version") or "").strip().lower()
    return bool(va and vb and va != vb)


def _merge_record(target: dict[str, Any], incoming: dict[str, Any], match_reason: str) -> None:
    repos = list(target.get("repositories") or ([target["repository_id"]] if target.get("repository_id") else []))
    for r in list(incoming.get("repositories") or ([incoming["repository_id"]] if incoming.get("repository_id") else [])):
        if r and r not in repos:
            repos.append(r)
    target["repositories"] = repos

    reasons = list(target.get("duplicate_match_reasons") or [])
    if match_reason not in reasons:
        reasons.append(match_reason)
    target["duplicate_match_reasons"] = reasons

    # Fill missing scalar fields without overwriting existing richer values.
    for fld in (
        "title", "doi", "canonical_article_id", "version", "abstract",
        "publication_date", "submission_date", "license", "article_url",
        "pdf_url", "xml_url", "publication_type", "corresponding_author", "corresponding_email",
    ):
        if not target.get(fld) and incoming.get(fld):
            target[fld] = incoming[fld]
            if (incoming.get("field_sources") or {}).get(fld):
                target.setdefault("field_sources", {})[fld] = incoming["field_sources"][fld]
            if (incoming.get("field_confidence") or {}).get(fld) is not None:
                target.setdefault("field_confidence", {})[fld] = incoming["field_confidence"][fld]

    if target.get("is_open_access") is None and incoming.get("is_open_access") is not None:
        target["is_open_access"] = incoming["is_open_access"]

    if not target.get("authors") and incoming.get("authors"):
        target["authors"] = list(incoming["authors"])

    for list_fld in ("affiliations", "keywords", "subject_categories", "emails", "unassigned_emails", "editorial_emails", "revision_dates"):
        target[list_fld] = list(dict.fromkeys(list(target.get(list_fld) or []) + list(incoming.get(list_fld) or [])))

    ext = dict(target.get("external_ids") or {})
    for k, v in (incoming.get("external_ids") or {}).items():
        if v and not ext.get(k):
            ext[k] = v
    target["external_ids"] = ext

    if not target.get("pdf_info") and incoming.get("pdf_info"):
        target["pdf_info"] = incoming["pdf_info"]


def deduplicate_repository_records(
    records: list[dict[str, Any]],
    title_similarity_threshold: float = 0.90,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Version-aware cross-repository deduplication preserving distinct revisions."""
    unique: list[dict[str, Any]] = []
    index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    stats = {
        "input_count": len(records or []),
        "unique_count": 0,
        "duplicates_merged": 0,
        "distinct_versions_preserved": 0,
        "by_doi": 0,
        "by_pmid": 0,
        "by_pmcid": 0,
        "by_repo_id": 0,
        "by_url": 0,
        "by_title_author": 0,
    }

    for rec in records or []:
        copy_rec = dict(rec)
        copy_rec["repositories"] = list(dict.fromkeys(list(rec.get("repositories") or ([rec["repository_id"]] if rec.get("repository_id") else []))))
        keys = _record_keys(copy_rec)
        matched_target = None
        matched_reason = None
        saw_version_conflict = False

        for key in keys:
            for cand in index.get(key, []):
                if _versions_conflict(cand, copy_rec):
                    saw_version_conflict = True
                    continue
                matched_target = cand
                matched_reason = f"by_{key[0]}"
                break
            if matched_target is not None:
                break

        # Fallback: normalized title + mandatory matching first-author surname (NEVER title alone!).
        if matched_target is None and not saw_version_conflict:
            nt = _norm_title(copy_rec.get("title"))
            sa = _first_author_surname(copy_rec)
            if len(nt) >= 24 and sa:
                for cand in unique:
                    if _versions_conflict(cand, copy_rec):
                        saw_version_conflict = True
                        continue
                    csa = _first_author_surname(cand)
                    if not csa or sa != csa:
                        continue
                    cnt = _norm_title(cand.get("title"))
                    if cnt and SequenceMatcher(None, nt, cnt).ratio() >= title_similarity_threshold:
                        matched_target = cand
                        matched_reason = "by_title_author"
                        break

        if matched_target is not None and matched_reason is not None:
            _merge_record(matched_target, copy_rec, matched_reason)
            stats["duplicates_merged"] += 1
            stats[matched_reason] = stats.get(matched_reason, 0) + 1
            for k in keys:
                lst = index.setdefault(k, [])
                if matched_target not in lst:
                    lst.append(matched_target)
        else:
            if saw_version_conflict:
                stats["distinct_versions_preserved"] += 1
            unique.append(copy_rec)
            for k in keys:
                index.setdefault(k, []).append(copy_rec)

    # Record cross-version links on all revisions sharing a canonical_article_id.
    by_canon: dict[str, list[dict[str, Any]]] = {}
    for u in unique:
        cid = u.get("canonical_article_id")
        if cid:
            by_canon.setdefault(cid, []).append(u)
    for cid, grp in by_canon.items():
        if len(grp) > 1:
            hist = [
                {"version": g.get("version"), "doi": g.get("doi"), "article_url": g.get("article_url"), "publication_date": g.get("publication_date")}
                for g in grp
            ]
            for g in grp:
                g["version_history"] = hist

    stats["unique_count"] = len(unique)
    return unique, stats
