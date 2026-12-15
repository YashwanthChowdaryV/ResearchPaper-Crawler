from __future__ import annotations

import ast
import shutil
from pathlib import Path

TARGET = Path("app/ojs.py")
REPLACEMENT = '    def extract_pdf(self, pdf_path: Path, keyword: str, pdf_url: str):\n        """Extract metadata, OCR-aware email evidence, and keyword matches."""\n        metadata = extract_pdf_metadata(pdf_path, pdf_url=pdf_url)\n        page_texts = metadata.get("page_texts") or []\n\n        # Reuse OCR text produced during metadata extraction. This avoids a\n        # second OCR pass and labels OCR-derived email evidence explicitly.\n        email_data = extract_pdf_email_evidence(\n            pdf_path, page_texts=page_texts if page_texts else None\n        )\n\n        if not page_texts:\n            # Compatibility fallback for metadata extractors without page_texts.\n            with fitz.open(pdf_path) as document:\n                page_texts = [\n                    {"page": page_no, "text": page.get_text("text", sort=True) or "",\n                     "text_source": "pymupdf"}\n                    for page_no, page in enumerate(document, start=1)\n                ]\n\n        def normalize_for_match(value: str) -> str:\n            value = unicodedata.normalize("NFKD", value or "")\n            value = "".join(ch for ch in value if not unicodedata.combining(ch))\n            value = value.casefold().replace("-\\n", "").replace("-\\r\\n", "")\n            value = re.sub(r"[\\s\\u00ad]+", " ", value)\n            return value.strip()\n\n        normalized_keyword = normalize_for_match(keyword)\n        matched_pages = []\n        for item in page_texts:\n            page_number = item.get("page")\n            normalized_page = normalize_for_match(item.get("text") or "")\n            if normalized_keyword and normalized_keyword in normalized_page:\n                matched_pages.append(page_number)\n\n        emails = list(dict.fromkeys(\n            list(metadata.get("emails") or [])\n            + list(email_data.get("emails") or [])\n        ))\n        return {\n            "matched": bool(matched_pages),\n            "matched_pages": matched_pages,\n            "page_count": metadata.get("page_count", len(page_texts)),\n            "title": metadata.get("title"),\n            "doi": metadata.get("doi"),\n            "authors": metadata.get("authors", []),\n            "emails": emails,\n            "email_evidence": email_data.get("email_evidence", []),\n            "corresponding_author": metadata.get("corresponding_author"),\n            "corresponding_email": metadata.get("corresponding_email"),\n            "publication_year": metadata.get("publication_year"),\n            "document_type": metadata.get("document_type"),\n            "metadata_sources": metadata.get("metadata_sources", {}),\n            "field_evidence": metadata.get("field_evidence", {}),\n            "warnings": metadata.get("warnings", []),\n            "suspicious_author_candidates": metadata.get("suspicious_author_candidates", []),\n            "pdf_metadata": metadata.get("pdf_metadata", {}),\n            "pdf_metadata_author": (metadata.get("pdf_metadata") or {}).get("author"),\n            "ocr_pages": metadata.get("ocr_pages", []),\n            "ocr_attempted": metadata.get("ocr_attempted", False),\n            "ocr_available": metadata.get("ocr_available"),\n            "page_texts": page_texts,\n        }\n'


def main() -> None:
    if not TARGET.exists():
        raise SystemExit("app/ojs.py was not found. Run this script from your project root.")
    source = TARGET.read_text(encoding="utf-8")
    tree = ast.parse(source)
    method = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "extract_pdf":
            method = node
            break
    if method is None:
        raise SystemExit("Could not find OJSCrawler.extract_pdf; no changes made.")

    lines = source.splitlines(keepends=True)
    lines[method.lineno - 1:method.end_lineno] = [line + "\n" for line in REPLACEMENT.rstrip().splitlines()]
    updated = "".join(lines)
    ast.parse(updated)

    backup = TARGET.with_suffix(".py.before_ocr_email.bak")
    if not backup.exists():
        shutil.copy2(TARGET, backup)
    TARGET.write_text(updated, encoding="utf-8")
    print(f"Updated {TARGET}; backup: {backup}")
    print("Next: python -m py_compile app\\author_email_extractor.py app\\ojs.py")


if __name__ == "__main__":
    main()
