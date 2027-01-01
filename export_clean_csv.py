"""Generate ONE clean, deterministic, Excel-compatible CSV from Firestore + local PDFs.

Read-only against Firestore: never modifies or deletes any historical records.
Uses the exact same core validation/deduplication functions as ``app/ojs.py``
(``app/author_merger.py`` + ``app/author_email_extractor.py``).

Output columns (exact order):
  article_url, title, title_source, author_order, author_name, author_source,
  author_email, email_match_confidence, article_emails, unassigned_emails
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from app.author_email_extractor import (
    build_author_email_records,
    extract_pdf_email_evidence,
    is_editorial_email,
    is_suspicious_email,
    is_valid_email_syntax,
    normalize_email,
)
from app.author_merger import (
    clean_display_text,
    deduplicate_author_records,
    is_bad_title,
    merge_html_and_pdf_authors,
    select_best_title,
)
from app.firebase_store import store
from app.metadata_extractor import extract_pdf_metadata

PDF_DIR = ROOT / "data" / "pdfs"
DEFAULT_OUTPUT = ROOT / "exports" / "cleaned_titles_authors_emails.csv"

CSV_COLUMNS = [
    "article_url",
    "title",
    "title_source",
    "author_order",
    "author_name",
    "author_source",
    "author_email",
    "email_match_confidence",
    "article_emails",
    "unassigned_emails",
    "keyword",
]


def _fetch_all(collection: str) -> list[dict[str, Any]]:
    import time as _time

    docs: list[dict[str, Any]] = []
    token: str | None = None
    retryable = {429, 500, 502, 503, 504}
    getter = store.session.get if getattr(store, "session", None) is not None else requests.get
    while True:
        params: dict[str, Any] = {"pageSize": 300}
        if token:
            params["pageToken"] = token
        resp = None
        for attempt in range(3):
            try:
                resp = getter(
                    f"{store.base_url}/{collection}",
                    headers=store._headers(),
                    params=params,
                    timeout=30,
                )
                if resp.status_code in retryable and attempt < 2:
                    _time.sleep(2 ** attempt)
                    continue
                break
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                if attempt >= 2:
                    raise
                _time.sleep(2 ** attempt)
        assert resp is not None
        resp.raise_for_status()
        payload = resp.json()
        for doc in payload.get("documents", []):
            fields = {
                k: store._decode_firestore_value(v)
                for k, v in doc.get("fields", {}).items()
            }
            fields["_id"] = doc["name"].rsplit("/", 1)[-1]
            docs.append(fields)
        token = payload.get("nextPageToken")
        if not token:
            return docs


_STRUCTURED_EMAIL_SOURCE_TOKENS = (
    "JATS",
    "XML",
    "CROSSREF",
    "EUROPE_PMC",
    "PUBMED",
    "OPENALEX",
    "ARXIV",
    "ZENODO",
    "HAL",
    "JS_JSON_API",
    "API",
)


def _is_structured_source(source_val: str | None) -> bool:
    """Return True when provenance originates from structured JATS/XML/API metadata."""
    up = (source_val or "").strip().upper()
    if not up or up.startswith(("PDF", "LEGACY")):
        return False
    return any(tok in up for tok in _STRUCTURED_EMAIL_SOURCE_TOKENS)


def _clean_email_list(raw_emails: list[str] | None, journal_domain: str | None) -> tuple[list[str], list[str]]:
    clean: list[str] = []
    editorial: list[str] = []
    seen = set()
    for raw in raw_emails or []:
        em = normalize_email(str(raw))
        if not em or em in seen:
            continue
        seen.add(em)
        if is_suspicious_email(em) or not is_valid_email_syntax(em):
            continue
        if is_editorial_email(em, journal_domain=journal_domain):
            editorial.append(em)
            continue
        clean.append(em)
    return clean, editorial


def build_clean_rows(
    articles: list[dict[str, Any]],
    authors: list[dict[str, Any]],
    links: list[dict[str, Any]],
    use_local_pdfs: bool = True,
) -> list[dict[str, Any]]:
    """Build deterministic clean single-CSV rows from article/author/link dicts."""
    # Map authors by ID and group per article via BOTH author.article_id and links.
    authors_by_id: dict[str, dict[str, Any]] = {}
    for a in authors:
        aid = a.get("author_id") or a.get("_id")
        if aid:
            authors_by_id[str(aid)] = a

    authors_by_article: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for a in authors:
        art_id = a.get("article_id")
        aid = str(a.get("author_id") or a.get("_id") or "")
        if art_id and aid:
            authors_by_article[str(art_id)][aid] = a
    for lk in links:
        art_id = lk.get("article_id")
        aid = str(lk.get("author_id") or "")
        if art_id and aid and aid in authors_by_id:
            authors_by_article[str(art_id)].setdefault(aid, authors_by_id[aid])

    # Sort articles deterministically by canonical article_url.
    sorted_articles = sorted(
        articles,
        key=lambda a: (str(a.get("article_url") or ""), str(a.get("article_id") or a.get("_id") or "")),
    )

    out_rows: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for art in sorted_articles:
        art_url = clean_display_text(art.get("article_url"))
        if not art_url or art_url in seen_urls:
            continue
        seen_urls.add(art_url)

        art_id = str(art.get("article_id") or art.get("_id") or "")
        journal_domain = urlparse(art_url).netloc
        pdf_id = art.get("pdf_id")
        pdf_path = (PDF_DIR / f"{pdf_id}.pdf") if (use_local_pdfs and pdf_id) else None
        pdf_exists = bool(pdf_path and pdf_path.is_file())

        # Resolve title from stored html/pdf fields (+ local PDF repair if legacy bad/missing).
        stored_title = art.get("title")
        stored_title_src = art.get("title_source")
        html_title = art.get("html_title") or (stored_title if (stored_title_src or "").startswith("HTML") else None)
        pdf_title = art.get("pdf_title") or (stored_title if (stored_title_src or "").startswith("PDF") else None)

        # Legacy articles lacked html_title/pdf_title separation.
        if not html_title and not pdf_title and stored_title:
            if not is_bad_title(stored_title):
                html_title = stored_title
                stored_title_src = stored_title_src or "LEGACY_RECORD"

        pdf_meta_cache: dict[str, Any] | None = None
        if pdf_exists and (is_bad_title(html_title) and is_bad_title(pdf_title)):
            try:
                pdf_meta_cache = extract_pdf_metadata(pdf_path)
                if pdf_meta_cache.get("title") and not is_bad_title(pdf_meta_cache["title"]):
                    pdf_title = pdf_meta_cache["title"]
            except Exception:
                pdf_meta_cache = None

        title, title_source, _ = select_best_title(
            html_title=html_title,
            html_source="HTML_CITATION" if art.get("html_title") else (stored_title_src or "LEGACY_RECORD"),
            pdf_title=pdf_title,
            pdf_source=(pdf_meta_cache or {}).get("metadata_sources", {}).get("title") or (
                stored_title_src if (stored_title_src or "").startswith("PDF") else "PDF_LAYOUT"
            ),
        )
        title = title or clean_display_text(stored_title)
        title_source = title_source or stored_title_src or ("PDF_LAYOUT" if pdf_title else "UNKNOWN")

        # Build authoritative deduplicated author records.
        raw_author_docs = list(authors_by_article.get(art_id, {}).values())

        # Sanitize author emails on raw docs (reject editorial & legacy glued artifacts).
        sanitized_author_docs: list[dict[str, Any]] = []
        for doc in raw_author_docs:
            rec = dict(doc)
            rec["name"] = clean_display_text(rec.get("name"))
            em = (rec.get("email") or "").strip().lower()
            if em and (is_suspicious_email(em) or is_editorial_email(em, journal_domain=journal_domain)):
                rec["email"] = None
                rec["email_match_confidence"] = None
                rec["email_match_source"] = None
            sanitized_author_docs.append(rec)

        merged_authors = deduplicate_author_records(sanitized_author_docs)

        # If legacy record had 0 valid authors OR ONLY legacy PDF_DOCUMENT_AUTHOR_METADATA
        # (incomplete /Author like 'Ivanec', 'Tamara', 'Elena'), replace from local PDF layout.
        only_legacy_pdf_meta = bool(merged_authors) and all(
            (a.get("source") or "").upper() == "PDF_DOCUMENT_AUTHOR_METADATA"
            for a in merged_authors
        )
        if pdf_exists and (not merged_authors or only_legacy_pdf_meta):
            try:
                if pdf_meta_cache is None:
                    pdf_meta_cache = extract_pdf_metadata(pdf_path)
                if pdf_meta_cache.get("authors"):
                    p_auths, p_src, _ = merge_html_and_pdf_authors(
                        html_authors=[],
                        html_source=None,
                        pdf_authors=pdf_meta_cache["authors"],
                        pdf_source=pdf_meta_cache.get("metadata_sources", {}).get("authors") or "PDF_LAYOUT",
                    )
                    if p_auths:
                        merged_authors = p_auths
            except Exception:
                pass

        # Clean article-level emails. Whenever a local PDF exists, verify stored
        # legacy author/article emails against fresh reading-order PDF extraction
        # so glued legacy prefixes (e.g., 'cork124108097@', 'bulgariaa.hristova@')
        # are cleanly replaced with the true PDF address.
        stored_emails = list(art.get("emails") or [])
        if pdf_exists:
            try:
                ev = extract_pdf_email_evidence(pdf_path)
                clean_art_emails, _ = _clean_email_list(ev["emails"], journal_domain=journal_domain)
                clean_set = set(clean_art_emails)
                if clean_set:
                    # Drop legacy/PDF-only author emails absent from clean PDF extraction,
                    # while protecting verified structured JATS/XML/API-sourced author emails.
                    for ma in merged_authors:
                        em = (ma.get("email") or "").strip().lower()
                        if not em or em in clean_set:
                            continue
                        if _is_structured_source(ma.get("email_match_source")) or _is_structured_source(ma.get("source")):
                            continue
                        ma["email"] = None
                        ma["email_match_confidence"] = None
                        ma["email_match_source"] = None
                if merged_authors and clean_art_emails:
                    rebuilt = build_author_email_records(
                        author_values=[a["name"] for a in merged_authors],
                        email_values=clean_art_emails,
                        email_evidence=ev["email_evidence"],
                        corresponding_author=art.get("corresponding_author"),
                        corresponding_email=art.get("corresponding_email"),
                        source=merged_authors[0].get("source") or "PDF_LAYOUT",
                        journal_domain=journal_domain,
                    )
                    rebuilt_by_idx = {r["author_order"]: r for r in rebuilt["authors"]}
                    for ma in merged_authors:
                        rb = rebuilt_by_idx.get(ma["author_order"])
                        if rb and rb.get("email") and not ma.get("email"):
                            ma["email"] = rb["email"]
                            ma["email_match_confidence"] = rb.get("email_match_confidence")
                            ma["email_match_source"] = rb.get("email_match_source")
                    merged_authors = deduplicate_author_records(merged_authors)
                    article_emails = list(dict.fromkeys(clean_art_emails))
                    if _is_structured_source(art.get("title_source")):
                        clean_stored, _ = _clean_email_list(stored_emails, journal_domain=journal_domain)
                        for sem in clean_stored:
                            if sem not in article_emails:
                                article_emails.append(sem)
                elif clean_art_emails:
                    article_emails = clean_art_emails
                    if _is_structured_source(art.get("title_source")):
                        clean_stored, _ = _clean_email_list(stored_emails, journal_domain=journal_domain)
                        for sem in clean_stored:
                            if sem not in article_emails:
                                article_emails.append(sem)
                else:
                    article_emails, _ = _clean_email_list(stored_emails, journal_domain=journal_domain)
            except Exception:
                article_emails, _ = _clean_email_list(stored_emails, journal_domain=journal_domain)
        else:
            article_emails, _ = _clean_email_list(stored_emails, journal_domain=journal_domain)

        # Ensure every valid assigned author email is also present in article_emails.
        for ma in merged_authors:
            em = (ma.get("email") or "").strip().lower()
            if em and not is_suspicious_email(em) and not is_editorial_email(em, journal_domain=journal_domain):
                if em not in article_emails:
                    article_emails.append(em)

        assigned_set = {
            (ma.get("email") or "").strip().lower()
            for ma in merged_authors
            if ma.get("email")
        }
        unassigned_emails = [em for em in article_emails if em not in assigned_set]

        article_emails_str = "; ".join(article_emails)
        unassigned_emails_str = "; ".join(unassigned_emails)
        keyword_str = clean_display_text(art.get("keyword"))

        if not merged_authors:
            out_rows.append({
                "article_url": art_url,
                "title": title,
                "title_source": title_source,
                "author_order": "",
                "author_name": "",
                "author_source": "",
                "author_email": "",
                "email_match_confidence": "",
                "article_emails": article_emails_str,
                "unassigned_emails": unassigned_emails_str,
                "keyword": keyword_str,
            })
            continue

        for idx, ma in enumerate(merged_authors):
            conf = ma.get("email_match_confidence")
            out_rows.append({
                "article_url": art_url,
                "title": title,
                "title_source": title_source,
                "author_order": ma["author_order"],
                "author_name": ma["name"],
                "author_source": ma.get("source") or "",
                "author_email": ma.get("email") or "",
                "email_match_confidence": "" if conf in (None, "") else conf,
                # Populate article-level email fields ONLY on the first row for this article.
                "article_emails": article_emails_str if idx == 0 else "",
                "unassigned_emails": unassigned_emails_str if idx == 0 else "",
                "keyword": keyword_str,
            })

    return out_rows


def write_csv(rows: list[dict[str, Any]], output_path: Path = DEFAULT_OUTPUT) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return output_path


def main(output_path: str | None = None) -> None:
    store.initialize()
    articles = _fetch_all("articles")
    authors = _fetch_all("authors")
    links = _fetch_all("article_authors")
    rows = build_clean_rows(articles, authors, links, use_local_pdfs=True)
    target = Path(output_path) if output_path else DEFAULT_OUTPUT
    write_csv(rows, target)
    print(f"Exported {len(rows)} rows across {len({r['article_url'] for r in rows})} unique articles -> {target}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
