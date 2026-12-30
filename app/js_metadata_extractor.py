"""Title, ordered author, and published email extraction for Pattern 6.

Strictly reuses existing ResearchReach extractors and validators:
  - ``app.publisher_metadata.extract_publisher_html_metadata``
  - ``app.author_email_extractor.build_author_email_records`` / ``is_editorial_email``
  - ``app.author_merger.deduplicate_author_records`` / ``is_bad_title`` / ``select_best_title``
Zero duplicated email-matching logic; zero invented/inferred emails.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from app.author_email_extractor import (
    build_author_email_records,
    extract_email_evidence_from_text,
    is_editorial_email,
)
from app.author_merger import (
    deduplicate_author_records,
    is_bad_title,
    select_best_title,
)
from app.publisher_metadata import extract_publisher_html_metadata


def extract_js_article_metadata(
    rendered_html: str,
    article_url: str,
    pdf_meta: dict[str, Any] | None = None,
    extra_selectors: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Extract normalized title, ordered authors, and public emails from rendered HTML (+ PDF)."""
    hm = extract_publisher_html_metadata(rendered_html or "", article_url, dom_selectors=extra_selectors)
    pm = pdf_meta or {}
    journal_domain = urlparse(article_url or "").netloc.lower().lstrip("www.") or None

    html_title = hm.get("title")
    pdf_title = pm.get("title")
    # Guard against truncated PDF fragments (e.g. "and Outcomes Research") beating a full HTML citation_title.
    if html_title and not is_bad_title(html_title) and pdf_title:
        if len(pdf_title.split()) <= 4 and len(html_title.split()) >= 6:
            pdf_title = None
        elif pdf_title[:1].islower():
            pdf_title = None
    title, title_source, _ = select_best_title(
        html_title=html_title if (html_title and not is_bad_title(html_title)) else None,
        html_source=hm.get("title_source") or "JS_HTML_METADATA",
        pdf_title=pdf_title if (pdf_title and not is_bad_title(pdf_title)) else None,
        pdf_source=(pm.get("metadata_sources") or {}).get("title") or "PDF_LAYOUT",
    )

    html_authors = list(hm.get("authors") or [])
    pdf_authors = list(pm.get("authors") or [])
    chosen_authors = html_authors or pdf_authors
    author_source = (hm.get("author_source") or "JS_HTML_METADATA") if html_authors else (
        ((pm.get("metadata_sources") or {}).get("authors") or "PDF_LAYOUT") if pdf_authors else None
    )

    # Collect published email evidence from rendered HTML + PDF, rejecting editorial inboxes.
    raw_emails: list[str] = []
    editorial_emails: list[str] = []
    for em in list(hm.get("emails") or []) + list(pm.get("emails") or []):
        low = str(em or "").strip().lower()
        if not low:
            continue
        if is_editorial_email(low, journal_domain=journal_domain):
            if low not in editorial_emails:
                editorial_emails.append(low)
        elif low not in raw_emails:
            raw_emails.append(low)
    for ed in list(pm.get("editorial_emails") or []):
        low = str(ed or "").strip().lower()
        if low and low not in editorial_emails:
            editorial_emails.append(low)

    evidence = list(pm.get("email_evidence") or [])
    if hm.get("emails") and rendered_html:
        evidence.extend(extract_email_evidence_from_text(rendered_html[:40000], source="js_html"))

    if chosen_authors and (raw_emails or editorial_emails):
        built = build_author_email_records(
            author_values=chosen_authors,
            email_values=raw_emails,
            email_evidence=evidence,
            corresponding_author=pm.get("corresponding_author"),
            corresponding_email=pm.get("corresponding_email"),
            source=author_source or "JS_HTML_METADATA",
            journal_domain=journal_domain,
        )
        authors_out = deduplicate_author_records(built["authors"])
        emails_out = list(dict.fromkeys(built["emails"]))
        unassigned_out = list(dict.fromkeys(built["unassigned_emails"]))
        for ed in built.get("editorial_emails") or []:
            if ed not in editorial_emails:
                editorial_emails.append(ed)
    else:
        authors_out = [
            {"name": nm, "author_order": i + 1, "source": author_source or "JS_HTML_METADATA"}
            for i, nm in enumerate(chosen_authors)
        ]
        emails_out = raw_emails
        unassigned_out = list(raw_emails)

    return {
        "article_url": article_url,
        "title": title,
        "title_source": title_source if title else None,
        "authors": authors_out,
        "author_source": author_source if authors_out else None,
        "emails": emails_out,
        "unassigned_emails": unassigned_out,
        "editorial_emails": editorial_emails,
        "doi": hm.get("doi") or pm.get("doi"),
        "pdf_url": hm.get("pdf_url") or pm.get("pdf_url"),
        "abstract": hm.get("abstract") or None,
    }
