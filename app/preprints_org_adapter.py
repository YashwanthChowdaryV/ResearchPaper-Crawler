"""Dedicated deep extraction adapter for Preprints.org (Stages 2–4).

Combines all legitimately accessible public sources in ranked provenance order:
  1. Official Preprints.org public subject browse HTML (``/subject/browse/{slug}``)
  2. Official Preprints.org RSS 2.0 newest feed (``/rss/newest.xml`` — fetched once)
  3. Official Europe PMC PPR API (``SRC:PPR AND PUBLISHER:"Preprints.org"`` — versionList & ORCIDs)
  4. Official Crossref REST API (``prefix:10.20944`` + cached ``/works/{doi}`` — ORCIDs, license,
     dates, version, ``relation.is-preprint-of``, ``relation.has-version``)
  5. Official OpenAlex API (``api.openalex.org/works/doi:{doi}`` — institutional affiliations,
     ORCIDs, ``abstract_inverted_index``, **original preprint ``/frontend/manuscript/.../download_pub``
     PDF URLs**, and strictly separated ``published_version_pdf_url`` journal OA PDFs)

Strictly respects ``robots.txt`` (never scrapes ``/search*``) and Akamai Bot Manager gates
(never bypasses or retries Akamai-protected detail/download pages).
"""
from __future__ import annotations

from datetime import datetime, timezone
import gzip
import html as html_lib
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from app.repository_adapters import BaseRepositoryAdapter
from app.repository_discovery import (
    RepositoryQuery,
    build_europe_pmc_query,
    matches_keyword_and_filters,
)
from app.repository_metadata import (
    clean_text,
    extract_version_info,
    normalize_doi,
    set_field,
)
from app.repository_parser import (
    merge_repository_metadata,
    parse_crossref_item,
    parse_europe_pmc_item,
    parse_preprints_org_rss_xml,
    parse_preprints_org_subject_html,
)
from app.repository_profiles import RepositoryPlatformSpec
from app.repository_public_sources import (
    _request_with_retry,
    crossref_work_by_doi,
    crossref_works_search,
    europe_pmc_search,
    fetch_public_html,
    preprints_org_rss_feed,
    preprints_org_subject_page,
)

OPENALEX_WORKS_BASE = "https://api.openalex.org/works"
PREPRINTS_ORG_SUBJECT_SLUGS: dict[str, str] = {
    "medicine": "medicine-and-pharmacology",
    "pharmacology": "medicine-and-pharmacology",
    "neurology": "medicine-and-pharmacology",
    "psychology": "psychology",
    "mental health": "psychology",
    "biology": "biology-and-life-sciences",
    "life sciences": "biology-and-life-sciences",
    "neuroscience": "biology-and-life-sciences",
    "chemistry": "chemistry-and-materials-science",
}

# Field-level source priority ranking (higher wins on conflict; never overwrites stronger official data).
SOURCE_RANK: dict[str, int] = {
    "PREPRINTS_ORG_SUBJECT_HTML": 95,
    "PREPRINTS_ORG_OFFICIAL_API": 94,
    "PREPRINTS_ORG_OFFICIAL_LINK": 90,
    "PREPRINTS_ORG_DOI_LOOKUP": 88,
    "PREPRINTS_ORG_RSS": 85,
    "EUROPE_PMC_PPR": 82,
    "EUROPE_PMC_REST": 82,
    "CROSSREF_RELATION": 81,
    "CROSSREF_API": 80,
    "CROSSREF_10.20944": 80,
    "CROSSREF_ENRICHMENT": 80,
    "OPENALEX_API": 70,
    "SECONDARY": 40,
    "INFERRED": 30,
}

_ORCID_RE = re.compile(r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])", re.I)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_orcid(raw: str | None) -> str | None:
    if not raw:
        return None
    m = _ORCID_RE.search(str(raw))
    return f"https://orcid.org/{m.group(1).upper()}" if m else None


def resolve_subject_slug(subject: str | None = None, keyword: str | None = None) -> str:
    probe = f"{subject or ''} {keyword or ''}".casefold()
    for token, slug in PREPRINTS_ORG_SUBJECT_SLUGS.items():
        if token in probe:
            return slug
    return "medicine-and-pharmacology"


def manuscript_url_to_doi(url: str | None) -> str | None:
    """Convert ``https://www.preprints.org/manuscript/202512.1733/v1`` to its canonical DOI."""
    if not url:
        return None
    m = re.search(r"/manuscript/(\d+\.\d+)(?:/(v\d+))?", url, re.I)
    if not m:
        return None
    ver = m.group(2) or "v1"
    return normalize_doi(f"10.20944/preprints{m.group(1)}.{ver}")


def normalize_abstract_preserving_paragraphs(raw: str | None) -> str | None:
    """Normalize XML/HTML abstract text while preserving paragraph breaks (``\\n\\n``)."""
    if not raw:
        return None
    txt = html_lib.unescape(str(raw))
    # Turn paragraph/section/line-break boundaries into blank lines.
    txt = re.sub(r"</?(?:jats:)?(?:p|sec|div|br)\b[^>]*>", "\n\n", txt, flags=re.I)
    txt = re.sub(r"</?(?:jats:)?title\b[^>]*>", "\n\n", txt, flags=re.I)
    # Remove any remaining markup tags cleanly.
    txt = re.sub(r"<[^>]+>", " ", txt)
    # Collapse horizontal whitespace inside each paragraph without losing paragraph boundaries.
    paras = [re.sub(r"[ \t\r\f\v]+", " ", p).strip() for p in re.split(r"\n{2,}", txt)]
    paras = [p for p in paras if p]
    return "\n\n".join(paras) if paras else None


def reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    """Reconstruct readable abstract text from OpenAlex ``abstract_inverted_index``."""
    if not isinstance(inverted_index, dict) or not inverted_index:
        return None
    pos_map: dict[int, str] = {}
    for token, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for p in positions:
            if isinstance(p, int) and p >= 0:
                pos_map[p] = str(token)
    if not pos_map:
        return None
    ordered = [pos_map[i] for i in sorted(pos_map)]
    return normalize_abstract_preserving_paragraphs(" ".join(ordered))


def is_truncated_abstract(text: str | None) -> bool:
    """Detect clearly truncated snippets (e.g. ellipsis or <100 chars) without false positives."""
    if not text:
        return True
    s = text.strip()
    if s.endswith(("...", "…", "[...]", "[…]")):
        return True
    return len(s) < 80


def _source_rank(source: str | None) -> int:
    return SOURCE_RANK.get(str(source or ""), 50)


def _norm_compare(value: Any) -> str:
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip().casefold()
    return repr(value)


def reconcile_field(
    record: dict[str, Any],
    field_name: str,
    value: Any,
    source: str,
    confidence: float,
    allow_replace_truncated: bool = False,
) -> bool:
    """Set or reconcile a field using explicit source ranking, timestamp, and conflict tracking.

    Never overwrites stronger official metadata with weaker secondary data (unless
    ``allow_replace_truncated=True`` and an abstract is genuinely truncated while the
    candidate is substantially more complete).
    """
    if value is None or value == "" or value == []:
        return False
    now = _utcnow()
    record.setdefault("field_sources", {})
    record.setdefault("field_confidence", {})
    meta_map = record.setdefault("field_metadata", {})
    existing = record.get(field_name)
    existing_source = record["field_sources"].get(field_name)
    existing_rank = _source_rank(existing_source)
    new_rank = _source_rank(source)

    if not existing:
        set_field(record, field_name, value, source, confidence, overwrite=True)
        meta_map[field_name] = {
            "source": source,
            "confidence": round(max(0.0, min(1.0, float(confidence))), 3),
            "rank": new_rank,
            "retrieved_at": now,
            "conflicts": [],
        }
        return True

    # Identical value -> no conflict.
    if _norm_compare(existing) == _norm_compare(value):
        return False

    # Special abstract safeguard: replace truncated snippet with substantially fuller abstract.
    replace_for_completeness = (
        allow_replace_truncated
        and field_name == "abstract"
        and isinstance(existing, str)
        and isinstance(value, str)
        and (
            (is_truncated_abstract(existing) and not is_truncated_abstract(value) and len(value) > len(existing) + 20)
            or (len(value) > len(existing) * 1.4 and len(existing) < 250)
        )
    )

    entry = meta_map.setdefault(field_name, {
        "source": existing_source,
        "confidence": record["field_confidence"].get(field_name),
        "rank": existing_rank,
        "retrieved_at": now,
        "conflicts": [],
    })
    conflict_rec = {
        "existing_source": existing_source,
        "candidate_source": source,
        "candidate_rank": new_rank,
        "existing_len": len(existing) if isinstance(existing, (str, list)) else None,
        "candidate_len": len(value) if isinstance(value, (str, list)) else None,
        "candidate_preview": str(value)[:120],
        "recorded_at": now,
        "accepted": bool(replace_for_completeness or new_rank > existing_rank),
    }

    if replace_for_completeness or new_rank > existing_rank:
        conflict_rec["replaced_preview"] = str(existing)[:120]
        set_field(record, field_name, value, source, confidence, overwrite=True)
        entry["source"] = source
        entry["confidence"] = round(max(0.0, min(1.0, float(confidence))), 3)
        entry["rank"] = new_rank
        entry["retrieved_at"] = now
        entry.setdefault("conflicts", []).append(conflict_rec)
        return True

    entry.setdefault("conflicts", []).append(conflict_rec)
    return False


def _author_name_parts(raw_name: str | None) -> tuple[str, str, str]:
    """Return ``(normalized_full, surname, first_initial)`` handling both name orders.

    Handles ``"Magdalena Białoń"`` and Europe PMC ``"Aliyev RR"`` / ``"Białoń M"`` conservatively.
    """
    txt = re.sub(r"[^a-z0-9\s-]", "", (raw_name or "").casefold()).strip()
    # Fold diacritics only for matching keys (display name is ALWAYS preserved unchanged).
    import unicodedata
    txt = "".join(c for c in unicodedata.normalize("NFKD", txt) if not unicodedata.combining(c))
    toks = [t for t in txt.split() if t]
    if not toks:
        return ("", "", "")
    if len(toks) == 1:
        return (toks[0], toks[0], "")
    # Europe PMC format: "Surname Initials" (e.g. "aliyev rr" or "smith j").
    if len(toks) == 2 and len(toks[1]) <= 3 and toks[1].isalpha() and len(toks[0]) > 2:
        surname, given_init = toks[0], toks[1][0]
        return (f"{given_init} {surname}", surname, given_init)
    surname = toks[-1]
    given_init = toks[0][0]
    return (" ".join(toks), surname, given_init)


def _match_author_strictly(
    target: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str | None]:
    """Match an author against candidate dicts WITHOUT blind positional fallback or surname collision."""
    t_orcid = normalize_orcid(target.get("orcid"))
    if t_orcid:
        for c in candidates:
            if normalize_orcid(c.get("orcid")) == t_orcid:
                return c, "ORCID_EXACT"

    t_full, t_sur, t_init = _author_name_parts(target.get("name"))
    if not t_sur:
        return None, None

    exact_hits = [c for c in candidates if _author_name_parts(c.get("name"))[0] == t_full and t_full]
    if len(exact_hits) == 1:
        return exact_hits[0], "FULL_NAME_EXACT"

    if t_init:
        si_hits = [
            c for c in candidates
            if _author_name_parts(c.get("name"))[1] == t_sur
            and _author_name_parts(c.get("name"))[2] == t_init
        ]
        if len(si_hits) == 1:
            return si_hits[0], "SURNAME_INITIAL_UNIQUE"

    return None, None


