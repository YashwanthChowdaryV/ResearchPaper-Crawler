"""Shared title validation, conflict resolution, and author merging/deduplication.

Used by both the live crawler (``app/ojs.py``) and the single-CSV exporter
(``export_clean_csv.py``) so deduplication, ordering, and source provenance
stay consistent across storage and reporting.
"""
from __future__ import annotations

import html as html_lib
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

# Generic / corrupted / non-title strings observed across OJS journals.
_BAD_TITLE_EXACT_RE = re.compile(
    r"(?i)^(?:"
    r"global\s+association\s+of\s+educational\s+and\s+research\s+in\s+psychology|"
    r"originales\s+y\s+revisiones|"
    r"revista\s+de\s+revistas\.?|"
    r"editorial\.?|"
    r"table\s+of\s+contents\.?|"
    r"editorial\s+board\.?|"
    r"instructions\s+for\s+authors\.?|"
    r"author\s+guidelines\.?|"
    r"about\s+the\s+journal\.?|"
    r"copyright\s+notice\.?|"
    r"call\s+for\s+papers\.?|"
    r"book\s+reviews?\.?|"
    r"full\s+text\.?|"
    r"download\.?|"
    r"pdf\.?|"
    r"front\s+matter\.?|"
    r"back\s+matter\.?|"
    r"reviewers\.?|"
    r"contents?|"
    r"layout\s+\d+|"
    r"untitled.*|"
    r"microsoft\s+word.*"
    r")$"
)

_PAGE_RANGE_ONLY_RE = re.compile(
    r"(?i)^(?:pp?\.?|pages?)\s*\d+\s*[-–—]\s*\d+\.?$"
)
_ISSN_ONLY_RE = re.compile(
    r"(?i)^(?:(?:[ep]-?)?issn\s*[:#]?\s*)?\d{4}[-–]\d{3}[\dx](?:\s*[/,;]\s*(?:(?:[ep]-?)?issn\s*[:#]?\s*)?\d{4}[-–]\d{3}[\dx])*\.?$"
)
_VOL_ISSUE_ONLY_RE = re.compile(
    r"(?i)^vol(?:ume|\.)?\s*(?:[ivxlcdm]+|\d+)\s*[,;/]?\s*(?:no\.?|num\.?|n[úu]m\.?|issue|broj)\s*\d+(?:\s*\(\d{4}\))?\.?$"
)
_ISSUE_NUMBER_YEAR_RE = re.compile(
    r"(?i)^[a-z0-9.:\-\s]{0,20}\b(?:number|no\.?|num\.?|n[úu]m\.?|issue)\s+\d{1,4}\s*[,(-]?\s*(?:19|20)\d{2}\)?\.?$"
)
_HTML_ENTITY_LEFTOVER_RE = re.compile(r"(?:&(?:#\d{2,5}|#x[0-9a-f]{2,4}|[a-z]{2,8});|\s&)$", re.I)
_NON_LATIN_SCRIPT_RE = re.compile(
    r"[\u0370-\u03FF\u0400-\u052F\u0590-\u05FF\u0600-\u06FF\u0900-\u097F\u0E00-\u0E7F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]"
)

_BAD_TITLE_PREFIX_RE = re.compile(
    r"(?i)^[.\s\uf000-\uf8ff*]*(?:"
    r"vol(?:ume)?\.?\s*(?:[ivxlcdm]+|\d+)|"
    r"volumen\s+\d+|"
    r"issue\s+\d+|"
    r"broj\s+\d+|"
    r"psihologijske\s+teme\s*,?\s*\d|"
    r"psychological\s+topics\s*,?\s*\d|"
    r"recepci[oó]n\s*:|"
    r"recibido\s*:|"
    r"received\s*:|"
    r"accepted\s*:|"
    r"aceptaci[oó]n\s*:|"
    r"original\s+article\s*\(|"
    r"research\s+article\s*\(|"
    r"review\s+article\s*\(|"
    r"ovaj\s+(?:je\s+)?rad\s+(?:je\s+)?(?:nastao|proizi[sš]ao)|"
    r"rad\s+je\s+nastao|"
    r"this\s+paper\s+was\s+written|"
    r"u\s+psiholingvistici\s+i\s+kognitivnoj|"
    r"kognitivni\s+i\s+neurodinami[cč]ki\s+aspekti.*šifra|"
    r"วัตถุประสงค์\s*:"
    r")"
)

