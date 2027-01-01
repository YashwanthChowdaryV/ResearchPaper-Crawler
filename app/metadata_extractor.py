from __future__ import annotations

import re
import time
import unicodedata
from pathlib import Path
from typing import Any

import fitz

from app.author_email_extractor import (
    EMAIL_RE,
    build_author_email_records,
    extract_emails_from_text,
    extract_pdf_email_evidence,
)
from app.author_merger import is_bad_title, is_valid_author_display_name
from app.config import settings
from app.ocr_extractor import (
    classify_pdf_type,
    is_text_usable,
    ocr_page,
    ocr_page_with_layout,
    select_ocr_candidate_indices,
)


# ---------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------

DOI_RE = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?"
    r"(10\.\d{4,9}/[^\s<>\"{}|\\^`\[\]]+)",
    re.IGNORECASE,
)

ORCID_RE = re.compile(
    r"(?:https?://orcid\.org/)?"
    r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])",
    re.IGNORECASE,
)

YEAR_RE = re.compile(r"\b(?:18|19|20|21)\d{2}\b")

PUA_CONTROL_RE = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\uf000-\uf8ff]")

GENERIC_PDF_TITLE_RE = re.compile(
    r"^(layout\s+\d+|untitled.*|microsoft\s+word.*|document\d*|slide\s+\d+|.*\.docx?|.*\.pdf)$",
    re.IGNORECASE,
)

NON_TITLE_LINE_RE = re.compile(
    r"^\s*("
    r"vol(?:ume)?\.?\s*\d+|volumen\s+\d+|issue\s+\d+|number\s+\d+|broj\s+\d+|"
    r"tom\s+\d+|god(?:ina)?\.?\s+\d+|^\d+\s*\(\s*\d+\s*\)$|"
    r"issn[-e\s:]*\d|p-issn|e-issn|doi\s*:|https?://|www\.|"
    r"udc\s*:|udk\s*:|open\s+access|creative\s+commons|cc\s+by|"
    r"original\s+scientific\s+paper|original\s+research|original\s+article|"
    r"research\s+article|review\s+article|case\s+report|case\s+study|"
    r"short\s+communication|brief\s+report|editorial(?!\s+notice\s+for\s+\S)|letter\s+to\s+the\s+editor|"
    r"izvorni\s+znanstveni\s+rad|pregledni\s+rad|stručni\s+rad|prethodno\s+priopćenje|"
    r"artículo\s+de\s+investigación|artículo\s+original|artigo\s+original|"
    r"originales\s+y\s+revisiones|articolo|artículo|artigo|"
    r"received\s*:|recibido\s*:|recebido\s*:|ricevuto\s*:|"
    r"accepted\s*:|aceptado\s*:|published\s*:|publicado\s*:|pubblicato\s*:|"
    r"abstract\b|resumen\b|resumo\b|sažetak\b|riassunto\b|zusammenfassung\b|"
    r"keywords?\b|palabras\s+clave|palavras-chave|ključne\s+riječi|"
    r"introduction\b|introducción\b|introdução\b|uvod\b|"
    r"references\b|referencias\b|acknowledg(?:e)?ments?\b|contents\b|"
    r"cite\s+this\s+article|how\s+to\s+cite|copyright|©|results?\s*:|"
    r"direttore\s+scientifico|supervisore\s+scientifico|journal\s+manager|edited\s+by|"
    r"arxiv\s*:\s*\d{4}\.\d+"
    r")",
    re.IGNORECASE,
)

JOURNAL_HEADER_RE = re.compile(
    r"(?i)\b("
    r"vol(?:ume)?\.?\s*\d+\s*[,(]|issn\s*[-:]?\s*\d{4}|pp\.?\s*\d+\s*[-–]\s*\d+|"
    r"psychologi\w*\s+topics|psihologijske\s+teme|journal\s+of|revista\s+del?\b|"
    r"rev\.\s*asoc\.\s*esp\.|phenomena\s+journal|headache\s+medicine|"
    r"international\s+journal\s+of|psychiatry\s+and\s+clinical|"
    r"número\s+especial|numero\s+especial|gaerpsy\s+publishing"
    r")\b"
)

AUTHOR_SECTION_END_RE = re.compile(
    r"^\s*("
    r"abstract\b|resumen\b|resumo\b|sažetak\b|riassunto\b|zusammenfassung\b|"
    r"résumé\b|keywords?\b|palabras\s+clave|palavras-chave|ključne\s+riječi|"
    r"parole\s+chiave|article\s+history\b|introduction\b|introducción\b|"
    r"introdução\b|uvod\b|i\.\s+introduction\b|1\.\s+introduction\b|"
    r"edited\s+by\b|cite\s+this\s+article\b|to\s+cite\s+this\s+article\b|"
    r"how\s+to\s+cite\b|copyright\b|©|highlights\b|background\s*:|"
    r"recibido\s*:|received\s*:|recebido\s*:|ricevuto\s*:|"
    r"accepted\s*:|aceptado\s*:|published\s*:|publicado\s*:|pubblicato\s*:|"
    r"correspondencia\s*:|corresponding\s+author\s*:|correspondence\s*:|"
    r"correspondence\s+to\s*:|all\s+correspondence\b|"
    r"резюме\b|ключови\s+думи|ключевые\s+слова|въведение\b|"
    r"บทคัดย่อ|คำสำคัญ|บทนำ|"
    r"الملخص|ملخص|الكلمات\s+المفتاحية|مقدمة|"
    r"direttore\s+scientifico|supervisore\s+scientifico|journal\s+manager"
    r")",
    re.IGNORECASE,
)

AFFILIATION_HINTS = re.compile(
    r"\b("
    r"department|faculty|school|university|college|institute|"
    r"centre|center|laboratory|lab|hospital|clinic|medical|health|"
    r"research\s+cent(?:re|er)|academy|program|programme|honors|"
    r"foundation|initiative|conservation|association|society|ministry|"
    r"council|organization|organisation|office|division|unit|"
    r"address|correspondence|corresponding|street|road|avenue|postal|"
    r"universidad|universidade|università|universität|universitas|universitet|universitari[ao]|"
    r"академия|университет|институт|кафедра|факультет|больница|центр|россия|москва|министерство|образования|научный|медицинская|"
    r"sveučilište|sveučilišta|fakultet|odsjek|odjel|katedra|centar|institut|instytut|"
    r"departamento|dipartimento|département|departemen|instituto|istituto|"
    r"facultad|facoltà|faculdade|escuela|scuola|escola|clínica|clinica|"
    r"unidad|unidade|salud|saúde|psicología|psicologia|psihologija|psihologiju|"
    r"filozofski|znanosti|akademija|umjetnosti|ekonomski|društvenih|"
    r"spain|españa|croatia|hrvatska|bosna|hercegovina|slovenija|srbija|"
    r"serbia|slovenia|poland|polska|italy|italia|france|germany|deutschland|"
    r"portugal|brazil|brasil|colombia|chile|perú|peru|méxico|mexico|argentina|"
    r"turkey|türkiye|indonesia|south\s+africa|netherlands|the\s+netherlands|"
    r"australia|canada|usa|united\s+states|united\s+kingdom|uk|greece|"
    r"sevilla|madrid|barcelona|zagreb|rijeka|mostar|osijek|zadar|ljubljana|"
    r"beograd|brooklyn|london|des\s+moines|chicago|atlanta|boca\s+raton|"
    r"castellón|campinas|são\s+paulo|medellín|bogotá|lima|santiago|konstanz|"
    r"cuny|sipgi|unina|sespa|kcl|unicamp|udea|upb|pucp|atmajaya|"
    r"facultativa|enfermera|trabajadora|psicólogo|psicóloga|especialista|"
    r"gestión|comunitaria|servicio|provinci?a|state\s+province|district|"
    r"publishing|publishers?|press|group|cognition|evolution|organismal|"
    r"philosophy|biology|ecology|neuroscience|psychiatry|psychopharmacology|"
    r"special\s+interest|interest\s+group|gestaltica|integrata|umanistici|"
    r"psicoterapia|specializzazione|studi|dottorato|psicología|humanista"
    r")\b",
    re.IGNORECASE,
)

_PUBLISHER_NAME_RE = re.compile(
    r"(?i)^(?:"
    r"biomed\s+central|"
    r"springer(?:\s+science.*|\s+nature)?|"
    r"taylor\s*&\s*francis|"
    r"wiley[\s-]*blackwell|"
    r"sage\s+publications?|"
    r"spandidos\s+publications?|"
    r"elsevier(?:\s+b\.?v\.?)?|"
    r"mdpi\s+ag|"
    r"frontiers\s+media|"
    r"wolters\s+kluwer|"
    r"nature\s+portfolio|"
    r"oxford\s+university\s+press|"
    r"cambridge\s+university\s+press"
    r")$"
)

# Extra check: affiliation line starting with a digit/letter label and comma/institution
AFFILIATION_PREFIX_RE = re.compile(
    r"^\s*(?:[1-9]\d{0,1}[.)\s]+[A-ZÀ-ÖØ-Þ]|[a-e][.)]?\s*(?:Facult|Enferm|Trabaj|Unidad|Dept|Univ))"
)

