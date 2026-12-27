"""Platform-independent author and email extraction utilities.

The module deliberately keeps article-level emails even when no author can be
reliably associated with an address. It uses only generic text, PDF-link,
HTML-field and author-name evidence; it contains no journal-specific rules.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

import fitz

EMAIL_RE = re.compile(
    r"(?i)(?<![\w.!#$%&'*+/=?^`{|}~-])"
    r"[\w.!#$%&'*+/=?^`{|}~-]+"
    r"@[A-Z0-9.-]+\.[A-Z]{2,}"
    r"(?![A-Z0-9.-])"
)



def _clean(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "").replace("\xad", "")).strip()


def normalize_email(value: str) -> str:
    value = _clean(value).strip(" \t\r\n<>()[]{};,\"'")
    value = re.sub(r"\s*@\s*", "@", value)
    value = re.sub(r"\s*\.\s*", ".", value)
    return value.casefold()


def _deobfuscate(text: str) -> str:
    """Normalize common human-written email obfuscations before regex scan."""
    text = text.replace("\u00ad", "")
    text = re.sub(r"(?i)\s*(?:\[at\]|\(at\)|\{at\})\s*", "@", text)
    text = re.sub(r"(?i)\s+at\s+", "@", text)
    text = re.sub(r"(?i)\s*(?:\[dot\]|\(dot\)|\{dot\})\s*", ".", text)
    text = re.sub(r"(?i)\s+dot\s+", ".", text)
    # Join addresses broken by PDF line wrapping or extraction whitespace.
    text = re.sub(r"(?<=[A-Za-z0-9._%+-])\s*\n\s*(?=[A-Za-z0-9._%+-]*@)", "", text)
    text = re.sub(r"(?<=@)\s*\n\s*", "", text)
    text = re.sub(r"(?<=[A-Za-z0-9-])\s*\n\s*(?=[A-Za-z0-9-]+\.[A-Za-z]{2,})", "", text)
    text = re.sub(r"(?<=[A-Za-z0-9._%+-])\s*@\s*", "@", text)
    text = re.sub(r"\s*\.\s*(?=[A-Za-z]{2,}(?:\b|$))", ".", text)
    return text


def extract_emails_from_text(text: str) -> list[str]:
    if not text:
        return []
    normalized = _deobfuscate(str(text))
    result: list[str] = []
    seen = set()
    for match in EMAIL_RE.findall(normalized):
        email = normalize_email(match)
        if email and email not in seen:
            seen.add(email)
            result.append(email)
    return result


def extract_email_evidence_from_text(text: str, source: str = "text", page_number: int | None = None) -> list[dict]:
    """Return each address with a small surrounding text window for matching."""
    if not text:
        return []
    normalized = _deobfuscate(str(text))
    lines = [line.strip() for line in normalized.splitlines() if line.strip()]
    records: list[dict] = []
    seen = set()
    for index, line in enumerate(lines):
        for email in extract_emails_from_text(line):
            key = (email, page_number, source)
            if key in seen:
                continue
            seen.add(key)
            start = max(0, index - 2)
            end = min(len(lines), index + 3)
            records.append({
                "email": email,
                "source": source,
                "page_number": page_number,
                "line_number": index + 1,
                "context": " ".join(lines[start:end])[:1200],
                "evidence_type": "text_context",
            })
    return records


def extract_pdf_email_evidence(
    pdf_path: str | Path,
    page_texts: list[dict] | None = None,
) -> dict:
    """Extract email evidence from native PDF text, OCR text, and mailto links.

    ``page_texts`` may be supplied by ``extract_pdf_metadata``. Each item has
    ``page``, ``text`` and optionally ``text_source`` (``rapidocr`` or
    ``pymupdf``). Passing it ensures OCR-recognized text is searched without
    rendering/OCRing the PDF a second time. Existing one-argument callers remain
    fully backward compatible.
    """
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(path)

    evidence: list[dict] = []
    with fitz.open(path) as document:
        supplied_by_page = {}
        if page_texts is not None:
            for item in page_texts:
                if not isinstance(item, dict):
                    continue
                try:
                    number = int(item.get("page"))
                except (TypeError, ValueError):
                    continue
                supplied_by_page[number] = item

        for page_number, page in enumerate(document, start=1):
            supplied = supplied_by_page.get(page_number)
            if supplied is None:
                page_text = page.get_text("text", sort=True) or ""
                source = "pdf_text"
            else:
                page_text = str(supplied.get("text") or "")
                source = (
                    "rapidocr"
                    if supplied.get("text_source") == "rapidocr"
                    else "pdf_text"
                )

            evidence.extend(extract_email_evidence_from_text(
                page_text, source=source, page_number=page_number
            ))

            try:
                links = page.get_links()
            except Exception:
                links = []
            for link in links:
                uri = _clean(link.get("uri"))
                if uri.casefold().startswith("mailto:"):
                    address = uri[7:].split("?", 1)[0]
                    for email in extract_emails_from_text(address):
                        evidence.append({
                            "email": email,
                            "source": "pdf_mailto_link",
                            "page_number": page_number,
                            "line_number": None,
                            "context": uri[:500],
                            "evidence_type": "mailto_link",
                        })

    unique: list[dict] = []
    seen = set()
    for item in evidence:
        key = (item["email"], item.get("source"), item.get("page_number"), item.get("line_number"))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    emails = list(dict.fromkeys(item["email"] for item in unique))
    return {"emails": emails, "email_evidence": unique}


def _name_key(value: str) -> str:
    value = unicodedata.normalize("NFKD", _clean(value))
    value = "".join(char for char in value if not unicodedata.combining(char)).casefold()
    return " ".join(re.findall(r"[a-z0-9]+", value))


def _name_parts(value: str) -> list[str]:
    return _name_key(value).split()


def _author_values(author_values: Any) -> list[dict]:
    if isinstance(author_values, (str, dict)):
        author_values = [author_values]
    if not isinstance(author_values, (list, tuple)):
        return []
    result = []
    seen = set()
    for item in author_values:
        if isinstance(item, dict):
            name = item.get("name") or item.get("full_name") or item.get("author") or item.get("value")
            email_value = item.get("email") or item.get("email_address") or item.get("emails")
        else:
            name, email_value = item, None
        name = _clean(name)
        if not name:
            continue
        key = _name_key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        explicit_emails = extract_emails_from_text(str(email_value)) if email_value else []
        result.append({"name": name, "email": explicit_emails[0] if explicit_emails else None})
    return result


def _context_match_score(author_name: str, context: str) -> float:
    """Score direct author-name evidence in the email's local context."""
    name_key = _name_key(author_name)
    context_key = _name_key(context)
    if not name_key or not context_key:
        return 0.0
    if name_key in context_key:
        return 0.98

    parts = _name_parts(author_name)
    context_parts = set(context_key.split())
    if len(parts) >= 2:
        surname = parts[-1]
        first = parts[0]
        if surname in context_parts and first in context_parts:
            return 0.94
        if surname in context_parts and len(first) == 1 and any(
            token.startswith(first) for token in context_parts
        ):
            return 0.88
    return 0.0


