"""Optional OCR fallback for scanned or badly encoded PDF pages.

Uses RapidOCR + ONNX Runtime lazily. PyMuPDF remains the primary extractor.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

import fitz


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


@lru_cache(maxsize=1)
def _get_engine():
    from rapidocr import RapidOCR
    return RapidOCR()


def ocr_page(page: fitz.Page, dpi: int = 190) -> str:
    """Render one PDF page and return recognized text, or raise on OCR errors."""
    import numpy as np

    engine = _get_engine()
    scale = dpi / 72.0
    pix = page.get_pixmap(
        matrix=fitz.Matrix(scale, scale),
        colorspace=fitz.csRGB,
        alpha=False,
    )
    image = np.frombuffer(pix.samples, dtype=np.uint8)
    image = image.reshape(pix.height, pix.width, pix.n)
    output = engine(image)
    lines = getattr(output, "txts", None) or ()
    return "\n".join(str(line).strip() for line in lines if str(line).strip())


def extract_page_texts(document: fitz.Document, dpi: int = 190) -> dict[str, Any]:
    """Return per-page text, OCR diagnostics and page numbers using OCR."""
    page_texts: list[dict[str, Any]] = []
    ocr_pages: list[int] = []
    warnings: list[str] = []
    ocr_available: bool | None = None

    for page_number, page in enumerate(document, start=1):
        native_text = page.get_text("text", sort=True) or ""
        selected_text = native_text
        source = "pymupdf"

        if not is_text_usable(native_text):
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
        "ocr_pages": ocr_pages,
        "ocr_attempted": bool(ocr_pages or warnings or ocr_available is not None),
        "ocr_available": ocr_available,
        "ocr_warnings": warnings,
    }
