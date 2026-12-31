"""Full-text & OCR enrichment resolver for the API-First Medical Literature Index Crawler.

Resolution order (stops early when rich metadata & emails are already obtained):
  1. JATS / structured XML (reuses ``app.publisher_metadata.parse_jats_xml``)
  2. Article HTML metadata (reuses ``app.publisher_metadata.extract_publisher_html_metadata``)
  3. Open-access PDF download & text layout extraction (reuses ``RepositoryPdfHandler`` &
     ``extract_pdf_metadata``)
  4. Selective RapidOCR fallback on scanned/image-based pages (reuses ``app.ocr_extractor``
     — ONLY first pages and ONLY when ``not is_text_usable``!)
"""
from __future__ import annotations

from pathlib import Path
import re
import time
from typing import Any

import fitz
import httpx

from app.api_metadata_normalizer import normalize_authors
from app.author_email_extractor import (
    build_author_email_records,
    extract_email_evidence_from_text,
    is_editorial_email,
    is_suspicious_email,
    is_valid_email_syntax,
)
from app.config import settings
from app.metadata_extractor import extract_pdf_metadata
from app.ocr_extractor import is_text_usable, ocr_page
from app.pdf_guard import run_pdf_task_async, run_pdf_task_sync
from app.publisher_metadata import extract_publisher_html_metadata, parse_jats_xml
from app.repository_pdf_handler import RepositoryPdfHandler


def apply_email_evidence(
    record: dict[str, Any],
    email_values: list[str],
    email_evidence: list[dict[str, Any]] | None = None,
    corresponding_author: str | None = None,
    corresponding_email: str | None = None,
    source: str = "fulltext",
) -> None:
    """Match discovered emails onto existing ordered authors while filtering editorial inboxes."""
    author_names = [a.get("name") for a in (record.get("authors") or []) if a.get("name")]
    built = build_author_email_records(
        author_values=author_names,
        email_values=email_values,
        email_evidence=email_evidence or [],
        corresponding_author=corresponding_author,
        corresponding_email=corresponding_email,
        source=source,
    )
    editorial_set = {e.lower() for e in (built.get("editorial_emails") or [])}
    matched_by_name = {
        a["name"]: a for a in (built.get("authors") or [])
        if a.get("email") and a["email"].lower() not in editorial_set
    }
    for a in (record.get("authors") or []):
        if not a.get("email"):
            hit = matched_by_name.get(a.get("name"))
            if hit:
                a["email"] = hit["email"]
                a["email_match_source"] = hit.get("email_match_source")
                a["email_match_confidence"] = hit.get("email_match_confidence")

    clean_emails = [e for e in (built.get("emails") or []) if e.lower() not in editorial_set]
    assigned = {a.get("email") for a in (record.get("authors") or []) if a.get("email")}
    record["emails"] = list(dict.fromkeys(list(record.get("emails") or []) + clean_emails))
    record["editorial_emails"] = list(dict.fromkeys(list(record.get("editorial_emails") or []) + list(built.get("editorial_emails") or [])))
    record["unassigned_emails"] = [e for e in record["emails"] if e not in assigned]


def enrich_from_jats_xml(record: dict[str, Any], xml_text: str, page_url: str = "") -> bool:
    if not xml_text or "<article" not in xml_text:
        return False
    jm = parse_jats_xml(xml_text, page_url=page_url)
    if not record.get("title") and jm.get("title"):
        record["title"] = jm["title"]
        record["title_source"] = "JATS_XML"
    if not record.get("authors") and jm.get("author_records"):
        record["authors"] = normalize_authors(jm["author_records"], "JATS_XML")
        record["author_source"] = "JATS_XML"
    elif jm.get("author_records") and len(jm["author_records"]) == len(record.get("authors") or []):
        for au, jau in zip(record["authors"], jm["author_records"]):
            if not au.get("email") and jau.get("email") and not is_editorial_email(jau["email"]):
                au["email"] = jau["email"]
                au["email_match_source"] = "JATS_XML"
                au["email_match_confidence"] = 0.99
            if not au.get("affiliations") and jau.get("affiliations"):
                au["affiliations"] = list(jau["affiliations"])
    if not record.get("abstract") and jm.get("abstract"):
        record["abstract"] = jm["abstract"]
    if not record.get("doi") and jm.get("doi"):
        record["doi"] = jm["doi"]
    for af in (jm.get("affiliations") or []):
        if af not in record["affiliations"]:
            record["affiliations"].append(af)
    xml_emails = list(jm.get("emails") or [])
    if jm.get("corresponding_email"):
        xml_emails.append(jm["corresponding_email"])
    if xml_emails:
        apply_email_evidence(
            record,
            email_values=xml_emails,
            corresponding_author=jm.get("corresponding_author"),
            corresponding_email=jm.get("corresponding_email"),
            source="JATS_XML",
        )
    record["extraction_status"] = "FULL_JATS_XML"
    record.setdefault("metadata_provenance", {})["fulltext_xml"] = "JATS_XML"
    return True