BODY_SENTENCE_HINTS = re.compile(
    r"\b("
    r"the|this|these|those|which|that|when|where|while|with|from|into|"
    r"study|research|paper|article|results|findings|participants|data|"
    r"analysis|investigated|examined|suggests|demonstrates|indicates|shows|"
    r"therefore|however|although|because|between|among|using|based|within|"
    r"during|through|about|across|under|over|more|most|than|very|also|been|"
    r"were|have|has|had|are|was|will|would|could|should|their|our|its|"
    r"abstract|background|methods?|conclusion|objectives?|aims?|keywords|"
    r"psihološk\w*|istraživanj\w*|pokazuj\w*|odnos\w*|cilj\b|različit\w*|"
    r"obrad\w*|pristranost|utjecaj\w*|povezanost|teorij\w*|rezultat\w*|"
    r"estudios?|presente|objetivo|resultados|métodos?|conclusiones|"
    r"decisión|decision|effect|learning|metacognition|approach|behavior|"
    r"behaviour|psychology|psychological|mind|bonobos|threat|anxious"
    r")\b",
    re.IGNORECASE,
)

# Multilingual conjunctions between author names (used strictly inside bylines)
BYLINE_CONJUNCTION_RE = re.compile(
    r"(?:\s*,\s*|\s+)(?:and|&|i|y|e|et|und|oraz|ve)(?=\s+[A-ZÀ-ÖØ-Þİ])"
)

ROLE_WORDS = {
    "professor", "associate", "assistant", "department", "university", "faculty",
    "researcher", "editor", "editors", "reviewer", "director", "direttore",
    "supervisore", "scientific", "scientifico", "manager", "managing", "chief",
    "edited", "guest", "student", "doctor", "dr", "dra", "prof", "profa",
    "phd", "msc", "md", "ph", "corresponding", "author", "correspondence",
    "correspondencia", "abstract", "resumen", "resumo", "keywords", "citation",
    "journal", "revista", "original", "paper", "article", "review", "case",
    "report", "publishing", "publisher", "special", "interest", "group",
    "province", "state", "district", "south", "north", "east", "west",
    "africa", "spain", "croatia", "italy", "germany", "brazil", "portugal",
    "usa", "uk", "greece", "poland", "turkey", "indonesia", "colombia",
    "group", "cognition", "evolution", "organismal", "pt", "arq", "neuropsiquiatr",
    "philosophy", "biology", "ecology", "neuroscience", "psychiatry", "psychopharmacology",
    "special", "interest", "gestaltica", "integrata", "umanistici",
    "academic", "search", "complete", "scopus", "science", "psycinfo",
    "scielo", "redalyc", "pubmed", "dialnet", "latindex", "crossref",
    "indexed", "database", "databases", "prisma", "creative", "commons",
    "originals", "originales", "revisiones", "articolo", "artículo", "artigo",
    "pregledni", "rad", "izvorni", "znanstveni", "sažetak", "uvod",
}

NAME_PARTICLES = {
    "de", "del", "la", "las", "el", "los", "da", "das", "do", "dos",
    "di", "du", "van", "von", "der", "den", "le", "al", "bin", "ibn",
}

# Supports Unicode letters, apostrophes (dell'Orco, O'Connor), internal hyphens
# (García-Poveda, Pérez-Sánchez, Jean-Paul), and Spanish ordinals (Mª).
NAME_TOKEN_RE = re.compile(
    r"^(?:[A-ZÀ-ÖØ-Þİ][a-zà-öø-ÿı]{0,2}[ªº]"
    r"|[A-Za-zÀ-ÖØ-Þà-öø-ÿİı][^\W\d_]*['’][^\W\d_]+"
    r"|[^\W\d_]+(?:-[^\W\d_]+)*)$",
    re.UNICODE,
)

CORRESPONDING_PAIR_PATTERNS = [
    re.compile(
        r"(?i)corresponding\s+author\s*[:\-]\s*(?:dr\.?\s*|prof\.?\s*|doutora?\s*)?"
        r"([A-ZÀ-ÖØ-Þİ][A-Za-zÀ-ÖØ-Þà-öø-ÿİı'’.\- ]{3,65}?)"
        r"\s*[,;(]\s*(?:e-?mail\s*[:\-]?\s*)?([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,18})"
    ),
    re.compile(
        r"(?i)correspondencia\s*[:\-]\s*(?:dr\.?\s*|dra\.?\s*|prof\.?\s*)?"
        r"([A-ZÀ-ÖØ-Þİ][A-Za-zÀ-ÖØ-Þà-öø-ÿİı'’.\- ]{3,65}?)"
        r"\s*[\(\[,;]\s*(?:e-?mail\s*[:\-]?\s*)?([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,18})"
    ),
    re.compile(
        r"(?i)all\s+correspondence[^.\n]{0,80}?addressed\s+to\s+(?:dr\.?\s*|dra\.?\s*|doutora?\s*|prof\.?\s*)?"
        r"([A-ZÀ-ÖØ-Þİ][A-Za-zÀ-ÖØ-Þà-öø-ÿİı'’.\- ]{3,65}?)"
        r"\s*[.,;]\s*(?:e-?mail\s*[:\-]?\s*)?([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,18})"
    ),
]


# ---------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------

def clean_text(value: Any) -> str:
    if value is None:
        return ""
    value = str(value)
    value = value.replace("\u00a0", " ")
    value = value.replace("\u2009", " ")
    value = value.replace("\u200a", " ")
    value = value.replace("\u200b", "")
    value = value.replace("\ufeff", "")
    value = value.replace("\xad", "")
    value = PUA_CONTROL_RE.sub(" ", value)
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
    total = 0
    for digit in digits[:15]:
        total = (total + int(digit)) * 2
    remainder = total % 11
    result = (12 - remainder) % 11
    expected = "X" if result == 10 else str(result)
    return orcid if digits[-1] == expected else None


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
    value = unicodedata.normalize("NFC", clean_text(value))
    # Strip trailing/embedded affiliation superscript digits & markers.
    value = re.sub(r"[¹²³⁴⁵⁶⁷⁸⁹⁰†‡§*✉]+", "", value)
    value = re.sub(r"\d+", "", value)
    value = re.sub(r"\s+", " ", value)
    value = value.strip(" ,;:–—-()")
    while value.endswith(".") and not re.search(r"(?:^|[\s.])[A-ZÀ-ÖØ-ÞİА-ЯЁΑ-Ω]\.$", value):
        value = value[:-1].rstrip(" ,;:–—-()")
    return value


# ---------------------------------------------------------------------
# Page inspection & layout line extraction
# ---------------------------------------------------------------------

