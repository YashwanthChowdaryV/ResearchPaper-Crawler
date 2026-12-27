"""Cross-source verification, incremental crawling, duplicate detection,
and adaptive extraction strategy planning.

All helpers in this module are pure or read-only against historical records:
they never delete, merge, or silently overwrite existing data.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import urlparse, urlunparse

from app.author_merger import (
    are_same_author,
    clean_display_text,
    compute_extraction_confidences,
    is_bad_title,
    is_valid_author_display_name,
    normalize_author_key,
)

DEFAULT_STRATEGY_ORDER = [
    "HTML_CITATION",
    "HTML_DUBLIN_CORE",
    "JSON_LD",
    "OJS_DOM",
    "PDF_METADATA",
    "PDF_LAYOUT",
    "PDF_OCR",
]

_FAILURE_WARNING_RE = re.compile(
    r"(?i)(failed|could\s+not\s+open|encrypted|not\s+confidently\s+extracted|no\s+reliable\s+pdf\s+author)"
)


def _normalize_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    text = str(doi).strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text)
    text = text.rstrip(".,;:)]}")
    return text if text.startswith("10.") else None


def _canonical_url_key(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlparse(str(url).strip())
    if not parsed.netloc:
        return None
    path = parsed.path.rstrip("/").lower()
    return urlunparse((parsed.scheme.lower() or "https", parsed.netloc.lower(), path, "", "", ""))


def _norm_title_key(title: str | None) -> str:
    cleaned = clean_display_text(title).casefold()
    cleaned = re.sub(r"[^\w\s]", " ", cleaned, flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


# ---------------------------------------------------------------------
# 3. Cross-Source Verification
# ---------------------------------------------------------------------

def verify_cross_source(
    html_title: str | None,
    pdf_title: str | None,
    selected_title: str | None,
    title_source: str | None,
    html_authors: list[str] | None,
    pdf_authors: list[str] | None,
    selected_authors: list[dict[str, Any]] | None,
    author_source: str | None,
    html_doi: str | None = None,
    pdf_doi: str | None = None,
    emails: list[str] | None = None,
    email_source: str | None = None,
) -> dict[str, Any]:
    """Compare HTML vs PDF metadata, compute independent confidences, and emit
    structured disagreements and review flags instead of silently overwriting."""
    disagreements: list[dict[str, Any]] = []
    review_flags: list[str] = []

    h_title = clean_display_text(html_title)
    p_title = clean_display_text(pdf_title)
    if h_title and p_title and not is_bad_title(h_title) and not is_bad_title(p_title):
        t_sim = SequenceMatcher(None, h_title.casefold(), p_title.casefold()).ratio()
        if t_sim < 0.80:
            disagreements.append({
                "field": "title",
                "type": "title_disagreement",
                "similarity": round(t_sim, 3),
                "html_value": h_title,
                "pdf_value": p_title,
            })
            review_flags.append("TITLE_HTML_PDF_DISAGREEMENT")
    elif not selected_title or is_bad_title(selected_title):
        review_flags.append("TITLE_MISSING_OR_INVALID")

    h_auths = [clean_display_text(a) for a in (html_authors or []) if is_valid_author_display_name(a)]
    p_auths = [clean_display_text(a) for a in (pdf_authors or []) if is_valid_author_display_name(a)]
    if h_auths and p_auths:
        overlap = sum(1 for ha in h_auths if any(are_same_author(ha, pa) for pa in p_auths))
        ratio = overlap / max(len(h_auths), len(p_auths))
        if len(h_auths) != len(p_auths) or ratio < 0.75:
            disagreements.append({
                "field": "authors",
                "type": "author_count_or_name_mismatch",
                "overlap_ratio": round(ratio, 3),
                "html_count": len(h_auths),
                "pdf_count": len(p_auths),
                "html_value": h_auths,
                "pdf_value": p_auths,
            })
            if ratio < 0.50:
                review_flags.append("AUTHORS_MAJOR_DISAGREEMENT")
            else:
                review_flags.append("AUTHORS_PARTIAL_MISMATCH")
    elif not (selected_authors or []):
        review_flags.append("AUTHORS_MISSING")

    h_doi = _normalize_doi(html_doi)
    p_doi = _normalize_doi(pdf_doi)
    if h_doi and p_doi and h_doi != p_doi:
        disagreements.append({
            "field": "doi",
            "type": "doi_disagreement",
            "html_value": h_doi,
            "pdf_value": p_doi,
        })
        review_flags.append("DOI_HTML_PDF_DISAGREEMENT")

    conf = compute_extraction_confidences(
        title=selected_title,
        title_source=title_source,
        html_title=html_title,
        pdf_title=pdf_title,
        authors=selected_authors,
        author_source=author_source,
        html_authors=html_authors,
        pdf_authors=pdf_authors,
        emails=emails,
        email_source=email_source,
    )

    if conf["title_confidence"] < 0.65 and selected_title:
        review_flags.append("LOW_TITLE_CONFIDENCE")
    if conf["author_confidence"] < 0.60 and (selected_authors or []):
        review_flags.append("LOW_AUTHOR_CONFIDENCE")

    return {
        "verified": len(disagreements) == 0 and not any(
            flag in review_flags
            for flag in ("TITLE_MISSING_OR_INVALID", "AUTHORS_MISSING")
        ),
        "disagreements": disagreements,
        "review_flags": list(dict.fromkeys(review_flags)),
        **conf,
    }


# ---------------------------------------------------------------------
# 4. Incremental Crawling
# ---------------------------------------------------------------------

def is_record_complete_for_skip(existing_article: dict[str, Any] | None) -> tuple[bool, str]:
    """Return (True, reason) ONLY when an existing Firestore article record has
    verified, successful, and complete extraction metadata.

    Records with missing/bad titles, no authors, missing pdf_id, missing
    title_source, or failure warnings remain eligible for reprocessing.
    """
    if not existing_article or not isinstance(existing_article, dict):
        return False, "not_found"

    title = existing_article.get("title")
    if not title or is_bad_title(title):
        return False, "missing_or_invalid_title"

    title_source = (existing_article.get("title_source") or "").strip().upper()
    if not title_source or title_source == "UNKNOWN":
        return False, "missing_title_source"

    if not existing_article.get("pdf_id"):
        return False, "missing_pdf_id"

    author_ids = existing_article.get("author_ids") or []
    pdf_authors = existing_article.get("pdf_authors") or []
    html_authors = existing_article.get("html_authors") or []
    if not author_ids and not pdf_authors and not html_authors:
        return False, "missing_authors"

    warnings = existing_article.get("extraction_warnings") or []
    for w in warnings:
        if _FAILURE_WARNING_RE.search(str(w)):
            return False, "previous_extraction_warning"

    status = str(existing_article.get("extraction_status") or "").upper()
    if status == "FAILED":
        return False, "previous_extraction_failed"

    return True, "complete_verified_record"


def should_skip_article(
    existing_article: dict[str, Any] | None,
    force_reprocess: bool = False,
    doi_match_article: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Decide whether to skip downloading/extracting an article."""
    if force_reprocess:
        return False, "force_reprocess_enabled"

    complete, reason = is_record_complete_for_skip(existing_article)
    if complete:
        return True, f"skip_url_match:{reason}"

    if doi_match_article:
        doi_complete, doi_reason = is_record_complete_for_skip(doi_match_article)
        if doi_complete:
            return True, f"skip_doi_match:{doi_reason}"
        return False, f"reprocess_doi_incomplete:{doi_reason}"

    return False, f"reprocess:{reason}"


