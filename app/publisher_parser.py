"""Unified publisher article parser combining HTML, optional JATS XML, and PDF/OCR.

Reuses the existing branch extractors directly:
  - ``app.metadata_extractor.extract_pdf_metadata``
  - ``app.author_email_extractor.build_author_email_records``
  - ``app.publisher_metadata``
"""
from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from urllib.parse import urlparse

from app.author_email_extractor import (
    build_author_email_records,
    classify_email,
    is_editorial_email,
)
from app.config import settings
from app.metadata_extractor import extract_pdf_metadata
from app.pdf_guard import run_pdf_task_sync
from app.publisher_metadata import (
    clean_display_text,
    extract_publisher_html_metadata,
    is_bad_title,
    is_valid_author_name,
    normalize_author_key,
    parse_jats_xml,
)


def _dedup_author_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_keys: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for rec in records or []:
        name = clean_display_text(rec.get("name"))
        if not name or not is_valid_author_name(name):
            continue
        key = normalize_author_key(name)
        if not key:
            continue
        if key not in seen_keys:
            entry = dict(rec)
            entry["name"] = name
            seen_keys[key] = entry
            ordered.append(entry)
        else:
            existing = seen_keys[key]
            if not existing.get("email") and rec.get("email"):
                existing["email"] = rec.get("email")
                existing["email_match_source"] = rec.get("email_match_source")
                existing["email_match_confidence"] = rec.get("email_match_confidence")
            if rec.get("affiliations"):
                merged_affs = list(dict.fromkeys(list(existing.get("affiliations") or []) + list(rec["affiliations"])))
                existing["affiliations"] = merged_affs
    for idx, entry in enumerate(ordered, start=1):
        entry["author_order"] = idx
        pub = list(entry.get("published_emails") or [])
        if entry.get("email") and entry["email"] not in pub:
            pub.insert(0, entry["email"])
        entry["published_emails"] = list(dict.fromkeys(pub))
    return ordered


def _select_title(html_title: str | None, html_src: str | None, pdf_title: str | None, pdf_src: str | None) -> tuple[str | None, str | None]:
    h_ok = bool(html_title and not is_bad_title(html_title))
    p_ok = bool(pdf_title and not is_bad_title(pdf_title))
    if h_ok:
        return clean_display_text(html_title), html_src or "HTML_CITATION"
    if p_ok:
        return clean_display_text(pdf_title), pdf_src or "PDF_LAYOUT"
    return None, None


def _compute_verification(
    html_title: str | None,
    pdf_title: str | None,
    selected_title: str | None,
    title_source: str | None,
    html_authors: list[str],
    pdf_authors: list[str],
    selected_authors: list[dict[str, Any]],
    author_source: str | None,
    html_doi: str | None,
    pdf_doi: str | None,
    emails: list[str],
) -> dict[str, Any]:
    disagreements: list[dict[str, Any]] = []
    review_flags: list[str] = []

    title_sim = None
    if html_title and pdf_title and not is_bad_title(html_title) and not is_bad_title(pdf_title):
        title_sim = round(SequenceMatcher(None, html_title.casefold(), pdf_title.casefold()).ratio(), 3)
        if title_sim < 0.80:
            disagreements.append({"field": "title", "similarity": title_sim})
            review_flags.append("TITLE_HTML_PDF_DISAGREEMENT")

    if html_doi and pdf_doi and html_doi.lower() != pdf_doi.lower():
        disagreements.append({"field": "doi", "html": html_doi, "pdf": pdf_doi})
        review_flags.append("DOI_HTML_PDF_DISAGREEMENT")

    if html_authors and pdf_authors and len(html_authors) != len(pdf_authors):
        disagreements.append({"field": "authors", "html_count": len(html_authors), "pdf_count": len(pdf_authors)})
        review_flags.append("AUTHORS_COUNT_MISMATCH")

    if not selected_title:
        t_conf = 0.0
        review_flags.append("TITLE_MISSING")
    else:
        t_conf = {
            "JATS_XML": 0.99,
            "HTML_CITATION": 0.94,
            "HTML_DUBLIN_CORE": 0.88,
            "JSON_LD": 0.88,
            "PUBLISHER_DOM": 0.85,
            "EMBEDDED_JSON": 0.82,
            "PDF_LAYOUT": 0.84,
            "PDF_METADATA": 0.65,
        }.get((title_source or "").upper(), 0.60)

    if not selected_authors:
        a_conf = 0.0
        review_flags.append("AUTHORS_MISSING")
    else:
        a_conf = 0.99 if author_source == "JATS_XML" else (0.92 if author_source in {"HTML_CITATION", "PDF_LAYOUT"} else 0.78)

    matched_confs = [
        float(a["email_match_confidence"])
        for a in selected_authors
        if a.get("email") and a.get("email_match_confidence") is not None
    ]
    e_conf = round(sum(matched_confs) / len(matched_confs), 3) if matched_confs else (0.50 if emails else 0.0)

    return {
        "verified": not disagreements and bool(selected_title) and bool(selected_authors),
        "disagreements": disagreements,
        "review_flags": list(dict.fromkeys(review_flags)),
        "title_confidence": round(t_conf, 3),
        "author_confidence": round(a_conf, 3),
        "email_confidence": e_conf,
        "title_similarity": title_sim,
    }