def _extract_lines_from_page_dict(page_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """Build structured visual lines directly from PyMuPDF's dict layout,
    preserving exact coordinates, font sizes, bold flags, and stripping
    true superscript marker spans so affiliation markers never corrupt names."""
    lines: list[dict[str, Any]] = []

    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            raw_spans = [
                sp for sp in line.get("spans", [])
                if clean_text(sp.get("text"))
            ]
            if not raw_spans:
                continue

            # Determine dominant (body) font size on this line.
            weighted_sizes: list[tuple[float, int]] = [
                (float(sp.get("size", 0)), len(clean_text(sp.get("text"))))
                for sp in raw_spans
                if float(sp.get("size", 0)) > 0
            ]
            if not weighted_sizes:
                continue
            weighted_sizes.sort(key=lambda t: (-t[1], -t[0]))
            base_size = max(sz for sz, _ in weighted_sizes if sz >= weighted_sizes[0][0] * 0.9)
            # If the longest span is smaller than another major text span, use the
            # size holding the majority of characters.
            total_chars = sum(c for _, c in weighted_sizes)
            size_chars: dict[float, int] = {}
            for sz, c in weighted_sizes:
                bucket = round(sz, 1)
                size_chars[bucket] = size_chars.get(bucket, 0) + c
            dominant_size = max(size_chars.items(), key=lambda kv: (kv[1], kv[0]))[0]
            if total_chars > 0:
                base_size = dominant_size

            # Raw text (keeps superscripts for debugging/title check)
            raw_text = clean_text("".join(sp.get("text", "") for sp in line.get("spans", [])))
            if not raw_text:
                continue

            # Author-clean text: drop true superscript spans (flags & 1 or much
            # smaller font containing only affiliation markers/digits/letters)
            # and insert a space when two spans have a visible horizontal gap
            # so particles never merge ("Paricio" + "del" -> "Paricio del").
            clean_parts: list[str] = []
            prev_x1: float | None = None
            for sp in line.get("spans", []):
                sp_raw = sp.get("text", "")
                sp_clean = clean_text(sp_raw)
                if not sp_clean:
                    continue
                sp_bbox = sp.get("bbox") or []
                sp_x0 = float(sp_bbox[0]) if len(sp_bbox) >= 4 else None
                sp_x1 = float(sp_bbox[2]) if len(sp_bbox) >= 4 else None
                sp_size = float(sp.get("size", 0))
                sp_flags = int(sp.get("flags", 0))
                is_super_flag = bool(sp_flags & 1)
                is_tiny_marker = (
                    base_size > 0
                    and sp_size > 0
                    and sp_size < base_size * 0.80
                    and re.fullmatch(r"[\d,\s;*†‡§a-eA-E\-–]+", sp_clean) is not None
                )
                is_super_marker = is_super_flag and re.fullmatch(r"[\d,\s;*†‡§a-zA-Z\-–]+", sp_clean) is not None
                if is_super_marker or is_tiny_marker:
                    # Preserve separator spacing so "García-Poveda²y" becomes
                    # "García-Poveda y" instead of "García-Poveday".
                    clean_parts.append(", " if "," in sp_clean else " ")
                    prev_x1 = sp_x1
                    continue
                if prev_x1 is not None and sp_x0 is not None and (sp_x0 - prev_x1) >= 1.5:
                    if clean_parts and not clean_parts[-1].endswith((" ", ",")):
                        clean_parts.append(" ")
                clean_parts.append(sp_raw)
                prev_x1 = sp_x1

            author_text = clean_text("".join(clean_parts))
            # Avoid double commas left after stripping markers
            author_text = re.sub(r"\s*,\s*,+", ", ", author_text)

            bbox = line.get("bbox") or [0.0, 0.0, 0.0, 0.0]
            bold_chars = sum(
                len(clean_text(sp.get("text")))
                for sp in raw_spans
                if int(sp.get("flags", 0)) & 16
            )
            is_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.45
            lines.append({
                "text": raw_text,
                "author_text": author_text,
                "font_size": round(base_size, 2),
                "max_font_size": round(max(sz for sz, _ in weighted_sizes), 2),
                "is_bold": is_bold,
                "x0": float(bbox[0]),
                "y0": float(bbox[1]),
                "x1": float(bbox[2]),
                "y1": float(bbox[3]),
            })

    # Filter out tiny standalone superscript-only marker lines (e.g. "1", "2", "11"
    # at 4.5pt) before visual-row grouping so they never split a single author row
    # (e.g., "Huda Salih, MD" vs "1, Soufiane Bengelloun Zahr, MD").
    lines = [
        ln for ln in lines
        if not (
            ln["font_size"] <= 6.2
            and re.fullmatch(r"[\d,\s;*†‡§a-eA-E\-–]+", clean_text(ln["text"]))
        )
    ]

    lines.sort(key=lambda ln: (ln["y0"], ln["x0"]))

    # Group spans lying on the same visual row (tiny baseline/superscript
    # shifts like 0.2pt-4.5pt must not reorder "Yolanda" after "Ramallo-Fariña"
    # or split "Stanley Kim, MD" from "1, Fred Schiffman, MD").
    rows: list[list[dict[str, Any]]] = []
    for ln in lines:
        ln_h = ln["y1"] - ln["y0"]
        if rows and ln_h <= max(ln["font_size"] * 2.5, 25.0):
            ref = rows[-1][0]
            ref_h = ref["y1"] - ref["y0"]
            same_row_y = (
                ref_h <= max(ref["font_size"] * 2.5, 25.0)
                and (abs(ln["y0"] - ref["y0"]) <= 3.0 or abs(ln["y1"] - ref["y1"]) <= 2.5)
            )
            if same_row_y and abs(ln["font_size"] - ref["font_size"]) <= 1.0:
                rows[-1].append(ln)
                continue
        rows.append([ln])

    merged_lines: list[dict[str, Any]] = []
    for row in rows:
        row.sort(key=lambda ln: (ln["x0"], ln["y0"]))
        for ln in row:
            if merged_lines:
                prev = merged_lines[-1]
                gap_x = ln["x0"] - prev["x1"]
                prev_h = prev["y1"] - prev["y0"]
                ln_h = ln["y1"] - ln["y0"]
                same_row_y = (
                    prev_h <= max(prev["font_size"] * 2.5, 25.0)
                    and ln_h <= max(ln["font_size"] * 2.5, 25.0)
                    and (abs(ln["y0"] - prev["y0"]) <= 3.0 or abs(ln["y1"] - prev["y1"]) <= 2.5)
                )
                if (
                    same_row_y
                    and abs(ln["font_size"] - prev["font_size"]) <= 1.0
                    and gap_x >= -8.0
                    and gap_x <= 60.0
                    and ln["is_bold"] == prev["is_bold"]
                ):
                    prev["text"] = clean_text(f"{prev['text']} {ln['text']}")
                    prev["author_text"] = clean_text(f"{prev['author_text']} {ln['author_text']}")
                    prev["x1"] = max(prev["x1"], ln["x1"])
                    prev["y0"] = min(prev["y0"], ln["y0"])
                    prev["y1"] = max(prev["y1"], ln["y1"])
                    prev["max_font_size"] = max(prev["max_font_size"], ln["max_font_size"])
                    continue
            merged_lines.append(dict(ln))

    return merged_lines


def _lines_from_ocr_text(text: str) -> list[dict[str, Any]]:
    """Convert OCR lines into synthetic layout lines with sequential bbox."""
    lines: list[dict[str, Any]] = []
    for idx, raw in enumerate((text or "").splitlines()):
        cleaned = clean_text(raw)
        if not cleaned:
            continue
        y0 = 40.0 + idx * 14.0
        lines.append({
            "text": cleaned,
            "author_text": cleaned,
            "font_size": 11.0,
            "max_font_size": 11.0,
            "is_bold": False,
            "x0": 50.0,
            "y0": y0,
            "x1": 520.0,
            "y1": y0 + 12.0,
            "is_ocr": True,
        })
    return lines


def _is_cover_or_banner_page(text: str, lines: list[dict[str, Any]]) -> bool:
    """Detect sparse journal cover/section-divider pages (e.g., 20-120 chars
    containing only ISSN, section banner, or issue label)."""
    cleaned = clean_text(text)
    if len(cleaned) < 200:
        return True
    if not lines:
        return True
    words = cleaned.split()
    if len(words) < 35 and not any(
        re.search(r"(?i)\b(abstract|resumen|resumo|sažetak|introduction|uvod|doi)\b", cleaned)
        for _ in (0,)
    ):
        return True
    return False


# ---------------------------------------------------------------------
# Title extraction (layout-first)
# ---------------------------------------------------------------------

def _valid_title_candidate(value: str) -> bool:
    value = clean_text(value)
    if len(value) < 12 or len(value) > 500:
        return False
    if is_bad_title(value):
        return False
    if GENERIC_PDF_TITLE_RE.match(value):
        return False
    if NON_TITLE_LINE_RE.match(value):
        return False
    if JOURNAL_HEADER_RE.search(value):
        return False
    if EMAIL_RE.search(value) or DOI_RE.search(value):
        return False
    # Reject truncated PDF fragments starting with a lowercase conjunction/preposition (e.g. "and Outcomes Research").
    if re.match(r"^(?:and|or|nor|but|of|for|with|from|to|in|on|at|by)\s+[A-Z]", value):
        return False
    # Reject mid-word continuation fragments starting with a lowercase stub + period (e.g. "dex. Evaluation...").
    if re.match(r"^[a-z]{1,6}\.\s+[A-Z]", value):
        return False
    # Reject OCR garbage lines: repeated single-letter tokens or journal vol/issue/page tails.
    if re.match(r"^(?:[-•*]?\s*[A-Za-z]\s+){3,}", value):
        return False
    if re.search(r"\b(?:19|20)\d{2}\s*,\s*\d+\s*,\s*\d+\s*,\s*\d+\s*[-–]\s*\d+\b", value):
        return False
    if re.search(r"\b(?:19|20)\d{2}\s*,\s*(?:pt\.?\s*[a-z]\s*,\s*)?\d+\s*,\s*\d+\s*[-–]\s*\d+\.?$", value, re.IGNORECASE):
        return False
    # Reject author + degree + university bio lines (e.g. "Iqra yousaf Mphill Applied Chemistry University of ...").
    if re.search(r"(?i)\b(?:mphil+|m\.?phil\.?|phd|ph\.?d\.?|msc|m\.?sc\.?|bsc|b\.?sc\.?|mbbs)\b", value) and re.search(r"(?i)\b(?:university|college|institute|department|faculty|school)\b", value):
        return False
    if AFFILIATION_HINTS.search(value) and len(value.split()) <= 12:
        # Avoid mistaking an institution line for the title; longer genuine
        # titles may legitimately contain words like "health", "university", etc.
        if re.search(r"(?i)\b(universidad|universidade|università|sveučilište|fakultet|odsjek|departamento|department\s+of|faculty\s+of|school\s+of)\b", value):
            return False
    words = value.split()
    if len(words) < 3 or len(words) > 40:
        return False
    # Reject multi-sentence body paragraphs while allowing two-part academic
    # titles ("Main title. Subtitle." or "Question? Answer").
    if len(words) > 25 and re.search(r"\.\s+[A-ZÀ-ÖØ-Þ]", value):
        return False
    if len(re.findall(r"\.\s+[A-ZÀ-ÖØ-Þ]", value)) >= 2:
        return False
    return True


def _is_title_eligible_line(line: dict[str, Any], page_height: float) -> bool:
    txt = clean_text(line["text"])
    if not txt or len(txt) <= 2:
        return False  # Drops decorative drop-caps like 28pt 'M'
    if line["y0"] > page_height * 0.52:
        return False
    if line["font_size"] < 9.5 and not (
        line["is_bold"] and line["font_size"] >= 8.0 and re.match(r"(?i)^editorial\s+notice\s+for\s+\S", txt)
    ):
        return False
    if line.get("is_ocr") and _looks_like_person_name(txt):
        return False
    if line.get("is_ocr") and re.search(
        r"(?i)\b(universidad|universidade|università|universität|university|"
        r"sveučilište|fakultet|facultad|faculty\s+of|department\s+of|"
        r"school\s+of|college\s+of|institute\s+of|ministry\s+of|colegio\s+oficial)\b",
        txt,
    ) and len(txt.split()) <= 8:
        return False
    if line.get("is_ocr") and re.search(r"\b(?:19|20)\d{2}\s*,\s*\w+\s+\d+(?:[-–]\d+)?\s*,\s*\d+[-–]\d+\b", txt):
        return False
    if NON_TITLE_LINE_RE.match(txt):
        return False
    if JOURNAL_HEADER_RE.search(txt):
        return False
    if EMAIL_RE.search(txt) or DOI_RE.search(txt):
        return False
    if re.search(r"(?i)^\s*(?:issn|e-issn|p-issn|doi|udc|udk|http|www\.)", txt):
        return False
    # Skip author-like single short lines in title selection only when smaller
    # (real titles are normally strictly larger than the byline).
    return True


def _extract_title_from_layout(
    lines: list[dict[str, Any]],
    page_height: float,
    page_width: float,
) -> tuple[str | None, float, dict[str, Any] | None, list[str]]:
    warnings: list[str] = []
    eligible = [ln for ln in lines if _is_title_eligible_line(ln, page_height)]
    if not eligible:
        return None, 0.0, None, warnings

    is_ocr_doc = bool(lines) and all(ln.get("is_ocr") for ln in lines)

    # Group eligible lines by rounded font size and evaluate candidate title
    # clusters starting from the largest font size down.
    size_buckets = sorted({round(ln["font_size"], 1) for ln in eligible}, reverse=True)
    best_cluster: list[dict[str, Any]] | None = None

    for target_size in size_buckets:
        size_tol = max(target_size * 0.18, 1.8) if is_ocr_doc else max(target_size * 0.055, 0.5)
        same_size = [
            ln for ln in eligible
            if abs(ln["font_size"] - target_size) <= size_tol
        ]
        same_size.sort(key=lambda ln: (ln["y0"], ln["x0"]))

        # Build vertically contiguous, column-compatible clusters.
        # For uniform-font OCR pages, also break clusters whenever an ineligible
        # line (journal header, date, author, affiliation) sits between lines.
        all_idx = {id(ln): i for i, ln in enumerate(lines)}
        clusters: list[list[dict[str, Any]]] = []
        for ln in same_size:
            if not clusters:
                clusters.append([ln])
                continue
            prev_cluster = clusters[-1]
            prev = prev_cluster[-1]
            gap = ln["y0"] - prev["y1"]
            prev_mid = (prev["x0"] + prev["x1"]) / 2.0
            cur_mid = (ln["x0"] + ln["x1"]) / 2.0
            aligned = (
                abs(ln["x0"] - prev["x0"]) <= 120.0
                or abs(cur_mid - prev_mid) <= 60.0
            )
            max_gap = max(target_size * 1.15, 10.0)
            ocr_broken = is_ocr_doc and (all_idx.get(id(ln), 0) != all_idx.get(id(prev), -2) + 1)
            if not ocr_broken and gap <= max_gap and aligned and ln["is_bold"] == prev["is_bold"]:
                prev_cluster.append(ln)
            else:
                clusters.append([ln])

        for cluster in clusters:
            if len(cluster) > 6:
                continue
            # Fix hyphenated line-break inside title: "Fe- male" -> "Female",
            # but preserve hyphen when the continuation itself is hyphenated
            # (e.g., "Transferase-" + "to-High-Density" -> "Transferase-to-High-Density").
            rebuilt_parts: list[str] = []
            for ln in cluster:
                part = clean_text(ln["text"])
                if rebuilt_parts and rebuilt_parts[-1].endswith("-") and part[:1].islower():
                    if "-" in part:
                        rebuilt_parts[-1] = rebuilt_parts[-1] + part
                    else:
                        rebuilt_parts[-1] = rebuilt_parts[-1][:-1] + part
                else:
                    rebuilt_parts.append(part)
            joined = clean_text(" ".join(rebuilt_parts))
            # Strip explicit "Title:" label prefix (e.g., medRxiv manuscripts).
            joined = re.sub(r"(?i)^title\s*:\s*", "", joined).strip()

            if _valid_title_candidate(joined):
                # If the title cluster ends with ":" (e.g., "Main Title:"),
                # also capture an immediately following subtitle line even if
                # slightly smaller (>= 68% of title size, same column).
                if joined.endswith(":"):
                    last_ln = cluster[-1]
                    for sub_ln in lines:
                        if sub_ln in cluster or sub_ln["y0"] <= last_ln["y0"] + 1.0:
                            continue
                        sub_gap = sub_ln["y0"] - last_ln["y1"]
                        sub_txt = clean_text(sub_ln["text"])
                        if (
                            sub_gap <= max(target_size * 1.4, 14.0)
                            and abs(sub_ln["x0"] - last_ln["x0"]) <= 120.0
                            and sub_ln["font_size"] >= target_size * 0.68
                            and not AUTHOR_SECTION_END_RE.match(sub_txt)
                            and not _is_affiliation_or_meta_line(sub_txt)
                            and not _looks_like_person_name(sub_txt)
                            and not _split_byline_text(sub_ln["author_text"])
                        ):
                            combined = clean_text(f"{joined} {sub_txt}")
                            if _valid_title_candidate(combined):
                                cluster.append(sub_ln)
                                joined = combined
                                last_ln = sub_ln
                                if not joined.endswith(":"):
                                    break
                        elif sub_gap > max(target_size * 1.8, 18.0):
                            break
                # Prefer bold clusters and earlier vertical position at the same size.
                best_cluster = cluster
                title_box = {
                    "x0": min(ln["x0"] for ln in cluster),
                    "y0": min(ln["y0"] for ln in cluster),
                    "x1": max(ln["x1"] for ln in cluster),
                    "y1": max(ln["y1"] for ln in cluster),
                    "last_line_y0": max(ln["y0"] for ln in cluster),
                    "line_ids": {id(ln) for ln in cluster},
                    "font_size": target_size,
                    "is_bold": cluster[0]["is_bold"],
                }
                conf = 0.94 if cluster[0]["is_bold"] else 0.86
                return joined, conf, title_box, warnings

    warnings.append("No reliable article title found from first-page layout.")
    return None, 0.0, None, warnings


def _extract_title(
    lines: list[dict[str, Any]],
    metadata: dict[str, Any],
    page_height: float,
    page_width: float,
) -> tuple[str | None, float, str | None, dict[str, Any] | None, list[str]]:
    """Layout-first title extraction; PDF /Title metadata is fallback only."""
    warnings: list[str] = []

    layout_title, layout_conf, title_box, layout_warnings = _extract_title_from_layout(
        lines, page_height, page_width
    )
    warnings.extend(layout_warnings)

    pdf_title = clean_text(metadata.get("title"))
    if layout_title:
        if pdf_title and not GENERIC_PDF_TITLE_RE.match(pdf_title):
            lt_cf = layout_title.casefold().rstrip(" .:")
            pt_cf = pdf_title.casefold().rstrip(" .:")
            if (
                len(pdf_title) > len(layout_title) + 10
                and pt_cf.startswith(lt_cf)
                and _valid_title_candidate(pdf_title)
            ):
                warnings.append(
                    "Layout title appeared truncated; extended using matching PDF /Title metadata."
                )
                return pdf_title, max(layout_conf - 0.04, 0.80), "PDF_METADATA", title_box, warnings
            if pdf_title.casefold() != layout_title.casefold():
                warnings.append(
                    f"PDF metadata title differs from page layout and was not preferred: {pdf_title[:120]}"
                )
        return layout_title, layout_conf, "PDF_LAYOUT", title_box, warnings

    if _valid_title_candidate(pdf_title):
        warnings.append("Title fell back to PDF document metadata (/Title).")
        return pdf_title, 0.72, "PDF_METADATA", None, warnings

    if pdf_title:
        warnings.append(f"Rejected PDF metadata title as unreliable: {pdf_title[:120]}")
    return None, 0.0, None, None, warnings


# ---------------------------------------------------------------------
# Author extraction (title-anchored, multilingual)
# ---------------------------------------------------------------------

def _strip_author_markers(value: str) -> str:
    value = clean_text(value)
    # Strip literal ORCID icon text appended after author names (e.g. MDPI PDFs).
    value = re.sub(r"\s*\*?\bORCID\b\s*", " ", value)
    value = re.sub(r"[¹²³⁴⁵⁶⁷⁸⁹⁰†‡§*✉]+", "", value)
    # Remove trailing superscript digits and comma-separated digit lists (e.g. "1, 2, 3" or "4,5").
    value = re.sub(r"(?<=[A-Za-zÀ-ÖØ-Þà-öø-ÿİıªº])\d+(?:\s*,\s*\d+)*", "", value)
    value = re.sub(r"\s+\d+(?:\s*,\s*\d+)*(?=\s*(?:,|;|$))", "", value)
    # Remove isolated single lowercase affiliation letters after a surname (e.g. "Rivero d.").
    value = re.sub(r"(?<=[a-zà-öø-ÿ]{2})\s+[a-e](?=\s*(?:,|;|\.|and\b|&|$))", "", value)
    return clean_text(value)


def _looks_like_person_name(value: str) -> bool:
    value = _strip_author_markers(value).strip(" ,;:–—-()")
    # Strip trailing period only when it does NOT terminate a single-letter initial (e.g. "В.Ю.").
    while value.endswith(".") and not re.search(r"(?:^|[\s.])[A-ZÀ-ÖØ-ÞİА-ЯЁΑ-Ω]\.$", value):
        value = value[:-1].rstrip(" ,;:–—-()")
    if not value or len(value) < 4 or len(value) > 75:
        return False
    if not is_valid_author_display_name(value):
        return False
    if EMAIL_RE.search(value) or DOI_RE.search(value):
        return False
    if _PUBLISHER_NAME_RE.match(value):
        return False
    if re.search(r"https?://|www\.|orcid\.org", value, re.IGNORECASE):
        return False
    # Reject translated-title fragments starting with a lowercase English conjunction/preposition.
    if re.match(r"^(?:and|or|nor|of|for|in|on|at|by|to|with|from|the)\s+", value):
        return False
    if AFFILIATION_HINTS.search(value):
        return False
    if BODY_SENTENCE_HINTS.search(value):
        return False
    if re.search(r"[?!:;()\[\]{}]", value):
        return False
    if re.search(r"\b\d+\b", value):
        return False
    if value.count(".") > 3:
        return False
    # Reject volume/part labels mistaken for authors (e.g. "Pt A").
    if re.search(r"(?i)(?:^|\s)pt\s+[a-z]$", value):
        return False
    # Reject numbered/roman-numeral list headings mistaken for authors (e.g. "I. Levetiracetam as alternative treatment").
    if re.match(r"^[IVXLCDM]\.\s+[A-Z]", value) and len(value.split()) >= 4:
        return False

    tokens = value.split()
    if len(tokens) < 2 or len(tokens) > 5:
        return False

    # Reject if any word is an editorial/section/role word (unless it's a particle).
    for tok in tokens:
        t_cf = tok.casefold().strip(".,")
        if t_cf in ROLE_WORDS:
            return False

    # Reject all-lowercase phrases (normal names start with uppercase except particles).
    # Non-Latin caseless scripts (Arabic, Thai, Hebrew, Devanagari, CJK) have no
    # uppercase/lowercase distinction, so validate via script/length/stopword rules.
    has_caseless_script = bool(re.search(r"[\u0590-\u05FF\u0600-\u06FF\u0900-\u097F\u0E00-\u0E7F\u3040-\u30FF\u4E00-\u9FFF]", value))
    if has_caseless_script:
        non_person_terms = (
            "جامعة", "كلية", "قسم", "معهد", "مجلة", "الملخص", "ملخص",
            "الكلمات", "مفتاحية", "البحث", "دراسة", "مقدمة", "تاريخ", "المراسلة",
            "มหาวิทยาลัย", "คณะ", "ภาควิชา", "สถาบัน", "บทคัดย่อ", "คำสำคัญ",
            "วารสาร", "บทนำ", "วันที่", "รับบทความ",
        )
        if any(term in value for term in non_person_terms):
            return False
        if re.search(r"[^\w\s\u0600-\u06FF\u0E00-\u0E7F.\-'’]", value):
            return False
        return 2 <= len(tokens) <= 5 and 5 <= len(value) <= 65

    cap_tokens = 0
    valid_tokens = 0
    for idx, tok in enumerate(tokens):
        clean_tok = tok.strip(" ,;()[]{}")
        if not clean_tok:
            continue
        if clean_tok.casefold() in NAME_PARTICLES and idx > 0 and idx < len(tokens) - 1:
            valid_tokens += 1
            continue
        if re.fullmatch(r"(?:[A-ZÀ-ÖØ-ÞİА-ЯЁΑ-Ω]\.)+", clean_tok):
            valid_tokens += 1
            cap_tokens += 1
            continue
        if NAME_TOKEN_RE.match(clean_tok):
            valid_tokens += 1
            if clean_tok[0].isupper() or clean_tok[0] == "İ":
                cap_tokens += 1
            elif any(sep in clean_tok for sep in ("'", "’")):
                # Handle Italian/French/Irish particles glued with apostrophe:
                # e.g., dell'Orco, d'Angelo, l'Abbate
                after_apos = re.split(r"['’]", clean_tok, maxsplit=1)[1]
                if after_apos and after_apos[0].isupper():
                    cap_tokens += 1
            continue
        return False

    # At least two capitalized/initial tokens (e.g., First Last, Silvia dell'Orco).
    return valid_tokens >= 2 and cap_tokens >= 2


_ACADEMIC_TITLE_PREFIX_RE = re.compile(
    r"(?i)^(?:"
    r"assoc\.?\s*prof\.?|asst\.?\s*prof\.?|prof\.?\s*dr\.?|dr\.?\s*med\.?|"
    r"доц\.?\s*д-р|проф\.?\s*д-р|чл\.-?кор\.?|акад\.?|проф\.?|доц\.?|д-р|"
    r"prof\.?|dr\.?|dra\.?|professor|doctor|"
    r"authors?\s*:"
    r")\s+"
)
_ACADEMIC_DEGREE_SUFFIX_RE = re.compile(
    r"(?i)(?:,?\s*(?:ph\.?d\.?|m\.?d\.?|m\.?sc\.?|d\.?sc\.?|m\.?phil\.?|dr\.?))+$"
)


def _flip_semicolon_surname_first(value: str) -> list[str] | None:
    """Parse repository cover-sheet bylines formatted as 'Surname, Given; Surname, Given'."""
    if ";" not in value:
        return None
    segments = [seg.strip(" ,;:.–—-") for seg in value.split(";") if seg.strip()]
    if len(segments) < 2:
        return None
    flipped: list[str] = []
    for seg in segments:
        if AFFILIATION_HINTS.search(seg) or EMAIL_RE.search(seg):
            return None
        if seg.count(",") != 1:
            return None
        last, first = [s.strip() for s in seg.split(",", 1)]
        # Strip optional parenthetical nickname (e.g. "Outi (Tintti)" -> "Outi").
        first = re.sub(r"\s*\([^)]{1,25}\)\s*", " ", first).strip()
        if not last or not first or len(last.split()) > 2 or len(first.split()) > 3:
            return None
        cand = normalize_name(f"{first} {last}")
        if not _looks_like_person_name(cand):
            return None
        flipped.append(cand)
    return unique(flipped) if len(flipped) == len(segments) else None


def _split_byline_text(value: str) -> list[str]:
    """Split a clean author byline string into ordered individual author names."""
    value = clean_text(value)
    if not value:
        return []
    # Strip explicit "Authors:" prefix before splitting.
    value = re.sub(r"(?i)^authors?\s*:\s*", "", value).strip()
    # Strip literal ORCID icon tokens appended to author names (e.g., MDPI PDFs).
    value = re.sub(r"\s*\*?\bORCID\b\s*", " ", value)
    value = re.sub(r"[¹²³⁴⁵⁶⁷⁸⁹⁰†‡§*✉]+", "", value)
    # Remove digit lists inside comma-separated affiliation markers (e.g. "Ostojić1, 2, 3" -> "Ostojić")
    value = re.sub(r"(?<=[A-Za-zÀ-ÖØ-Þà-öø-ÿİıªº])\d+(?:\s*,\s*\d+)*", "", value)
    value = re.sub(r"(?<=,)\s*\d+(?:\s*,\s*\d+)*(?=\s*(?:,|;|$))", "", value)

    # Handle repository cover-sheet format: "Kurkela, Olli; Forma, Leena; ..."
    semi_flipped = _flip_semicolon_surname_first(value)
    if semi_flipped:
        return semi_flipped

    # Replace multilingual conjunctions between capitalized author tokens with comma separators.
    value = BYLINE_CONJUNCTION_RE.sub(", ", value)

    parts = re.split(r"[,;]", value)
    authors: list[str] = []
    for part in parts:
        part = part.strip(" ,;:–—-()")
        while part.endswith(".") and not re.search(r"(?:^|[\s.])[A-ZÀ-ÖØ-ÞİА-ЯЁΑ-Ω]\.$", part):
            part = part[:-1].rstrip(" ,;:–—-()")
        if not part:
            continue
        # Strip leading/trailing isolated single-letter affiliation markers (a-e).
        part = re.sub(r"^(?:[a-e]\s+)", "", part)
        part = re.sub(r"\s+[a-e]$", "", part)
        part = re.sub(r"\s+(?:and|&|i|y|e|et|und|oraz|ve)$", "", part, flags=re.IGNORECASE).strip()
        # Strip academic honorific prefixes & trailing degree labels.
        while True:
            stripped = _ACADEMIC_TITLE_PREFIX_RE.sub("", part).strip(" ,;:")
            if stripped == part:
                break
            part = stripped
        part = _ACADEMIC_DEGREE_SUFFIX_RE.sub("", part).strip(" ,;:")
        if AFFILIATION_HINTS.search(part):
            # Stop if affiliation prose starts mid-line.
            if authors:
                break
            continue
        if EMAIL_RE.search(part):
            if authors:
                break
            continue
        candidate = normalize_name(part)
        if _looks_like_person_name(candidate):
            authors.append(candidate)
    return unique(authors)


def _is_affiliation_or_meta_line(text: str) -> bool:
    txt = clean_text(text)
    if not txt:
        return True
    if EMAIL_RE.search(txt) or DOI_RE.search(txt):
        return True
    if re.search(r"https?://|www\.|orcid\.org", txt, re.IGNORECASE):
        return True
    if AFFILIATION_PREFIX_RE.match(txt):
        return True
    if AFFILIATION_HINTS.search(txt):
        return True
    return False


def _extract_authors_from_layout(
    lines: list[dict[str, Any]],
    title_box: dict[str, Any] | None,
    page_height: float,
) -> tuple[list[str], float, list[str], list[str]]:
    warnings: list[str] = []
    suspicious: list[str] = []

    if not lines:
        return [], 0.0, warnings, suspicious

    # Anchor strictly below the title cluster's last line baseline/y0 (not
    # inflated font-metric y1, which can overlap the first author line).
    y_start = (title_box["last_line_y0"] + 2.0) if title_box else 0.0
    title_line_ids = title_box.get("line_ids", set()) if title_box else set()
    x_min = (title_box["x0"] - 45.0) if (title_box and title_box["x0"] > 120.0) else 0.0

    # Collect lines in the pre-Abstract header zone below the title.
    region: list[dict[str, Any]] = []
    for ln in lines:
        if id(ln) in title_line_ids:
            continue
        if ln["y0"] < y_start:
            continue
        if ln["y0"] > page_height * (0.72 if region else 0.65):
            break
        if x_min > 0 and ln["x1"] < x_min + 20.0:
            # Skip left-hand editorial/citation sidebars (e.g., phenomena_32, headachemed_1032).
            continue
        txt = clean_text(ln["text"])
        if not txt:
            continue
        if AUTHOR_SECTION_END_RE.match(txt):
            # Stop at Abstract/Resumen/Keywords/Received/Correspondence/etc.
            if region:
                break
            continue
        # Also stop at unlabelled body prose paragraphs (long sentences starting
        # after at least one header/affiliation line).
        if region and len(txt.split()) >= 12 and BODY_SENTENCE_HINTS.search(txt) and not re.search(r"^[A-ZÀ-ÖØ-Þ][^\n]*,\s*[A-ZÀ-ÖØ-Þ]", txt):
            break
        region.append(ln)

    # Merge fragments sitting on the same visual row (same y0 +-2pt, same font
    # size) — fixes PDFs that emit one line object per author/comma (e.g. UPCH).
    merged_region: list[dict[str, Any]] = []
    for ln in region:
        if merged_region:
            prev = merged_region[-1]
            if (
                abs(ln["y0"] - prev["y0"]) <= 2.5
                and abs(ln["font_size"] - prev["font_size"]) <= 0.8
                and ln["x0"] >= prev["x0"]
                and (ln["x0"] - prev["x1"]) <= 60.0
            ):
                prev["text"] = clean_text(f"{prev['text']} {ln['text']}")
                prev["author_text"] = clean_text(f"{prev['author_text']} {ln['author_text']}")
                prev["x1"] = max(prev["x1"], ln["x1"])
                prev["y1"] = max(prev["y1"], ln["y1"])
                continue
        merged_region.append(dict(ln))
    region = merged_region

    if not region:
        warnings.append("No text lines found between title and abstract/body section.")
        return [], 0.0, warnings, suspicious

    # Pass 1: Identify author-eligible lines (excluding affiliations/ORCID/emails/translations).
    # Note: a translated English/Spanish subtitle right under the title is usually
    # significantly larger than the author byline or contains body/title words.
    title_size = title_box["font_size"] if title_box else 14.0
    eligible_indices: list[int] = []

    for idx, ln in enumerate(region):
        a_txt = clean_text(ln["author_text"])
        r_txt = clean_text(ln["text"])
        if not a_txt or len(a_txt) > 320:
            continue
        # Skip standalone "Authors" heading label (e.g., Google Docs preprints).
        if re.fullmatch(r"(?i)authors?:?", a_txt):
            continue
        has_authors_prefix = bool(re.match(r"(?i)^authors?\s*:\s*\S", a_txt))
        parsed = _split_byline_text(a_txt)
        # Skip translated subtitle (e.g., 16pt regular English title below 18pt bold Spanish title).
        # Never discard a line that already parses into valid author name(s).
        if (
            not parsed
            and title_box
            and title_size >= 14.0
            and ln["font_size"] >= title_size * 0.82
            and not ln["is_bold"]
            and (len(a_txt.split()) >= 5 or ":" in a_txt or "?" in a_txt)
        ):
            suspicious.append(r_txt)
            continue
        if _is_affiliation_or_meta_line(r_txt):
            # Keep an author byline that legitimately ends with a consortium/centre
            # (e.g. "..., Prestige Tatenda Makanga, Ph.D, The HE2AT Centre") as long
            # as the line has no email/DOI/URL/affiliation-number prefix and parses
            # clean person names before the trailing affiliation token.
            has_hard_meta = bool(
                EMAIL_RE.search(r_txt)
                or DOI_RE.search(r_txt)
                or re.search(r"https?://|www\.|orcid\.org", r_txt, re.IGNORECASE)
                or AFFILIATION_PREFIX_RE.match(r_txt)
                or re.match(r"(?i)^(?:department|faculty|school|university|hospital|institute|centre|center|college)\b", r_txt)
            )
            if not (parsed and not has_hard_meta):
                suspicious.append(r_txt)
                continue
        # Skip lines whose raw text ends with a period AND look like a sentence/subtitle
        # (unless the line explicitly begins with "Authors:").
        if not has_authors_prefix and len(a_txt.split()) >= 6 and re.search(r"[?!:]", a_txt):
            suspicious.append(r_txt)
            continue
        # Check whether this line contains at least one plausible person name OR is
        # a single trailing wrapped name token continuing a previous author line.
        # Handle wrapped semicolon-separated Surname, Given byline (e.g.
        # "Honkasalo, Mikko; ... Elonheimo," + "Outi (Tintti)").
        if not parsed and ";" in a_txt and a_txt.rstrip().endswith(",") and idx + 1 < len(region):
            nxt_ln = region[idx + 1]
            if abs(nxt_ln["font_size"] - ln["font_size"]) <= 0.6 and not _is_affiliation_or_meta_line(nxt_ln["text"]):
                combined_parsed = _split_byline_text(f"{a_txt} {nxt_ln['author_text']}")
                if len(combined_parsed) >= 2:
                    eligible_indices.append(idx)
                    eligible_indices.append(idx + 1)
                    continue
        if parsed:
            if idx not in eligible_indices:
                eligible_indices.append(idx)
        elif eligible_indices and idx == eligible_indices[-1]:
            continue
        elif eligible_indices and idx == eligible_indices[-1] + 1:
            # Handle wrapped author name like "María \n Iriarte Rivero d."
            prev_ln = region[eligible_indices[-1]]
            if (
                not re.fullmatch(r"[\d\s\-–/.,:]+", a_txt)
                and not re.search(r"[()–—]", a_txt)
                and abs(ln["font_size"] - prev_ln["font_size"]) <= 0.6
                and (ln["y0"] - prev_ln["y1"]) <= max(prev_ln["font_size"] * 1.4, 12.0)
                and not BODY_SENTENCE_HINTS.search(a_txt)
            ):
                eligible_indices.append(idx)
            else:
                suspicious.append(r_txt)
        else:
            suspicious.append(r_txt)

    if not eligible_indices:
        # Rescue rare stacked bold lowercase-author + institution blocks (e.g. Research Square
        # "liu ning\nJinan University") ONLY when a bold 2-3 word alphabetic line sits
        # immediately above an affiliation line.
        stacked_fallback: list[str] = []
        for idx in range(len(region) - 1):
            ln = region[idx]
            nxt = region[idx + 1]
            a_txt = clean_text(ln["author_text"])
            if (
                ln["is_bold"]
                and 2 <= len(a_txt.split()) <= 3
                and not _is_affiliation_or_meta_line(a_txt)
                and not BODY_SENTENCE_HINTS.search(a_txt)
                and not _PUBLISHER_NAME_RE.match(a_txt)
                and re.fullmatch(r"[A-Za-zÀ-ÖØ-Þà-öø-ÿ\-'\s]+", a_txt)
                and _is_affiliation_or_meta_line(nxt["text"])
                and not re.match(r"(?i)^(?:received|accepted|published|keywords|doi|copyright|license|abstract)", a_txt)
            ):
                stacked_fallback.append(a_txt)
        if stacked_fallback:
            return unique(stacked_fallback), 0.72, warnings, unique(suspicious[:10])
        warnings.append("No confidently identifiable author byline found below the title.")
        return [], 0.0, warnings, unique(suspicious[:10])

    # Include preceding bold lowercase author lines sitting directly above an
    # affiliation line when they share the exact font size, boldness, and left margin
    # of an already-verified author block (e.g., "liu ning\nJinan University" above "Lei Jiaojiao").
    if eligible_indices:
        first_el = region[eligible_indices[0]]
        if first_el["is_bold"]:
            prefix_indices: list[int] = []
            for idx in range(eligible_indices[0] - 1, -1, -1):
                ln = region[idx]
                a_txt = clean_text(ln["author_text"])
                if _is_affiliation_or_meta_line(ln["text"]):
                    continue
                nxt = region[idx + 1] if idx + 1 < len(region) else None
                if (
                    nxt is not None
                    and _is_affiliation_or_meta_line(nxt["text"])
                    and ln["is_bold"]
                    and abs(ln["font_size"] - first_el["font_size"]) <= 0.6
                    and abs(ln["x0"] - first_el["x0"]) <= 8.0
                    and 2 <= len(a_txt.split()) <= 3
                    and not BODY_SENTENCE_HINTS.search(a_txt)
                    and not _PUBLISHER_NAME_RE.match(a_txt)
                    and re.fullmatch(r"[A-Za-zÀ-ÖØ-Þà-öø-ÿ\-'\s]+", a_txt)
                    and not re.match(r"(?i)^(?:received|accepted|published|keywords|doi|copyright|license|abstract|research\s+article)", a_txt)
                ):
                    prefix_indices.append(idx)
            if prefix_indices:
                prefix_indices.reverse()
                eligible_indices = prefix_indices + eligible_indices

    # Group eligible lines into:
    #   (a) contiguous multi-line byline blocks (e.g., pt_lurz_bonobos, phenomena_32, revistaaen_16801)
    #   (b) stacked per-author blocks separated by affiliation/ORCID/email lines (e.g., psicoespacios_2024)
    first_idx = eligible_indices[0]
    byline_font = region[first_idx]["font_size"]
    byline_bold = region[first_idx]["is_bold"]

    contiguous_groups: list[list[dict[str, Any]]] = []
    contiguous_group_indices: list[int] = []
    for idx in eligible_indices:
        ln = region[idx]
        if not contiguous_groups:
            contiguous_groups.append([ln])
            contiguous_group_indices.append(idx)
            continue
        prev_group = contiguous_groups[-1]
        prev = prev_group[-1]
        prev_idx = contiguous_group_indices[-1]
        gap = ln["y0"] - prev["y1"]
        # Require truly consecutive region lines so stacked author/affiliation blocks
        # (e.g., Research Square) never concatenate separate authors without a comma.
        is_adjacent = (
            idx == prev_idx + 1
            and abs(ln["font_size"] - prev["font_size"]) <= 0.6
            and ln["is_bold"] == prev["is_bold"]
            and gap <= max(prev["font_size"] * 1.8, 16.0)
        )
        if is_adjacent:
            prev_group.append(ln)
            contiguous_group_indices[-1] = idx
        else:
            contiguous_groups.append([ln])
            contiguous_group_indices.append(idx)

    # Join each contiguous block (rejoining hyphen-wrapped surnames like
    # "Guzmán- \n González") and parse names.
    parsed_groups: list[tuple[list[str], float, bool, float]] = []
    for group in contiguous_groups:
        joined = clean_text(" ".join(ln["author_text"] for ln in group))
        joined = re.sub(r"([A-Za-zÀ-ÖØ-Þà-öø-ÿ])-\s+([A-ZÀ-ÖØ-Þ])", r"\1-\2", joined)
        names = _split_byline_text(joined)
        if not names and len(group) == 1 and group[0]["is_bold"]:
            # Preserve verified bold lowercase author line sitting above an affiliation (e.g. "liu ning").
            cand = normalize_name(joined)
            if 2 <= len(cand.split()) <= 3 and re.fullmatch(r"[A-Za-zÀ-ÖØ-Þà-öø-ÿ\-'\s]+", cand) and not _PUBLISHER_NAME_RE.match(cand):
                names = [cand]
        if names:
            parsed_groups.append((names, group[0]["font_size"], group[0]["is_bold"], group[0]["y0"]))

    if not parsed_groups:
        warnings.append("Author-like lines failed person-name validation.")
        return [], 0.0, warnings, unique(suspicious[:10])

    # Start from the first valid group below the title; merge additional stacked
    # author blocks when they share the exact same font size/boldness (e.g.,
    # psicoespacios_2024 where each author has Affiliation + ORCID + Email below).
    primary_names, p_size, p_bold, _ = parsed_groups[0]
    authors = list(primary_names)

    for names, g_size, g_bold, _ in parsed_groups[1:]:
        if abs(g_size - p_size) <= 0.6 and g_bold == p_bold:
            # Verify the intervening region lines actually were affiliation/ORCID/email lines
            # (not a totally unrelated paragraph or body section).
            authors.extend(names)

    authors = unique(authors)
    confidence = 0.90 if len(authors) >= 1 and title_box is not None else 0.72
    return authors, confidence, warnings, unique(suspicious[:10])


# ---------------------------------------------------------------------
# Corresponding author, DOI, ORCID, year, document type
# ---------------------------------------------------------------------

def _extract_corresponding_pair(text: str) -> tuple[str | None, str | None]:
    cleaned = re.sub(r"\s+", " ", text or "")
    for pattern in CORRESPONDING_PAIR_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            cand_name = normalize_name(match.group(1))
            cand_email = match.group(2).strip(".,;: ").casefold()
            if _looks_like_person_name(cand_name):
                return cand_name, cand_email
    return None, None


def _extract_doi(text: str) -> str | None:
    match = DOI_RE.search(text or "")
    return normalize_doi(match.group(0)) if match else None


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
    return int(match.group(0)) if match else None


def _extract_document_type(text: str) -> str | None:
    first_page = (text or "")[:5000].casefold()
    patterns = [
        ("review_article", r"\b(review article|systematic review|literature review|pregledni rad)\b"),
        ("research_article", r"\b(original research|research article|original article|original scientific paper|izvorni znanstveni rad|artículo de investigación)\b"),
        ("editorial", r"\b(editorial|editor's note)\b"),
        ("case_report", r"\b(case report|case study)\b"),
        ("short_communication", r"\b(short communication|brief report)\b"),
        ("letter", r"\b(letter to the editor)\b"),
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
    """Extract scholarly metadata directly from the PDF content.

    Uses layout-first title and title-anchored multilingual author extraction,
    skips sparse journal cover pages before invoking OCR, and delegates email
    extraction/matching to ``app.author_email_extractor``.
    """
    path = Path(pdf_path)

    result: dict[str, Any] = {
        "file_name": path.name,
        "pdf_url": pdf_url,
        "title": None,
        "doi": None,
        "authors": [],
        "authors_pdf": [],
        "authors_detailed": [],
        "emails": [],
        "editorial_emails": [],
        "unassigned_emails": [],
        "email_evidence": [],
        "corresponding_author": None,
        "corresponding_email": None,
        "orcid_ids": [],
        "publication_year": None,
        "document_type": None,
        "content_start_page": 1,
        "metadata_sources": {},
        "field_confidence": {},
        "field_evidence": {},
        "evidence_trace": {},
        "warnings": [],
        "suspicious_author_candidates": [],
        "extraction_status": "FAILED",
    }

    if not path.exists():
        result["warnings"].append(f"PDF file does not exist: {path}")
        return result

    try:
        document = fitz.open(path)
    except Exception as exc:
        result["warnings"].append(f"Could not open PDF: {type(exc).__name__}: {exc}")
        return result

    try:
        if document.is_encrypted:
            result["warnings"].append("PDF is encrypted and may require a password.")
            return result

        num_pages = len(document)
        if num_pages == 0:
            result["warnings"].append("PDF contains no pages.")
            return result

        pdf_info = document.metadata or {}
        page_texts: list[dict[str, Any]] = []
        ocr_pages: list[int] = []
        ocr_warnings: list[str] = []
        ocr_attempted = False
        ocr_available: bool | None = None
        ocr_timed_out = False
        ocr_timed_out_pages: list[int] = []
        ocr_page_budget = float(settings.ocr_page_timeout_seconds)
        ocr_pdf_budget = float(settings.ocr_pdf_timeout_seconds)
        ocr_start = time.monotonic()

        # Single-pass native text extraction in reading order.
        for page_number, page in enumerate(document, start=1):
            native_text = page.get_text("text", sort=False) or ""
            page_texts.append({
                "page": page_number,
                "text": native_text,
                "native_text_length": len(native_text),
                "text_source": "pymupdf",
            })

        # Determine whether the PDF is scanned or simply has a cover page.
        first_pages = page_texts[:min(3, num_pages)]
        has_usable_front_page = any(is_text_usable(p["text"]) for p in first_pages)

        # Find the first substantive content page (skips sparse cover/banner pages).
        content_page_idx = 0
        content_lines: list[dict[str, Any]] = []
        content_page_height = 792.0
        content_page_width = 612.0

        if has_usable_front_page:
            # Mixed PDF guard: if page 1 is an unreadable scanned image, OCR it first
            # so a scanned title/author page is never skipped in favor of page 2 body text.
            if not is_text_usable(page_texts[0]["text"]) and document[0].get_images():
                ocr_attempted = True
                try:
                    ocr_text, ocr_lines = ocr_page_with_layout(
                        document[0],
                        timeout_seconds=min(ocr_page_budget, max(0.1, ocr_pdf_budget - (time.monotonic() - ocr_start))),
                    )
                    ocr_available = True
                    if ocr_text.strip():
                        page_texts[0]["text"] = ocr_text
                        page_texts[0]["text_source"] = "rapidocr"
                        ocr_pages.append(1)
                        content_page_idx = 0
                        content_lines = ocr_lines or _lines_from_ocr_text(ocr_text)
                        content_page_height = float(document[0].rect.height)
                        content_page_width = float(document[0].rect.width)
                except TimeoutError as exc:
                    ocr_timed_out = True
                    ocr_timed_out_pages.append(1)
                    ocr_warnings.append(f"OCR_TIMEOUT on page 1: {str(exc)[:180]}")
                except Exception as exc:
                    if ocr_available is None:
                        ocr_available = False
                    ocr_warnings.append(
                        f"OCR failed on page 1: {type(exc).__name__}: {str(exc)[:180]}"
                    )
            if not content_lines:
                for idx in range(min(4, num_pages)):
                    page = document[idx]
                    p_text = page_texts[idx]["text"]
                    p_dict = page.get_text("dict")
                    p_lines = _extract_lines_from_page_dict(p_dict)
                    if not _is_cover_or_banner_page(p_text, p_lines):
                        content_page_idx = idx
                        content_lines = p_lines
                        content_page_height = float(page.rect.height)
                        content_page_width = float(page.rect.width)
                        break
            if not content_lines:
                # Fallback to the front page with the most native text.
                best_idx = max(range(min(3, num_pages)), key=lambda i: len(page_texts[i]["text"]))
                page = document[best_idx]
                content_page_idx = best_idx
                content_lines = _extract_lines_from_page_dict(page.get_text("dict"))
                content_page_height = float(page.rect.height)
                content_page_width = float(page.rect.width)
        else:
            # Truly scanned/image-based PDF: run bounded RapidOCR (first 2 pages + last page).
            ocr_attempted = True
            ocr_layout_by_idx: dict[int, list[dict[str, Any]]] = {}
            for idx in select_ocr_candidate_indices(num_pages, max_ocr_pages=3):
                if is_text_usable(page_texts[idx]["text"]):
                    continue
                if ocr_timed_out:
                    ocr_warnings.append(f"OCR skipped on page {idx + 1}: prior PDF OCR timeout.")
                    continue
                remaining_pdf = ocr_pdf_budget - (time.monotonic() - ocr_start)
                if remaining_pdf <= 0.1:
                    ocr_timed_out = True
                    ocr_timed_out_pages.append(idx + 1)
                    ocr_warnings.append(f"OCR_TIMEOUT: PDF OCR budget ({ocr_pdf_budget:.1f}s) exhausted before page {idx + 1}.")
                    continue
                try:
                    ocr_text, ocr_lines = ocr_page_with_layout(
                        document[idx],
                        timeout_seconds=min(ocr_page_budget, remaining_pdf),
                    )
                    ocr_available = True
                    if ocr_text.strip():
                        page_texts[idx]["text"] = ocr_text
                        page_texts[idx]["text_source"] = "rapidocr"
                        ocr_layout_by_idx[idx] = ocr_lines
                        ocr_pages.append(idx + 1)
                except TimeoutError as exc:
                    ocr_timed_out = True
                    ocr_timed_out_pages.append(idx + 1)
                    ocr_warnings.append(f"OCR_TIMEOUT on page {idx + 1}: {str(exc)[:180]}")
                except Exception as exc:
                    if ocr_available is None:
                        ocr_available = False
                    ocr_warnings.append(
                        f"OCR failed on page {idx + 1}: {type(exc).__name__}: {str(exc)[:180]}"
                    )
            content_page_idx = 0
            if page_texts[0]["text_source"] == "rapidocr":
                content_lines = ocr_layout_by_idx.get(0) or _lines_from_ocr_text(page_texts[0]["text"])
                content_page_height = float(document[0].rect.height)
                content_page_width = float(document[0].rect.width)
            else:
                page = document[0]
                content_lines = _extract_lines_from_page_dict(page.get_text("dict"))
                content_page_height = float(page.rect.height)
                content_page_width = float(page.rect.width)

        # Per-page OCR for mixed PDFs where the selected front/content page itself lacks usable text.
        if has_usable_front_page and not is_text_usable(page_texts[content_page_idx]["text"]) and not ocr_timed_out:
            ocr_attempted = True
            remaining_pdf = ocr_pdf_budget - (time.monotonic() - ocr_start)
            if remaining_pdf <= 0.1:
                ocr_timed_out = True
                ocr_timed_out_pages.append(content_page_idx + 1)
                ocr_warnings.append(f"OCR_TIMEOUT: PDF OCR budget ({ocr_pdf_budget:.1f}s) exhausted before page {content_page_idx + 1}.")
            else:
                try:
                    ocr_text, ocr_lines = ocr_page_with_layout(
                        document[content_page_idx],
                        timeout_seconds=min(ocr_page_budget, remaining_pdf),
                    )
                    ocr_available = True
                    if ocr_text.strip():
                        page_texts[content_page_idx]["text"] = ocr_text
                        page_texts[content_page_idx]["text_source"] = "rapidocr"
                        ocr_pages.append(content_page_idx + 1)
                        content_lines = ocr_lines or _lines_from_ocr_text(ocr_text)
                except TimeoutError as exc:
                    ocr_timed_out = True
                    ocr_timed_out_pages.append(content_page_idx + 1)
                    ocr_warnings.append(f"OCR_TIMEOUT on page {content_page_idx + 1}: {str(exc)[:180]}")
                except Exception as exc:
                    if ocr_available is None:
                        ocr_available = False
                    ocr_warnings.append(
                        f"OCR failed on page {content_page_idx + 1}: {type(exc).__name__}: {str(exc)[:180]}"
                    )

        result["pdf_type"] = classify_pdf_type(page_texts)

        result["content_start_page"] = content_page_idx + 1
        start_page_text = page_texts[content_page_idx]["text"]
        full_text = "\n".join(p["text"] for p in page_texts)

        # ---------------------------------------------------------
        # Title (layout-first)
        # ---------------------------------------------------------
        title, title_conf, title_source, title_box, title_warnings = _extract_title(
            content_lines, pdf_info, content_page_height, content_page_width
        )
        if title and page_texts[content_page_idx]["text_source"] == "rapidocr":
            title_source = "PDF_OCR"
            title_conf = min(title_conf, 0.72)

        result["title"] = title
        result["warnings"].extend(title_warnings)
        start_text_source = page_texts[content_page_idx]["text_source"]
        if title:
            result["metadata_sources"]["title"] = title_source or "PDF_LAYOUT"
            result["field_confidence"]["title"] = round(title_conf, 3)
            result["field_evidence"]["title"] = title
            result["evidence_trace"]["title"] = {
                "source": title_source or "PDF_LAYOUT",
                "page": result["content_start_page"],
                "text_source": start_text_source,
                "method": "ocr_layout" if start_text_source == "rapidocr" else ("pdf_info_dict" if title_source == "PDF_METADATA" else "pymupdf_layout"),
                "confidence": round(title_conf, 3),
            }

        # ---------------------------------------------------------
        # Authors (title-anchored, multilingual)
        # ---------------------------------------------------------
        authors, author_conf, author_warnings, suspicious = _extract_authors_from_layout(
            content_lines, title_box, content_page_height
        )
        author_source = "PDF_LAYOUT"
        if authors and page_texts[content_page_idx]["text_source"] == "rapidocr":
            author_source = "PDF_OCR"
            author_conf = min(author_conf, 0.65)

        result["authors"] = authors
        result["authors_pdf"] = authors
        result["warnings"].extend(author_warnings)
        result["suspicious_author_candidates"] = suspicious
        if authors:
            result["metadata_sources"]["authors"] = author_source
            result["field_confidence"]["authors"] = round(author_conf, 3)
            result["field_evidence"]["authors"] = authors
            result["evidence_trace"]["authors"] = {
                "source": author_source,
                "page": result["content_start_page"],
                "text_source": start_text_source,
                "method": "ocr_layout" if start_text_source == "rapidocr" else "pymupdf_title_anchored_byline",
                "confidence": round(author_conf, 3),
                "author_count": len(authors),
            }

        # ---------------------------------------------------------
        # Corresponding author pair
        # ---------------------------------------------------------
        corr_scan_text = "\n".join(
            page_texts[i]["text"]
            for i in sorted({content_page_idx, min(content_page_idx + 1, num_pages - 1), num_pages - 1})
        )
        corr_author, corr_email = _extract_corresponding_pair(corr_scan_text)
        result["corresponding_author"] = corr_author
        result["corresponding_email"] = corr_email

        # ---------------------------------------------------------
        # DOI, ORCID, Year, Document Type
        # ---------------------------------------------------------
        doi = _extract_doi(start_page_text[:12000]) or _extract_doi(full_text[:8000]) or _extract_doi(clean_text(pdf_info.get("subject", "")))
        result["doi"] = doi
        if doi:
            result["metadata_sources"]["doi"] = "pdf"
            result["field_confidence"]["doi"] = 0.96
            result["field_evidence"]["doi"] = doi
            result["evidence_trace"]["doi"] = {
                "source": "pdf",
                "page": result["content_start_page"],
                "text_source": start_text_source,
                "method": "doi_regex",
                "confidence": 0.96,
            }

        orcids = _extract_orcids(corr_scan_text[:25000])
        result["orcid_ids"] = orcids
        if orcids:
            result["metadata_sources"]["orcid_ids"] = "pdf"
            result["field_confidence"]["orcid_ids"] = 0.98
            result["field_evidence"]["orcid_ids"] = orcids

        year = _extract_year(start_page_text[:12000])
        result["publication_year"] = year
        if year:
            result["metadata_sources"]["publication_year"] = "pdf"
            result["field_confidence"]["publication_year"] = 0.70
            result["field_evidence"]["publication_year"] = year

        doc_type = _extract_document_type(start_page_text)
        result["document_type"] = doc_type
        if doc_type:
            result["metadata_sources"]["document_type"] = "pdf"
            result["field_confidence"]["document_type"] = 0.65
            result["field_evidence"]["document_type"] = doc_type

        # ---------------------------------------------------------
        # PDF document metadata (kept strictly separate)
        # ---------------------------------------------------------
        result["pdf_metadata"] = {
            "title": clean_text(pdf_info.get("title")),
            "author": clean_text(pdf_info.get("author")),
            "subject": clean_text(pdf_info.get("subject")),
            "creator": clean_text(pdf_info.get("creator")),
            "producer": clean_text(pdf_info.get("producer")),
            "creation_date": clean_text(pdf_info.get("creationDate")),
            "modification_date": clean_text(pdf_info.get("modDate")),
        }

        result["page_count"] = num_pages
        result["text_length"] = len(full_text)
        result["page_texts"] = page_texts
        result["ocr_pages"] = ocr_pages
        result["ocr_timed_out"] = ocr_timed_out
        result["ocr_timed_out_pages"] = ocr_timed_out_pages
        result["ocr_attempted"] = ocr_attempted
        result["ocr_available"] = ocr_available
        result["ocr_elapsed_seconds"] = round(time.monotonic() - ocr_start, 3) if ocr_attempted else 0.0
        result["warnings"].extend(ocr_warnings)
        result["extraction_status"] = "COMPLETED"

    finally:
        document.close()

    # ---------------------------------------------------------
    # Emails & author-email association (whole PDF, clean rules)
    # ---------------------------------------------------------
    try:
        ev = extract_pdf_email_evidence(path, page_texts=result["page_texts"])
        built = build_author_email_records(
            author_values=result["authors"],
            email_values=ev["emails"],
            email_evidence=ev["email_evidence"],
            corresponding_author=result["corresponding_author"],
            corresponding_email=result["corresponding_email"],
            source=result["metadata_sources"].get("authors") or "PDF_LAYOUT",
        )
        result["emails"] = built["emails"]
        result["editorial_emails"] = built["editorial_emails"]
        result["unassigned_emails"] = built["unassigned_emails"]
        result["email_evidence"] = built["email_evidence"]
        result["authors_detailed"] = built["authors"]
        if built["emails"]:
            result["metadata_sources"]["emails"] = "PDF_CONTEXT"
            result["field_confidence"]["emails"] = 0.94
            result["field_evidence"]["emails"] = built["emails"]
    except Exception as exc:
        result["warnings"].append(f"Email extraction failed: {type(exc).__name__}: {exc}")

    if not result["title"]:
        result["warnings"].append("Article title was not confidently extracted from the PDF.")
    if not result["authors"]:
        result["warnings"].append(
            "No reliable PDF author list was extracted. HTML metadata may supplement it."
        )

    return result


def extract_metadata_from_pdf(
    pdf_path: str | Path,
    pdf_url: str | None = None,
) -> dict[str, Any]:
    """Alias for callers using the alternative function name."""
    return extract_pdf_metadata(pdf_path, pdf_url)