# ---------------------------------------------------------------------
# 5. Cross-Journal Duplicate Detection (Read-Only)
# ---------------------------------------------------------------------

def _author_key_set(article: dict[str, Any]) -> set[str]:
    names: list[str] = []
    for field in ("authors", "html_authors", "pdf_authors"):
        vals = article.get(field) or []
        for item in vals:
            if isinstance(item, dict):
                name = item.get("name") or item.get("author_name") or ""
            else:
                name = str(item)
            key = normalize_author_key(name)
            if key:
                names.append(key)
    return set(names)


def detect_cross_journal_duplicates(articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Identify potential duplicate articles across journal URLs (read-only).

    Matching hierarchy:
      1. Normalized DOI (strongest identifier)
      2. Canonical article URL
      3. High normalized title similarity (>= 0.92) guarded by author overlap
         or matching publication year so distinct similarly titled papers are
         not falsely flagged as duplicates.

    Never modifies, merges, or deletes input records.
    """
    groups: list[dict[str, Any]] = []
    seen_pair_keys: set[tuple[str, ...]] = set()

    def _ref(art: dict[str, Any]) -> dict[str, Any]:
        return {
            "article_id": art.get("article_id") or art.get("_id"),
            "article_url": art.get("article_url"),
            "journal_id": art.get("journal_id"),
            "doi": _normalize_doi(art.get("doi")),
            "title": clean_display_text(art.get("title")),
        }

    def _add_group(match_type: str, confidence: float, items: list[dict[str, Any]], key_value: str) -> None:
        if len(items) < 2:
            return
        ids = tuple(sorted(str(x.get("article_id") or x.get("article_url") or "") for x in items))
        if ids in seen_pair_keys:
            return
        seen_pair_keys.add(ids)
        groups.append({
            "match_type": match_type,
            "match_key": key_value,
            "confidence": round(confidence, 3),
            "count": len(items),
            "articles": [_ref(x) for x in items],
        })

    # Pass 1: DOI exact match
    by_doi: dict[str, list[dict[str, Any]]] = {}
    for art in articles or []:
        doi = _normalize_doi(art.get("doi"))
        if doi:
            by_doi.setdefault(doi, []).append(art)
    for doi, items in by_doi.items():
        if len(items) >= 2:
            _add_group("DOI", 0.99, items, doi)

    # Pass 2: Canonical URL exact match
    by_url: dict[str, list[dict[str, Any]]] = {}
    for art in articles or []:
        ckey = _canonical_url_key(art.get("article_url"))
        if ckey:
            by_url.setdefault(ckey, []).append(art)
    for ckey, items in by_url.items():
        if len(items) >= 2:
            _add_group("CANONICAL_URL", 0.97, items, ckey)

    # Pass 3: Guarded normalized title similarity
    indexed = []
    for art in articles or []:
        tkey = _norm_title_key(art.get("title"))
        if len(tkey) >= 25:
            indexed.append((art, tkey, _author_key_set(art), art.get("publication_year")))

    for i in range(len(indexed)):
        art_a, ta, auth_a, year_a = indexed[i]
        doi_a = _normalize_doi(art_a.get("doi"))
        for j in range(i + 1, len(indexed)):
            art_b, tb, auth_b, year_b = indexed[j]
            doi_b = _normalize_doi(art_b.get("doi"))
            # Distinct non-empty DOIs indicate distinct publications.
            if doi_a and doi_b and doi_a != doi_b:
                continue
            # Fast exact-safe length-ratio bound before SequenceMatcher.
            la, lb = len(ta), len(tb)
            if (2 * min(la, lb)) / (la + lb) < 0.92:
                continue
            sm = SequenceMatcher(None, ta, tb)
            if sm.quick_ratio() < 0.92:
                continue
            sim = sm.ratio()
            if sim < 0.92:
                continue
            # Require author overlap OR same publication year when available.
            shared_authors = bool(auth_a and auth_b and auth_a.intersection(auth_b))
            same_year = (year_a is not None and year_b is not None and str(year_a) == str(year_b))
            different_authors_explicit = bool(auth_a and auth_b and not shared_authors)
            if different_authors_explicit:
                continue
            if not (shared_authors or same_year or (not auth_a and not auth_b)):
                continue
            conf = 0.88 if shared_authors else 0.78
            _add_group("TITLE_SIMILARITY", min(conf, sim), [art_a, art_b], ta[:120])

    return groups


# ---------------------------------------------------------------------
# 6. Adaptive Extraction Fallback & Trace
# ---------------------------------------------------------------------

class StrategyTrace:
    """Audit trail recording which extraction strategy succeeded, failed, or was skipped."""

    def __init__(self, planned_order: list[str]):
        self.planned_order = list(planned_order)
        self.steps: list[dict[str, Any]] = []

    def record(self, strategy: str, status: str, reason: str = "") -> None:
        self.steps.append({
            "strategy": strategy,
            "status": status,
            "reason": reason,
        })

    def to_dict(self) -> dict[str, Any]:
        return {
            "planned_order": self.planned_order,
            "steps": list(self.steps),
            "succeeded": [s["strategy"] for s in self.steps if s["status"] == "succeeded"],
            "skipped": [s["strategy"] for s in self.steps if s["status"] == "skipped"],
            "failed": [s["strategy"] for s in self.steps if s["status"] == "failed"],
        }


def plan_extraction_strategy(
    platform: str | None = None,
    validated_profile: dict[str, Any] | None = None,
    has_usable_native_text: bool = True,
    previous_failures: list[str] | None = None,
) -> list[str]:
    """Select an ordered fallback strategy list.

    Safety rule: unvalidated adapter profiles (``status != 'validated'``) are
    STRICTLY ignored and never influence production strategy ordering.
    """
    order = list(DEFAULT_STRATEGY_ORDER)

    if validated_profile and validated_profile.get("status") == "validated":
        strats = validated_profile.get("winning_strategies") or {}
        title_wins = strats.get("title_source") or {}
        if title_wins:
            best_src = max(title_wins.items(), key=lambda kv: kv[1])[0]
            mapped = "OJS_DOM" if "DOM" in best_src.upper() else best_src.upper()
            if mapped in order:
                order.remove(mapped)
                order.insert(0, mapped)

    # Avoid unnecessary OCR whenever embedded PDF text is already usable.
    if has_usable_native_text and "PDF_OCR" in order:
        order.remove("PDF_OCR")

    # Deprioritize previously failed strategies rather than retrying blindly first.
    if previous_failures:
        failed_set = {f.upper() for f in previous_failures}
        ok_steps = [s for s in order if s.upper() not in failed_set]
        failed_steps = [s for s in order if s.upper() in failed_set]
        order = ok_steps + failed_steps

    return order