def parse_publisher_article(
    article_url: str,
    html_text: str | None = None,
    jats_xml_text: str | None = None,
    pdf_path: Path | str | None = None,
    pdf_url: str | None = None,
    dom_selectors: dict[str, str] | None = None,
    adapter_name: str = "generic",
    platform_name: str = "GENERIC_PUBLISHER",
) -> dict[str, Any]:
    """Consolidate HTML + JATS XML + PDF metadata with field-level provenance."""
    warnings: list[str] = []
    trace_steps: list[dict[str, str]] = []

    html_meta: dict[str, Any] = {}
    if html_text:
        html_meta = extract_publisher_html_metadata(html_text, article_url, dom_selectors=dom_selectors)
        if html_meta.get("title"):
            src = ((html_meta.get("fields") or {}).get("title") or {}).get("source") or "HTML_CITATION"
            trace_steps.append({"strategy": src, "status": "succeeded"})

    jats_meta: dict[str, Any] = {}
    if jats_xml_text:
        jats_meta = parse_jats_xml(jats_xml_text, page_url=article_url)
        warnings.extend(jats_meta.get("warnings") or [])
        trace_steps.append({"strategy": "JATS_XML", "status": "succeeded" if jats_meta.get("title") else "failed"})

    pdf_meta: dict[str, Any] = {}
    if pdf_path:
        pdf_obj = Path(pdf_path)
        if pdf_obj.is_file():
            try:
                pdf_meta = run_pdf_task_sync(
                    extract_pdf_metadata,
                    pdf_obj,
                    pdf_url=pdf_url,
                    timeout=float(settings.pdf_processing_timeout_seconds),
                )
                warnings.extend(pdf_meta.get("warnings") or [])
                trace_steps.append({
                    "strategy": "PDF_OCR",
                    "status": "succeeded" if pdf_meta.get("ocr_pages") else "skipped",
                })
                if pdf_meta.get("title"):
                    trace_steps.append({"strategy": "PDF_LAYOUT", "status": "succeeded"})
            except TimeoutError as exc:
                trace_steps.append({"strategy": "PDF_LAYOUT", "status": "timeout"})
                warnings.append(f"PDF_PROCESSING_TIMEOUT: {str(exc)[:180]}")
            except Exception as exc:
                trace_steps.append({"strategy": "PDF_LAYOUT", "status": "failed"})
                warnings.append(f"PDF extraction failed: {type(exc).__name__}: {exc}")

    html_fields = html_meta.get("fields") or {}
    html_title = html_meta.get("title")
    html_title_src = (html_fields.get("title") or {}).get("source")
    pdf_title = pdf_meta.get("title")
    pdf_title_src = (pdf_meta.get("metadata_sources") or {}).get("title") or "PDF_LAYOUT"

    if jats_meta.get("title"):
        title = jats_meta["title"]
        title_source = "JATS_XML"
    else:
        title, title_source = _select_title(html_title, html_title_src, pdf_title, pdf_title_src)

    jats_authors = list(jats_meta.get("authors") or [])
    html_authors = list(html_meta.get("authors") or [])
    pdf_authors = list(pdf_meta.get("authors") or [])

    if jats_meta.get("author_records"):
        merged_authors = _dedup_author_records(jats_meta["author_records"])
        author_source = "JATS_XML"
        all_emails = list(jats_meta.get("emails") or [])
        assigned = {a["email"] for a in merged_authors if a.get("email")}
        unassigned_emails = [em for em in all_emails if em not in assigned]
        editorial_emails = list(jats_meta.get("editorial_emails") or [])
    else:
        if html_authors:
            author_source = (html_fields.get("authors") or {}).get("source") or "HTML_CITATION"
            combined_names = list(dict.fromkeys(html_authors + [p for p in pdf_authors if normalize_author_key(p) not in {normalize_author_key(h) for h in html_authors}]))
        elif pdf_authors:
            author_source = (pdf_meta.get("metadata_sources") or {}).get("authors") or "PDF_LAYOUT"
            combined_names = list(pdf_authors)
        else:
            author_source = None
            combined_names = []

        journal_domain = urlparse(article_url or "").netloc.lower().lstrip("www.") or None
        cand_emails: list[str] = []
        editorial_emails: list[str] = []
        for raw_em in list(pdf_meta.get("emails") or []) + list(html_meta.get("emails") or []):
            if not raw_em:
                continue
            low = raw_em.strip().lower()
            if is_editorial_email(low, journal_domain=journal_domain):
                if low not in editorial_emails:
                    editorial_emails.append(low)
            elif low not in cand_emails:
                cand_emails.append(low)

        built = build_author_email_records(
            author_values=combined_names,
            email_values=cand_emails,
            email_evidence=pdf_meta.get("email_evidence") or [],
            corresponding_author=pdf_meta.get("corresponding_author"),
            corresponding_email=pdf_meta.get("corresponding_email"),
            source=author_source or "unknown",
            journal_domain=journal_domain,
        )
        merged_authors = _dedup_author_records(built["authors"])
        for ed_em in (built.get("editorial_emails") or []):
            if ed_em not in editorial_emails:
                editorial_emails.append(ed_em)
        # Do NOT fall back to cand_emails when built["emails"] is empty: that
        # previously leaked filtered editorial addresses back into article emails.
        all_emails = [em for em in (built.get("emails") or []) if em not in editorial_emails]
        unassigned_emails = [em for em in (built.get("unassigned_emails") or []) if em not in editorial_emails]

    doi = jats_meta.get("doi") or html_meta.get("doi") or pdf_meta.get("doi")
    affiliations = list(dict.fromkeys(list(jats_meta.get("affiliations") or []) + list(html_meta.get("affiliations") or [])))
    abstract = jats_meta.get("abstract") or html_meta.get("abstract")
    pub_date = jats_meta.get("publication_date") or html_meta.get("publication_date")
    pub_year = jats_meta.get("publication_year") or html_meta.get("publication_year") or pdf_meta.get("publication_year")
    keywords = list(dict.fromkeys(list(jats_meta.get("keywords") or []) + list(html_meta.get("keywords") or [])))
    email_source = (
        "JATS_XML" if jats_meta.get("emails")
        else ("PDF_CONTEXT" if pdf_meta.get("emails") else ("HTML_META_OR_MAILTO" if (all_emails or editorial_emails) else None))
    )

    # Additive explicit email classification breakdown (preserves shared correspondence emails).
    matched_author_emails = {a["email"].lower() for a in merged_authors if a.get("email")}
    corr_email_val = (jats_meta.get("corresponding_email") or pdf_meta.get("corresponding_email") or "").strip().lower()
    corresponding_emails: list[str] = []
    if corr_email_val and corr_email_val not in editorial_emails:
        corresponding_emails.append(corr_email_val)
    email_classifications: dict[str, str] = {}
    for em in editorial_emails:
        email_classifications[em] = "editorial"
    for em in all_emails:
        low_em = em.lower()
        if low_em in corresponding_emails:
            email_classifications[em] = "corresponding_author"
        elif low_em in matched_author_emails:
            email_classifications[em] = "author"
        elif classify_email(low_em) == "editorial":
            email_classifications[em] = "editorial"
        else:
            email_classifications[em] = "unassigned"

    verification = _compute_verification(
        html_title=jats_meta.get("title") or html_title,
        pdf_title=pdf_title,
        selected_title=title,
        title_source=title_source,
        html_authors=jats_authors or html_authors,
        pdf_authors=pdf_authors,
        selected_authors=merged_authors,
        author_source=author_source,
        html_doi=jats_meta.get("doi") or html_meta.get("doi"),
        pdf_doi=pdf_meta.get("doi"),
        emails=all_emails,
    )

    evidence_trace = {
        "title": {
            "selected_source": title_source,
            "jats_detail": ((jats_meta.get("fields") or {}).get("title") or {}).get("evidence_detail"),
            "html_detail": (html_fields.get("title") or {}).get("source"),
            "pdf_source": pdf_title_src if pdf_title else None,
        },
        "authors": {
            "selected_source": author_source,
            "jats_detail": ((jats_meta.get("fields") or {}).get("authors") or {}).get("evidence_detail"),
            "html_count": len(html_authors),
            "pdf_count": len(pdf_authors),
        },
        "doi": {
            "selected_source": "JATS_XML" if jats_meta.get("doi") else ("HTML" if html_meta.get("doi") else ("PDF" if pdf_meta.get("doi") else None)),
        },
    }

    return {
        "platform": "publisher",
        "publisher_platform": platform_name,
        "adapter_used": adapter_name,
        "article_url": article_url,
        "title": title,
        "title_source": title_source,
        "html_title": html_title,
        "pdf_title": pdf_title,
        "doi": doi,
        "authors": merged_authors,
        "author_source": author_source,
        "affiliations": affiliations,
        "corresponding_author": jats_meta.get("corresponding_author") or pdf_meta.get("corresponding_author"),
        "corresponding_email": jats_meta.get("corresponding_email") or pdf_meta.get("corresponding_email"),
        "corresponding_emails": corresponding_emails,
        "emails": all_emails,
        "email_source": email_source,
        "unassigned_emails": unassigned_emails,
        "editorial_emails": editorial_emails,
        "email_classifications": email_classifications,
        "abstract": abstract,
        "publication_date": pub_date,
        "publication_year": pub_year,
        "keywords": keywords,
        "pdf_url": pdf_url or html_meta.get("pdf_url"),
        "xml_url": html_meta.get("xml_url"),
        "title_confidence": verification["title_confidence"],
        "author_confidence": verification["author_confidence"],
        "email_confidence": verification["email_confidence"],
        "cross_source_verification": verification,
        "review_flags": verification["review_flags"],
        "evidence_trace": evidence_trace,
        "extraction_trace": {"steps": trace_steps},
        "warnings": warnings,
        "ocr_pages": list(pdf_meta.get("ocr_pages") or []),
    }
