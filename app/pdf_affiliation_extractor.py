"""Evidence-based PDF affiliation extraction (additive, read-only on PyMuPDF).

Does NOT modify ``app.metadata_extractor`` (shared by OJS and publisher engines).
Returns both article-level unique affiliations and evidence-based author-to-affiliation
mappings (superscript markers or unambiguous single-affiliation header).
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import fitz

# Explicit institution keywords (deliberately excludes bare city/country names like
# "peru", "london", "united kingdom", or topical terms like "salud mental").
INSTITUTION_RE = re.compile(
    r"(?i)\b("
    r"department|dept\.?|faculty|school\s+of|university|college|institute|"
    r"centre|center|laboratory|laboratories|lab\b|hospital|clinic|medical\s+cent(?:re|er)|"
    r"research\s+cent(?:re|er)|academy|division\s+of|unit\s+of|polytechnic|"
    r"universidad|universidade|università|universität|universitas|universitet|"
    r"sveučilište|sveučilišta|fakultet|odsjek|odjel|katedra|instytut|"
    r"departamento|dipartimento|département|departemen|instituto|istituto|"
    r"facultad|facoltà|faculdade|escuela|scuola|escola|clínica|clinica|"
    r"co\.,?\s*ltd\.?|nutrition\s+co|foundation|association\s+for"
    r")\b"
)

_STOP_RE = re.compile(
    r"(?i)^\s*(?:"
    r"abstract\b|resumen\b|resumo\b|sažetak\b|riassunto\b|zusammenfassung\b|résumé\b|"
    r"keywords?\b|palabras\s+clave|palavras-chave|introduction\b|uvod\b|"
    r"1\.\s+introduction\b|article\s+history\b|received\b|recibido\b|accepted\b|"
    r"copyright\b|©|how\s+to\s+cite\b|cite\s+this\s+article\b"
    r")"
)

_SKIP_LINE_RE = re.compile(
    r"(?i)(?:corresponding\s+author|correspondence(?:\s+to)?\s*[:\-]|correspondencia\s*[:\-]|"
    r"orcid\.org|https?://|doi\s*:|@|e-?mail\s*:|issn\b|vol\.?\s*\d+|pp\.?\s*\d+[-–]\d+|"
    r"received\s*:|accepted\s*:|published\s*:|^\s*[*†‡]?\s*correspondence\b|"
    r"^\s*annals\s+of\s+the\b|^\s*journal\s+of\b|^\s*revista\s+(?:de|española)\b|"
    r"psychology-pedagogy\s+series)"
)

_PROSE_VERB_RE = re.compile(
    r"(?i)\b(?:have\s+been|has\s+been|was\s+established|were\s+established|"
    r"with\s+(?:support|funding)\s+from|in\s+contrast|started\s+in|should\s+\w+|"
    r"is\s+an\s+important|based\s+on|this\s+(?:study|paper|article)|aimed\s+to|"
    r"we\s+(?:investigated|examined|analyzed|found|propose)|can\s+be|may\s+be|"
    r"inaugurated\s+the|sources\s+of)\b"
)

_LABELED_NUM_RE = re.compile(r"^\s*(?:\(\s*(\d{1,2})\s*\)|(\d{1,2})\s*[.)]?)\s*(?=[A-ZÀ-ÖØ-Þ])(.+)$")
_LABELED_ALPHA_RE = re.compile(r"^\s*(?:\(\s*([a-h])\s*\)|([a-h])\s*[.)]?)\s*(?=[A-ZÀ-ÖØ-Þ])(.+)$")
_BAD_ALPHA_PREFIX_RE = re.compile(r"^\s*a\s+[A-Z][a-z]+(?:\s+[a-z]+){2,}")


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\u00a0", " ").replace("\u200b", "")).strip()


def _fold(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).casefold().strip()


def _clean_aff_text(text: str) -> str:
    txt = _norm_ws(text).strip(" ;,.*†‡")
    txt = re.split(r"(?i)\s*(?:e-?mail|correspond(?:ing|ence)|orcid)\s*[:\-]", txt, maxsplit=1)[0].strip(" ;,.*†‡")
    return txt


def _overlaps_title(text: str, title: str | None) -> bool:
    if not title or len(title) < 12:
        return False
    tf = _fold(title)
    lf = _fold(text)
    if not lf:
        return False
    if lf in tf and len(lf) >= 12:
        return True
    if tf in lf and len(tf) >= 12:
        return True
    return SequenceMatcher(None, lf, tf).ratio() >= 0.78


def _looks_like_affiliation(text: str, title: str | None = None) -> bool:
    txt = _norm_ws(text)
    if not txt or len(txt) < 10 or len(txt) > 260:
        return False
    if _SKIP_LINE_RE.search(txt):
        return False
    if _PROSE_VERB_RE.search(txt):
        return False
    if _overlaps_title(txt, title):
        return False
    # Reject lines that look like full prose sentences (lowercase start + long).
    if txt[0].islower() and len(txt.split()) >= 6:
        return False
    if len(txt.split()) > 26 and txt.endswith("."):
        return False
    return bool(INSTITUTION_RE.search(txt))


def _extract_page1_lines_with_spans(page: fitz.Page) -> list[dict[str, Any]]:
    lines_out: list[dict[str, Any]] = []
    data = page.get_text("dict")
    for blk in data.get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            spans = []
            parts = []
            sizes = []
            for sp in ln.get("spans", []):
                t = sp.get("text", "")
                if not t:
                    continue
                sz = float(sp.get("size", 0) or 0)
                fl = int(sp.get("flags", 0) or 0)
                parts.append(t)
                if t.strip():
                    spans.append({"text": t, "size": sz, "flags": fl, "is_sup": bool(fl & 1)})
                    sizes.append(sz)
            full = _norm_ws("".join(parts))
            if not full:
                continue
            med_size = sorted(sizes)[len(sizes) // 2] if sizes else 0.0
            lines_out.append({"text": full, "spans": spans, "median_size": med_size})
    return lines_out


def _parse_labeled_affiliation(line: str, title: str | None = None) -> tuple[str | None, str, str | None]:
    m_num = _LABELED_NUM_RE.match(line)
    if m_num:
        marker = m_num.group(1) or m_num.group(2)
        body = _clean_aff_text(m_num.group(3))
        if _looks_like_affiliation(body, title):
            return marker, body, "numeric"

    # Glued lowercase letter marker (e.g. "aDepartment of Psychology...", "bWork and Organizational...")
    m_glued = re.match(r"^\s*([a-h])([A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ].+)$", line)
    if m_glued:
        marker = m_glued.group(1)
        body = _clean_aff_text(m_glued.group(2))
        if _looks_like_affiliation(body, title):
            return marker, body, "alpha"

    m_alpha = _LABELED_ALPHA_RE.match(line)
    if m_alpha and not _BAD_ALPHA_PREFIX_RE.match(line):
        marker = m_alpha.group(1) or m_alpha.group(2)
        body = _clean_aff_text(m_alpha.group(3))
        if _looks_like_affiliation(body, title) and (
            marker != "a"
            or re.match(r"^\s*(?:\(\s*a\s*\)|a[.)])", line)
            or re.match(
                r"^(?:Department|Faculty|School|Center|Centre|Institute|University|College|Hospital|Laboratory|Work\s+and)\b",
                body,
                re.I,
            )
        ):
            return marker, body, "alpha"

    return None, "", None


def _extract_markers_for_author(author_name: str, header_text: str) -> list[str]:
    """Extract affiliation marker tokens immediately following an author name."""
    name_norm = _norm_ws(author_name)
    if not name_norm:
        return []
    tokens_esc = [re.escape(tok) for tok in name_norm.split()]
    escaped = r"\s+".join(tokens_esc)

    # 1. Numeric marker glued directly ("Mosanya1") or spaced ("Mosanya 1, 2").
    m = re.search(rf"(?i)(?<![A-Za-zÀ-ÖØ-öø-ÿ]){escaped}\s*([0-9](?:\s*,\s*[0-9])*)(?![0-9A-Za-z])", header_text)
    if not m:
        # 2. Spaced lowercase letter marker ("Arlinghaus a", "Elmawazini a, b").
        m = re.search(rf"(?<![A-Za-zÀ-ÖØ-öø-ÿ]){escaped}\s+([a-h](?:\s*,\s*[a-h])*)(?![A-Za-z0-9])", header_text)
    if not m:
        return []
    return [t.strip() for t in re.split(r"[,;\s]+", m.group(1)) if t.strip()]


def extract_pdf_affiliations(
    pdf_path: str | Path,
    authors: list[str] | None = None,
    page_texts: list[Any] | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Extract article-level affiliations and evidence-based author-affiliation mappings.

    Never raises on malformed PDFs; returns empty structures when no reliable
    institutional affiliation evidence exists on page 1.
    """
    empty: dict[str, Any] = {
        "affiliations": [],
        "affiliation_map": {},
        "author_affiliations": {},
        "affiliation_source": None,
    }
    path = Path(pdf_path)
    if not path.is_file():
        return empty

    try:
        doc = fitz.open(path)
        try:
            if len(doc) == 0:
                return empty
            lines_info = _extract_page1_lines_with_spans(doc[0])
        finally:
            doc.close()
    except Exception:
        lines_info = []
        if page_texts:
            first = page_texts[0]
            txt = first.get("text", "") if isinstance(first, dict) else str(first or "")
            lines_info = [{"text": _norm_ws(ln), "spans": [], "median_size": 0.0} for ln in txt.splitlines() if _norm_ws(ln)]
        if not lines_info:
            return empty

    # Limit scan to page 1 frontmatter before Abstract/Keywords/Introduction.
    front_lines: list[str] = []
    for item in lines_info[:45]:
        txt = item["text"]
        if _STOP_RE.match(txt) and len(front_lines) >= 2:
            break
        front_lines.append(txt)

    affiliation_map: dict[str, str] = {}
    unlabeled_affs: list[str] = []
    header_author_lines: list[str] = []

    for ln in front_lines:
        marker, body, _kind = _parse_labeled_affiliation(ln, title=title)
        if marker and body:
            if marker not in affiliation_map:
                affiliation_map[marker] = body
            continue
        if _looks_like_affiliation(ln, title=title):
            cleaned = _clean_aff_text(ln)
            if cleaned and cleaned not in unlabeled_affs and cleaned not in affiliation_map.values():
                unlabeled_affs.append(cleaned)
        else:
            header_author_lines.append(ln)

    ordered_affs: list[str] = []
    for mk in affiliation_map:
        val = affiliation_map[mk]
        if val not in ordered_affs:
            ordered_affs.append(val)

    if not ordered_affs:
        # Collapse subset lines (e.g., individual wrapped fragments already inside a fuller line).
        for ua in sorted(unlabeled_affs, key=len, reverse=True):
            if not any(_fold(ua) in _fold(existing) for existing in ordered_affs):
                ordered_affs.append(ua)
    else:
        for ua in unlabeled_affs:
            if not any(_fold(ua) in _fold(existing) or _fold(existing) in _fold(ua) for existing in ordered_affs):
                ordered_affs.append(ua)

    if not ordered_affs:
        return empty

    header_text = "\n".join(header_author_lines)
    author_affs: dict[str, dict[str, Any]] = {}
    author_list = [_norm_ws(a) for a in (authors or []) if _norm_ws(a)]

    for author_name in author_list:
        if affiliation_map:
            markers = _extract_markers_for_author(author_name, header_text)
            valid_markers = [mk for mk in markers if mk in affiliation_map]
            if valid_markers:
                matched = list(dict.fromkeys(affiliation_map[mk] for mk in valid_markers))
                author_affs[author_name] = {
                    "affiliations": matched,
                    "markers": valid_markers,
                    "confidence": 0.96,
                    "source": "PDF_SUPERSCRIPT_MARKER",
                }
                continue
        if len(ordered_affs) == 1:
            author_affs[author_name] = {
                "affiliations": [ordered_affs[0]],
                "markers": list(affiliation_map.keys())[:1],
                "confidence": 0.85,
                "source": "PDF_SINGLE_AFFILIATION_HEADER",
            }

    return {
        "affiliations": ordered_affs,
        "affiliation_map": affiliation_map,
        "author_affiliations": author_affs,
        "affiliation_source": "PDF_LAYOUT",
    }
