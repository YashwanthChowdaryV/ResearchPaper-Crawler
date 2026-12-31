"""Optional OCR fallback for scanned, rotated, or badly encoded PDF pages.

Uses RapidOCR + ONNX Runtime lazily. PyMuPDF remains the primary extractor.
"""
from __future__ import annotations

from functools import lru_cache
import re
from typing import Any

import fitz

# Known safe email punctuation corruptions produced by OCR on dense 6-8pt footnotes.
_OCR_COMMA_TLD_RE = re.compile(
    r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+),([A-Za-z]{2,6})\b"
)
_OCR_SPACED_AT_RE = re.compile(
    r"(?<=[A-Za-z0-9._%+-])\s+@\s+(?=[A-Za-z0-9.-]+\.[A-Za-z]{2,12})"
)
_OCR_SPACED_DOT_RE = re.compile(
    r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+)[ \t]*\.[ \t]*([A-Za-z]{2,12})\b"
)


def is_text_usable(text: str) -> bool:
    """Reject empty, very short, or visibly corrupted PDF text layers."""
    value = (text or "").strip()
    if len(value) < 80:
        return False

    visible = [ch for ch in value if not ch.isspace()]
    if not visible:
        return False

    alpha = sum(ch.isalpha() for ch in visible)
    alnum = sum(ch.isalnum() for ch in visible)
    replacement = value.count("\ufffd")
    control = sum(ord(ch) < 32 and ch not in "\n\r\t" for ch in value)
    words = [w for w in value.split() if any(ch.isalpha() for ch in w)]

    alpha_ratio = alpha / len(visible)
    alnum_ratio = alnum / len(visible)
    replacement_ratio = replacement / len(value)
    control_ratio = control / len(value)

    # Academic text normally has a substantial alphabetic component. This
    # catches font-map gibberish even when the PDF reports thousands of chars.
    return (
        alpha_ratio >= 0.38
        and alnum_ratio >= 0.48
        and replacement_ratio < 0.02
        and control_ratio < 0.01
        and len(words) >= 8
    )


def classify_pdf_type(page_texts: list[dict[str, Any]]) -> str:
    """Classify a document into TEXT_BASED, IMAGE_BASED, MIXED, or EMPTY_OR_CORRUPT."""
    if not page_texts:
        return "EMPTY_OR_CORRUPT"
    usable_native = 0
    for pt in page_texts:
        native_len = pt.get("native_text_length")
        if pt.get("text_source") == "rapidocr":
            continue
        txt = pt.get("text") or ""
        if native_len is not None and native_len < 80:
            continue
        if is_text_usable(txt):
            usable_native += 1
    total = len(page_texts)
    if usable_native == total:
        return "TEXT_BASED"
    if usable_native == 0:
        return "IMAGE_BASED"
    return "MIXED"


def repair_ocr_email_artifacts(text: str) -> str:
    """Conservatively repair OCR punctuation glitches inside email tokens without inventing addresses."""
    if not text:
        return ""
    cleaned = text.replace("\u00a0", " ")
    cleaned = re.sub(r"(?i)\s*(?:\[\s*at\s*\]|\(\s*at\s*\))\s*", "@", cleaned)
    cleaned = _OCR_SPACED_AT_RE.sub("@", cleaned)
    cleaned = _OCR_SPACED_DOT_RE.sub(r"\1.\2", cleaned)
    cleaned = _OCR_COMMA_TLD_RE.sub(r"\1.\2", cleaned)
    return cleaned


def select_ocr_candidate_indices(num_pages: int, max_ocr_pages: int = 3) -> list[int]:
    """Select first front pages + last page (correspondence/footnotes) bounded by ``max_ocr_pages``."""
    if num_pages <= 0 or max_ocr_pages <= 0:
        return []
    ordered: list[int] = [0]
    if num_pages >= 2:
        ordered.append(1)
    if num_pages >= 3:
        ordered.append(num_pages - 1)
    # Include page 3 if space allows in case page 1 is a sparse cover.
    if num_pages >= 4 and len(ordered) < max_ocr_pages:
        ordered.insert(2, 2)
    seen: list[int] = []
    for idx in ordered:
        if 0 <= idx < num_pages and idx not in seen:
            seen.append(idx)
        if len(seen) >= max_ocr_pages:
            break
    return sorted(seen)


