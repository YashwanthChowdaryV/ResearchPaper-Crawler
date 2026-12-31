"""Optional OCR fallback for scanned, rotated, or badly encoded PDF pages.

Uses RapidOCR + ONNX Runtime lazily. PyMuPDF remains the primary extractor.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import re
import threading
import time
from typing import Any

import fitz

from app.config import settings

# Thread-safe lazy singleton for RapidOCR ONNX Runtime sessions so repeated
# calls reuse warm sessions without paying cold-init overhead per PDF.
_ENGINE_LOCK = threading.Lock()
_ENGINE_INSTANCE: Any = None
_OCR_EXECUTOR: ThreadPoolExecutor | None = None
_OCR_EXECUTOR_LOCK = threading.Lock()
_OCR_EXECUTION_SEM = threading.Semaphore(1)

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


def _get_engine():
    global _ENGINE_INSTANCE
    if _ENGINE_INSTANCE is not None:
        return _ENGINE_INSTANCE
    with _ENGINE_LOCK:
        if _ENGINE_INSTANCE is None:
            from rapidocr import RapidOCR
            _ENGINE_INSTANCE = RapidOCR()
    return _ENGINE_INSTANCE


def warm_ocr_engine() -> bool:
    """Pre-initialize the shared RapidOCR engine once for batch runs."""
    try:
        _get_engine()
        return True
    except Exception:
        return False


def _get_ocr_executor() -> ThreadPoolExecutor:
    global _OCR_EXECUTOR
    if _OCR_EXECUTOR is None:
        with _OCR_EXECUTOR_LOCK:
            if _OCR_EXECUTOR is None:
                _OCR_EXECUTOR = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="ocr-worker",
                )
    return _OCR_EXECUTOR


def compute_safe_ocr_scale(
    width_pt: float,
    height_pt: float,
    dpi: int | None = None,
    max_dimension: int | None = None,
    max_pixels: int | None = None,
) -> tuple[float, bool]:
    """Compute a memory-safe raster scale for a PDF page.

    Returns ``(scale, was_downscaled)``. Preserves full target DPI for normal
    academic pages while clamping oversized scans/posters so RAM and CPU stay bounded.
    """
    target_dpi = int(dpi if dpi is not None else settings.ocr_dpi)
    dim_cap = int(max_dimension if max_dimension is not None else settings.ocr_max_raster_dimension)
    pix_cap = int(max_pixels if max_pixels is not None else settings.ocr_max_pixels)

    w_pt = max(float(width_pt or 0.0), 1.0)
    h_pt = max(float(height_pt or 0.0), 1.0)
    scale = target_dpi / 72.0
    downscaled = False

    w_px = w_pt * scale
    h_px = h_pt * scale
    max_side = max(w_px, h_px)
    if dim_cap > 0 and max_side > dim_cap:
        scale *= dim_cap / max_side
        downscaled = True
        w_px = w_pt * scale
        h_px = h_pt * scale

    area = w_px * h_px
    if pix_cap > 0 and area > pix_cap:
        scale *= (pix_cap / area) ** 0.5
        downscaled = True

    return max(scale, 0.25), downscaled


def _run_engine_on_image(engine: Any, image: Any) -> Any:
    return engine(image)


def ocr_page_with_layout(
    page: fitz.Page,
    dpi: int | None = None,
    *,
    timeout_seconds: float | None = None,
    max_dimension: int | None = None,
    max_pixels: int | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Render one PDF page (rotation-aware, dimension-capped, timeout-bounded)
    and return ``(text, layout_lines)``.

    Each layout line converts RapidOCR pixel bounding boxes into PDF points so
    layout-first title/author extraction can distinguish large scanned titles
    from smaller journal mastheads and author lines without heuristics.
    """
    import numpy as np

    target_dpi = int(dpi if dpi is not None else settings.ocr_dpi)
    timeout_s = float(timeout_seconds if timeout_seconds is not None else settings.ocr_page_timeout_seconds)
    if timeout_s <= 0:
        raise TimeoutError("OCR timeout budget exhausted before page started.")

    rect = page.rect
    rotation = int(getattr(page, "rotation", 0) or 0)
    eff_w = float(rect.height if rotation % 180 else rect.width)
    eff_h = float(rect.width if rotation % 180 else rect.height)
    scale, _ = compute_safe_ocr_scale(
        eff_w,
        eff_h,
        dpi=target_dpi,
        max_dimension=max_dimension,
        max_pixels=max_pixels,
    )

    # Honor page rotation metadata so rotated scanned pages render upright.
    matrix = fitz.Matrix(scale, scale)
    if rotation:
        matrix = matrix.prerotate(-rotation)
    pix = page.get_pixmap(
        matrix=matrix,
        colorspace=fitz.csRGB,
        alpha=False,
    )
    image = np.frombuffer(pix.samples, dtype=np.uint8).copy()
    image = image.reshape(pix.height, pix.width, pix.n)
    # Free PyMuPDF pixmap buffer immediately to keep peak RSS low.
    del pix

    engine = _get_engine()
    t0 = time.monotonic()
    acquired = _OCR_EXECUTION_SEM.acquire(timeout=timeout_s)
    if not acquired:
        raise TimeoutError(f"OCR worker busy; exceeded {timeout_s:.1f}s wait budget.")
    remaining = max(0.05, timeout_s - (time.monotonic() - t0))

    def _task():
        try:
            return _run_engine_on_image(engine, image)
        finally:
            _OCR_EXECUTION_SEM.release()

    executor = _get_ocr_executor()
    future = executor.submit(_task)
    try:
        output = future.result(timeout=remaining)
    except FuturesTimeoutError as exc:
        future.cancel()
        raise TimeoutError(f"OCR page timed out after {timeout_s:.1f}s.") from exc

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