def enrich_from_html(record: dict[str, Any], html_text: str, page_url: str = "") -> bool:
    if not html_text:
        return False
    hm = extract_publisher_html_metadata(html_text, page_url)
    if not record.get("title") and hm.get("title"):
        record["title"] = hm["title"]
        record["title_source"] = hm.get("title_source") or "HTML_METADATA"
    if not record.get("authors") and hm.get("authors"):
        record["authors"] = normalize_authors(hm["authors"], hm.get("author_source") or "HTML_METADATA")
        record["author_source"] = hm.get("author_source") or "HTML_METADATA"
    if not record.get("doi") and hm.get("doi"):
        record["doi"] = hm["doi"]
    if not record.get("abstract") and hm.get("abstract"):
        record["abstract"] = hm["abstract"]
    if not record.get("pdf_url") and hm.get("pdf_url"):
        record["pdf_url"] = hm["pdf_url"]
    if hm.get("emails"):
        ev = extract_email_evidence_from_text(html_text[:30000], source="html")
        apply_email_evidence(record, list(hm["emails"]), ev, source="HTML_METADATA")
    return bool(hm.get("title") or hm.get("authors") or hm.get("emails"))


def enrich_from_local_pdf(
    record: dict[str, Any],
    pdf_path: Path | str,
    pdf_url: str | None = None,
    enable_ocr: bool = True,
    max_ocr_pages: int = 2,
) -> dict[str, Any]:
    """Extract PDF metadata preserving real PDF_OCR provenance without double-running OCR."""
    p = Path(pdf_path)
    pm = run_pdf_task_sync(
        extract_pdf_metadata,
        p,
        pdf_url=pdf_url,
        timeout=float(settings.pdf_processing_timeout_seconds),
    )
    pm_sources = pm.get("metadata_sources") or {}
    pdf_title_src = pm_sources.get("title") or ("PDF_OCR" if pm.get("ocr_pages") else "PDF_LAYOUT")
    pdf_author_src = pm_sources.get("authors") or ("PDF_OCR" if pm.get("ocr_pages") else "PDF_LAYOUT")
    ocr_pages_done = list(pm.get("ocr_pages") or [])

    api_title = (record.get("title") or "").strip()
    pdf_title = (pm.get("title") or "").strip()
    title_match: bool | None = None
    if api_title and pdf_title:
        ta = set(re.findall(r"[a-z0-9]{3,}", api_title.lower()))
        tp = set(re.findall(r"[a-z0-9]{3,}", pdf_title.lower()))
        title_match = bool(ta and tp and (len(ta & tp) / max(1, min(len(ta), len(tp)))) >= 0.6)

    if not record.get("title") and pm.get("title"):
        record["title"] = pm["title"]
        record["title_source"] = pdf_title_src
    if not record.get("authors") and pm.get("authors"):
        record["authors"] = normalize_authors(pm["authors"], pdf_author_src)
        record["author_source"] = pdf_author_src
    if not record.get("doi") and pm.get("doi"):
        record["doi"] = pm["doi"]
    if pm.get("emails"):
        apply_email_evidence(
            record,
            email_values=list(pm["emails"]),
            email_evidence=pm.get("email_evidence") or [],
            corresponding_author=pm.get("corresponding_author"),
            corresponding_email=pm.get("corresponding_email"),
            source="PDF_OCR" if ocr_pages_done else "PDF_CONTEXT",
        )

    # Selective OCR ONLY if extract_pdf_metadata did NOT already OCR AND data is still incomplete.
    # Always enforces per-page and per-PDF OCR deadlines (never unbounded).
    ocr_timed_out = bool(pm.get("ocr_timed_out"))
    if (
        enable_ocr
        and not ocr_pages_done
        and not ocr_timed_out
        and (not record.get("title") or not record.get("authors") or not record.get("emails"))
    ):
        page_budget = float(settings.ocr_page_timeout_seconds)
        pdf_budget = float(settings.ocr_pdf_timeout_seconds)
        ocr_start = time.monotonic()
        try:
            with fitz.open(p) as doc:
                ocr_texts: list[str] = []
                for idx in range(min(len(doc), max(1, max_ocr_pages))):
                    remaining_pdf = pdf_budget - (time.monotonic() - ocr_start)
                    if remaining_pdf <= 0.1:
                        ocr_timed_out = True
                        record.setdefault("metadata_provenance", {})["ocr_warning"] = (
                            f"OCR_TIMEOUT: PDF OCR budget ({pdf_budget:.1f}s) exhausted before page {idx + 1}"
                        )
                        break
                    page = doc[idx]
                    native = page.get_text("text", sort=True) or ""
                    if is_text_usable(native):
                        continue
                    effective_timeout = min(page_budget, remaining_pdf)
                    try:
                        txt = ocr_page(
                            page,
                            dpi=int(getattr(settings, "ocr_dpi", 240)),
                            timeout_seconds=effective_timeout,
                            max_dimension=int(getattr(settings, "ocr_max_raster_dimension", 2400)),
                            max_pixels=int(getattr(settings, "ocr_max_pixels", 4_500_000)),
                        )
                    except TimeoutError as tex:
                        ocr_timed_out = True
                        record.setdefault("metadata_provenance", {})["ocr_warning"] = (
                            f"OCR_TIMEOUT on page {idx + 1}: {str(tex)[:140]}"
                        )
                        break
                    if txt and txt.strip():
                        ocr_pages_done.append(idx + 1)
                        ocr_texts.append(txt)
                if ocr_texts:
                    joined = "\n\n".join(ocr_texts)
                    ev = extract_email_evidence_from_text(joined, source="rapidocr", page_number=ocr_pages_done[0])
                    clean_ev = [
                        e for e in ev
                        if is_valid_email_syntax(e.get("email") or "") and not is_suspicious_email(e.get("email") or "")
                    ]
                    if clean_ev:
                        apply_email_evidence(
                            record,
                            email_values=[e["email"] for e in clean_ev],
                            email_evidence=clean_ev,
                            source="PDF_OCR",
                        )
        except Exception as exc:
            record.setdefault("metadata_provenance", {})["ocr_warning"] = f"{type(exc).__name__}: {str(exc)[:140]}"

    if p.is_file():
        record["pdf_downloaded"] = True
        record["local_pdf_path"] = str(p)
        record.setdefault("pdf_info", {})["local_path"] = str(p)
        record["pdf_info"].setdefault("final_url", pdf_url or record.get("pdf_url"))
        record["pdf_info"].setdefault("size_bytes", p.stat().st_size)

    if ocr_pages_done:
        record["ocr_pages"] = ocr_pages_done
        record.setdefault("metadata_provenance", {})["ocr_pages"] = ocr_pages_done
    if ocr_timed_out:
        record["ocr_timed_out"] = True

    record["pdf_verification"] = {
        "pdf_type": pm.get("pdf_type") or "UNKNOWN",
        "ocr_pages": ocr_pages_done,
        "pdf_title_source": pdf_title_src if pdf_title else None,
        "pdf_author_source": pdf_author_src if pm.get("authors") else None,
        "pdf_title_matches_api": title_match,
    }

    if record.get("extraction_status") != "FULL_JATS_XML":
        record["extraction_status"] = "FULL_PDF_OCR" if ocr_pages_done else "FULL_PDF"
    elif ocr_pages_done:
        record["extraction_status"] = "FULL_JATS_AND_OCR"
    return {"ocr_pages": ocr_pages_done, "pdf_emails_found": len(pm.get("emails") or []), "pdf_type": pm.get("pdf_type")}


