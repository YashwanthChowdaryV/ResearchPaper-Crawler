"""Reusable publisher metadata extraction (HTML, JATS XML, embedded JSON).

Reuses the existing branch modules directly:
  - ``app.html_metadata_extractor.extract_html_metadata``, ``normalize_doi``, ``normalize_orcid``
  - ``app.author_email_extractor.EMAIL_RE``, ``normalize_email``

Never modifies or duplicates PDF/OCR/email-matching internals.
"""
from __future__ import annotations

import html as html_lib
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.author_email_extractor import EMAIL_RE, normalize_email
from app.html_metadata_extractor import extract_html_metadata, normalize_doi, normalize_orcid

_EDITORIAL_LOCALS = {
    "editor", "editors", "editorial", "editorinchief", "chiefeditor",
    "managingeditor", "support", "info", "contact", "admin", "webmaster",
    "office", "editorialoffice", "journal", "journals", "noreply", "no-reply",
    "permissions", "subscriptions", "sales", "marketing", "press", "media",
    "submissions", "submission", "manuscripts", "copyright", "customercare",
    "service", "services", "publisher", "publishing", "production",
}

_BAD_TITLE_RE = re.compile(
    r"(?i)^(?:editorial|table of contents|author guidelines|instructions for authors|"
    r"copyright notice|about the journal|book review|full text|pdf|download|"
    r"untitled.*|just a moment\.\.\.|error\s+\d+.*)$"
)


def clean_display_text(value: Any) -> str:
    if value is None:
        return ""
    text = html_lib.unescape(str(value))
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "").replace("\xad", "")
    text = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def is_bad_title(title: str | None) -> bool:
    cleaned = clean_display_text(title)
    if not cleaned or len(cleaned) < 8:
        return True
    if _BAD_TITLE_RE.match(cleaned):
        return True
    if re.fullmatch(r"[\d\s\-–,().:/]+", cleaned):
        return True
    return False


def is_valid_author_name(name: str | None) -> bool:
    cleaned = clean_display_text(name)
    if not cleaned or len(cleaned) < 2 or len(cleaned) > 100:
        return False
    low = cleaned.casefold()
    if "@" in low or "http" in low or "orcid" in low:
        return False
    if re.search(r"\b(university|department|faculty|institute|journal|editorial|copyright|license)\b", low):
        return False
    return True


def normalize_author_key(name: str | None) -> str:
    cleaned = clean_display_text(name).casefold()
    if re.search(r"[\u0370-\u03FF\u0400-\u052F\u0600-\u06FF\u0E00-\u0E7F\u4E00-\u9FFF]", cleaned):
        return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", cleaned, flags=re.UNICODE)).strip()
    nfkd = unicodedata.normalize("NFKD", cleaned)
    ascii_str = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", ascii_str)).strip()


def is_editorial_email(email: str | None) -> bool:
    norm = normalize_email(email or "")
    if "@" not in norm:
        return False
    local = norm.split("@", 1)[0].casefold()
    return local in _EDITORIAL_LOCALS or local.startswith(("editor-", "editor.", "editorial-", "noreply", "no-reply", "support-"))


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _elem_text(elem: ET.Element | None) -> str:
    return clean_display_text("".join(elem.itertext())) if elem is not None else ""


