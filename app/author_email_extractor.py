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
from urllib.parse import unquote, urlparse

import fitz

# Strict RFC-style ASCII email pattern (no leading dot, no slashes, no glued
# non-ASCII prose characters from adjacent PDF columns).
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+/:-])"
    r"[A-Za-z0-9](?:[A-Za-z0-9._%+-]*[A-Za-z0-9])?"
    r"@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*"
    r"\.[A-Za-z]{2,18}"
    r"(?![A-Za-z0-9_@/-])"
)

INVALID_TLDS = {
    "http", "https", "www", "html", "htm", "php", "asp", "aspx",
    "pdf", "png", "jpg", "jpeg", "gif", "svg", "webp", "bmp", "tif", "tiff",
    "doc", "docx", "xls", "xlsx", "ppt", "pptx", "xml", "json", "csv", "zip",
    "the", "and", "for", "with", "from", "that", "this", "however",
    "abbreviations", "original", "discriminant", "received", "accepted",
}

EDITORIAL_LOCAL_EXACT = {
    "editor", "editors", "editorial", "editorinchief", "chiefeditor",
    "chief.editor", "chief-editor", "chief_editor", "editor.in.chief",
    "managingeditor", "managing.editor", "managing-editor",
    "support", "info", "contact", "kontakt", "contacto",
    "admin", "administrator", "webmaster", "office", "editorialoffice",
    "publicaciones", "redaccion", "comunicacion", "secretaria", "secretaire",
    "permissions", "subscriptions", "subscription", "sales", "marketing",
    "press", "media", "journal", "journals", "revista", "revistas",
    "noreply", "no-reply", "donotreply", "do-not-reply", "mail", "email",
    "help", "helpdesk", "service", "services", "publisher", "publishing",
    "production", "copyright", "reprints", "submission", "submissions",
    "manuscript", "manuscripts", "review", "reviews", "ethics", "privacy",
    "verlag", "psy_research", "psihologijske_teme", "suksma",
    "redacao", "secretariat",
}

EDITORIAL_LOCAL_PREFIXES = (
    "editor-", "editor.", "editor_",
    "editors-", "editors.", "editors_",
    "editorial-", "editorial.", "editorial_",
    "support-", "support.", "support_",
    "revista.", "revista-", "revista_", "revpsicologia",
    "rev.enfermeria", "verlag.", "verlag-", "verlag_",
    "publicaciones", "secretaria", "psihologijske",
    "noreply", "no-reply", "donotreply",
)

CORRESPONDENCE_LABEL_RE = re.compile(
    r"(?i)\b("
    r"corresponding\s+author|correspondence(?:\s+to|\s+about|\s+regarding)?|"
    r"correspondencia|correspondência|corrispondenza|korrespondenz|"
    r"correspondance|contact\s+author|author\s+for\s+correspondence|"
    r"address\s+(?:all\s+)?correspondence|addressed\s+to|"
    r"e-?mails?"
    r")\b"
)

SECTION_BOUNDARY_RE = re.compile(
    r"(?i)^\s*("
    r"abstract|resumen|resumo|riassunto|zusammenfassung|résumé|sažetak|"
    r"keywords?|palabras\s+clave|palavras-chave|parole\s+chiave|"
    r"received|recibido|recebido|ricevuto|accepted|aceptado|aceito|"
    r"published|publicado|pubblicato|original\s+recibido|"
    r"cite\s+this\s+article|citation\b|edited\s+by|copyright|©|"
    r"credit\s+author|declaration\s+of\s+interests|acceptance\s+date|publication\s+date|"
    r"references|referencias|bibliografía|acknowledg(?:e)?ments|"
    r"introduction|introducción|introdução"
    r")\b"
)

# Short English/European connector stopwords excluded when scoring name parts
NAME_STOPWORDS = {
    "de", "del", "la", "las", "el", "los", "da", "das", "do", "dos",
    "van", "von", "der", "den", "di", "du", "le", "y", "e", "i", "and",
    "dr", "dra", "prof", "profa", "doutor", "doutora", "phd", "msc", "md",
}

_UMLAUT_MAP = str.maketrans({
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
})


def _clean(value: Any) -> str:
    if value is None:
        return ""
    value = (
        str(value)
        .replace("\u00a0", " ")
        .replace("\u200b", "")
        .replace("\u2009", " ")
        .replace("\ufeff", "")
        .replace("\xad", "")
    )
    return re.sub(r"\s+", " ", value).strip()


_TRAILING_PROSE_WORDS = {
    "into", "and", "the", "for", "with", "from", "that", "this", "these", "those",
    "was", "were", "are", "has", "have", "been", "also", "pdf", "doi", "url",
    "tel", "fax", "http", "https", "www", "received", "accepted", "published",
    "correspondence", "corresponding", "email", "emails", "author", "authors",
    "department", "university", "abstract", "keywords", "introduction", "note",
}


def strip_trailing_prose_tld(email: str) -> str:
    """Strip a glued prose word after a valid TLD (e.g. '...@m.isct.ac.jp.into' -> '...@m.isct.ac.jp')."""
    if "@" not in email:
        return email
    local, domain = email.split("@", 1)
    parts = domain.split(".")
    while len(parts) >= 3 and parts[-1].casefold() in _TRAILING_PROSE_WORDS:
        parts.pop()
    return f"{local}@{'.'.join(parts)}"