@lru_cache(maxsize=1)
def _get_engine():
    from rapidocr import RapidOCR
    return RapidOCR()


def ocr_page_with_layout(page: fitz.Page, dpi: int = 240) -> tuple[str, list[dict[str, Any]]]:
    """Render one PDF page (normalizing rotation) and return (text, layout_lines).

    Each layout line converts RapidOCR pixel bounding boxes into PDF points so
    layout-first title/author extraction can distinguish large scanned titles
    from smaller journal mastheads and author lines without heuristics.
    """
    import numpy as np

    engine = _get_engine()
    scale = dpi / 72.0
    # Honor page rotation metadata so rotated scanned pages render upright.
    matrix = fitz.Matrix(scale, scale)
    if getattr(page, "rotation", 0):
        matrix = matrix.prerotate(-int(page.rotation))
    pix = page.get_pixmap(
        matrix=matrix,
        colorspace=fitz.csRGB,
        alpha=False,
    )
    image = np.frombuffer(pix.samples, dtype=np.uint8)
    image = image.reshape(pix.height, pix.width, pix.n)
    output = engine(image)
    raw_txts = getattr(output, "txts", None) or ()
    raw_boxes = getattr(output, "boxes", None)
    if raw_boxes is None:
        raw_boxes = []

    text_lines: list[str] = []
    layout_lines: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_txts):
        line_txt = repair_ocr_email_artifacts(str(raw).strip())
        if not line_txt:
            continue
        text_lines.append(line_txt)
        if idx < len(raw_boxes) and raw_boxes[idx] is not None:
            pts = raw_boxes[idx]
            xs = [float(pt[0]) / scale for pt in pts]
            ys = [float(pt[1]) / scale for pt in pts]
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
            h_pt = max(y1 - y0, 4.0)
        else:
            x0, x1 = 50.0, 520.0
            y0 = 40.0 + idx * 14.0
            y1 = y0 + 12.0
            h_pt = 11.0
        layout_lines.append({
            "text": line_txt,
            "author_text": line_txt,
            "font_size": round(h_pt, 2),
            "max_font_size": round(h_pt, 2),
            "is_bold": False,
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "is_ocr": True,
        })

    layout_lines.sort(key=lambda ln: (ln["y0"], ln["x0"]))
    return "\n".join(text_lines), layout_lines


def ocr_page(page: fitz.Page, dpi: int = 240) -> str:
    """Render one PDF page (normalizing rotation) and return OCR text."""
    raw_text, _ = ocr_page_with_layout(page, dpi=dpi)
    return raw_text


def extract_page_texts(
    document: fitz.Document,
    dpi: int = 240,
    max_ocr_pages: int = 3,
) -> dict[str, Any]:
    """Return per-page text, PDF type, OCR diagnostics and page numbers using bounded OCR."""
    page_texts: list[dict[str, Any]] = []
    ocr_pages: list[int] = []
    warnings: list[str] = []
    ocr_available: bool | None = None

    num_pages = len(document)
    target_ocr_indices = set(select_ocr_candidate_indices(num_pages, max_ocr_pages=max_ocr_pages))

    for page_number, page in enumerate(document, start=1):
        idx = page_number - 1
        native_text = page.get_text("text", sort=True) or ""
        selected_text = native_text
        source = "pymupdf"

        if not is_text_usable(native_text) and idx in target_ocr_indices:
            try:
                ocr_text = ocr_page(page, dpi=dpi)
                ocr_available = True
                if len(ocr_text.strip()) > len(native_text.strip()) and ocr_text.strip():
                    selected_text = ocr_text
                    source = "rapidocr"
                    ocr_pages.append(page_number)
            except Exception as exc:
                if ocr_available is None:
                    ocr_available = False
                warnings.append(
                    f"OCR failed on page {page_number}: {type(exc).__name__}: {str(exc)[:180]}"
                )

        page_texts.append({
            "page": page_number,
            "text": selected_text,
            "native_text_length": len(native_text),
            "text_source": source,
        })

    return {
        "page_texts": page_texts,
        "pdf_type": classify_pdf_type(page_texts),
        "ocr_pages": ocr_pages,
        "ocr_attempted": bool(ocr_pages or warnings or ocr_available is not None),
        "ocr_available": ocr_available,
        "ocr_warnings": warnings,
    }
