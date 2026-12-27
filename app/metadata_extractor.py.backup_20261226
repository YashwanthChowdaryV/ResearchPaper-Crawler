
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

import fitz

from app.ocr_extractor import extract_page_texts


# ---------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------

DOI_RE = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?"
    r"(10\.\d{4,9}/[^\s<>\"{}|\\^`\[\]]+)",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
    re.IGNORECASE,
)

ORCID_RE = re.compile(
    r"(?:https?://orcid\.org/)?"
    r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])",
    re.IGNORECASE,
)

YEAR_RE = re.compile(r"\b(?:18|19|20|21)\d{2}\b")

AFFILIATION_HINTS = re.compile(
    r"\b("
    r"department|faculty|school|university|college|institute|"
    r"centre|center|laboratory|lab|hospital|clinic|"
    r"research centre|research center|academy|"
    r"address|correspondence|corresponding author|"
    r"street|road|avenue|postal code|"
    r"croatia|hrvatska|usa|united states|uk|"
    r"united kingdom|germany|france|italy|spain|"
    r"the netherlands|australia|canada"
    r")\b",
    re.IGNORECASE,
)

ABSTRACT_HINTS = re.compile(
    r"\b("
    r"abstract|background|objective|objectives|"
    r"aim|aims|method|methods|methodology|"
    r"results|conclusion|conclusions|"
    r"this study|this paper|this article|"
    r"we investigated|we examine|we examined|"
    r"the present study|the purpose of this"
    r")\b",
    re.IGNORECASE,
)

BODY_SENTENCE_HINTS = re.compile(
    r"\b("
    r"the|this|these|those|which|that|"
    r"study|research|paper|article|results|"
    r"findings|participants|data|analysis|"
    r"investigated|examined|suggests|"
    r"demonstrates|indicates|shows|"
    r"therefore|however|although|because"
    r")\b",
    re.IGNORECASE,
)

TITLE_SECTION_HINTS = re.compile(
    r"^\s*(abstract|keywords|introduction|"
    r"references|acknowledgements|"
    r"acknowledgments|contents)\s*$",
    re.IGNORECASE,
)

NAME_TOKEN_RE = re.compile(
    r"^[^\W\d_][^\W\d_.'’\-]*$",
    re.UNICODE,
)

# Common academic titles and roles should not be interpreted as names.
ROLE_WORDS = {
    "professor",
    "associate",
    "assistant",
    "department",
    "university",
    "faculty",
    "researcher",
    "editor",
    "reviewer",
    "director",
    "student",
    "doctor",
    "dr",
    "prof",
    "phd",
    "msc",
    "md",
    "ph",
    "corresponding",
    "author",
}


# ---------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------

def clean_text(value: Any) -> str:
    if value is None:
        return ""

    value = str(value)
    value = value.replace("\u00a0", " ")
    value = value.replace("\u200b", "")
    value = value.replace("\ufeff", "")

    return re.sub(r"\s+", " ", value).strip()


def normalize_doi(value: Any) -> str | None:
    if not value:
        return None

    match = DOI_RE.search(clean_text(value))

    if not match:
        return None

    return match.group(1).rstrip(".,;:)]}").lower()


def normalize_orcid(value: Any) -> str | None:
    if not value:
        return None

    match = ORCID_RE.search(clean_text(value))

    if not match:
        return None

    orcid = match.group(1).upper()
    digits = orcid.replace("-", "")

    # ORCID uses ISO 7064 MOD 11-2.
    total = 0

    for digit in digits[:15]:
        total = (total + int(digit)) * 2

    remainder = total % 11
    result = (12 - remainder) % 11
    expected = "X" if result == 10 else str(result)

    if digits[-1] != expected:
        return None

    return orcid