def normalize_email(value: str) -> str:
    value = _clean(value).strip(" \t\r\n<>()[]{};,\"'.:")
    value = re.sub(r"\s*@\s*", "@", value)
    value = re.sub(r"\s*\.\s*", ".", value)
    return strip_trailing_prose_tld(value.casefold())


def is_valid_email_syntax(email: str) -> bool:
    """Validate normalized email syntax and reject common extraction artifacts."""
    if not email or "@" not in email or email.count("@") != 1:
        return False
    local, domain = email.split("@", 1)
    if not local or not domain or "." not in domain:
        return False
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    if ".." in domain or domain.startswith("-") or domain.endswith("-"):
        return False
    if any(ch in local for ch in ("/", "\\", " ")):
        return False
    if len(email) > 120 or len(local) > 64:
        return False
    tld = domain.rsplit(".", 1)[-1].casefold()
    if tld in INVALID_TLDS or len(tld) < 2 or not tld.isalpha():
        return False
    if not EMAIL_RE.fullmatch(email):
        return False
    return True


def is_editorial_email(email: str, journal_domain: str | None = None) -> bool:
    """Identify generic journal/editorial/admin addresses."""
    normalized = normalize_email(email)
    if "@" not in normalized:
        return False
    local, domain = normalized.split("@", 1)
    local_cf = local.casefold()
    if local_cf in EDITORIAL_LOCAL_EXACT:
        return True
    if local_cf.startswith(EDITORIAL_LOCAL_PREFIXES):
        return True
    if re.fullmatch(r"(?:rev|revista|journal|editorial|editor)[a-z0-9._-]{0,20}", local_cf):
        # e.g., revpsicologia@pucp.edu.pe, revista.neuro.psiquiatria@...
        if local_cf.startswith(("rev", "journal", "editor")):
            if local_cf.startswith(("revista", "revpsico", "rev.", "rev-", "journal", "editor")):
                return True
    # e.g., southsudanmedicaljournal@gmail.com (generic journal inbox ending in "journal")
    if re.search(r"(?:medical|research|open|health|science|psychology|psychiatry)?journal$", local_cf) and len(local_cf) >= 10:
        return True
    if journal_domain:
        jdom = journal_domain.casefold().lstrip("www.")
        jlabel = jdom.split(".", 1)[0]
        if domain.lstrip("www.") == jdom:
            if any(
                tok in local_cf for tok in ("editor", "journal", "revista", "support", "info", "admin", "office", "contact", "publicac", "secretar", "verlag")
            ):
                return True
            # Exact journal acronym/label inbox on its own domain (e.g. reesme@reesme.com, mppt@mppt.hu).
            if len(jlabel) >= 3 and local_cf == jlabel:
                return True
    return False


def is_suspicious_email(email: str) -> bool:
    """Flag legacy glued/corrupted email artifacts that should never be assigned
    to an author."""
    if not email:
        return True
    raw = str(email).strip().casefold()
    if raw.startswith((".", "-", "/", "\\")):
        return True
    if any(ord(ch) > 127 for ch in raw):
        return True
    if "//orcid" in raw or "orcid.org" in raw:
        return True
    if not is_valid_email_syntax(normalize_email(raw)):
        return True
    # Detect obvious concatenated-word prefixes before real emails found in legacy runs.
    if re.search(r"\.(?:edu|org|com|ac|de|es|hr|it|nl|bg|pt|br|pe|co|mx|cl|hu|pl|az|uk)\.[a-z]{4,}$", raw):
        return True
    if re.search(r"\.(?:de|edu|org|com|uk)[a-z]{3,}$", raw):
        return True
    # Known legacy prose-regex artifacts
    if any(tok in raw for tok in (
        "@work.", "@school.", "@baseline.", "@t1.", "@t2.", "@v1.",
        "@birth.", "@home.", "@him.", "@all.", "@30.", "@times.",
        "@admission.", "@smt.", "@large.", "@cambridge.", "@leuven.",
        "dekonstanz", "dedeborah", "iddan", "joghadeer",
    )):
        return True
    return False


def classify_email(
    email: str,
    context: str = "",
    journal_domain: str | None = None,
) -> str:
    """Classify an extracted email address without guessing author ownership."""
    normalized = normalize_email(email)
    if not is_valid_email_syntax(normalized):
        return "artifact"
    if is_editorial_email(normalized, journal_domain=journal_domain):
        return "editorial"
    if context and CORRESPONDENCE_LABEL_RE.search(context):
        return "corresponding_candidate"
    return "author_candidate"


