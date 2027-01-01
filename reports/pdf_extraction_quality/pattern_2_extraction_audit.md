# Pattern 2 — Publisher PDF & JATS Extraction Audit

- **Existing branch:** `fix/publisher-hardening` (`8bca6c2`)
- **Audit focus:** JATS XML `<corresp>` attribution, Crossref/API vs PDF agreement, shared PDF/OCR extraction.
- **Root cause found:** `app/publisher_metadata.py::parse_jats_xml` stored `corresp_emails: dict[str, str]`, keeping only the **first** email in any multi-email `<corresp id="...">` element and assigning that first email to every author referencing `rid="c1"` (explaining the *Anesthesiology* `Michael Eichinger` ↔ `michael.eichlseder@medunigraz.at` mismatch).
- **Fix applied:** Upgraded `corresp_emails` to `dict[str, list[str]]` with `_match_shared_corresp_email()`, matching strictly on author surname (`>=4` chars) when a `<corresp>` holds multiple emails, while preserving legitimate single-email shared `<corresp>` links.
- **Shared fixes inherited:** `app/ocr_extractor.py`, `app/author_email_extractor.py` (trailing-prose TLD strip), `app/metadata_extractor.py` (title guards, mixed-PDF OCR, bounded OCR, `pdf_type`).