def _extract_authors_from_crossref(cr_item: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for a in (cr_item.get("author") or []):
        nm = clean_text(f"{a.get('given', '')} {a.get('family', '')}") or clean_text(a.get("name"))
        if not nm:
            continue
        affs = [clean_text(x.get("name")) for x in (a.get("affiliation") or []) if clean_text(x.get("name"))]
        entry: dict[str, Any] = {
            "name": nm,
            "author_order": len(out) + 1,
            "source": "CROSSREF_API",
            "email": None,
            "email_match_source": None,
            "email_match_confidence": None,
            "affiliations": affs,
        }
        orcid = normalize_orcid(a.get("ORCID"))
        if orcid:
            entry["orcid"] = orcid
        if affs:
            entry["affiliation_source"] = "CROSSREF_API"
            entry["affiliation_match_method"] = "SOURCE_EXPLICIT"
        out.append(entry)
    return out


def _extract_authors_from_openalex(oa_work: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for a in (oa_work.get("authorships") or []):
        au_obj = a.get("author") or {}
        nm = clean_text(au_obj.get("display_name") or a.get("raw_author_name"))
        if not nm:
            continue
        insts = [clean_text(i.get("display_name")) for i in (a.get("institutions") or []) if clean_text(i.get("display_name"))]
        ror_ids = [i.get("ror") for i in (a.get("institutions") or []) if i.get("ror")]
        entry: dict[str, Any] = {
            "name": nm,
            "author_order": len(out) + 1,
            "source": "OPENALEX_API",
            "email": None,
            "email_match_source": None,
            "email_match_confidence": None,
            "affiliations": insts,
        }
        orcid = normalize_orcid(au_obj.get("orcid"))
        if orcid:
            entry["orcid"] = orcid
        if insts:
            entry["affiliation_source"] = "OPENALEX_API"
            entry["affiliation_match_method"] = "SOURCE_EXPLICIT"
        if ror_ids:
            entry["institution_ror_ids"] = ror_ids
        out.append(entry)
    return out


def _compare_and_recover_authors(
    record: dict[str, Any],
    source_author_lists: dict[str, list[dict[str, Any]]],
) -> None:
    """Recover missing authors and conservatively map ORCIDs & affiliations across sources."""
    existing = list(record.get("authors") or [])
    counts = {src: len(lst) for src, lst in source_author_lists.items() if lst}

    # Recover authors if missing using ranked sources.
    if not existing:
        ranked = sorted(source_author_lists.items(), key=lambda kv: _source_rank(kv[0]), reverse=True)
        for src, lst in ranked:
            if lst:
                existing = [dict(a) for a in lst]
                reconcile_field(record, "authors", existing, src, 0.90 if "CROSSREF" in src else 0.85)
                break

    # Cross-check author counts/order and record comparison transparently.
    order_checks: dict[str, bool] = {}
    if existing:
        ex_sig = [_author_name_parts(a.get("name"))[1] for a in existing]
        for src, lst in source_author_lists.items():
            if not lst:
                continue
            cand_sig = [_author_name_parts(a.get("name"))[1] for a in lst]
            order_checks[src] = (ex_sig == cand_sig)

        # Strict non-positional enrichment of ORCIDs & affiliations onto existing ordered authors.
        for src, lst in sorted(source_author_lists.items(), key=lambda kv: _source_rank(kv[0]), reverse=True):
            if not lst:
                continue
            for au in existing:
                match, method = _match_author_strictly(au, lst)
                if not match:
                    continue
                if match.get("orcid") and not au.get("orcid"):
                    au["orcid"] = match["orcid"]
                    au["orcid_source"] = src
                if match.get("affiliations") and not au.get("affiliations"):
                    au["affiliations"] = list(match["affiliations"])
                    au["affiliation_source"] = src
                    au["affiliation_match_method"] = method
                    if match.get("institution_ror_ids"):
                        au["institution_ror_ids"] = list(match["institution_ror_ids"])

        # Guarantee clean sequential author_order (1..N).
        for idx, au in enumerate(existing, 1):
            au["author_order"] = idx
        record["authors"] = existing

        # Update record-level unique affiliations ONLY from actual mapped/explicit affiliations.
        all_affs: list[str] = list(record.get("affiliations") or [])
        aff_src = (record.get("field_sources") or {}).get("affiliations")
        for au in existing:
            for af in (au.get("affiliations") or []):
                if af and af not in all_affs:
                    all_affs.append(af)
                    if not aff_src:
                        aff_src = au.get("affiliation_source") or "OPENALEX_API"
        if all_affs:
            reconcile_field(record, "affiliations", all_affs, aff_src or "OPENALEX_API", 0.90)

    record["author_comparison"] = {
        "counts_by_source": counts,
        "order_matches_primary": order_checks,
        "has_count_disagreement": len(set(counts.values())) > 1 if counts else False,
        "has_order_disagreement": any(v is False for v in order_checks.values()),
    }


def _is_preprints_org_url(url: str | None) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("preprints.org")


def _init_pdf_fields(record: dict[str, Any]) -> None:
    record.setdefault("preprint_pdf_url", None)
    record.setdefault("preprint_pdf_candidates", [])
    record.setdefault("preprint_pdf_download_status", "UNAVAILABLE")
    record.setdefault("published_version_pdf_url", None)
    record.setdefault("published_pdf_download_status", "UNAVAILABLE")


def _add_preprint_pdf_candidate(record: dict[str, Any], url: str, source: str, priority: int) -> None:
    _init_pdf_fields(record)
    cands = record["preprint_pdf_candidates"]
    if any(c.get("url") == url for c in cands):
        return
    cands.append({"url": url, "source": source, "priority": priority})
    cands.sort(key=lambda x: x["priority"])
    best = cands[0]["url"]
    record["preprint_pdf_url"] = best
    # Mirror ONLY genuine original preprint PDF candidates into pdf_url (never journal PDFs!).
    set_field(record, "pdf_url", best, cands[0]["source"], 0.85 if "download_pub" in best else 0.55, overwrite=True)
    if record["preprint_pdf_download_status"] == "UNAVAILABLE":
        record["preprint_pdf_download_status"] = "NOT_ATTEMPTED"


def sync_pdf_download_statuses(record: dict[str, Any]) -> None:
    """Keep ``preprint_pdf_download_status`` synchronized with ``pdf_download_attempts``."""
    _init_pdf_fields(record)
    attempts = record.get("pdf_download_attempts") or []
    if not attempts:
        return
    last = attempts[-1]
    if last.get("pdf_signature_valid"):
        record["preprint_pdf_download_status"] = "DUPLICATE_SKIPPED" if last.get("download_result") == "DUPLICATE_SKIPPED" else "VALID_PDF"
    else:
        reason = last.get("failure_reason") or last.get("download_result") or "FAILED"
        record["preprint_pdf_download_status"] = f"FAILED:{reason}"


def _update_published_version(
    record: dict[str, Any],
    published_doi: str | None = None,
    publication_title: str | None = None,
    publication_date: str | None = None,
    journal_name: str | None = None,
    published_pdf_url: str | None = None,
    relationship_source: str | None = None,
) -> None:
    """Maintain structured ``published_version`` object strictly separate from preprint fields."""
    _init_pdf_fields(record)
    norm_pre = normalize_doi(record.get("doi"))
    norm_pub = normalize_doi(published_doi)
    if norm_pub and norm_pub == norm_pre:
        norm_pub = None
    pv = dict(record.get("published_version") or {
        "preprint_doi": norm_pre,
        "published_doi": None,
        "publication_title": None,
        "publication_date": None,
        "journal_name": None,
        "published_pdf_url": None,
        "published_pdf_candidates": [],
        "relationship_source": None,
        "published_pdf_download_status": "UNAVAILABLE",
    })
    pv["preprint_doi"] = norm_pre or pv.get("preprint_doi")
    if norm_pub and not pv.get("published_doi"):
        pv["published_doi"] = norm_pub
        record.setdefault("external_ids", {})["published_version_doi"] = norm_pub
    if publication_title and not pv.get("publication_title"):
        pv["publication_title"] = clean_text(publication_title)
    if publication_date and not pv.get("publication_date"):
        pv["publication_date"] = str(publication_date)
    if journal_name and not pv.get("journal_name"):
        pv["journal_name"] = clean_text(journal_name)
    if relationship_source and not pv.get("relationship_source"):
        pv["relationship_source"] = relationship_source
    if published_pdf_url:
        cands = list(pv.get("published_pdf_candidates") or [])
        if published_pdf_url not in cands:
            cands.append(published_pdf_url)
        pv["published_pdf_candidates"] = cands
        if not pv.get("published_pdf_url"):
            pv["published_pdf_url"] = published_pdf_url
            record["published_version_pdf_url"] = published_pdf_url
            record.setdefault("field_sources", {})["published_version_pdf_url"] = relationship_source or "OPENALEX_API"
            if pv["published_pdf_download_status"] == "UNAVAILABLE":
                pv["published_pdf_download_status"] = "NOT_ATTEMPTED"
                record["published_pdf_download_status"] = "NOT_ATTEMPTED"
    record["published_version"] = pv


def resolve_published_version_from_crossref(record: dict[str, Any], cr_item: dict[str, Any], is_published_work: bool = False) -> None:
    """Extract ``relation.is-preprint-of`` or published Crossref work metadata."""
    if not cr_item:
        return
    if is_published_work:
        pub_doi = normalize_doi(cr_item.get("DOI"))
        titles = cr_item.get("title") or []
        containers = cr_item.get("container-title") or []
        pub_date = None
        for dk in ("published-online", "published-print", "issued", "created"):
            dp = ((cr_item.get(dk) or {}).get("date-parts") or [[]])[0]
            if dp:
                pub_date = "-".join(f"{int(x):02d}" if i > 0 else f"{int(x):04d}" for i, x in enumerate(dp[:3]))
                break
        _update_published_version(
            record,
            published_doi=pub_doi,
            publication_title=titles[0] if titles else None,
            publication_date=pub_date,
            journal_name=containers[0] if containers else None,
            relationship_source="CROSSREF_RELATION",
        )
        return

    rel = cr_item.get("relation") or {}
    pre_of = rel.get("is-preprint-of") or []
    if pre_of and isinstance(pre_of[0], dict) and pre_of[0].get("id"):
        _update_published_version(record, published_doi=pre_of[0]["id"], relationship_source="CROSSREF_RELATION")


async def fetch_openalex_work_by_doi(
    client: httpx.AsyncClient,
    doi: str,
    delay: float = 0.3,
) -> dict[str, Any] | None:
    """Fetch public OpenAlex scholarly metadata for a DOI (no API key required)."""
    norm = normalize_doi(doi)
    if not norm:
        return None
    try:
        r = await _request_with_retry(
            client,
            "GET",
            f"{OPENALEX_WORKS_BASE}/doi:{norm}",
            delay=delay,
            retries=1,
            params={"mailto": "researchreach@example.org"},
        )
        if r.status_code != 200:
            return None
        data = r.json()
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def enrich_record_with_openalex(record: dict[str, Any], oa_work: dict[str, Any]) -> dict[str, Any]:
    """Enrich affiliations, ORCIDs, abstract, **original preprint ``download_pub`` PDF**, and
    strictly separated ``published_version`` / ``published_version_pdf_url`` from OpenAlex.

    Never overwrites stronger primary title, authors, abstract, or preprint DOI.
    """
    _init_pdf_fields(record)
    if not oa_work:
        return record

    # 1. Recover abstract from OpenAlex inverted index ONLY when missing or truncated.
    oa_abs = reconstruct_openalex_abstract(oa_work.get("abstract_inverted_index"))
    if oa_abs:
        reconcile_field(record, "abstract", oa_abs, "OPENALEX_API", 0.78, allow_replace_truncated=True)

    # 2. Extract OA authors for strict non-positional recovery / affiliation / ORCID enrichment.
    oa_authors = _extract_authors_from_openalex(oa_work)
    if oa_authors:
        existing_src = (record.get("field_sources") or {}).get("authors") or "PRIMARY"
        _compare_and_recover_authors(record, {existing_src: list(record.get("authors") or []), "OPENALEX_API": oa_authors})

    # 3. Inspect ALL OpenAlex locations to cleanly separate original preprint PDFs vs published journal PDFs!
    norm_pre_doi = normalize_doi(record.get("doi"))
    oa_doi = normalize_doi(oa_work.get("doi"))
    is_oa_published_work = bool(oa_doi and norm_pre_doi and oa_doi != norm_pre_doi)

    all_locs = list(oa_work.get("locations") or [])
    best_oa = oa_work.get("best_oa_location") or {}
    if best_oa and best_oa not in all_locs:
        all_locs.insert(0, best_oa)

    for loc in all_locs:
        if not isinstance(loc, dict):
            continue
        pdf_u = loc.get("pdf_url")
        loc_ver = str(loc.get("version") or "")
        loc_doi = normalize_doi(loc.get("doi") or oa_work.get("doi"))
        src_obj = loc.get("source") or {}
        src_name = src_obj.get("display_name")

        if pdf_u:
            if _is_preprints_org_url(pdf_u):
                # Verified Stage 4 breakthrough: /frontend/manuscript/{hash}/download_pub returns HTTP 200 %PDF-1.5!
                prio = 1 if "/frontend/manuscript/" in pdf_u and "download_pub" in pdf_u else 5
                _add_preprint_pdf_candidate(record, pdf_u, "OPENALEX_API", prio)
            elif loc_ver == "publishedVersion" or (loc_doi and loc_doi != norm_pre_doi):
                _update_published_version(
                    record,
                    published_doi=loc_doi if loc_doi != norm_pre_doi else None,
                    publication_title=oa_work.get("title") if is_oa_published_work else None,
                    publication_date=oa_work.get("publication_date") if is_oa_published_work else None,
                    journal_name=src_name if src_name and "preprints" not in src_name.lower() else None,
                    published_pdf_url=pdf_u,
                    relationship_source="OPENALEX_API",
                )
        elif loc_ver == "publishedVersion" and (loc_doi and loc_doi != norm_pre_doi):
            _update_published_version(
                record,
                published_doi=loc_doi,
                publication_title=oa_work.get("title") if is_oa_published_work else None,
                publication_date=oa_work.get("publication_date") if is_oa_published_work else None,
                journal_name=src_name if src_name and "preprints" not in src_name.lower() else None,
                relationship_source="OPENALEX_API",
            )

    if is_oa_published_work:
        prim_src = ((oa_work.get("primary_location") or {}).get("source") or {}).get("display_name")
        _update_published_version(
            record,
            published_doi=oa_doi,
            publication_title=oa_work.get("title"),
            publication_date=oa_work.get("publication_date"),
            journal_name=prim_src if prim_src and "preprints" not in prim_src.lower() else None,
            relationship_source="OPENALEX_API",
        )

    if record.get("is_open_access") is None and (oa_work.get("open_access") or {}).get("is_oa") is not None:
        reconcile_field(record, "is_open_access", bool(oa_work["open_access"]["is_oa"]), "OPENALEX_API", 0.92)

    return record


def attach_europe_pmc_versions(record: dict[str, Any], epmc_item: dict[str, Any]) -> None:
    """Extract ``versionList`` dates & ORCIDs from Europe PMC PPR payloads."""
    record.setdefault("field_sources", {})
    record.setdefault("field_confidence", {})
    vlist = ((epmc_item.get("versionList") or {}).get("version") or [])
    if vlist:
        hist = []
        rev_dates = list(record.get("revision_dates") or [])
        for v in vlist:
            vn = v.get("versionNumber")
            vdate = v.get("firstPublishDate")
            hist.append({"version": f"v{vn}" if vn else None, "id": v.get("id"), "date": vdate})
            if vn == 1 and vdate and not record.get("submission_date"):
                reconcile_field(record, "submission_date", vdate, "EUROPE_PMC_PPR", 0.96)
            elif vdate and vdate not in rev_dates:
                rev_dates.append(vdate)
        record["version_history"] = hist
        record["revision_dates"] = rev_dates
    vnum = epmc_item.get("versionNumber")
    if vnum and not record.get("version"):
        record["version"] = f"v{vnum}"

    # Attach Europe PMC ORCIDs strictly without positional guesses.
    ep_authors_raw = ((epmc_item.get("authorList") or {}).get("author") or [])
    ep_cands = []
    for a in ep_authors_raw:
        nm = clean_text(a.get("fullName") or f"{a.get('firstName', '')} {a.get('lastName', '')}")
        aid = normalize_orcid((a.get("authorId") or {}).get("value"))
        if nm:
            ep_cands.append({"name": nm, "orcid": aid})
    if ep_cands and record.get("authors"):
        for au in record["authors"]:
            m, _ = _match_author_strictly(au, ep_cands)
            if m and m.get("orcid") and not au.get("orcid"):
                au["orcid"] = m["orcid"]
                au["orcid_source"] = "EUROPE_PMC_PPR"


def assess_preprints_completeness(record: dict[str, Any]) -> dict[str, Any]:
    """Explainable completeness breakdown keeping metadata strictly separate from PDF availability.

    ``metadata_completeness_score`` = fraction of 9 core metadata fields present:
    ``title, authors, affiliations, abstract, doi, keywords, dates, version, license``.
    Published-version relationship and original preprint PDF availability are reported separately.
    """
    _init_pdf_fields(record)
    sync_pdf_download_statuses(record)
    meta_checks = {
        "title": bool(record.get("title")),
        "authors": bool(record.get("authors")),
        "affiliations": bool(record.get("affiliations")),
        "abstract": bool(record.get("abstract")),
        "doi": bool(record.get("doi")),
        "keywords": bool(record.get("keywords") or record.get("subject_categories")),
        "dates": bool(record.get("publication_date") or record.get("submission_date")),
        "version": bool(record.get("version")),
        "license": bool(record.get("license")),
    }
    meta_score = round(sum(1 for v in meta_checks.values() if v) / len(meta_checks), 3)

    # Original preprint PDF availability ONLY counts genuine Preprints.org PDFs!
    pdf_info = record.get("pdf_info") or {}
    pre_pdf_ok = bool(
        (pdf_info.get("pdf_signature_valid") and _is_preprints_org_url(pdf_info.get("original_url") or record.get("preprint_pdf_url")))
        or record.get("preprint_pdf_download_status") in ("VALID_PDF", "DUPLICATE_SKIPPED")
    )
    pub_info = record.get("published_version") or {}
    pub_doi = pub_info.get("published_doi") or (record.get("external_ids") or {}).get("published_version_doi")
    pub_pdf_url = pub_info.get("published_pdf_url") or record.get("published_version_pdf_url")

    result = {
        "metadata_fields": meta_checks,
        "metadata_completeness_score": meta_score,
        "has_published_version_doi": bool(pub_doi),
        "published_version_relationship_complete": bool(pub_doi and pub_info.get("journal_name") and pub_info.get("publication_date")),
        "preprint_pdf_available": pre_pdf_ok,
        "preprint_pdf_download_status": record.get("preprint_pdf_download_status"),
        "published_version_pdf_url": pub_pdf_url,
        "published_pdf_download_status": record.get("published_pdf_download_status"),
        "scoring_methodology": (
            "metadata_completeness_score averages 9 core metadata booleans "
            "(title, authors, affiliations, abstract, doi, keywords, dates, version, license). "
            "Original preprint PDF availability and published-version journal PDF availability "
            "are tracked strictly separately."
        ),
    }
    record["completeness_assessment"] = result
    return result


async def fetch_sitemap_manuscript_urls(
    client: httpx.AsyncClient,
    subject_slug: str = "medicine_and_pharmacology",
    limit: int = 50,
    delay: float = 0.6,
) -> list[str]:
    """Parse official gzipped Preprints.org subject sitemap for historical discovery."""
    slug = (subject_slug or "medicine_and_pharmacology").replace("-", "_")
    url = f"https://www.preprints.org/sitemap/{slug}.xml.gz"
    r = await _request_with_retry(client, "GET", url, delay=delay, retries=1)
    if r.status_code != 200 or (r.content or b"")[:2] != b"\x1f\x8b":
        return []
    xml_txt = gzip.decompress(r.content).decode("utf-8", errors="ignore")
    locs = re.findall(r"<loc>(https://www\.preprints\.org/manuscript/[^<]+)</loc>", xml_txt)
    return locs[: max(1, int(limit))]


class PreprintsOrgDeepAdapter(BaseRepositoryAdapter):
    """Deep, cached, robots-compliant multi-source adapter for Preprints.org (Stage 4)."""

    name = "preprints_org"

    def __init__(self) -> None:
        self._crossref_cache: dict[str, dict[str, Any]] = {}
        self._openalex_cache: dict[str, dict[str, Any]] = {}
        self._seen_listing_pages: dict[str, str] = {}
        self._rss_cache: str | None = None
        self._gated_urls: set[str] = set()

    def clear_caches(self) -> None:
        self._crossref_cache.clear()
        self._openalex_cache.clear()
        self._seen_listing_pages.clear()
        self._rss_cache = None
        self._gated_urls.clear()

    async def _cached_crossref_doi(self, client: httpx.AsyncClient, doi: str, delay: float) -> dict[str, Any] | None:
        norm = normalize_doi(doi)
        if not norm:
            return None
        if norm in self._crossref_cache:
            return self._crossref_cache[norm]
        item = await crossref_work_by_doi(client, norm, delay=delay)
        if item:
            self._crossref_cache[norm] = item
        return item

    async def _cached_openalex_doi(self, client: httpx.AsyncClient, doi: str, delay: float) -> dict[str, Any] | None:
        norm = normalize_doi(doi)
        if not norm:
            return None
        if norm in self._openalex_cache:
            return self._openalex_cache[norm]
        work = await fetch_openalex_work_by_doi(client, norm, delay=delay)
        if work:
            self._openalex_cache[norm] = work
        return work

    async def _enrich_record(self, client: httpx.AsyncClient, rec: dict[str, Any], spec: RepositoryPlatformSpec) -> None:
        _init_pdf_fields(rec)
        # Normalize existing abstract preserving paragraphs.
        if rec.get("abstract"):
            norm_abs = normalize_abstract_preserving_paragraphs(rec["abstract"])
            if norm_abs:
                rec["abstract"] = norm_abs

        source_authors: dict[str, list[dict[str, Any]]] = {}
        if rec.get("authors"):
            prim_src = (rec.get("field_sources") or {}).get("authors") or "PRIMARY"
            source_authors[prim_src] = list(rec["authors"])

        doi = normalize_doi(rec.get("doi"))
        if doi:
            # 1. Crossref DOI enrichment (ORCIDs, license, dates, full JATS abstract, relation.is-preprint-of).
            cr_item = await self._cached_crossref_doi(client, doi, spec.rate_limit_seconds)
            if cr_item:
                cr_rec = parse_crossref_item(cr_item, spec.repository_id, spec.display_name, "CROSSREF_ENRICHMENT")
                cr_raw_abs = normalize_abstract_preserving_paragraphs(cr_item.get("abstract"))
                if cr_raw_abs:
                    reconcile_field(rec, "abstract", cr_raw_abs, "CROSSREF_API", 0.88, allow_replace_truncated=True)
                cr_authors = _extract_authors_from_crossref(cr_item)
                if cr_authors:
                    source_authors["CROSSREF_API"] = cr_authors
                # Fill missing metadata via merge (never overwrites stronger fields!).
                merge_repository_metadata(rec, cr_rec)
                # Preserve published-version relationship from Crossref.
                resolve_published_version_from_crossref(rec, cr_item, is_published_work=False)

            # 2. OpenAlex enrichment (affiliations, ORCIDs, abstract_inverted_index,
            #    ORIGINAL preprint /frontend/manuscript/.../download_pub PDF, AND separate published OA PDF!).
            oa_work = await self._cached_openalex_doi(client, doi, 0.3)
            if oa_work:
                enrich_record_with_openalex(rec, oa_work)
                oa_authors = _extract_authors_from_openalex(oa_work)
                if oa_authors:
                    source_authors["OPENALEX_API"] = oa_authors

            # 3. If published DOI is known but journal name/title/date missing, enrich published_version via Crossref.
            pub_doi = (rec.get("published_version") or {}).get("published_doi") or (rec.get("external_ids") or {}).get("published_version_doi")
            if pub_doi and (not (rec.get("published_version") or {}).get("journal_name") or not (rec.get("published_version") or {}).get("publication_title")):
                pub_cr = await self._cached_crossref_doi(client, pub_doi, 0.25)
                if pub_cr:
                    resolve_published_version_from_crossref(rec, pub_cr, is_published_work=True)

        # Reconcile authors across all collected sources (recover missing + compare order + map ORCIDs/affiliations).
        if source_authors:
            _compare_and_recover_authors(rec, source_authors)

        # Ensure version & canonical ID are always populated.
        canon_id, vtag = extract_version_info(doi=rec.get("doi"), article_url=rec.get("article_url"), explicit_version=rec.get("version"))
        rec["canonical_article_id"] = rec.get("canonical_article_id") or canon_id
        rec["version"] = rec.get("version") or vtag

        # Check preprint PDF candidate fallback (only if OpenAlex did NOT already provide /download_pub!).
        art_url = rec.get("article_url")
        if art_url and "/manuscript/" in art_url:
            if art_url in self._gated_urls and "ARTICLE_PAGE_AKAMAI_GATED" not in rec.get("validation_warnings", []):
                rec.setdefault("validation_warnings", []).append("ARTICLE_PAGE_AKAMAI_GATED")
            if not rec.get("preprint_pdf_url"):
                m_ver = re.search(r"/manuscript/\d+\.\d+/v\d+", art_url)
                if m_ver and art_url not in self._gated_urls:
                    _add_preprint_pdf_candidate(rec, f"{art_url.rstrip('/')}/download", "PREPRINTS_ORG_OFFICIAL_LINK", 10)
        elif rec.get("pdf_url") and _is_preprints_org_url(rec["pdf_url"]) and not rec.get("preprint_pdf_url"):
            _add_preprint_pdf_candidate(rec, rec["pdf_url"], (rec.get("field_sources") or {}).get("pdf_url") or "PREPRINTS_ORG_OFFICIAL_LINK", 10)

        assess_preprints_completeness(rec)

    async def lookup_by_doi(self, client: httpx.AsyncClient, doi: str, spec: RepositoryPlatformSpec) -> dict[str, Any] | None:
        norm = normalize_doi(doi)
        if not norm:
            return None
        cr_item = await self._cached_crossref_doi(client, norm, spec.rate_limit_seconds)
        if not cr_item:
            return None
        rec = parse_crossref_item(cr_item, spec.repository_id, spec.display_name, "PREPRINTS_ORG_DOI_LOOKUP")
        _init_pdf_fields(rec)
        rec["publication_type"] = rec.get("publication_type") or "preprint"
        rec["is_open_access"] = True

        # Single check on article landing page (never bypass/retry Akamai!).
        art_url = rec.get("article_url")
        if art_url and art_url not in self._gated_urls:
            html_res = await fetch_public_html(client, art_url, delay=spec.rate_limit_seconds)
            if html_res["gated"] or html_res["status_code"] in (403, 404):
                self._gated_urls.add(art_url)
                rec["validation_warnings"].append("ARTICLE_PAGE_AKAMAI_GATED" if html_res["gated"] else f"ARTICLE_PAGE_HTTP_{html_res['status_code']}")

        await self._enrich_record(client, rec, spec)
        return rec

    async def search(self, client: httpx.AsyncClient, spec: RepositoryPlatformSpec, query: RepositoryQuery) -> dict[str, Any]:
        # 0. Direct manuscript URL or DOI input.
        kw_stripped = (query.keyword or "").strip()
        doi_in_kw = normalize_doi(kw_stripped) or (manuscript_url_to_doi(kw_stripped) if "preprints.org/manuscript/" in kw_stripped.lower() else None)
        if doi_in_kw and doi_in_kw.startswith("10.20944/"):
            single = await self.lookup_by_doi(client, doi_in_kw, spec)
            if single:
                return {"strategy_used": "PREPRINTS_ORG_DOI_LOOKUP", "total_available": 1, "records": [single], "status_code": 200}

        collected: list[dict[str, Any]] = []
        seen_by_ver: dict[str, dict[str, Any]] = {}
        sources_used: list[str] = []
        total_avail = 0

        def _register(rec: dict[str, Any], require_kw: bool = True) -> None:
            if require_kw and not matches_keyword_and_filters(rec, query):
                return
            _init_pdf_fields(rec)
            ver_key = (normalize_doi(rec.get("doi")) or rec.get("article_url") or rec.get("title") or "").lower()
            if not ver_key:
                return
            if ver_key in seen_by_ver:
                existing = seen_by_ver[ver_key]
                merge_repository_metadata(existing, rec)
                if rec.get("abstract"):
                    reconcile_field(
                        existing,
                        "abstract",
                        normalize_abstract_preserving_paragraphs(rec["abstract"]) or rec["abstract"],
                        (rec.get("field_sources") or {}).get("abstract") or "SECONDARY",
                        (rec.get("field_confidence") or {}).get("abstract") or 0.85,
                        allow_replace_truncated=True,
                    )
                if rec.get("authors") and not existing.get("authors"):
                    reconcile_field(existing, "authors", rec["authors"], (rec.get("field_sources") or {}).get("authors") or "SECONDARY", 0.90)
                return
            seen_by_ver[ver_key] = rec
            collected.append(rec)

        slug = resolve_subject_slug(query.subject, query.keyword)

        # 1. Official Preprints.org subject browse HTML (with visited-page safeguard; stops if ?page=2 repeats!).
        prev_keys: set[str] = set()
        for page_num in (1, 2):
            cache_key = f"{slug}:p{page_num}"
            if cache_key in self._seen_listing_pages:
                html_txt = self._seen_listing_pages[cache_key]
                sub_url = f"https://www.preprints.org/subject/browse/{slug}"
                sub_ok = bool(html_txt)
            else:
                sub_res = await preprints_org_subject_page(client, subject_slug=slug, page=page_num, delay=spec.rate_limit_seconds)
                sub_ok = (sub_res["status_code"] == 200 and bool(sub_res["html"]))
                html_txt = sub_res["html"] if sub_ok else ""
                sub_url = sub_res["url"]
                if sub_ok:
                    self._seen_listing_pages[cache_key] = html_txt
            if not sub_ok:
                break
            parsed_page = parse_preprints_org_subject_html(html_txt, sub_url)
            page_keys = {r.get("doi") or r.get("article_url") or "" for r in parsed_page}
            if page_num > 1 and page_keys and page_keys.issubset(prev_keys):
                break
            prev_keys |= page_keys
            if page_num == 1 and "SUBJECT_HTML" not in sources_used:
                sources_used.append("SUBJECT_HTML")
            for rec in parsed_page:
                _register(rec, require_kw=True)

        # 2. Official newest RSS 2.0 feed (fetched once — subject RSS aliases to newest.xml!).
        if self._rss_cache is None:
            rss_res = await preprints_org_rss_feed(client, subject_slug="newest", delay=spec.rate_limit_seconds)
            if rss_res["status_code"] == 200 and rss_res["xml"]:
                self._rss_cache = rss_res["xml"]
        if self._rss_cache:
            sources_used.append("RSS_NEWEST")
            for rec in parse_preprints_org_rss_xml(self._rss_cache):
                _register(rec, require_kw=True)

        # 3. Official Europe PMC PPR API (resilient if transiently 503!).
        ep_q = build_europe_pmc_query(query, extra_filter='SRC:PPR AND PUBLISHER:"Preprints.org"', open_access_only=False)
        ep = await europe_pmc_search(client, ep_q, page_size=min(max(query.max_articles, 5), 100), delay=spec.rate_limit_seconds)
        if ep["status_code"] == 200 and ep["results"]:
            sources_used.append("EUROPE_PMC_PPR")
            total_avail = max(total_avail, ep["hit_count"])
            for item in ep["results"]:
                rec = parse_europe_pmc_item(item, spec.repository_id, spec.display_name, "EUROPE_PMC_PPR")
                rec["is_open_access"] = True
                rec["publication_type"] = "preprint"
                # Do NOT treat published journal links in Europe PMC as preprint PDFs unless hosted on preprints.org.
                if rec.get("pdf_url") and not _is_preprints_org_url(rec["pdf_url"]):
                    _update_published_version(record=rec, published_pdf_url=rec["pdf_url"], relationship_source="EUROPE_PMC_PPR")
                    rec["pdf_url"] = None
                attach_europe_pmc_versions(rec, item)
                rec["canonical_article_id"], rec["version"] = extract_version_info(doi=rec.get("doi"), article_url=rec.get("article_url"), explicit_version=rec.get("version"))
                _register(rec, require_kw=True)

        # 4. Official Crossref prefix:10.20944 keyword search (ORCIDs, license, dates, published-version links).
        cr = await crossref_works_search(
            client,
            query.keyword,
            prefix=spec.doi_prefix or "10.20944",
            date_from=query.date_from,
            date_to=query.date_to,
            rows=min(max(query.max_articles, 5), 100),
            delay=spec.rate_limit_seconds,
        )
        if cr["status_code"] == 200 and cr["items"]:
            sources_used.append("CROSSREF_10.20944")
            total_avail = max(total_avail, cr["total"])
            for it in cr["items"]:
                norm_doi = normalize_doi(it.get("DOI"))
                if norm_doi:
                    self._crossref_cache[norm_doi] = it
                rec = parse_crossref_item(it, spec.repository_id, spec.display_name, "CROSSREF_10.20944")
                rec["publication_type"] = rec.get("publication_type") or "preprint"
                rec["is_open_access"] = True
                cr_authors = _extract_authors_from_crossref(it)
                if cr_authors:
                    rec["authors"] = cr_authors
                resolve_published_version_from_crossref(rec, it, is_published_work=False)
                _register(rec, require_kw=True)

        # Enrich selected matching records via cached Crossref + OpenAlex.
        selected = collected[: query.max_articles]
        for rec in selected:
            await self._enrich_record(client, rec, spec)

        strat = "+".join(sources_used) if sources_used else "PREPRINTS_ORG_EMPTY"
        return {
            "strategy_used": strat,
            "total_available": max(total_avail, len(collected)),
            "records": selected,
            "status_code": 200 if selected else (cr.get("status_code") or 200),
        }