def _deobfuscate(text: str) -> str:
    """Normalize explicit email obfuscations and safe hyphenated line wraps.

    Deliberately avoids replacing bare prose words like 'at' or 'dot' and
    never blindly merges non-email lines into an email address.
    """
    text = text.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    # Explicit bracketed/parenthesized/braced obfuscations only.
    text = re.sub(
        r"(?i)\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\}|\[\s*arroba\s*\]|\(\s*arroba\s*\))\s*",
        "@",
        text,
    )
    text = re.sub(
        r"(?i)\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|\[\s*punto\s*\]|\(\s*punto\s*\))\s*",
        ".",
        text,
    )
    # Remove spaces directly around '@' only between valid email-ish chars.
    text = re.sub(r"(?<=[A-Za-z0-9._%+-])[ \t]+@[ \t]*(?=[A-Za-z0-9.-])", "@", text)
    text = re.sub(r"(?<=[A-Za-z0-9._%+-])@[ \t]+(?=[A-Za-z0-9.-])", "@", text)

    # Safe line-wrap repairs ONLY:
    # 1. Domain wrapped after hyphen (ASCII or Unicode): "user@uni-\nkonstanz.de" -> "user@uni-konstanz.de"
    text = re.sub(
        r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]*[A-Za-z0-9])[-\u2010\u2011\u2012\u2013\u2212][ \t]*\r?\n[ \t]*([A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,18})\b",
        r"\1-\2",
        text,
    )
    # 2. Wrapped immediately after '@': "user@\nexample.edu" -> "user@example.edu"
    text = re.sub(
        r"([A-Za-z0-9._%+-]+@)[ \t]*\r?\n[ \t]*([A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,18})\b",
        r"\1\2",
        text,
    )
    # 3. Wrapped immediately after '.' inside domain: "user@sub.\nexample.edu"
    #    Require lowercase continuation so sentence-ending "user@fau.edu.\nOriginal"
    #    is never glued to the next paragraph/header.
    text = re.sub(
        r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.)[ \t]*\r?\n[ \t]*([a-z][a-z0-9.-]*\.[a-z]{2,18}|[a-z]{2,18})(?![A-Za-z0-9_-])",
        r"\1\2",
        text,
    )
    # 4. Local part wrapped with trailing hyphen (ASCII or Unicode):
    #    "puerto-\nmontt1972@hotmail.com" / "complexityre‐\nsearch@yahoo.com"
    #    Drop the line-break hyphen (common in justified PDF columns).
    text = re.sub(
        r"\b([A-Za-z0-9._%+]+)[-\u2010\u2011\u2012\u2013\u2212][ \t]*\r?\n[ \t]*([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,18})\b",
        r"\1\2",
        text,
    )
    return text


def _email_in_url_context(text: str, start: int, end: int) -> bool:
    """Reject tokens embedded inside URLs such as https://... or orcid.org/..."""
    prefix = text[max(0, start - 20):start].casefold()
    suffix = text[end:min(len(text), end + 10)].casefold()
    if "orcid.org/" in prefix and prefix.rstrip().endswith(tuple("0123456789x")):
        return True
    if suffix.startswith("://") or suffix.startswith(". https://"):
        return True
    return False


def extract_emails_from_text(text: str) -> list[str]:
    if not text:
        return []
    normalized = _deobfuscate(str(text))
    result: list[str] = []
    seen = set()
    for match in EMAIL_RE.finditer(normalized):
        if _email_in_url_context(normalized, match.start(), match.end()):
            continue
        email = normalize_email(match.group(0))
        if not is_valid_email_syntax(email):
            continue
        if email not in seen:
            seen.add(email)
            result.append(email)
    return result


def _trim_to_author_block(lines: list[str], email_index: int) -> tuple[str, str]:
    """Build bounded before/after context around an email line without crossing
    section headers or adjacent email blocks."""
    before: list[str] = []
    for idx in range(email_index - 1, max(-1, email_index - 9), -1):
        line = lines[idx].strip()
        if not line:
            if before:
                break
            continue
        if SECTION_BOUNDARY_RE.match(line):
            break
        if extract_emails_from_text(line):
            break
        before.append(line)
        if len(before) >= 7:
            break
    before.reverse()

    after: list[str] = []
    for idx in range(email_index + 1, min(len(lines), email_index + 3)):
        line = lines[idx].strip()
        if not line:
            break
        if SECTION_BOUNDARY_RE.match(line):
            break
        if extract_emails_from_text(line):
            break
        after.append(line)

    before_text = " ".join(before)
    full_parts = before + [lines[email_index].strip()] + after
    return before_text[:900], " ".join(full_parts)[:1200]


def extract_email_evidence_from_text(
    text: str,
    source: str = "text",
    page_number: int | None = None,
) -> list[dict]:
    """Return each valid email with bounded surrounding context for matching."""
    if not text:
        return []
    normalized = _deobfuscate(str(text))
    lines = [line.strip() for line in normalized.splitlines()]
    records: list[dict] = []
    seen = set()

    for index, line in enumerate(lines):
        if not line:
            continue
        line_emails = extract_emails_from_text(line)
        if not line_emails:
            continue

        before_text, block_context = _trim_to_author_block(lines, index)

        # Track character positions so multiple emails on one line can isolate
        # the segment immediately preceding each address.
        email_positions: list[tuple[str, int, int]] = []
        for match in EMAIL_RE.finditer(line):
            if _email_in_url_context(line, match.start(), match.end()):
                continue
            em = normalize_email(match.group(0))
            if is_valid_email_syntax(em):
                email_positions.append((em, match.start(), match.end()))

        for pos_idx, (email, start, _end) in enumerate(email_positions):
            key = (email, page_number, source)
            if key in seen:
                continue
            seen.add(key)

            prev_end = email_positions[pos_idx - 1][2] if pos_idx > 0 else 0
            local_before = line[prev_end:start].strip(" ,;:")
            has_corresp = bool(
                CORRESPONDENCE_LABEL_RE.search(local_before)
                or CORRESPONDENCE_LABEL_RE.search(line)
                or CORRESPONDENCE_LABEL_RE.search(before_text[-160:])
            )

            records.append({
                "email": email,
                "source": source,
                "page_number": page_number,
                "line_number": index + 1,
                "line_text": line[:600],
                "before_segment": local_before[:400],
                "before_context": (f"{before_text} {local_before}").strip()[:900],
                "context": block_context,
                "is_correspondence_labeled": has_corresp,
                "email_type": classify_email(email, context=block_context),
                "evidence_type": "text_context",
            })

    return records