_BAD_TITLE_CONTAINS_RE = re.compile(
    r"(?i)(?:"
    r"\buf02a\b|"
    r"[\uf000-\uf8ff]|"
    r"sv[eě]u[cč]ili[sš]te\s+u\s+zagrebu|"
    r"sveučilište\s+u\s+rijeci|"
    r"instytut\s+psychologii\s+stosowanej|"
    r"school\s+of\s+psychology\s+and\s+neuroscience|"
    r"odsjek\s+za\s+psihologiju|"
    r"^\s*fields\.\s+however|"
    r"^\s*studies\s+animal\s+behaviour"
    r")"
)

_MOJIBAKE_HINT_RE = re.compile(r"[ÃÂ][\x80-\xbf\u0152-\u02dc\u2013-\u203a\u20ac\u2122]")

_HONORIFIC_RE = re.compile(
    r"(?i)^(?:do[cç]\.?\s*dr\.?|dr\.?|dra\.?|prof\.?|profa\.?|professor|phd\.?|md\.?|lic\.?|mg\.?)\s+"
)

_NON_AUTHOR_EXACT = {
    "licencia cc by",
    "creative commons",
    "human afflictions",
    "experience in fantasy",
    "academic search complete",
    "originales y revisiones",
    "editorial",
    "unknown",
    "n/a",
    "none",
}

_NON_AUTHOR_CONTAINS_RE = re.compile(
    r"(?i)\b("
    r"licencia|license|cc\s+by|copyright|creative\s+commons|"
    r"all\s+rights\s+reserved|afflictions|university|department|"
    r"faculty|institute|journal|revista|editorial|"
    r"academic\s+search|scopus|psycinfo|scielo"
    r")\b"
)

_UMLAUT_MAP = str.maketrans({
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
})


