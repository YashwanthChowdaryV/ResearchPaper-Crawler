from __future__ import annotations

import ast
import shutil
from pathlib import Path

TARGET = Path('app/ojs.py')

REPLACEMENT = '''    def extract_pdf(self, pdf_path: Path, keyword: str, pdf_url: str):
        """Extract metadata and match keywords using native text or OCR text."""
        metadata = extract_pdf_metadata(pdf_path, pdf_url=pdf_url)
        email_data = extract_pdf_email_evidence(pdf_path)

        page_texts = metadata.get("page_texts") or []
        if not page_texts:
            # Backward-compatible fallback if an older metadata extractor is used.
            with fitz.open(pdf_path) as document:
                page_texts = [
                    {"page": page_no, "text": page.get_text("text", sort=True) or "",
                     "text_source": "pymupdf"}
                    for page_no, page in enumerate(document, start=1)
                ]

        def normalize_for_match(value: str) -> str:
            value = unicodedata.normalize("NFKD", value or "")
            value = "".join(ch for ch in value if not unicodedata.combining(ch))
            value = value.casefold().replace("-\\n", "").replace("-\\r\\n", "")
            value = re.sub(r"[\\s\\u00ad]+", " ", value)
            return value.strip()

        normalized_keyword = normalize_for_match(keyword)
        matched_pages = []
        for item in page_texts:
            page_number = item.get("page")
            page_text = item.get("text") or ""
            normalized_page = normalize_for_match(page_text)
            # Also allow a keyword split by a line-wrap hyphen.
            if normalized_keyword and normalized_keyword in normalized_page:
                matched_pages.append(page_number)

        ocr_emails = []
        for page_item in page_texts:
            if page_item.get("text_source") == "rapidocr":
                ocr_emails.extend(EMAIL_RE.findall(page_item.get("text") or ""))
        emails = list(dict.fromkeys(
            list(metadata.get("emails") or [])
            + list(email_data.get("emails") or [])
            + [email.strip().lower() for email in ocr_emails]
        ))
        email_evidence = list(email_data.get("email_evidence") or [])
        evidenced = {
            str(item.get("email", "")).strip().lower()
            for item in email_evidence if isinstance(item, dict)
        }
        for page_item in page_texts:
            if page_item.get("text_source") != "rapidocr":
                continue
            page_text = page_item.get("text") or ""
            for email in EMAIL_RE.findall(page_text):
                normalized_email = email.strip().lower()
                if normalized_email not in evidenced:
                    email_evidence.append({
                        "email": normalized_email,
                        "source": "rapidocr",
                        "page_number": page_item.get("page"),
                        "line_number": None,
                        "context": page_text[:1200],
                        "evidence_type": "ocr_text",
                    })
                    evidenced.add(normalized_email)

        return {
            "matched": bool(matched_pages),
            "matched_pages": matched_pages,
            "page_count": metadata.get("page_count", len(page_texts)),
            "title": metadata.get("title"),
            "doi": metadata.get("doi"),
            "authors": metadata.get("authors", []),
            "emails": emails,
            "email_evidence": email_evidence,
            "corresponding_author": metadata.get("corresponding_author"),
            "corresponding_email": metadata.get("corresponding_email"),
            "publication_year": metadata.get("publication_year"),
            "document_type": metadata.get("document_type"),
            "metadata_sources": metadata.get("metadata_sources", {}),
            "field_evidence": metadata.get("field_evidence", {}),
            "warnings": metadata.get("warnings", []),
            "suspicious_author_candidates": metadata.get("suspicious_author_candidates", []),
            "pdf_metadata": metadata.get("pdf_metadata", {}),
            "pdf_metadata_author": (metadata.get("pdf_metadata") or {}).get("author"),
            "ocr_pages": metadata.get("ocr_pages", []),
            "ocr_attempted": metadata.get("ocr_attempted", False),
            "ocr_available": metadata.get("ocr_available"),
            "page_texts": page_texts,
        }
'''


def main() -> None:
    if not TARGET.exists():
        raise SystemExit('app/ojs.py was not found. Run this script from your project root.')
    source = TARGET.read_text(encoding='utf-8')
    tree = ast.parse(source)
    method = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'extract_pdf':
            method = node
            break
    if method is None:
        raise SystemExit('Could not find OJSCrawler.extract_pdf; no changes made.')

    lines = source.splitlines(keepends=True)
    start = method.lineno - 1
    end = method.end_lineno
    backup = TARGET.with_suffix('.py.before_ocr.bak')
    if not backup.exists():
        shutil.copy2(TARGET, backup)

    replacement_lines = REPLACEMENT.splitlines(keepends=True)
    if not replacement_lines[-1].endswith('\n'):
        replacement_lines[-1] += '\n'
    lines[start:end] = replacement_lines
    updated = ''.join(lines)

    # Add OCR diagnostics once, without duplicating keys on repeat execution.
    if '"pdfs_using_ocr"' not in updated:
        updated = updated.replace(
            '"duplicate_pdf_content_skipped": 0,',
            '"duplicate_pdf_content_skipped": 0,\n            "pdfs_using_ocr": 0,\n            "ocr_pages_processed": 0,',
            1,
        )
    if 'diagnostics["pdfs_using_ocr"] += 1' not in updated:
        import re
        pattern = re.compile(
            r'(?m)^(?P<indent>[ \t]*)extracted = self\.extract_pdf\(\s*'
            r'downloaded\["path"\], keyword, downloaded\["final_url"\]\s*\)'
        )
        match = pattern.search(updated)
        if not match:
            raise SystemExit('Could not find PDF extraction call; no changes written.')
        indent = match.group("indent")
        addition = (
            match.group(0) + "\n"
            + indent + 'if extracted.get("ocr_pages"):\n'
            + indent + '    diagnostics["pdfs_using_ocr"] += 1\n'
            + indent + '    diagnostics["ocr_pages_processed"] += len(extracted["ocr_pages"])'
        )
        updated = updated[:match.start()] + addition + updated[match.end():]

    # Keep unicode normalization import required by the new keyword matcher.
    if 'import unicodedata' not in updated:
        updated = updated.replace('import uuid\n', 'import uuid\nimport unicodedata\n', 1)

    ast.parse(updated)  # fail safely before writing malformed Python
    TARGET.write_text(updated, encoding='utf-8')
    print(f'Patched {TARGET}. Backup: {backup}')
    print('Run: python -m py_compile app\\ojs.py app\\metadata_extractor.py app\\ocr_extractor.py')


if __name__ == '__main__':
    main()