def ocr_page(
    page: fitz.Page,
    dpi: int | None = None,
    *,
    timeout_seconds: float | None = None,
    max_dimension: int | None = None,
    max_pixels: int | None = None,
) -> str:
    """Render one PDF page (normalizing rotation) and return OCR text."""
    raw_text, _ = ocr_page_with_layout(
        page,
        dpi=dpi,
        timeout_seconds=timeout_seconds,
        max_dimension=max_dimension,
        max_pixels=max_pixels,
    )
    return raw_text


def extract_page_texts(
    document: fitz.Document,
    dpi: int | None = None,
    max_ocr_pages: int = 3,
    *,
    page_timeout_seconds: float | None = None,
    pdf_timeout_seconds: float | None = None,
    max_dimension: int | None = None,
    max_pixels: int | None = None,
) -> dict[str, Any]:
    """Return per-page text, PDF type, OCR diagnostics and page numbers using bounded OCR."""
    page_texts: list[dict[str, Any]] = []
    ocr_pages: list[int] = []
    ocr_timed_out_pages: list[int] = []
    warnings: list[str] = []
    ocr_available: bool | None = None
    ocr_timed_out = False

    page_budget = float(page_timeout_seconds if page_timeout_seconds is not None else settings.ocr_page_timeout_seconds)
    pdf_budget = float(pdf_timeout_seconds if pdf_timeout_seconds is not None else settings.ocr_pdf_timeout_seconds)
    pdf_start = time.monotonic()

    num_pages = len(document)
    target_ocr_indices = set(select_ocr_candidate_indices(num_pages, max_ocr_pages=max_ocr_pages))

    for page_number, page in enumerate(document, start=1):
        idx = page_number - 1
        native_text = page.get_text("text", sort=True) or ""
        selected_text = native_text
        source = "pymupdf"

        if not is_text_usable(native_text) and idx in target_ocr_indices:
            if ocr_timed_out:
                warnings.append(f"OCR skipped on page {page_number}: prior PDF OCR timeout.")
            else:
                remaining_pdf = pdf_budget - (time.monotonic() - pdf_start)
                if remaining_pdf <= 0.1:
                    ocr_timed_out = True
                    ocr_timed_out_pages.append(page_number)
                    warnings.append(f"OCR_TIMEOUT: PDF OCR budget ({pdf_budget:.1f}s) exhausted before page {page_number}.")
                else:
                    effective_timeout = min(page_budget, remaining_pdf)
                    try:
                        ocr_text = ocr_page(
                            page,
                            dpi=dpi,
                            timeout_seconds=effective_timeout,
                            max_dimension=max_dimension,
                            max_pixels=max_pixels,
                        )
                        ocr_available = True
                        if len(ocr_text.strip()) > len(native_text.strip()) and ocr_text.strip():
                            selected_text = ocr_text
                            source = "rapidocr"
                            ocr_pages.append(page_number)
                    except TimeoutError as exc:
                        ocr_timed_out = True
                        ocr_timed_out_pages.append(page_number)
                        warnings.append(f"OCR_TIMEOUT on page {page_number}: {str(exc)[:180]}")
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
        "ocr_timed_out": ocr_timed_out,
        "ocr_timed_out_pages": ocr_timed_out_pages,
        "ocr_attempted": bool(ocr_pages or warnings or ocr_available is not None),
        "ocr_available": ocr_available,
        "ocr_elapsed_seconds": round(time.monotonic() - pdf_start, 3),
        "ocr_warnings": warnings,
    }