def _unique_clean(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for val in values:
        cleaned = clean_display_text(val)
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def _empty_result(source: str, page_url: str) -> dict[str, Any]:
    return {
        "article_url": page_url,
        "title": None,
        "doi": None,
        "authors": [],
        "author_records": [],
        "affiliations": [],
        "corresponding_author": None,
        "corresponding_email": None,
        "emails": [],
        "editorial_emails": [],
        "orcid_ids": [],
        "abstract": None,
        "publication_date": None,
        "publication_year": None,
        "keywords": [],
        "journal": None,
        "publisher": None,
        "pdf_url": None,
        "xml_url": None,
        "fields": {},
        "extraction_source": source,
        "warnings": [],
    }


def _put_field(fields: dict[str, Any], name: str, value: Any, source: str, confidence: float, detail: str) -> None:
    if value is None or value == "" or value == []:
        return
    fields[name] = {
        "value": value,
        "source": source,
        "confidence": round(confidence, 3),
        "evidence": value,
        "evidence_detail": detail,
    }


def parse_jats_xml(xml_text: str, page_url: str = "") -> dict[str, Any]:
    """Parse JATS/NLM article XML (Frontiers, Pensoft/ARPHA, PLOS, etc.)."""
    res = _empty_result("JATS_XML", page_url)
    if not xml_text or not xml_text.strip():
        res["warnings"].append("Empty JATS XML content.")
        return res

    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError as exc:
        res["warnings"].append(f"JATS XML parse error: {exc}")
        return res

    fields: dict[str, Any] = {}
    article_meta = next((el for el in root.iter() if _local_tag(el.tag) == "article-meta"), None)
    journal_meta = next((el for el in root.iter() if _local_tag(el.tag) == "journal-meta"), None)

    if journal_meta is not None:
        jt = _elem_text(next((el for el in journal_meta.iter() if _local_tag(el.tag) == "journal-title"), None))
        if jt:
            res["journal"] = jt
            _put_field(fields, "journal", jt, "JATS_XML", 0.99, "jats:journal-title")
        pt = _elem_text(next((el for el in journal_meta.iter() if _local_tag(el.tag) == "publisher-name"), None))
        if pt:
            res["publisher"] = pt
            _put_field(fields, "publisher", pt, "JATS_XML", 0.99, "jats:publisher-name")

    if article_meta is None:
        res["warnings"].append("No <article-meta> element found in JATS XML.")
        res["fields"] = fields
        return res

    title_text = _elem_text(next((el for el in article_meta.iter() if _local_tag(el.tag) == "article-title"), None))
    if title_text and not is_bad_title(title_text):
        res["title"] = title_text
        _put_field(fields, "title", title_text, "JATS_XML", 0.99, "jats:article-title")

    for aid in article_meta.iter():
        if _local_tag(aid.tag) == "article-id" and (aid.attrib.get("pub-id-type") or "").lower() == "doi":
            doi = normalize_doi(_elem_text(aid))
            if doi:
                res["doi"] = doi
                _put_field(fields, "doi", doi, "JATS_XML", 0.99, "jats:article-id[@pub-id-type='doi']")
                break

    aff_map: dict[str, str] = {}
    all_affs: list[str] = []
    for el in article_meta.iter():
        if _local_tag(el.tag) == "aff":
            aff_id = el.attrib.get("id") or ""
            aff_text = clean_display_text(" ".join(el.itertext()))
            label_el = next((c for c in el if _local_tag(c.tag) == "label"), None)
            if label_el is not None:
                lbl = _elem_text(label_el)
                if lbl and aff_text.startswith(lbl):
                    aff_text = aff_text[len(lbl):].strip(" ,;.")
            if aff_text:
                all_affs.append(aff_text)
                if aff_id:
                    aff_map[aff_id] = aff_text

    corresp_emails: dict[str, list[str]] = {}
    all_emails: list[str] = []
    editorial_emails: list[str] = []
    for el in article_meta.iter():
        if _local_tag(el.tag) == "corresp":
            cid = el.attrib.get("id") or ""
            found_in_cid: list[str] = []
            for raw_em in EMAIL_RE.findall(_elem_text(el)):
                em = normalize_email(raw_em)
                if not em:
                    continue
                if is_editorial_email(em):
                    editorial_emails.append(em)
                    continue
                all_emails.append(em)
                found_in_cid.append(em)
            if cid and found_in_cid:
                corresp_emails.setdefault(cid, [])
                for em in found_in_cid:
                    if em not in corresp_emails[cid]:
                        corresp_emails[cid].append(em)

    def _match_shared_corresp_email(author_name: str, emails_in_cid: list[str]) -> str | None:
        """Assign an email from a shared <corresp> ONLY when unique or supported by author name tokens."""
        if not emails_in_cid:
            return None
        if len(emails_in_cid) == 1:
            return emails_in_cid[0]
        tokens = [
            re.sub(r"[^a-z]", "", t.lower())
            for t in author_name.split()
        ]
        surname_tok = tokens[-1] if tokens else ""
        given_tok = tokens[0] if len(tokens) >= 2 else ""
        # Match strictly on surname (>=4 chars) inside email local part to prevent Eichinger -> eichlseder mismatches.
        best_em = None
        best_score = 0
        for em in emails_in_cid:
            local = re.sub(r"[^a-z]", "", em.split("@", 1)[0].lower())
            score = 0
            if surname_tok and len(surname_tok) >= 4 and surname_tok in local:
                score += 10
            if given_tok and len(given_tok) >= 4 and given_tok in local:
                score += 4
            if score > best_score:
                best_score = score
                best_em = em
        return best_em if best_score >= 10 else None

    author_names: list[str] = []
    author_records: list[dict[str, Any]] = []
    orcids: list[str] = []
    for contrib in article_meta.iter():
        if _local_tag(contrib.tag) != "contrib":
            continue
        ctype = (contrib.attrib.get("contrib-type") or "").lower()
        if ctype and ctype != "author":
            continue
        given = _elem_text(next((el for el in contrib.iter() if _local_tag(el.tag) == "given-names"), None))
        surname = _elem_text(next((el for el in contrib.iter() if _local_tag(el.tag) == "surname"), None))
        collab = _elem_text(next((el for el in contrib.iter() if _local_tag(el.tag) == "collab"), None))
        name = f"{given} {surname}" if (given and surname) else (surname or given or collab)
        if not name or not is_valid_author_name(name):
            continue

        order = len(author_names) + 1
        author_names.append(name)

        auth_affs: list[str] = []
        auth_emails: list[str] = []
        is_corresp = (contrib.attrib.get("corresp") or "").lower() == "yes"
        for xref in contrib.iter():
            if _local_tag(xref.tag) != "xref":
                continue
            ref_type = (xref.attrib.get("ref-type") or "").lower()
            rid = (xref.attrib.get("rid") or "").strip()
            for token in rid.split():
                if ref_type == "aff" and token in aff_map:
                    auth_affs.append(aff_map[token])
                if ref_type == "corresp":
                    is_corresp = True
                    if token in corresp_emails:
                        matched_em = _match_shared_corresp_email(name, corresp_emails[token])
                        if matched_em:
                            auth_emails.append(matched_em)

        for em_el in contrib.iter():
            if _local_tag(em_el.tag) == "email":
                for raw_em in EMAIL_RE.findall(_elem_text(em_el)):
                    em = normalize_email(raw_em)
                    if not em:
                        continue
                    if is_editorial_email(em):
                        editorial_emails.append(em)
                        continue
                    auth_emails.append(em)
                    all_emails.append(em)

        for cid_el in contrib.iter():
            if _local_tag(cid_el.tag) == "contrib-id":
                orcid = normalize_orcid(_elem_text(cid_el))
                if orcid:
                    orcids.append(orcid)

        auth_emails = _unique_clean(auth_emails)
        primary_em = auth_emails[0] if auth_emails else None
        if is_corresp and not res["corresponding_author"]:
            res["corresponding_author"] = name
            if primary_em:
                res["corresponding_email"] = primary_em

        author_records.append({
            "name": name,
            "author_order": order,
            "source": "JATS_XML",
            "affiliations": _unique_clean(auth_affs),
            "email": primary_em,
            "published_emails": auth_emails,
            "email_match_source": "jats_xml_contrib" if primary_em else None,
            "email_match_confidence": 0.99 if primary_em else None,
            "is_corresponding": is_corresp,
        })

    if not res["corresponding_email"] and corresp_emails:
        res["corresponding_email"] = next(iter(corresp_emails.values()))

    for pd_el in article_meta.iter():
        if _local_tag(pd_el.tag) == "pub-date":
            y = _elem_text(next((c for c in pd_el if _local_tag(c.tag) == "year"), None))
            m = _elem_text(next((c for c in pd_el if _local_tag(c.tag) == "month"), None))
            d = _elem_text(next((c for c in pd_el if _local_tag(c.tag) == "day"), None))
            if y and y.isdigit():
                pub_date = "-".join(p.zfill(2) if i > 0 else p for i, p in enumerate([p for p in (y, m, d) if p]))
                res["publication_date"] = pub_date
                res["publication_year"] = int(y)
                _put_field(fields, "publication_date", pub_date, "JATS_XML", 0.99, "jats:pub-date")
                _put_field(fields, "publication_year", int(y), "JATS_XML", 0.99, "jats:pub-date/year")
                break

    abs_text = _elem_text(next((el for el in article_meta.iter() if _local_tag(el.tag) == "abstract"), None))
    if len(abs_text) >= 20:
        res["abstract"] = abs_text
        _put_field(fields, "abstract", abs_text, "JATS_XML", 0.99, "jats:abstract")

    kws = _unique_clean([_elem_text(el) for el in article_meta.iter() if _local_tag(el.tag) == "kwd"])
    if kws:
        res["keywords"] = kws
        _put_field(fields, "keywords", kws, "JATS_XML", 0.99, "jats:kwd")

    res["authors"] = author_names
    res["author_records"] = author_records
    res["affiliations"] = _unique_clean(all_affs)
    res["emails"] = _unique_clean(all_emails)
    res["editorial_emails"] = _unique_clean(editorial_emails)
    res["orcid_ids"] = _unique_clean(orcids)

    _put_field(fields, "authors", author_names, "JATS_XML", 0.99, "jats:contrib[@contrib-type='author']")
    _put_field(fields, "affiliations", res["affiliations"], "JATS_XML", 0.98, "jats:aff")
    _put_field(fields, "emails", res["emails"], "JATS_XML", 0.98, "jats:corresp|jats:email")
    _put_field(fields, "orcid_ids", res["orcid_ids"], "JATS_XML", 0.99, "jats:contrib-id")
    res["fields"] = fields
    return res


def extract_embedded_json_metadata(html_text: str, page_url: str = "") -> dict[str, Any]:
    """Extract structured article metadata from ``__NEXT_DATA__`` or JSON script blocks."""
    res = _empty_result("EMBEDDED_JSON", page_url)
    if not html_text:
        return res

    soup = BeautifulSoup(html_text, "lxml")
    payloads: list[Any] = []
    next_script = soup.find("script", id="__NEXT_DATA__")
    if next_script and (next_script.string or next_script.get_text()):
        try:
            payloads.append(json.loads(next_script.string or next_script.get_text()))
        except json.JSONDecodeError:
            pass
    for script in soup.select('script[type="application/json"], script[data-nuxt-data]'):
        raw = (script.string or script.get_text() or "").strip()
        if raw.startswith(("{", "[")) and len(raw) < 2_000_000:
            try:
                payloads.append(json.loads(raw))
            except json.JSONDecodeError:
                pass

    def _walk(node: Any):
        if isinstance(node, dict):
            yield node
            for v in node.values():
                yield from _walk(v)
        elif isinstance(node, list):
            for i in node:
                yield from _walk(i)

    fields: dict[str, Any] = {}
    for root in payloads:
        for obj in _walk(root):
            if not res["doi"] and obj.get("doi"):
                doi = normalize_doi(str(obj.get("doi")))
                if doi:
                    res["doi"] = doi
                    _put_field(fields, "doi", doi, "EMBEDDED_JSON", 0.90, "embedded_json.doi")
            if not res["title"]:
                cand = obj.get("articleTitle") or obj.get("headline") or (obj.get("title") if obj.get("doi") or obj.get("authors") else None)
                if isinstance(cand, str) and not is_bad_title(cand):
                    res["title"] = clean_display_text(cand)
                    _put_field(fields, "title", res["title"], "EMBEDDED_JSON", 0.86, "embedded_json.title")
            if not res["authors"] and isinstance(obj.get("authors"), list) and obj["authors"]:
                names = []
                for a in obj["authors"]:
                    if isinstance(a, str) and is_valid_author_name(a):
                        names.append(clean_display_text(a))
                    elif isinstance(a, dict):
                        nm = clean_display_text(a.get("fullName") or a.get("name") or f"{a.get('firstName', '')} {a.get('lastName', '')}".strip())
                        if nm and is_valid_author_name(nm):
                            names.append(nm)
                if names:
                    res["authors"] = _unique_clean(names)
                    _put_field(fields, "authors", res["authors"], "EMBEDDED_JSON", 0.86, "embedded_json.authors")
            if not res["pdf_url"] and isinstance(obj.get("pdfUrl"), str) and obj["pdfUrl"].strip():
                res["pdf_url"] = urljoin(page_url, obj["pdfUrl"].strip()) if page_url else obj["pdfUrl"].strip()

    res["fields"] = fields
    return res


def extract_publisher_html_metadata(
    html: str | BeautifulSoup,
    page_url: str,
    dom_selectors: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Reuse ``app.html_metadata_extractor`` plus PDF/XML meta tags and DOM fallbacks."""
    soup = html if isinstance(html, BeautifulSoup) else BeautifulSoup(html or "", "lxml")
    base = extract_html_metadata(soup, page_url)
    fields = dict(base.get("fields") or {})

    # Keep title/author/email strings HTML-unescaped and filter editorial emails.
    if base.get("title"):
        base["title"] = clean_display_text(base["title"])
    if base.get("authors"):
        base["authors"] = _unique_clean(base["authors"])
    if base.get("emails"):
        base["emails"] = [e for e in _unique_clean(base["emails"]) if not is_editorial_email(e)]

    pdf_meta = soup.find("meta", attrs={"name": re.compile("^citation_pdf_url$", re.I)})
    pdf_url = urljoin(page_url, pdf_meta["content"].strip()) if (pdf_meta and pdf_meta.get("content")) else None
    xml_meta = soup.find("meta", attrs={"name": re.compile("^citation_xml_url$", re.I)})
    xml_url = urljoin(page_url, xml_meta["content"].strip()) if (xml_meta and xml_meta.get("content")) else None
    if pdf_url:
        _put_field(fields, "pdf_url", pdf_url, "HTML_CITATION", 0.99, "meta[name=citation_pdf_url]")
    if xml_url:
        _put_field(fields, "xml_url", xml_url, "HTML_CITATION", 0.99, "meta[name=citation_xml_url]")

    if dom_selectors:
        if not base.get("title") and dom_selectors.get("title"):
            el = soup.select_one(dom_selectors["title"])
            if el:
                txt = clean_display_text(el.get_text(" ", strip=True))
                if txt and not is_bad_title(txt):
                    base["title"] = txt
                    _put_field(fields, "title", txt, "PUBLISHER_DOM", 0.87, f"css:{dom_selectors['title']}")
        if not base.get("authors") and dom_selectors.get("authors"):
            names = [
                n for n in _unique_clean([e.get_text(" ", strip=True) for e in soup.select(dom_selectors["authors"])])
                if is_valid_author_name(n)
            ]
            if names:
                base["authors"] = names
                _put_field(fields, "authors", names, "PUBLISHER_DOM", 0.86, f"css:{dom_selectors['authors']}")
        if not base.get("affiliations") and dom_selectors.get("affiliations"):
            affs = _unique_clean([e.get_text(" ", strip=True) for e in soup.select(dom_selectors["affiliations"])])
            if affs:
                base["affiliations"] = affs
                _put_field(fields, "affiliations", affs, "PUBLISHER_DOM", 0.85, f"css:{dom_selectors['affiliations']}")
        if not base.get("doi") and dom_selectors.get("doi"):
            el = soup.select_one(dom_selectors["doi"])
            if el:
                doi = normalize_doi(el.get("href") or el.get_text(" ", strip=True))
                if doi:
                    base["doi"] = doi
                    _put_field(fields, "doi", doi, "PUBLISHER_DOM", 0.90, f"css:{dom_selectors['doi']}")
        if not pdf_url and dom_selectors.get("pdf_link"):
            el = soup.select_one(dom_selectors["pdf_link"])
            if el and (el.get("href") or el.get("data-pdf-url")):
                pdf_url = urljoin(page_url, (el.get("href") or el.get("data-pdf-url")).strip())
                _put_field(fields, "pdf_url", pdf_url, "PUBLISHER_DOM", 0.88, f"css:{dom_selectors['pdf_link']}")

    if not isinstance(html, BeautifulSoup) and (not base.get("title") or not base.get("authors") or not base.get("doi")):
        emb = extract_embedded_json_metadata(html, page_url)
        for key in ("title", "doi", "authors", "pdf_url"):
            if key == "pdf_url" and not pdf_url and emb.get("pdf_url"):
                pdf_url = emb["pdf_url"]
            elif key != "pdf_url" and not base.get(key) and emb.get(key):
                base[key] = emb[key]
                if key in emb["fields"]:
                    fields[key] = emb["fields"][key]

    base["pdf_url"] = pdf_url
    base["xml_url"] = xml_url
    base["fields"] = fields
    return base
