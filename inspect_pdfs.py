from pathlib import Path
import fitz
from app.config import settings

pdf_dir = Path(settings.local_data_dir) / "pdfs"
files = sorted(
    pdf_dir.glob("*.pdf"),
    key=lambda p: p.stat().st_mtime,
    reverse=True
)[:5]

print("PDF directory:", pdf_dir)
print("PDFs found:", len(files))

for index, pdf_path in enumerate(files, 1):
    print("\n" + "=" * 80)
    print(f"PDF {index}: {pdf_path.name}")

    try:
        with fitz.open(pdf_path) as doc:
            print("Pages:", len(doc))

            for page_no, page in enumerate(doc, 1):
                text = page.get_text("text", sort=True) or ""
                print(f"\n--- PAGE {page_no} | {len(text)} characters ---")
                print(text[:1800])

                if page_no >= 2:
                    break

    except Exception as exc:
        print("ERROR:", repr(exc))