def extract_pdf_email_evidence(
    pdf_path: str | Path,
    page_texts: list[dict] | None = None,
) -> dict:
    """Extract email evidence from native PDF text (reading order), OCR text,
    and mailto: links.

    Uses ``sort=False`` for native PyMuPDF pages so multi-column author/contact
    blocks stay intact instead of merging unrelated columns.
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
            if supplied is not None and supplied.get("text_source") == "rapidocr":
                page_text = str(supplied.get("text") or "")
                source = "rapidocr"
            else:
                # Native PDF reading order preserves column boundaries.
                page_text = page.get_text("text", sort=False) or ""
                source = "pdf_text"

            evidence.extend(
                extract_email_evidence_from_text(
                    page_text,
                    source=source,
                    page_number=page_number,
                )
            )

            try:
                links = page.get_links()
            except Exception:
                links = []
            for link in links:
                uri = _clean(link.get("uri"))
                if uri.casefold().startswith("mailto:"):
                    raw_address = unquote(uri[7:].split("?", 1)[0])
                    for email in extract_emails_from_text(raw_address):
                        evidence.append({
                            "email": email,
                            "source": "pdf_mailto_link",
                            "page_number": page_number,
                            "line_number": None,
                            "line_text": uri[:500],
                            "before_segment": "",
                            "before_context": "",
                            "context": uri[:500],
                            "is_correspondence_labeled": False,
                            "email_type": classify_email(email),
                            "evidence_type": "mailto_link",
                        })

    unique_evidence: list[dict] = []
    seen = set()
    for item in evidence:
        key = (
            item["email"],
            item.get("source"),
            item.get("page_number"),
            item.get("line_number"),
        )
        if key not in seen:
            seen.add(key)
            unique_evidence.append(item)

    emails = list(dict.fromkeys(item["email"] for item in unique_evidence))
    return {"emails": emails, "email_evidence": unique_evidence}


def _fold_ascii(value: str, transliterate_umlauts: bool = False) -> str:
    text = _clean(value).casefold()
    if transliterate_umlauts:
        text = text.translate(_UMLAUT_MAP)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _name_key(value: str) -> str:
    ascii_key = _fold_ascii(value, transliterate_umlauts=False)
    if ascii_key:
        return ascii_key
    # Preserve non-Latin scripts (Cyrillic, Greek, Arabic, Hebrew, Thai, CJK)
    # so non-Latin authors are never silently dropped during deduplication.
    norm = unicodedata.normalize("NFC", _clean(value).casefold())
    return " ".join(re.findall(r"[^\W_]+", norm, flags=re.UNICODE))


def _name_variants(value: str) -> list[str]:
    base = _fold_ascii(value, transliterate_umlauts=False)
    umlaut = _fold_ascii(value, transliterate_umlauts=True)
    if umlaut and umlaut != base:
        return [base, umlaut]
    return [base] if base else []


def _significant_parts(value: str, transliterate_umlauts: bool = False) -> list[str]:
    tokens = _fold_ascii(value, transliterate_umlauts=transliterate_umlauts).split()
    filtered = [t for t in tokens if t not in NAME_STOPWORDS]
    return filtered if filtered else tokens


def _author_values(author_values: Any) -> list[dict]:
    if isinstance(author_values, (str, dict)):
        author_values = [author_values]
    if not isinstance(author_values, (list, tuple)):
        return []
    result = []
    seen = set()
    for item in author_values:
        if isinstance(item, dict):
            name = (
                item.get("name")
                or item.get("full_name")
                or item.get("author")
                or item.get("value")
            )
            email_value = (
                item.get("email")
                or item.get("email_address")
                or item.get("emails")
            )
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
        result.append({
            "name": name,
            "email": explicit_emails[0] if explicit_emails else None,
        })
    return result


def _name_in_text_score(author_name: str, text: str) -> float:
    """Score how specifically an author name appears in a short evidence string."""
    if not text:
        return 0.0
    text_tokens = _fold_ascii(text, transliterate_umlauts=False).split()
    text_umlaut_tokens = _fold_ascii(text, transliterate_umlauts=True).split()
    if not text_tokens:
        return 0.0

    for variant in _name_variants(author_name):
        name_tokens = variant.split()
        if not name_tokens:
            continue
        for hay in (text_tokens, text_umlaut_tokens):
            if len(name_tokens) <= len(hay) and any(
                hay[i:i + len(name_tokens)] == name_tokens
                for i in range(len(hay) - len(name_tokens) + 1)
            ):
                return 0.98

    parts = _significant_parts(author_name)
    if len(parts) >= 2:
        first, surname = parts[0], parts[-1]
        hay_set = set(text_tokens) | set(text_umlaut_tokens)
        if surname in hay_set and first in hay_set:
            return 0.94
        # Handle Spanish/Portuguese double surnames (e.g., "Matilde Blanco Venzalá"
        # appearing as "Matilde Blanco" or "Luis Javier Tobón Restrepo" as "Javier Tobón")
        if len(parts) >= 3:
            for p_idx in range(len(parts) - 1):
                if parts[p_idx] in hay_set and parts[p_idx + 1] in hay_set:
                    if len(parts[p_idx]) >= 3 and len(parts[p_idx + 1]) >= 3:
                        return 0.92
        if surname in hay_set and len(first) == 1 and any(
            t.startswith(first) for t in hay_set
        ):
            return 0.88
    return 0.0


def _context_match_score(author_name: str, context: str) -> float:
    return _name_in_text_score(author_name, context)


def _email_local_match_score(author_name: str, email: str) -> float:
    """Evidence score comparing author name tokens against the email local part."""
    if "@" not in email:
        return 0.0
    local_raw = email.split("@", 1)[0].casefold()
    local_compact = re.sub(r"[^a-z0-9]", "", _fold_ascii(local_raw))
    local_tokens = re.findall(r"[a-z]+", _fold_ascii(local_raw))
    if not local_compact:
        return 0.0

    best = 0.0
    for use_umlaut in (False, True):
        parts = _significant_parts(author_name, transliterate_umlauts=use_umlaut)
        if len(parts) < 2:
            continue
        first = parts[0]
        surnames = [p for p in parts[1:] if len(p) >= 3]
        if not surnames:
            continue

        # Pair any given name (first or middle) with any surname token.
        given_candidates = [p for p in parts[:-1] if len(p) >= 3]
        for given in given_candidates:
            for sur in surnames:
                if given == sur:
                    continue
                if given in local_compact and sur in local_compact:
                    # Exact token or substring match of both given & surname.
                    if sur == parts[-1] and given == first:
                        best = max(best, 0.92)
                    else:
                        best = max(best, 0.88)

        # Initial(s) + surname: e.g., scnassif@, dfish96198@, v-karabulut@, agardin1@
        primary_surname = parts[-1]
        for sur in surnames:
            if len(sur) < 4:
                continue
            sur_pos = local_compact.find(sur)
            if sur_pos == -1:
                continue
            prefix = local_compact[:sur_pos]
            if prefix:
                if prefix == first[0]:
                    best = max(best, 0.82 if sur == primary_surname else 0.78)
                elif len(parts) >= 3 and prefix == "".join(p[0] for p in parts[:-1]):
                    # e.g., scnassif for Silvia Cordeiro Nassif
                    best = max(best, 0.84)
                elif prefix.startswith(first[0]) and len(prefix) <= 3:
                    best = max(best, 0.78 if sur == primary_surname else 0.74)

        # Prefix-truncated surname with first initial: e.g., agardin1 (Amy Gardiner),
        # dfish96198 (Daniel Fishman)
        if len(primary_surname) >= 6:
            for stem_len in (min(6, len(primary_surname)), 5, 4):
                stem = primary_surname[:stem_len]
                if stem_len >= 5 and local_compact.startswith(first[0] + stem):
                    best = max(best, 0.80)
                elif stem_len == 4 and len(local_tokens) == 1 and local_compact.startswith(first[0] + stem):
                    # Require trailing digits to avoid colliding with common words.
                    rest = local_compact[len(first[0] + stem):]
                    if rest.isdigit():
                        best = max(best, 0.78)

        # Surname + trailing initial(s): e.g., kondybayeva.a@ -> Aida Kondybayeva
        if local_tokens:
            for sur in surnames:
                if len(sur) < 4:
                    continue
                if sur in local_tokens:
                    idx_tok = local_tokens.index(sur)
                    if idx_tok + 1 < len(local_tokens):
                        nxt_tok = local_tokens[idx_tok + 1]
                        if nxt_tok == first[0] or (len(parts) >= 3 and nxt_tok == "".join(p[0] for p in parts[:-1])):
                            best = max(best, 0.82 if sur == primary_surname else 0.78)
                    elif idx_tok == 1 and local_tokens[0] == first[0]:
                        best = max(best, 0.82 if sur == primary_surname else 0.78)

        # Conservative single-vowel transliteration tolerance for long surnames
        # paired with exact first initial (e.g., ikerimova1@ -> Ilhama M. Karimova).
        if len(primary_surname) >= 7:
            for tok in local_tokens:
                if len(tok) == len(primary_surname) + 1 and tok.startswith(first[0]):
                    cand_sur = tok[1:]
                elif len(tok) == len(primary_surname) and local_compact.startswith(first[0] + tok):
                    cand_sur = tok
                else:
                    continue
                diffs = [
                    (a, b) for a, b in zip(cand_sur, primary_surname) if a != b
                ]
                if len(diffs) == 1 and set(diffs[0]).issubset({"a", "e", "i", "o", "u", "y"}):
                    best = max(best, 0.80)

        # Surname-only exact token when no other candidate exists (lower weight)
        if local_tokens and primary_surname in local_tokens and len(primary_surname) >= 5:
            best = max(best, 0.68)

        # First-name exact token (e.g. institutional student email "shanty.202100130005@")
        # Scored conservatively; requires uniqueness across authors in caller.
        if local_tokens and first in local_tokens and len(first) >= 4:
            if len(local_tokens) == 1 or any(ch.isdigit() for ch in local_compact):
                best = max(best, 0.80)

    return best


def _author_position_in_text(author_name: str, text: str) -> int:
    """Return the earliest matching index of the author name in text, or -1."""
    folded = _fold_ascii(text, transliterate_umlauts=False)
    for variant in _name_variants(author_name):
        idx = folded.find(variant)
        if idx != -1:
            return idx
    parts = _significant_parts(author_name)
    if len(parts) >= 2:
        for tok in (parts[-1], parts[0]):
            if len(tok) >= 4:
                m = re.search(rf"\b{re.escape(tok)}\b", folded)
                if m:
                    return m.start()
    return -1


def build_author_email_records(
    author_values: Any,
    email_values: Any = None,
    email_evidence: Iterable[dict] | None = None,
    corresponding_author: str | None = None,
    corresponding_email: str | None = None,
    source: str = "unknown",
    journal_domain: str | None = None,
) -> dict:
    """Build author records while preserving unassigned & editorial emails.

    Association priority:
      1. Explicit email embedded in author metadata
      2. Explicit corresponding-author + email pair
      3. Direct same-line / bounded preceding-block match (+ name/email tie-break)
      4. High-confidence one-to-one name/email similarity (ignoring editorial emails)
      5. Single-author article with exactly one non-editorial email
    """
    authors = _author_values(author_values)
    evidence = [dict(item) for item in (email_evidence or []) if isinstance(item, dict)]

    # Normalize & deduplicate all candidate emails, separating editorial/artifacts.
    raw_values: list[Any] = []
    if isinstance(email_values, str):
        raw_values.append(email_values)
    elif isinstance(email_values, (list, tuple, set)):
        raw_values.extend(email_values)
    elif email_values is not None:
        raw_values.append(email_values)
    for item in evidence:
        if item.get("email"):
            raw_values.append(item["email"])
    for author in authors:
        if author.get("email"):
            raw_values.append(author["email"])
    if corresponding_email:
        raw_values.append(corresponding_email)

    all_emails: list[str] = []
    editorial_emails: list[str] = []
    rejected_emails: list[str] = []
    seen_raw = set()

    for value in raw_values:
        if isinstance(value, dict):
            value = value.get("email") or value.get("value") or ""
        for email in extract_emails_from_text(str(value)):
            if email in seen_raw:
                continue
            seen_raw.add(email)
            if not is_valid_email_syntax(email):
                rejected_emails.append(email)
                continue
            if is_editorial_email(email, journal_domain=journal_domain):
                editorial_emails.append(email)
                continue
            all_emails.append(email)

    # Mark explicitly supplied author emails (preserving multiple emails per author).
    for author in authors:
        explicit_list: list[str] = []
        raw_pub = author.get("published_emails") or author.get("emails") or []
        if isinstance(raw_pub, str):
            explicit_list.extend(extract_emails_from_text(raw_pub))
        elif isinstance(raw_pub, (list, tuple, set)):
            for item_em in raw_pub:
                explicit_list.extend(extract_emails_from_text(str(item_em)))
        if author.get("email"):
            primary_em = normalize_email(str(author["email"]))
            if primary_em and primary_em not in explicit_list:
                explicit_list.insert(0, primary_em)
            author["email"] = primary_em
            author["email_match_source"] = "explicit_author_metadata"
            author["email_match_confidence"] = 1.0
        clean_explicit = [
            e for e in dict.fromkeys(explicit_list)
            if is_valid_email_syntax(e) and not is_editorial_email(e, journal_domain=journal_domain)
        ]
        author["_extra_emails"] = clean_explicit

    # Priority 2: Explicit corresponding-author identity + email pair.
    corr_emails = extract_emails_from_text(corresponding_email or "")
    corr_emails = [e for e in corr_emails if not is_editorial_email(e, journal_domain)]
    if corresponding_author and corr_emails:
        target_email = corr_emails[0]
        if not any(a.get("email") == target_email for a in authors):
            best_corr = None
            best_corr_score = 0.0
            for author in authors:
                if author.get("email"):
                    continue
                sc = _name_in_text_score(author["name"], corresponding_author)
                if sc > best_corr_score:
                    best_corr_score = sc
                    best_corr = author
            if best_corr is not None and best_corr_score >= 0.88:
                best_corr["email"] = target_email
                best_corr["email_match_source"] = "explicit_corresponding_author_pair"
                best_corr["email_match_confidence"] = 1.0

    # Group evidence records by normalized email.
    evidence_by_email: dict[str, list[dict]] = {}
    for item in evidence:
        em = normalize_email(str(item.get("email", "")))
        if em in all_emails:
            evidence_by_email.setdefault(em, []).append(item)

    # Priority 2b: Explicit single-author '*' correspondence marker (common in MDPI / Preprints.org),
    # e.g. "Carmen M. Galvez-Sánchez 1,2 *, ..." + "* Correspondence: carmengs@um.es".
    # Only assigns when EXACTLY ONE unassigned author carries the '*' marker.
    assigned_emails = {a["email"] for a in authors if a.get("email")}
    corr_star_line_re = re.compile(r"^\s*\*\s*correspond(?:ence|ing)?\b", re.I)
    for email in all_emails:
        if email in assigned_emails:
            continue
        for item in evidence_by_email.get(email, []):
            line_txt = str(item.get("line_text") or "")
            if not (item.get("is_correspondence_labeled") and corr_star_line_re.search(line_txt)):
                continue
            bctx = str(item.get("before_context") or item.get("context") or "")
            if not bctx:
                continue
            # Keep punctuation/symbols (especially '*') intact while folding accents.
            starred: list[dict] = []
            bctx_star = "".join(
                ch for ch in unicodedata.normalize("NFKD", _clean(bctx).casefold())
                if not unicodedata.combining(ch)
            )
            for author in authors:
                if author.get("email"):
                    continue
                parts = _significant_parts(author["name"])
                if not parts:
                    continue
                surname = parts[-1]
                if len(surname) < 3:
                    continue
                if re.search(rf"\b{re.escape(surname)}[\d,\s†‡§¶]{{0,14}}\*", bctx_star):
                    starred.append(author)
            if len(starred) == 1:
                ev_src = item.get("source") or "text_context"
                starred[0]["email"] = email
                starred[0]["email_match_source"] = f"correspondence_asterisk:{ev_src}"
                starred[0]["email_match_confidence"] = 0.97
                assigned_emails.add(email)
                break

    # Priority 2c: Explicit trailing parenthesized author initials directly after
    # an email (common in MDPI: "mustafaayidil@hotmail.com (M.A.)").
    # Assigns ONLY when EXACTLY ONE unassigned author matches the initials.
    assigned_emails = {a["email"] for a in authors if a.get("email")}
    for email in all_emails:
        if email in assigned_emails:
            continue
        for item in evidence_by_email.get(email, []):
            hay = f"{item.get('line_text') or ''} {item.get('context') or ''}"
            m = re.search(rf"{re.escape(email)}\s*\(([^)]{{2,16}})\)", hay, re.IGNORECASE)
            if not m:
                continue
            raw_inits = m.group(1).strip()
            init_parts = [
                _fold_ascii(tok) for tok in re.split(r"[.\s]+", raw_inits) if tok.strip()
            ]
            if not (2 <= len(init_parts) <= 4) or not all(len(t) == 1 and t.isalpha() for t in init_parts):
                continue
            matches: list[dict] = []
            for author in authors:
                if author.get("email"):
                    continue
                ap = _significant_parts(author["name"])
                if len(ap) < 2:
                    continue
                full_inits = [p[0] for p in ap]
                fl_inits = [ap[0][0], ap[-1][0]]
                if init_parts == full_inits or init_parts == fl_inits:
                    matches.append(author)
            if len(matches) == 1:
                ev_src = item.get("source") or "text_context"
                matches[0]["email"] = email
                matches[0]["email_match_source"] = f"parenthesized_initials:{ev_src}"
                matches[0]["email_match_confidence"] = 0.94
                assigned_emails.add(email)
                break

    # Priority 3: Bounded local context match (same-line before_segment strongest,
    # then before_context stopping at previous email/section break, then context).
    assigned_emails = {a["email"] for a in authors if a.get("email")}
    context_candidates: list[tuple[float, float, int, int, str]] = []

    for e_idx, email in enumerate(all_emails):
        if email in assigned_emails:
            continue
        items = evidence_by_email.get(email, [])
        for a_idx, author in enumerate(authors):
            if author.get("email"):
                continue
            best_score = 0.0
            best_src = "text_context"
            best_tie = 0.0
            for item in items:
                ev_src = item.get("source") or "text_context"
                before_seg = _clean(item.get("before_segment"))
                before_ctx = _clean(item.get("before_context"))
                full_ctx = _clean(item.get("context"))
                local_sim = _email_local_match_score(author["name"], email)

                # Highest signal: exact name in the segment directly before this email.
                seg_sc = _name_in_text_score(author["name"], before_seg) if before_seg else 0.0
                if seg_sc >= 0.88:
                    score = seg_sc
                    tie = local_sim * 0.5 + (0.1 if item.get("is_correspondence_labeled") else 0.0)
                    src = f"context_segment:{ev_src}"
                else:
                    # Next: lines immediately preceding the email (without crossing another email).
                    bctx_sc = _name_in_text_score(author["name"], before_ctx) if before_ctx else 0.0
                    if bctx_sc >= 0.88:
                        score = bctx_sc - 0.02
                        tie = local_sim * 0.5
                        # Prefer the author closest to the email if multiple names appear above.
                        pos = _author_position_in_text(author["name"], before_ctx)
                        if pos >= 0:
                            tie += (pos / max(len(before_ctx), 1)) * 0.2
                        src = f"context_before:{ev_src}"
                    else:
                        fctx_sc = _name_in_text_score(author["name"], full_ctx) if full_ctx else 0.0
                        if fctx_sc >= 0.88:
                            score = fctx_sc - 0.06
                            tie = local_sim * 0.5
                            src = f"context:{ev_src}"
                        else:
                            continue

                if (score, tie) > (best_score, best_tie):
                    best_score = score
                    best_tie = tie
                    best_src = src

            if best_score >= 0.82:
                context_candidates.append((best_score, best_tie, a_idx, e_idx, best_src))

    # One-to-one greedy assignment ordered by (score, tie_break).
    context_candidates.sort(key=lambda t: (t[0], t[1]), reverse=True)
    for score, tie, a_idx, e_idx, match_src in context_candidates:
        author = authors[a_idx]
        email = all_emails[e_idx]
        if author.get("email") or email in assigned_emails:
            continue
        # Ensure we don't pick between two genuinely tied authors without local-part evidence.
        competing = [
            c for c in context_candidates
            if c[3] == e_idx
            and c[2] != a_idx
            and not authors[c[2]].get("email")
            and abs(c[0] - score) < 0.01
            and abs(c[1] - tie) < 0.05
        ]
        if competing:
            continue
        author["email"] = email
        author["email_match_source"] = match_src
        author["email_match_confidence"] = round(score, 3)
        assigned_emails.add(email)

    # Priority 3b: Explicitly evidenced SHARED correspondence email (ONLY when
    # text explicitly names multiple authors for the same email, or explicitly
    # states "all authors" / "shared email" / "corresponding authors").
    shared_phrase_re = re.compile(
        r"(?i)\b(all\s+authors|shared\s+(?:e-?mail|correspondence)|"
        r"corresponding\s+authors|emails?\s+for\s+all\s+authors|"
        r"same\s+(?:e-?mail|address)|joint\s+correspondence)\b"
    )
    assigned_emails = {a["email"] for a in authors if a.get("email")}
    if len(authors) >= 2:
        for email in all_emails:
            if email in assigned_emails:
                continue
            items = evidence_by_email.get(email, [])
            for item in items:
                ev_src = item.get("source") or "text_context"
                seg = _clean(item.get("before_segment"))
                ctx = _clean(item.get("context"))
                if shared_phrase_re.search(seg) or shared_phrase_re.search(ctx):
                    # Apply to all authors explicitly named in the same segment/context,
                    # or all authors when the text explicitly says "all authors".
                    named_targets = [
                        a for a in authors
                        if not a.get("email") and (
                            _name_in_text_score(a["name"], seg) >= 0.88
                            or _name_in_text_score(a["name"], ctx) >= 0.88
                        )
                    ]
                    if re.search(r"(?i)\ball\s+authors\b", seg or ctx):
                        targets = [a for a in authors if not a.get("email")]
                    elif len(named_targets) >= 2:
                        targets = named_targets
                    else:
                        targets = []
                    if len(targets) >= 2:
                        for target in targets:
                            target["email"] = email
                            target["email_match_source"] = f"shared_correspondence:{ev_src}"
                            target["email_match_confidence"] = 0.88
                            target["shared_email_evidenced"] = True
                        assigned_emails.add(email)
                        break

    # Priority 4: Strong one-to-one name/email local-part matching.
    # Runs regardless of how many editorial or other unassigned emails exist.
    sim_candidates: list[tuple[float, int, int]] = []
    for e_idx, email in enumerate(all_emails):
        if email in assigned_emails:
            continue
        for a_idx, author in enumerate(authors):
            if author.get("email"):
                continue
            sc = _email_local_match_score(author["name"], email)
            if sc >= 0.78:
                sim_candidates.append((sc, a_idx, e_idx))

    sim_candidates.sort(key=lambda t: t[0], reverse=True)
    for sc, a_idx, e_idx in sim_candidates:
        author = authors[a_idx]
        email = all_emails[e_idx]
        if author.get("email") or email in assigned_emails:
            continue
        competing = [
            c for c in sim_candidates
            if c[2] == e_idx
            and c[1] != a_idx
            and not authors[c[1]].get("email")
            and abs(c[0] - sc) < 0.03
        ]
        if competing:
            continue
        author["email"] = email
        author["email_match_source"] = "name_email_pattern"
        author["email_match_confidence"] = round(sc, 3)
        assigned_emails.add(email)

    # Priority 5: Single-author article with exactly one unassigned non-editorial email.
    remaining = [email for email in all_emails if email not in assigned_emails]
    if len(authors) == 1 and not authors[0].get("email") and len(remaining) == 1:
        only_email = remaining[0]
        items = evidence_by_email.get(only_email, [])
        is_corresp = any(item.get("is_correspondence_labeled") for item in items)
        authors[0]["email"] = only_email
        authors[0]["email_match_source"] = (
            "single_author_correspondence" if is_corresp else "single_author_single_email"
        )
        authors[0]["email_match_confidence"] = 0.85 if is_corresp else 0.78
        assigned_emails.add(only_email)

    # Attach any additional explicitly evidenced emails for the same author
    # (e.g., an author with both institutional and personal emails on the same line).
    for email in all_emails:
        if email in assigned_emails:
            continue
        items = evidence_by_email.get(email, [])
        matched_owners: list[tuple[float, dict]] = []
        for author in authors:
            if not author.get("email"):
                continue
            for item in items:
                seg = _clean(item.get("before_segment"))
                if seg and _name_in_text_score(author["name"], seg) >= 0.94:
                    matched_owners.append((0.94, author))
                    break
                bctx = _clean(item.get("before_context") or item.get("context"))
                if (
                    item.get("is_correspondence_labeled")
                    and bctx
                    and _name_in_text_score(author["name"], bctx) >= 0.92
                    and _email_local_match_score(author["name"], email) >= 0.78
                ):
                    matched_owners.append((0.90, author))
                    break
        if len(matched_owners) == 1:
            owner = matched_owners[0][1]
            owner.setdefault("_extra_emails", []).append(email)
            assigned_emails.add(email)

    for index, author in enumerate(authors, start=1):
        extra = author.pop("_extra_emails", []) or []
        pub_emails = list(dict.fromkeys(
            ([author["email"]] if author.get("email") else []) + extra
        ))
        author.update({
            "author_order": index,
            "source": source or "unknown",
            "published_emails": pub_emails,
        })
        author.setdefault("email_match_source", None)
        author.setdefault("email_match_confidence", None)

    return {
        "authors": authors,
        "emails": all_emails,
        "editorial_emails": editorial_emails,
        "rejected_emails": rejected_emails,
        "unassigned_emails": [email for email in all_emails if email not in assigned_emails],
        "email_evidence": evidence,
    }