def _email_local_match_score(author_name: str, email: str) -> float:
    """Low-weight generic name/email similarity; never sufficient alone by default."""
    parts = _name_parts(author_name)
    if len(parts) < 2:
        return 0.0
    local = re.sub(r"[^a-z0-9]", "", email.split("@", 1)[0].casefold())
    first, surname = parts[0], parts[-1]
    if len(surname) < 3 or not local.endswith(surname):
        return 0.0
    if first in local:
        return 0.78
    if len(first) == 1 and local.startswith(first):
        return 0.68
    return 0.0


def build_author_email_records(
    author_values: Any,
    email_values: Any = None,
    email_evidence: Iterable[dict] | None = None,
    corresponding_author: str | None = None,
    corresponding_email: str | None = None,
    source: str = "unknown",
) -> dict:
    """Build author records while retaining every article email.

    Association priority: explicit author metadata, explicit corresponding-
    author pair, local textual co-occurrence, then unique high-confidence
    name/email similarity. Weak or ambiguous candidates remain unassigned.
    """
    authors = _author_values(author_values)
    evidence = [dict(item) for item in (email_evidence or []) if isinstance(item, dict)]

    raw_values = []
    if isinstance(email_values, str):
        raw_values.append(email_values)
    elif isinstance(email_values, (list, tuple, set)):
        raw_values.extend(email_values)
    elif email_values is not None:
        raw_values.append(email_values)
    for item in evidence:
        if item.get("email"):
            raw_values.append(item["email"])
    # Preserve addresses embedded directly in author metadata objects too.
    for author in authors:
        if author.get("email"):
            raw_values.append(author["email"])
    if corresponding_email:
        raw_values.append(corresponding_email)

    all_emails: list[str] = []
    for value in raw_values:
        if isinstance(value, dict):
            value = value.get("email") or value.get("value") or ""
        for email in extract_emails_from_text(str(value)):
            if email not in all_emails:
                all_emails.append(email)

    # Explicit email values embedded in author metadata are strongest.
    for author in authors:
        if author["email"]:
            continue

    # Explicit corresponding-author identity plus address is authoritative.
    corresponding_key = _name_key(corresponding_author or "")
    corresponding_email_values = extract_emails_from_text(corresponding_email or "")
    if corresponding_key and corresponding_email_values:
        for author in authors:
            if _name_key(author["name"]) == corresponding_key and not author["email"]:
                author["email"] = corresponding_email_values[0]
                author["email_match_source"] = "explicit_corresponding_author_pair"
                author["email_match_confidence"] = 1.0
                break

    # Use local context around each address. The same line is strongest;
    # a short context window is accepted only if it identifies one author.
    for email in all_emails:
        if any(author.get("email") == email for author in authors):
            continue
        scored = []
        for author in authors:
            if author.get("email"):
                continue
            best_score, best_source = 0.0, None
            for item in evidence:
                if normalize_email(str(item.get("email", ""))) != email:
                    continue
                context = _clean(item.get("context"))
                score = _context_match_score(author["name"], context)
                if score > best_score:
                    best_score = score
                    best_source = item.get("source") or "text_context"
            if best_score:
                scored.append((best_score, author, best_source))
        scored.sort(key=lambda value: value[0], reverse=True)
        if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            score, author, match_source = scored[0]
            if score >= 0.88:
                author["email"] = email
                author["email_match_source"] = f"context:{match_source}"
                author["email_match_confidence"] = score

    # Email-local-part similarity is a fallback candidate only. Apply it only
    # when exactly one author and exactly one email form a strong full-name
    # match, avoiding speculative assignment across multi-author papers.
    unassigned = [email for email in all_emails if not any(a.get("email") == email for a in authors)]
    if len(unassigned) == 1:
        candidates = []
        for author in authors:
            if author.get("email"):
                continue
            score = _email_local_match_score(author["name"], unassigned[0])
            if score >= 0.78:
                candidates.append((score, author))
        candidates.sort(key=lambda item: item[0], reverse=True)
        if candidates and (len(candidates) == 1 or candidates[0][0] > candidates[1][0]):
            score, author = candidates[0]
            author["email"] = unassigned[0]
            author["email_match_source"] = "unique_name_email_pattern"
            author["email_match_confidence"] = score

    for index, author in enumerate(authors, start=1):
        author.update({
            "author_order": index,
            "source": source or "unknown",
            "published_emails": [author["email"]] if author.get("email") else [],
        })
        author.setdefault("email_match_source", None)
        author.setdefault("email_match_confidence", None)

    return {
        "authors": authors,
        "emails": all_emails,
        "unassigned_emails": [email for email in all_emails if not any(a.get("email") == email for a in authors)],
        "email_evidence": evidence,
    }
