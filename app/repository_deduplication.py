"""Cross-repository deduplication preserving provenance across multiple repositories.

Priority key order:
  1. Normalized DOI
  2. PMID
  3. PMCID
  4. Repository-specific identifier (``repository_id:native_id``)
  5. Canonical article URL
  6. Normalized title + first-author surname similarity fallback (>= 0.90)
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

from app.repository_discovery import canonicalize_repository_url
from app.repository_metadata import normalize_doi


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


def _record_keys(record: dict[str, Any]) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    doi = normalize_doi(record.get("doi"))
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
    canon = canonicalize_repository_url(record.get("article_url"))
    if canon:
        keys.append(("url", canon))
    return keys


def _merge_record(target: dict[str, Any], incoming: dict[str, Any], match_reason: str) -> None:
    """Merge provenance and missing richer fields into ``target`` without losing data."""
    repos = list(target.get("repositories") or ([target["repository_id"]] if target.get("repository_id") else []))
    for r in list(incoming.get("repositories") or ([incoming["repository_id"]] if incoming.get("repository_id") else [])):
        if r and r not in repos:
            repos.append(r)
    target["repositories"] = repos

    reasons = list(target.get("duplicate_match_reasons") or [])
    if match_reason not in reasons:
        reasons.append(match_reason)
    target["duplicate_match_reasons"] = reasons

    # Fill missing scalar fields from the incoming record.
    for fld in (
        "title", "doi", "abstract", "publication_date", "submission_date",
        "article_url", "pdf_url", "xml_url", "publication_type",
        "corresponding_author", "corresponding_email",
    ):
        if not target.get(fld) and incoming.get(fld):
            target[fld] = incoming[fld]
            if incoming.get("field_sources", {}).get(fld):
                target.setdefault("field_sources", {})[fld] = incoming["field_sources"][fld]
            if incoming.get("field_confidence", {}).get(fld) is not None:
                target.setdefault("field_confidence", {})[fld] = incoming["field_confidence"][fld]

    if target.get("is_open_access") is None and incoming.get("is_open_access") is not None:
        target["is_open_access"] = incoming["is_open_access"]

    # Prefer richer author list if target has none.
    if not target.get("authors") and incoming.get("authors"):
        target["authors"] = list(incoming["authors"])

    # Merge unique affiliations, keywords, emails, external IDs.
    target["affiliations"] = list(dict.fromkeys(list(target.get("affiliations") or []) + list(incoming.get("affiliations") or [])))
    target["keywords"] = list(dict.fromkeys(list(target.get("keywords") or []) + list(incoming.get("keywords") or [])))
    target["emails"] = list(dict.fromkeys(list(target.get("emails") or []) + list(incoming.get("emails") or [])))
    target["unassigned_emails"] = list(dict.fromkeys(list(target.get("unassigned_emails") or []) + list(incoming.get("unassigned_emails") or [])))
    target["editorial_emails"] = list(dict.fromkeys(list(target.get("editorial_emails") or []) + list(incoming.get("editorial_emails") or [])))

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
    """Deduplicate records across repositories while preserving multi-repository provenance."""
    unique: list[dict[str, Any]] = []
    index: dict[tuple[str, str], dict[str, Any]] = {}
    stats = {
        "input_count": len(records or []),
        "unique_count": 0,
        "duplicates_merged": 0,
        "by_doi": 0,
        "by_pmid": 0,
        "by_pmcid": 0,
        "by_repo_id": 0,
        "by_url": 0,
        "by_title_author": 0,
    }

    for rec in records or []:
        keys = _record_keys(rec)
        matched_target = None
        matched_reason = None

        for key in keys:
            if key in index:
                matched_target = index[key]
                matched_reason = f"by_{key[0]}"
                break

        if matched_target is None:
            nt = _norm_title(rec.get("title"))
            sa = _first_author_surname(rec)
            if len(nt) >= 24:
                for cand in unique:
                    cnt = _norm_title(cand.get("title"))
                    csa = _first_author_surname(cand)
                    if not cnt or (sa and csa and sa != csa):
                        continue
                    # When surnames are missing on either side, require stricter similarity.
                    req = title_similarity_threshold if (sa and csa) else 0.96
                    if SequenceMatcher(None, nt, cnt).ratio() >= req:
                        matched_target = cand
                        matched_reason = "by_title_author"
                        break

        if matched_target is not None and matched_reason is not None:
            _merge_record(matched_target, rec, matched_reason)
            stats["duplicates_merged"] += 1
            stats[matched_reason] = stats.get(matched_reason, 0) + 1
            # Register any newly acquired identifiers for subsequent lookups.
            for k in keys:
                index.setdefault(k, matched_target)
        else:
            copy_rec = dict(rec)
            copy_rec["repositories"] = list(dict.fromkeys(list(rec.get("repositories") or ([rec["repository_id"]] if rec.get("repository_id") else []))))
            unique.append(copy_rec)
            for k in keys:
                index.setdefault(k, copy_rec)

    stats["unique_count"] = len(unique)
    return unique, stats
