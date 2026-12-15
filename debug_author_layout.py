
import fitz
from pathlib import Path

PDF_FILES = [
    "1bae6c4dfef279367ffaf0b442a5c3f6d1dcecb7f76d4049a347f223c89d17eb.pdf",
    "1c4ec3058910ed072d2be8619d2e73b0786e58bf31cd523ade02fc22daec7cec.pdf",
    "401feb32f47244341e349ef2b716efcf7090762e29bbac12e4108d08f0382c2a.pdf",
]

for filename in PDF_FILES:

    path = Path("data/pdfs") / filename

    print("\n" + "=" * 100)
    print("PDF:", filename)
    print("=" * 100)

    doc = fitz.open(path)
    page = doc[0]

    for block in page.get_text("dict")["blocks"]:

        if "lines" not in block:
            continue

        for line in block["lines"]:

            parts = []

            for span in line["spans"]:

                text = span["text"].strip()

                if not text:
                    continue

                parts.append(
                    f"[{span['size']:.1f}pt | {span['font']}] {text}"
                )

            if parts:
                print(" | ".join(parts))

    doc.close()