def clean_display_text(value: Any) -> str:
    if value is None:
        return ""
    text = html_lib.unescape(str(value))
    text = text.replace("\u00a0", " ").replace("\u2009", " ").replace("\u200b", "").replace("\ufeff", "").replace("\xad", "")
    # Strip invisible bidi directional marks (e.g., U+200F seen in joned/52166 HTML title).
    text = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)
    text = re.sub(r"[\uf000-\uf8ff]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return repair_mojibake(text)


def repair_mojibake(value: str) -> str:
    """Conservatively fix UTF-8 mis-decoded as Latin-1 (e.g., 'BrÃ¼necke' -> 'Brünecke')."""
    if not value or not _MOJIBAKE_HINT_RE.search(value):
        return value
    try:
        repaired = value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value
    return repaired if len(repaired) < len(value) else value


def _looks_like_author_list_title(title: str) -> bool:
    """Detect titles that are actually a comma-separated list of author names
    (e.g., 'Clara Calia, Corinne Reid, Cristobal Guerra, Action Amos, ...')."""
    parts = [p.strip() for p in title.split(",") if p.strip()]
    if len(parts) < 4:
        return False
    name_like = 0
    for p in parts:
        toks = p.split()
        if 2 <= len(toks) <= 3 and all(t[:1].isupper() and t.replace("-", "").isalpha() for t in toks):
            name_like += 1
    return name_like >= len(parts) - 1


def is_bad_title(title: str | None) -> bool:
    """Return True when a title string is a journal header, volume label,
    correspondence/affiliation line, abstract fragment, author list, or empty."""
    cleaned = clean_display_text(title)
    if not cleaned or len(cleaned) < 8:
        return True
    if _BAD_TITLE_EXACT_RE.match(cleaned):
        return True
    if _PAGE_RANGE_ONLY_RE.match(cleaned):
        return True
    if _ISSN_ONLY_RE.match(cleaned):
        return True
    if _VOL_ISSUE_ONLY_RE.match(cleaned):
        return True
    if _ISSUE_NUMBER_YEAR_RE.match(cleaned):
        return True
    if _HTML_ENTITY_LEFTOVER_RE.search(cleaned):
        return True
    if _BAD_TITLE_PREFIX_RE.search(cleaned):
        return True
    if _BAD_TITLE_CONTAINS_RE.search(cleaned):
        return True
    if _looks_like_author_list_title(cleaned):
        return True
    # Pure page range or issue number
    if re.fullmatch(r"[\d\s\-–,().:/]+", cleaned):
        return True
    # Too many replacement characters indicates broken font encoding
    if cleaned.count("\ufffd") >= 2:
        return True
    return False


def _title_quality_score(title: str | None, source: str | None) -> float:
    cleaned = clean_display_text(title)
    if is_bad_title(cleaned):
        return -1.0
    score = 0.0
    src = (source or "").upper()
    # Prioritize accurate OJS structured HTML metadata when valid & clean.
    if src == "HTML_CITATION":
        score += 1.00
    elif src in {"HTML_DUBLIN_CORE", "JSON_LD"}:
        score += 0.94
    elif src == "PDF_LAYOUT":
        score += 0.88
    elif src == "PDF_OCR":
        score += 0.72
    elif src in {"PDF_METADATA", "HTML_OPEN_GRAPH"}:
        score += 0.65
    else:
        score += 0.50

    # Small bonuses/penalties for completeness & cleanliness.
    words = cleaned.split()
    if 4 <= len(words) <= 28:
        score += 0.08
    if cleaned.endswith(":"):
        score -= 0.10
    if cleaned.endswith("...") or cleaned.endswith("…"):
        score -= 0.12
    if cleaned.isupper() and len(cleaned) > 25:
        score -= 0.08
    if "\ufffd" in cleaned:
        score -= 0.25
    # Penalize titles ending abruptly on a preposition/article (truncated PDF title)
    if words and words[-1].casefold() in {"in", "of", "the", "and", "on", "to", "for", "with", "de", "la", "el", "en", "y"}:
        score -= 0.18
    return round(score, 4)


def select_best_title(
    html_title: str | None,
    html_source: str | None,
    pdf_title: str | None,
    pdf_source: str | None,
) -> tuple[str | None, str | None, list[str]]:
    """Resolve HTML vs PDF title using evidence & quality scoring.

    Prioritizes clean OJS HTML citation metadata; falls back to PDF layout/OCR
    when HTML is missing, invalid, or clearly weaker.
    """
    warnings: list[str] = []
    h_clean = clean_display_text(html_title)
    p_clean = clean_display_text(pdf_title)

    # Strip stray trailing ":" when it's an obvious artifact from OJS HTML tags
    if h_clean.endswith(":") and not h_clean.endswith(" :"):
        h_clean_norm = h_clean[:-1].strip()
    else:
        h_clean_norm = h_clean

    h_bad = is_bad_title(h_clean_norm)
    p_bad = is_bad_title(p_clean)

    if h_clean_norm and h_bad:
        warnings.append(f"Rejected unreliable HTML title: {h_clean_norm[:100]}")
    if p_clean and p_bad:
        warnings.append(f"Rejected unreliable PDF title: {p_clean[:100]}")

    h_score = _title_quality_score(h_clean_norm, html_source or "HTML_CITATION") if not h_bad else -1.0
    p_score = _title_quality_score(p_clean, pdf_source or "PDF_LAYOUT") if not p_bad else -1.0

    # If both valid and nearly identical, prefer the cleaner/HTML citation form.
    if not h_bad and not p_bad:
        sim = SequenceMatcher(None, h_clean_norm.casefold(), p_clean.casefold()).ratio()
        if sim < 0.85:
            warnings.append(
                f"HTML and PDF titles differ (sim={sim:.2f}): selected higher-scored source."
            )
        # Special guard: if HTML title contains a duplicated subtitle ("X : X")
        # or trailing preposition, prefer clean PDF title.
        if ":" in h_clean_norm:
            left, right = [s.strip().casefold() for s in h_clean_norm.split(":", 1)]
            if left and left == right:
                h_score -= 0.30
        if p_score > h_score:
            return p_clean, (pdf_source or "PDF_LAYOUT"), warnings
        return h_clean_norm, (html_source or "HTML_CITATION"), warnings

    if not h_bad:
        return h_clean_norm, (html_source or "HTML_CITATION"), warnings
    if not p_bad:
        return p_clean, (pdf_source or "PDF_LAYOUT"), warnings
    return None, None, warnings


# ---------------------------------------------------------------------
# Author validation, normalization, matching, and merging
# ---------------------------------------------------------------------

def _strip_honorific(name: str) -> str:
    return _HONORIFIC_RE.sub("", clean_display_text(name)).strip()


def _expand_spanish_abbrevs(name: str) -> str:
    # Expand common "Mª" / "Ma." -> "Maria" strictly for matching comparisons.
    return re.sub(r"\bM(?:ª|a\.)\s*", "Maria ", name)


def normalize_author_key(name: str, transliterate_umlauts: bool = True) -> str:
    """Canonical comparison key for an author name (preserves display separately).

    For Latin-script names, transliterates umlauts and folds diacritics to ASCII.
    For non-Latin scripts (Arabic, Thai, Cyrillic, Greek, CJK, etc.), preserves
    the script characters while normalizing punctuation and whitespace so valid
    multilingual authors are never dropped as empty keys.
    """
    raw = _strip_honorific(name)
    if _NON_LATIN_SCRIPT_RE.search(raw):
        text = raw.casefold()
        text = re.sub(r"[^\w\s\u0E00-\u0E7F\u0600-\u06FF\u0400-\u052F\u0370-\u03FF]", " ", text, flags=re.UNICODE)
        text = re.sub(r"\d+", " ", text)
        return re.sub(r"\s+", " ", text).strip()

    text = _expand_spanish_abbrevs(raw).casefold()
    if transliterate_umlauts:
        text = text.translate(_UMLAUT_MAP)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _compact_key(name: str) -> str:
    return normalize_author_key(name).replace(" ", "")


def is_valid_author_display_name(name: str | None) -> bool:
    """Reject license strings, title fragments, and obvious non-person entries."""
    cleaned = clean_display_text(name)
    if not cleaned or len(cleaned) < 2 or len(cleaned) > 100:
        return False
    key = normalize_author_key(cleaned)
    if not key or key in _NON_AUTHOR_EXACT:
        return False
    if _NON_AUTHOR_CONTAINS_RE.search(cleaned):
        return False
    if "@" in cleaned or "http" in cleaned.casefold() or "orcid" in cleaned.casefold():
        return False
    # Reject ALL-CAPS generic multi-word English phrases like "EXPERIENCE IN FANTASY"
    if cleaned.isupper():
        tokens = key.split()
        if any(t in {"in", "of", "the", "and", "for", "with", "experience", "fantasy", "research", "study", "analysis", "report", "review"} for t in tokens):
            return False
    return True


def _name_tokens(name: str) -> list[str]:
    return normalize_author_key(name).split()


def are_same_author(name_a: str, name_b: str) -> bool:
    """Conservatively determine whether two author strings refer to the same person.

    Never merges distinct people with different first names/initials (e.g.,
    'B. Atanasova' vs 'P. Atanasova' stay strictly separate).
    """
    ka = normalize_author_key(name_a)
    kb = normalize_author_key(name_b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True

    # Catch missing PDF spaces around particles: "Mónica Díazde Neira Hernando"
    # vs "Mónica Díaz de Neira Hernando".
    if _compact_key(name_a) == _compact_key(name_b):
        return True

    ta = _name_tokens(name_a)
    tb = _name_tokens(name_b)
    if not ta or not tb:
        return False

    # Reject if one is a single token unless the other starts with that exact first token
    # and we're careful — actually NEVER auto-merge single token blindly across unknown order;
    # handle single-token truncation via explicit caller position check!
    if len(ta) < 2 or len(tb) < 2:
        return False

    # Same surname (last token) required for partial/initial/middle-name matching.
    if ta[-1] != tb[-1]:
        return False

    # Case 1: One has an initial matching the other's first name (e.g., "B. Atanasova"
    # vs "Borislava Atanasova", "A. M. Dzhambov" vs "Angel Dzhambov").
    if len(ta[0]) == 1 and tb[0].startswith(ta[0]):
        return True
    if len(tb[0]) == 1 and ta[0].startswith(tb[0]):
        return True

    # Case 2: Same first name AND same surname, one includes a middle name/initial
    # (e.g., "Konstantin Korotkov" vs "Konstantin G. Korotkov", "Michael Scott" vs "Michael J. Scott").
    if ta[0] == tb[0]:
        return True

    # Case 3: One name is a strict contiguous token subsequence adding a leading given name
    # (e.g., "Davide Di Sarno" vs "Alfonso Davide Di Sarno").
    shorter, longer = (ta, tb) if len(ta) < len(tb) else (tb, ta)
    if len(shorter) >= 2 and longer[-len(shorter):] == shorter:
        return True

    # Case 4: Minor spelling/transliteration variant with same first name prefix
    # (e.g., "Yevgeny Ryaboy" vs "Yevgeny Raboy") when first token is identical.
    if SequenceMatcher(None, ta[0], tb[0]).ratio() >= 0.85 and ta[-1] == tb[-1]:
        return True

    # Case 5: Same first name with minor surname typo (e.g., "Ryaboy" vs "Raboy" checked below)
    return False


def are_same_author_at_same_position(name_a: str, name_b: str) -> bool:
    """Slightly more permissive check ONLY when two records share the exact same
    author position (e.g., HTML order 1 vs PDF order 1 for the same article)."""
    if are_same_author(name_a, name_b):
        return True
    ta = _name_tokens(name_a)
    tb = _name_tokens(name_b)
    if not ta or not tb:
        return False
    # Truncated single-token HTML author vs full PDF author at same order
    # (e.g., "Pedro" vs "Pedro Benedetti").
    if len(ta) == 1 and len(tb) >= 2 and tb[0] == ta[0]:
        return True
    if len(tb) == 1 and len(ta) >= 2 and ta[0] == tb[0]:
        return True
    # Minor spelling variant of surname or given name at same position
    # (e.g., "Enrichetta Spalletta" vs "Enrica Spalletta", "Yevgeny Ryaboy" vs "Yevgeny Raboy").
    if len(ta) >= 2 and len(tb) >= 2:
        if ta[-1] == tb[-1] and ta[0][:4] == tb[0][:4] and len(ta[0]) >= 4 and len(tb[0]) >= 4:
            return True
        if ta[0] == tb[0] and SequenceMatcher(None, ta[-1], tb[-1]).ratio() >= 0.82:
            return True
    return False


def _display_name_score(name: str, source: str | None = None) -> tuple:
    """Score display quality to pick the best representation of a merged author."""
    cleaned = clean_display_text(name)
    has_non_ascii = any(ord(ch) > 127 for ch in cleaned)
    is_all_caps = cleaned.isupper() and len(cleaned) > 4
    is_all_lower = cleaned.islower()
    has_proper_case = not is_all_caps and not is_all_lower
    tokens = cleaned.split()
    # Prefer full multi-token names with spaces over merged words like "Díazde"
    has_glued_particle = bool(re.search(r"[a-záéíóúñ]{4,}(?:de|del|la)\b", cleaned))
    # Prefer non-abbreviated first name (len > 2) over initial ("B.")
    first_expanded = len(tokens[0].strip(".")) > 2 if tokens else False
    src_rank = 2 if (source or "").upper() == "HTML_CITATION" else 1 if (source or "").upper() == "PDF_LAYOUT" else 0
    return (
        int(first_expanded),
        int(not has_glued_particle),
        int(has_proper_case),
        len(tokens),
        int(has_non_ascii),
        len(cleaned),
        src_rank,
    )


def choose_best_display_name(name_a: str, src_a: str | None, name_b: str, src_b: str | None) -> tuple[str, str | None]:
    sa = _display_name_score(name_a, src_a)
    sb = _display_name_score(name_b, src_b)
    if sb > sa:
        return clean_display_text(name_b), src_b
    return clean_display_text(name_a), src_a


def deduplicate_author_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge duplicate author dicts within ONE article without losing genuine authors.

    Preserves the strongest display name, best valid email (with highest
    evidence confidence), and reconstructs unique sequential ``author_order`` 1..N.
    """
    filtered = [
        dict(r) for r in (records or [])
        if is_valid_author_display_name(r.get("name"))
    ]
    if not filtered:
        return []

    # Sort primarily by author_order (if numeric), then prefer newer/PDF_LAYOUT records
    # so primary order is deterministic.
    def _order_key(r: dict[str, Any]) -> tuple:
        raw_order = r.get("author_order")
        try:
            ord_num = int(raw_order)
        except (TypeError, ValueError):
            ord_num = 9999
        src = (r.get("source") or "").upper()
        # Slightly prefer PDF_LAYOUT first when identical order
        src_pri = 0 if src == "PDF_LAYOUT" else 1 if src == "HTML_CITATION" else 2
        return (ord_num, src_pri, -len(clean_display_text(r.get("name"))))

    filtered.sort(key=_order_key)

    merged: list[dict[str, Any]] = []
    for rec in filtered:
        rec_name = clean_display_text(rec.get("name"))
        rec_src = rec.get("source")
        rec_order = rec.get("author_order")
        try:
            rec_order_int = int(rec_order)
        except (TypeError, ValueError):
            rec_order_int = None

        matched_target = None
        for existing in merged:
            ex_order = existing.get("_orig_order")
            same_pos = (rec_order_int is not None and ex_order is not None and rec_order_int == ex_order)
            if are_same_author(existing["name"], rec_name) or (
                same_pos and are_same_author_at_same_position(existing["name"], rec_name)
            ):
                matched_target = existing
                break

        if matched_target is None:
            new_entry = dict(rec)
            new_entry["name"] = rec_name
            new_entry["_orig_order"] = rec_order_int
            new_entry["_sources"] = [rec_src] if rec_src else []
            merged.append(new_entry)
        else:
            best_name, best_src = choose_best_display_name(
                matched_target["name"], matched_target.get("source"),
                rec_name, rec_src,
            )
            matched_target["name"] = best_name
            # Keep track of source preferring the one backing best_name / email
            if rec_src and rec_src not in matched_target["_sources"]:
                matched_target["_sources"].append(rec_src)
            matched_target["source"] = best_src or matched_target.get("source")

            # Merge email only if candidate is higher quality/confidence than existing
            ex_em = (matched_target.get("email") or "").strip().lower() or None
            rec_em = (rec.get("email") or "").strip().lower() or None
            ex_conf = float(matched_target.get("email_match_confidence") or 0.0)
            rec_conf = float(rec.get("email_match_confidence") or 0.0)
            if rec_em and not ex_em:
                matched_target["email"] = rec_em
                matched_target["email_match_confidence"] = rec.get("email_match_confidence")
                matched_target["email_match_source"] = rec.get("email_match_source")
            elif rec_em and ex_em and rec_em != ex_em:
                # Prefer email matching this author's own name tokens, then PDF
                # evidence over legacy HTML, then higher confidence.
                def _pair_strength(em: str, src: str | None, em_src: str | None, conf: float) -> tuple:
                    local = re.sub(r"[^a-z]", "", em.split("@", 1)[0])
                    toks = _name_tokens(matched_target["name"])
                    local_hit = int(any(len(t) >= 4 and t in local for t in toks))
                    is_pdf = int((src or "").upper() == "PDF_LAYOUT" or "pdf" in str(em_src or "").lower())
                    is_pdf_author = int((src or "").upper() == "PDF_LAYOUT")
                    return (local_hit, is_pdf_author, is_pdf, conf)

                ex_rank = _pair_strength(ex_em, matched_target.get("source"), matched_target.get("email_match_source"), ex_conf)
                rec_rank = _pair_strength(rec_em, rec_src, rec.get("email_match_source"), rec_conf)
                if rec_rank > ex_rank:
                    matched_target["email"] = rec_em
                    matched_target["email_match_confidence"] = rec.get("email_match_confidence")
                    matched_target["email_match_source"] = rec.get("email_match_source")

    # Enforce unique email-per-distinct-author inside the merged article:
    # if the same email ended up on two distinct authors, keep only the highest-confidence
    # (preferring PDF evidence over legacy HTML).
    email_owners: dict[str, list[dict[str, Any]]] = {}
    for entry in merged:
        em = (entry.get("email") or "").strip().lower()
        if em:
            email_owners.setdefault(em, []).append(entry)

    for em, owners in email_owners.items():
        if len(owners) <= 1:
            continue
        # Preserve legitimate shared correspondence emails when EVERY owner
        # carries explicit shared-correspondence evidence.
        if all(
            bool(e.get("shared_email_evidenced"))
            or str(e.get("email_match_source") or "").startswith("shared_correspondence")
            for e in owners
        ):
            continue

        def _owner_strength(e: dict[str, Any]) -> tuple:
            src_str = str(e.get("email_match_source") or "").lower()
            is_pdf = int("pdf" in src_str or (e.get("source") or "").upper() == "PDF_LAYOUT")
            # Bonus if author name matches email local part
            local = re.sub(r"[^a-z]", "", em.split("@", 1)[0])
            toks = _name_tokens(e["name"])
            local_hit = int(any(len(t) >= 4 and t in local for t in toks))
            conf = float(e.get("email_match_confidence") or 0.0)
            return (local_hit, is_pdf, conf)

        owners.sort(key=_owner_strength, reverse=True)
        for weaker in owners[1:]:
            weaker["email"] = None
            weaker["email_match_confidence"] = None
            weaker["email_match_source"] = None

    # Assign unique, sequential author_order 1..N and remove internal keys.
    for order_idx, entry in enumerate(merged, start=1):
        entry["author_order"] = order_idx
        entry.pop("_orig_order", None)
        entry.pop("_sources", None)
        existing_pub = [
            e.strip().lower()
            for e in (entry.get("published_emails") or [])
            if isinstance(e, str) and e.strip()
        ]
        if entry.get("email"):
            primary_em = entry["email"].strip().lower()
            entry["published_emails"] = list(dict.fromkeys([primary_em] + existing_pub))
        else:
            entry["published_emails"] = list(dict.fromkeys(existing_pub))

    return merged


def merge_html_and_pdf_authors(
    html_authors: list[str] | None,
    html_source: str | None,
    pdf_authors: list[str] | None,
    pdf_source: str | None,
) -> tuple[list[dict[str, Any]], str | None, list[str]]:
    """Merge HTML and PDF author lists into one deduplicated, ordered list."""
    warnings: list[str] = []
    h_clean = [clean_display_text(a) for a in (html_authors or []) if is_valid_author_display_name(a)]
    p_clean = [clean_display_text(a) for a in (pdf_authors or []) if is_valid_author_display_name(a)]

    if not h_clean and not p_clean:
        return [], None, warnings

    # Choose the more complete list as primary order backbone, then merge the other
    # to enrich display names (accents/middle names/truncated tokens) without duplicates.
    if p_clean and not h_clean:
        primary_src = pdf_source or "PDF_LAYOUT"
        records = [
            {"name": name, "author_order": i, "source": primary_src}
            for i, name in enumerate(p_clean, start=1)
        ]
        return deduplicate_author_records(records), primary_src, warnings

    if h_clean and not p_clean:
        primary_src = html_source or "HTML_CITATION"
        records = [
            {"name": name, "author_order": i, "source": primary_src}
            for i, name in enumerate(h_clean, start=1)
        ]
        return deduplicate_author_records(records), primary_src, warnings

    # Both lists exist: prefer PDF_LAYOUT as backbone unless HTML has strictly more
    # full multi-token names (never overwrite full PDF names with truncated HTML names!).
    h_all_full = all(len(a.split()) >= 2 for a in h_clean)
    if h_all_full and len(h_clean) > len(p_clean):
        primary_list, p_src = h_clean, (html_source or "HTML_CITATION")
        secondary_list, s_src = p_clean, (pdf_source or "PDF_LAYOUT")
    else:
        primary_list, p_src = p_clean, (pdf_source or "PDF_LAYOUT")
        secondary_list, s_src = h_clean, (html_source or "HTML_CITATION")

    merged_records: list[dict[str, Any]] = [
        {"name": name, "author_order": i, "source": p_src}
        for i, name in enumerate(primary_list, start=1)
    ]

    for s_idx, s_name in enumerate(secondary_list, start=1):
        matched = None
        for rec in merged_records:
            same_pos = (rec["author_order"] == s_idx)
            if are_same_author(rec["name"], s_name) or (same_pos and are_same_author_at_same_position(rec["name"], s_name)):
                matched = rec
                break
        if matched is not None:
            best_name, best_src = choose_best_display_name(matched["name"], matched["source"], s_name, s_src)
            matched["name"] = best_name
            matched["source"] = best_src
        else:
            # Avoid silently dropping a genuine missing co-author from the other source
            # (only append if same list lengths disagreed and it's a valid multi-token name).
            if len(s_name.split()) >= 2:
                merged_records.append({
                    "name": s_name,
                    "author_order": len(merged_records) + 1,
                    "source": s_src,
                })

    deduped = deduplicate_author_records(merged_records)
    if len(h_clean) != len(p_clean):
        warnings.append(
            f"HTML ({len(h_clean)}) and PDF ({len(p_clean)}) author counts differed; merged to {len(deduped)} unique authors."
        )
    overall_source = p_src
    return deduped, overall_source, warnings


def compute_extraction_confidences(
    title: str | None,
    title_source: str | None,
    html_title: str | None,
    pdf_title: str | None,
    authors: list[dict[str, Any]] | None,
    author_source: str | None,
    html_authors: list[str] | None,
    pdf_authors: list[str] | None,
    emails: list[str] | None,
    email_source: str | None,
) -> dict[str, Any]:
    """Compute independent, evidence-based confidence scores for title, authors,
    and emails plus HTML/PDF agreement diagnostics."""
    # --- Title confidence ---
    title_sim = None
    h_t = clean_display_text(html_title)
    p_t = clean_display_text(pdf_title)
    if h_t and p_t and not is_bad_title(h_t) and not is_bad_title(p_t):
        title_sim = round(SequenceMatcher(None, h_t.casefold(), p_t.casefold()).ratio(), 3)

    if not title or is_bad_title(title):
        title_conf = 0.0
    else:
        tsrc = (title_source or "").upper()
        base = {
            "HTML_CITATION": 0.92,
            "HTML_DUBLIN_CORE": 0.88,
            "JSON_LD": 0.88,
            "OJS3_DOM": 0.83,
            "OJS2_DOM": 0.81,
            "PDF_LAYOUT": 0.86,
            "PDF_OCR": 0.68,
            "PDF_METADATA": 0.62,
            "HTML_OPEN_GRAPH": 0.72,
        }.get(tsrc, 0.55)
        if title_sim is not None:
            if title_sim >= 0.90:
                base = min(0.99, base + 0.06)
            elif title_sim < 0.70:
                base = max(0.45, base - 0.14)
        title_conf = round(base, 3)

    # --- Author confidence ---
    author_list = authors or []
    h_a = [clean_display_text(a) for a in (html_authors or []) if is_valid_author_display_name(a)]
    p_a = [clean_display_text(a) for a in (pdf_authors or []) if is_valid_author_display_name(a)]
    author_agreement = None
    if h_a and p_a:
        matched_pairs = 0
        for ha in h_a:
            if any(are_same_author(ha, pa) for pa in p_a):
                matched_pairs += 1
        author_agreement = round(matched_pairs / max(len(h_a), len(p_a)), 3)

    if not author_list:
        author_conf = 0.0
    else:
        asrc = (author_source or "").upper()
        a_base = {
            "HTML_CITATION": 0.90,
            "PDF_LAYOUT": 0.88,
            "HTML_DUBLIN_CORE": 0.85,
            "JSON_LD": 0.85,
            "OJS3_DOM": 0.82,
            "OJS2_DOM": 0.80,
            "PDF_OCR": 0.65,
        }.get(asrc, 0.60)
        if author_agreement is not None:
            if author_agreement >= 0.99:
                a_base = min(0.99, a_base + 0.08)
            elif author_agreement >= 0.75:
                a_base = min(0.96, a_base + 0.04)
            elif author_agreement < 0.50:
                a_base = max(0.45, a_base - 0.12)
        author_conf = round(a_base, 3)

    # --- Email confidence ---
    matched_confs = [
        float(a["email_match_confidence"])
        for a in author_list
        if a.get("email") and a.get("email_match_confidence") is not None
    ]
    email_list = [e for e in (emails or []) if e]
    if matched_confs:
        email_conf = round(sum(matched_confs) / len(matched_confs), 3)
    elif email_list:
        esrc = str(email_source or "").lower()
        email_conf = 0.55 if "pdf" in esrc else 0.45
    else:
        email_conf = 0.0

    return {
        "title_confidence": title_conf,
        "author_confidence": author_conf,
        "email_confidence": email_conf,
        "html_pdf_agreement": {
            "title_similarity": title_sim,
            "author_overlap": author_agreement,
            "html_title_present": bool(h_t),
            "pdf_title_present": bool(p_t),
            "html_author_count": len(h_a),
            "pdf_author_count": len(p_a),
        },
    }