def unique(values: list[str]) -> list[str]:
    result = []
    seen = set()

    for value in values:
        value = clean_text(value)

        if not value:
            continue

        key = value.casefold()

        if key not in seen:
            seen.add(key)
            result.append(value)

    return result


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"\d+", "", value)
    value = re.sub(r"[†‡*]+", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" ,;:. ")


# ---------------------------------------------------------------------
# PDF text and layout extraction
# ---------------------------------------------------------------------

def _extract_page_data(document: fitz.Document) -> list[dict[str, Any]]:
    pages = []

    for page_number, page in enumerate(document):
        text = page.get_text("text", sort=True) or ""
        blocks = page.get_text("dict").get("blocks", [])

        spans = []

        for block in blocks:
            if block.get("type") != 0:
                continue

            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    content = clean_text(span.get("text"))

                    if not content:
                        continue

                    spans.append({
                        "text": content,
                        "size": float(span.get("size", 0)),
                        "font": span.get("font", ""),
                        "flags": span.get("flags", 0),
                        "bbox": span.get("bbox", []),
                        "origin": span.get("origin", []),
                    })

        pages.append({
            "page": page_number + 1,
            "text": text,
            "spans": spans,
        })

    return pages


def _first_page_lines(page: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Group nearby spans into visual lines.

    This retains font-size and position information, which helps
    distinguish a title from ordinary body text.
    """
    grouped: dict[tuple[int, int], list[dict[str, Any]]] = {}

    for span in page["spans"]:
        bbox = span.get("bbox") or []

        if len(bbox) < 4:
            continue

        y = round(float(bbox[1]) / 3)
        x = round(float(bbox[0]) / 3)

        grouped.setdefault((y, x), []).append(span)

    lines = []

    for (y, x), spans in sorted(grouped.items()):
        spans.sort(
            key=lambda item: (
                (item.get("bbox") or [0])[0]
            )
        )

        text = clean_text(
            " ".join(span["text"] for span in spans)
        )

        if not text:
            continue

        sizes = [
            span["size"]
            for span in spans
            if span["size"] > 0
        ]

        lines.append({
            "text": text,
            "font_size": max(sizes) if sizes else 0,
            "y": y,
            "x": x,
        })

    return lines


# ---------------------------------------------------------------------
# Title extraction
# ---------------------------------------------------------------------


def _valid_title_candidate(value: str) -> bool:
    value = clean_text(value)

    if len(value) < 12 or len(value) > 500:
        return False

    if TITLE_SECTION_HINTS.match(value):
        return False

    # Reject journal issue headers and volume/issue labels.
    issue_patterns = [
        r"^vol(?:ume)?\.?\s*\d+",
        r"^volumen\s+\d+",
        r"^issue\s+\d+",
        r"^number\s+\d+",
        r"^broj\s+\d+",
        r"^tom\s+\d+",
        r"^god(?:ina)?\.?\s+\d+",
        r"^\d+\s*\(\s*\d+\s*\)$",
    ]

    if any(re.search(p, value, re.IGNORECASE) for p in issue_patterns):
        return False

    if EMAIL_RE.search(value) or DOI_RE.search(value):
        return False

    if ABSTRACT_HINTS.search(value):
        return False

    words = value.split()

    if len(words) < 3 or len(words) > 35:
        return False

    if len(value) < 20:
        return False

    if len(words) > 20 and re.search(r"[.!?]\s", value):
        return False

    return True



def _extract_title(
    pages: list[dict[str, Any]],
    metadata: dict[str, Any],
) -> tuple[str | None, float, list[str]]:
    warnings = []

    pdf_title = clean_text(metadata.get("title"))

    if _valid_title_candidate(pdf_title):
        return pdf_title, 0.90, warnings

    if pdf_title:
        warnings.append(
            f"Rejected PDF metadata title as unreliable: {pdf_title}"
        )

    if not pages:
        return None, 0.0, warnings

    lines = _first_page_lines(pages[0])

    candidates = [
        line for line in lines
        if line["y"] <= 220
        and _valid_title_candidate(line["text"])
    ]

    if not candidates:
        warnings.append(
            "No reliable article title found on the first page."
        )
        return None, 0.0, warnings

    max_size = max(
        line["font_size"] for line in candidates
    )

    prominent = [
        line for line in candidates
        if line["font_size"] >= max_size * 0.78
    ]

    prominent.sort(
        key=lambda item: (item["y"], item["x"])
    )

    # Combine nearby title lines only.
    selected = []

    for line in prominent:
        if not selected:
            selected.append(line)
            continue

        previous = selected[-1]

        if line["y"] - previous["y"] <= 35:
            selected.append(line)

        if len(selected) >= 4:
            break

    title = clean_text(
        " ".join(line["text"] for line in selected)
    )

    if not _valid_title_candidate(title):
        warnings.append(
            "First-page title candidates failed validation."
        )
        return None, 0.0, warnings

    return title, 0.78, warnings

# ---------------------------------------------------------------------
# Author extraction
# ---------------------------------------------------------------------

def _strip_author_markers(value: str) -> str:
    value = clean_text(value)

    # Remove superscript affiliation numbers and common markers.
    value = re.sub(r"(?<=\w)[0-9]{1,3}(?=\s|,|;|$)", "", value)
    value = re.sub(r"[†‡*]+", "", value)

    value = re.sub(
        r"\s+(and|&)\s+",
        ", ",
        value,
        flags=re.IGNORECASE,
    )

    return clean_text(value)


def _looks_like_person_name(value: str) -> bool:
    value = _strip_author_markers(value)

    if not value or len(value) > 90:
        return False

    if EMAIL_RE.search(value) or DOI_RE.search(value):
        return False

    if ABSTRACT_HINTS.search(value):
        return False

    if AFFILIATION_HINTS.search(value):
        return False

    if BODY_SENTENCE_HINTS.search(value):
        return False

    if re.search(r"[.!?]", value):
        return False

    tokens = value.split()

    if len(tokens) < 2 or len(tokens) > 6:
        return False

    if any(token.casefold().strip(".,") in ROLE_WORDS for token in tokens):
        return False

    valid_tokens = 0

    for token in tokens:
        token = token.strip(" ,;()[]{}")

        if not token:
            continue

        # Handle initials such as J. or J.V.
        if re.fullmatch(r"(?:[A-ZÀ-ÖØ-Þ]\.)+", token):
            valid_tokens += 1
            continue

        # Handle accented and hyphenated names.
        token_without_suffix = re.sub(
            r"\d+$",
            "",
            token,
        )

        if NAME_TOKEN_RE.match(token_without_suffix):
            valid_tokens += 1
            continue

        return False

    return valid_tokens >= 2



def _parse_author_line(value: str) -> list[str]:
    value = clean_text(value)

    if not value or len(value) > 350:
        return []

    if EMAIL_RE.search(value):
        # Keep the text before the email, if it looks like a byline.
        value = value.split("E-mail:")[0]
        value = value.split("Email:")[0]

    if ABSTRACT_HINTS.search(value):
        return []

    # Remove common affiliation numbering.
    value = re.sub(r"(?<=\w)[¹²³⁴⁵⁶⁷⁸⁹⁰]+", "", value)

    # Split comma-separated segments. Stop when an affiliation
    # begins, but retain valid author names before it.
    parts = re.split(r"[,;]", value)

    authors = []

    for part in parts:
        part = clean_text(part)

        if not part:
            continue

        # An affiliation often follows the author name.
        if AFFILIATION_HINTS.search(part):
            break

        # Stop before address/email details.
        if EMAIL_RE.search(part):
            break

        candidate = normalize_name(part)

        if _looks_like_person_name(candidate):
            authors.append(candidate)

    return unique(authors)



def _extract_authors(
    pages: list[dict[str, Any]],
) -> tuple[list[str], float, list[str], list[str]]:
    warnings = []
    suspicious = []

    if not pages:
        return [], 0.0, warnings, suspicious

    lines = _first_page_lines(pages[0])

    if not lines:
        return [], 0.0, warnings, suspicious

    scored = []

    # Inspect the upper portion of page one. Do not depend on
    # identifying the title position correctly.
    candidate_lines = [
        line for line in lines
        if line["y"] <= 450
    ]

    for line in candidate_lines:
        text = clean_text(line["text"])

        if not text:
            continue

        names = _parse_author_line(text)

        if names:
            score = 0.65

            if len(text) <= 150:
                score += 0.08

            if len(names) >= 2:
                score += 0.05

            if line["font_size"] >= 9:
                score += 0.03

            # Author line containing an affiliation after the
            # names is still useful evidence.
            if AFFILIATION_HINTS.search(text):
                score += 0.04

            scored.append((score, line["y"], names))

        elif (
            len(text.split()) >= 3
            or ABSTRACT_HINTS.search(text)
            or AFFILIATION_HINTS.search(text)
        ):
            suspicious.append(text)

    if not scored:
        warnings.append(
            "No confidently identifiable author byline found on the first page."
        )
        return [], 0.0, warnings, unique(suspicious[:10])

    scored.sort(
        key=lambda item: (-item[0], item[1])
    )

    best_score, best_y, authors = scored[0]

    # Merge nearby author lines only. This avoids accidentally
    # combining names from unrelated page sections.
    for score, y, names in scored[1:]:
        if abs(y - best_y) <= 45 and score >= best_score - 0.12:
            for name in names:
                if name not in authors:
                    authors.append(name)

    return (
        unique(authors),
        min(best_score, 0.85),
        warnings,
        unique(suspicious[:10]),
    )


# ---------------------------------------------------------------------
# DOI, email, ORCID, date extraction
# ---------------------------------------------------------------------

def _extract_doi(text: str) -> str | None:
    match = DOI_RE.search(text or "")

    if not match:
        return None

    return normalize_doi(match.group(0))


def _extract_emails(text: str) -> list[str]:
    return unique(EMAIL_RE.findall(text or ""))


def _extract_orcids(text: str) -> list[str]:
    results = []

    for match in ORCID_RE.finditer(text or ""):
        value = normalize_orcid(match.group(0))

        if value:
            results.append(value)

    return unique(results)


def _extract_year(text: str) -> int | None:
    if not text:
        return None

    match = YEAR_RE.search(text)

    if not match:
        return None

    return int(match.group(0))


def _extract_document_type(text: str) -> str | None:
    first_page = (text or "")[:5000].casefold()

    patterns = [
        (
            "review_article",
            r"\b(review article|systematic review|literature review)\b",
        ),
        (
            "research_article",
            r"\b(original research|research article|original article)\b",
        ),
        (
            "editorial",
            r"\b(editorial|editor's note)\b",
        ),
        (
            "case_report",
            r"\b(case report|case study)\b",
        ),
        (
            "short_communication",
            r"\b(short communication|brief report)\b",
        ),
        (
            "letter",
            r"\b(letter to the editor)\b",
        ),
    ]

    for document_type, pattern in patterns:
        if re.search(pattern, first_page):
            return document_type

    return None


# ---------------------------------------------------------------------
# Main extraction function
# ---------------------------------------------------------------------

def extract_pdf_metadata(
    pdf_path: str | Path,
    pdf_url: str | None = None,
) -> dict[str, Any]:
    """
    Extract metadata from a scholarly PDF.

    HTML metadata should remain the primary source in the overall
    crawler. This function provides PDF-derived fallback evidence.

    Args:
        pdf_path: Local PDF file path.
        pdf_url: Optional original PDF URL.

    Returns:
        Dictionary containing metadata, field sources, confidence,
        warnings, and suspicious author candidates.
    """

    path = Path(pdf_path)

    result: dict[str, Any] = {
        "file_name": path.name,
        "pdf_url": pdf_url,
        "title": None,
        "doi": None,
        "authors": [],
        "authors_pdf": [],
        "emails": [],
        "orcid_ids": [],
        "publication_year": None,
        "document_type": None,
        "metadata_sources": {},
        "field_confidence": {},
        "field_evidence": {},
        "warnings": [],
        "suspicious_author_candidates": [],
        "extraction_status": "FAILED",
    }

    if not path.exists():
        result["warnings"].append(
            f"PDF file does not exist: {path}"
        )
        return result

    try:
        document = fitz.open(path)

    except Exception as exc:
        result["warnings"].append(
            f"Could not open PDF: {type(exc).__name__}: {exc}"
        )
        return result

    try:
        if document.is_encrypted:
            result["warnings"].append(
                "PDF is encrypted and may require a password."
            )
            return result

        if len(document) == 0:
            result["warnings"].append("PDF contains no pages.")
            return result

        pdf_info = document.metadata or {}
        pages = _extract_page_data(document)

        # OCR only pages whose native text layer is missing or corrupted.
        ocr_result = extract_page_texts(document)
        ocr_by_number = {item["page"]: item for item in ocr_result["page_texts"]}
        for page in pages:
            ocr_page_data = ocr_by_number.get(page["page"], {})
            if ocr_page_data.get("text_source") == "rapidocr":
                ocr_text = ocr_page_data.get("text", "")
                page["text"] = ocr_text
                # Synthetic spans let existing first-page layout heuristics
                # operate on OCR lines without changing their public API.
                page["spans"] = [
                    {"text": line.strip(), "size": 10.0, "font": "OCR",
                     "flags": 0, "bbox": [], "origin": []}
                    for line in ocr_text.splitlines() if line.strip()
                ]

        full_text = "\n".join(page["text"] for page in pages)
        first_page_text = pages[0]["text"] if pages else ""

        # ---------------------------------------------------------
        # Title
        # ---------------------------------------------------------

        title, title_confidence, title_warnings = _extract_title(
            pages,
            pdf_info,
        )

        # OCR does not preserve native font geometry. If the normal title
        # heuristic cannot decide, use a conservative first-page line fallback.
        if not title and pages and ocr_by_number.get(1, {}).get("text_source") == "rapidocr":
            for candidate_line in first_page_text.splitlines()[:14]:
                candidate_line = clean_text(candidate_line)
                if _valid_title_candidate(candidate_line):
                    title = candidate_line
                    title_confidence = 0.62
                    title_warnings.append("Title was recovered from OCR first-page text.")
                    break

        result["title"] = title
        result["warnings"].extend(title_warnings)

        if title:
            result["metadata_sources"]["title"] = "pdf"
            result["field_confidence"]["title"] = title_confidence
            result["field_evidence"]["title"] = title

        # ---------------------------------------------------------
        # DOI
        # ---------------------------------------------------------

        doi = _extract_doi(
            first_page_text[:12000]
        )

        if not doi:
            doi = _extract_doi(
                clean_text(pdf_info.get("subject", ""))
            )

        result["doi"] = doi

        if doi:
            result["metadata_sources"]["doi"] = "pdf"
            result["field_confidence"]["doi"] = 0.96
            result["field_evidence"]["doi"] = doi

        # ---------------------------------------------------------
        # Authors
        # ---------------------------------------------------------

        authors, author_confidence, author_warnings, suspicious = (
            _extract_authors(pages)
        )
        if not authors and pages and ocr_by_number.get(1, {}).get("text_source") == "rapidocr":
            for candidate_line in first_page_text.splitlines()[1:18]:
                candidate_line = clean_text(candidate_line)
                parsed_names = _parse_author_line(candidate_line)
                if parsed_names:
                    authors = unique(parsed_names)
                    author_confidence = 0.58
                    author_warnings.append("Author names were recovered from OCR first-page text; verify manually.")
                    break

        result["authors"] = authors
        result["authors_pdf"] = authors

        result["warnings"].extend(author_warnings)
        result["suspicious_author_candidates"] = suspicious

        if authors:
            result["metadata_sources"]["authors"] = "pdf"
            result["field_confidence"]["authors"] = author_confidence
            result["field_evidence"]["authors"] = authors

        # ---------------------------------------------------------
        # Emails
        # ---------------------------------------------------------

        emails = _extract_emails(
            first_page_text[:15000]
        )

        result["emails"] = emails

        if emails:
            result["metadata_sources"]["emails"] = "pdf"
            result["field_confidence"]["emails"] = 0.90
            result["field_evidence"]["emails"] = emails

        # ---------------------------------------------------------
        # ORCID
        # ---------------------------------------------------------

        orcids = _extract_orcids(
            first_page_text[:20000]
        )

        result["orcid_ids"] = orcids

        if orcids:
            result["metadata_sources"]["orcid_ids"] = "pdf"
            result["field_confidence"]["orcid_ids"] = 0.98
            result["field_evidence"]["orcid_ids"] = orcids

        # ---------------------------------------------------------
        # Publication year
        # ---------------------------------------------------------

        year = _extract_year(
            first_page_text[:12000]
        )

        result["publication_year"] = year

        if year:
            result["metadata_sources"]["publication_year"] = "pdf"
            result["field_confidence"]["publication_year"] = 0.70
            result["field_evidence"]["publication_year"] = year

        # ---------------------------------------------------------
        # Document type
        # ---------------------------------------------------------

        document_type = _extract_document_type(
            first_page_text
        )

        result["document_type"] = document_type

        if document_type:
            result["metadata_sources"]["document_type"] = "pdf"
            result["field_confidence"]["document_type"] = 0.65
            result["field_evidence"]["document_type"] = document_type

        # ---------------------------------------------------------
        # General PDF metadata
        # ---------------------------------------------------------

        result["pdf_metadata"] = {
            "author": clean_text(pdf_info.get("author")),
            "subject": clean_text(pdf_info.get("subject")),
            "creator": clean_text(pdf_info.get("creator")),
            "producer": clean_text(pdf_info.get("producer")),
            "creation_date": clean_text(pdf_info.get("creationDate")),
            "modification_date": clean_text(pdf_info.get("modDate")),
        }

        # Do not use PDF document metadata author as article authors.
        if result["pdf_metadata"]["author"]:
            result["warnings"].append(
                "PDF document-author metadata was retained separately "
                "and was not treated as the article author list."
            )

        result["page_count"] = len(document)
        result["text_length"] = len(full_text)
        result["page_texts"] = [
            {"page": page["page"], "text": page["text"],
             "text_source": ocr_by_number.get(page["page"], {}).get("text_source", "pymupdf")}
            for page in pages
        ]
        result["ocr_pages"] = list(ocr_result.get("ocr_pages", []))
        result["ocr_attempted"] = bool(ocr_result.get("ocr_attempted"))
        result["ocr_available"] = ocr_result.get("ocr_available")
        result["warnings"].extend(ocr_result.get("ocr_warnings", []))
        result["extraction_status"] = "COMPLETED"

        if not title:
            result["warnings"].append(
                "Article title was not confidently extracted from the PDF."
            )

        if not authors:
            result["warnings"].append(
                "No reliable PDF author list was extracted. "
                "HTML or verified external metadata may supplement it."
            )

        return result

    finally:
        document.close()


# ---------------------------------------------------------------------
# Backward-compatible alias
# ---------------------------------------------------------------------

def extract_metadata_from_pdf(
    pdf_path: str | Path,
    pdf_url: str | None = None,
) -> dict[str, Any]:
    """
    Alias for callers using the alternative function name.
    """
    return extract_pdf_metadata(pdf_path, pdf_url)