class ApiFullTextResolver:
    """Downloads permitted XML/HTML/PDF resources and enriches normalized API records."""

    def __init__(self, pdf_dir: Path | str, timeout_seconds: float = 25.0):
        self.pdf_handler = RepositoryPdfHandler(pdf_dir, timeout_seconds=timeout_seconds)

    async def enrich(
        self,
        client: httpx.AsyncClient,
        record: dict[str, Any],
        download_pdfs: bool = True,
        enable_ocr: bool = True,
    ) -> None:
        # 1. Structured JATS/XML (highest fidelity, zero OCR needed).
        xml_url = record.get("xml_url")
        xml_ok = False
        if xml_url:
            try:
                r = await client.get(xml_url, timeout=12.0)
                if r.status_code == 200 and "<article" in (r.text or ""):
                    xml_ok = enrich_from_jats_xml(record, r.text, page_url=record.get("article_url") or xml_url)
            except Exception:
                pass
        # Fallback: NCBI EFetch db=pmc JATS XML when Europe PMC fullTextXML times out or fails.
        if not xml_ok and xml_url:
            m_pmc = re.search(r"PMC(\d+)", xml_url, re.I)
            if m_pmc:
                ef_url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc&id={m_pmc.group(1)}&retmode=xml"
                try:
                    r2 = await client.get(ef_url, timeout=15.0)
                    if r2.status_code == 200 and "<article" in (r2.text or ""):
                        xml_ok = enrich_from_jats_xml(record, r2.text, page_url=record.get("article_url") or ef_url)
                except Exception:
                    pass

        # 2. If still missing emails or PDF link (and JATS XML didn't already give emails), check public HTML.
        art_url = record.get("fulltext_url") or record.get("article_url")
        if art_url and not (xml_ok and record.get("emails")) and (not record.get("emails") or not record.get("pdf_url")):
            try:
                r = await client.get(art_url, timeout=15.0)
                if r.status_code == 200 and "text/html" in (r.headers.get("content-type") or "").lower():
                    enrich_from_html(record, r.text, page_url=str(r.url))
            except Exception:
                pass

        # 3. Permitted direct OA PDF + text layout + selective OCR fallback.
        #    Skip redundant PDF download when JATS XML already supplied verified emails & title/authors.
        need_pdf = not (xml_ok and record.get("title") and record.get("authors") and record.get("emails"))
        if download_pdfs and need_pdf and record.get("pdf_url"):
            info = await self.pdf_handler.download_and_validate(client, record["pdf_url"], extract_text_meta=False)
            if info.get("pdf_signature_valid") and info.get("local_path"):
                local_path = str(info["local_path"])
                record["pdf_downloaded"] = True
                record["local_pdf_path"] = local_path
                record["pdf_info"] = {
                    "local_path": local_path,
                    "final_url": info.get("final_url") or record["pdf_url"],
                    "sha256": info.get("sha256"),
                    "size_bytes": info.get("size_bytes") or info.get("file_size") or 0,
                    "duplicate_skipped": bool(info.get("duplicate_skipped")),
                }
                try:
                    await run_pdf_task_async(
                        enrich_from_local_pdf,
                        record,
                        local_path,
                        pdf_url=record["pdf_url"],
                        enable_ocr=enable_ocr,
                        timeout=float(settings.pdf_processing_timeout_seconds),
                    )
                except TimeoutError as exc:
                    record["pdf_processing_timed_out"] = True
                    record.setdefault("metadata_provenance", {})["pdf_timeout"] = (
                        f"PDF_PROCESSING_TIMEOUT: {str(exc)[:160]}"
                    )
            elif info.get("failure_reason"):
                record.setdefault("metadata_provenance", {})["pdf_download_failure"] = info["failure_reason"]
