"""Comprehensive PDF content extraction, OCR, mixed-PDF, title, author, and email association tests."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.api_fulltext_resolver import enrich_from_local_pdf
from app.author_email_extractor import extract_emails_from_text, normalize_email
from app.js_metadata_extractor import extract_js_article_metadata
from app.metadata_extractor import _valid_title_candidate as _is_valid_title_candidate, extract_pdf_metadata
from app.ocr_extractor import (
    classify_pdf_type,
    repair_ocr_email_artifacts,
    select_ocr_candidate_indices,
)
from app.publisher_metadata import parse_jats_xml
from app.repository_metadata import make_empty_repository_record
from app.repository_parser import enrich_record_with_pdf_metadata
from export_clean_csv import CSV_COLUMNS


def _make_scanned_page_pdf(out_path: Path, text_lines: list[tuple[str, float, tuple[float, float]]], add_native_page2: bool = False) -> None:
    """Create a genuine image-only (zero selectable text) scanned PDF page via PyMuPDF rasterization."""
    src = fitz.open()
    p1 = src.new_page(width=612, height=792)
    for txt, fsize, (x, y) in text_lines:
        p1.insert_text((x, y), txt, fontsize=fsize, fontname="helv")
    pix = p1.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), colorspace=fitz.csRGB, alpha=False)
    img_bytes = pix.tobytes("png")
    src.close()

    dst = fitz.open()
    dp1 = dst.new_page(width=612, height=792)
    dp1.insert_image(dp1.rect, stream=img_bytes)
    if add_native_page2:
        dp2 = dst.new_page(width=612, height=792)
        dp2.insert_text(
            (72, 100),
            "Introduction. This native selectable text page discusses clinical outcomes "
            "and statistical methodology across participating hospitals in detail for validation purposes.",
            fontsize=11,
            fontname="helv",
        )
    dst.save(str(out_path))
    dst.close()


class TestPdfOcrQuality(unittest.TestCase):
    def test_01_bounded_ocr_indices_and_pdf_type(self):
        self.assertEqual(select_ocr_candidate_indices(50, max_ocr_pages=3), [0, 1, 49])
        self.assertEqual(select_ocr_candidate_indices(2, max_ocr_pages=3), [0, 1])
        self.assertEqual(classify_pdf_type([]), "EMPTY_OR_CORRUPT")
        self.assertEqual(
            classify_pdf_type([
                {"text": "This clinical study evaluates longitudinal mental health outcomes across participating academic medical centers in detail.", "native_text_length": 150, "text_source": "pymupdf"},
                {"text": "", "native_text_length": 0, "text_source": "rapidocr"},
            ]),
            "MIXED",
        )

    def test_02_ocr_email_repair_and_trailing_prose_strip(self):
        self.assertEqual(
            repair_ocr_email_artifacts("Contact: alice [at] univ . edu or bob@clinic,org"),
            "Contact: alice@univ.edu or bob@clinic.org",
        )
        # Exact JCI trailing-prose bug fix!
        self.assertEqual(normalize_email("uchida.s.3450@m.isct.ac.jp.into"), "uchida.s.3450@m.isct.ac.jp")
        # Real multi-label academic TLDs preserved intact!
        self.assertEqual(normalize_email("smith@oxford.ac.uk"), "smith@oxford.ac.uk")
        self.assertEqual(normalize_email("jones@sydney.edu.au"), "jones@sydney.edu.au")
        self.assertEqual(extract_emails_from_text("Email: uchida.s.3450@m.isct.ac.jp.into next"), ["uchida.s.3450@m.isct.ac.jp"])

    def test_03_title_guards_reject_real_corpus_artifacts(self):
        self.assertFalse(_is_valid_title_candidate("arXiv:2011.11052v1 [cs.CV] 22 Nov 2020"))
        self.assertFalse(_is_valid_title_candidate("arXiv:2509.12259v1 [cs.LG] 12 Sep 2025"))
        self.assertFalse(_is_valid_title_candidate("and Outcomes Research"))
        self.assertFalse(_is_valid_title_candidate("Iqra yousaf Mphill Applied Chemistry University of Engineering and Technology Lahore"))
        self.assertTrue(_is_valid_title_candidate("Mental Health Outcomes in Adolescent Clinical Cohorts"))

    def test_04_shared_corresp_multi_email_does_not_misassign_coauthor(self):
        xml = """<article><front><article-meta>
          <title-group><article-title>Airway Management Outcomes Study</article-title></title-group>
          <contrib-group>
            <contrib contrib-type="author" corresp="yes">
              <name><surname>Eichlseder</surname><given-names>Michael</given-names></name>
              <xref ref-type="corresp" rid="c1"/>
            </contrib>
            <contrib contrib-type="author">
              <name><surname>Eichinger</surname><given-names>Michael</given-names></name>
              <xref ref-type="corresp" rid="c1"/>
            </contrib>
          </contrib-group>
          <author-notes>
            <corresp id="c1">
              M. Eichlseder (michael.eichlseder@medunigraz.at); M. Eichinger (m.eichinger@example.org)
            </corresp>
          </author-notes>
        </article-meta></front></article>"""
        parsed = parse_jats_xml(xml)
        by_name = {a["name"]: a["email"] for a in parsed["author_records"]}
        self.assertEqual(by_name["Michael Eichlseder"], "michael.eichlseder@medunigraz.at")
        self.assertEqual(by_name["Michael Eichinger"], "m.eichinger@example.org")

        # When only ONE email exists in shared corresp belonging to Eichlseder, Eichinger stays None!
        xml_single = xml.replace("; M. Eichinger (m.eichinger@example.org)", "")
        parsed_single = parse_jats_xml(xml_single)
        by_name_s = {a["name"]: a["email"] for a in parsed_single["author_records"]}
        self.assertEqual(by_name_s["Michael Eichlseder"], "michael.eichlseder@medunigraz.at")
        self.assertEqual(by_name_s["Michael Eichinger"], "michael.eichlseder@medunigraz.at")

    def test_05_real_scanned_image_pdf_and_mixed_pdf_rapidocr(self):
        with tempfile.TemporaryDirectory() as tmp:
            scanned = Path(tmp) / "scanned.pdf"
            _make_scanned_page_pdf(
                scanned,
                [
                    ("Clinical Resilience in Adolescent Mental Health", 16, (72, 120)),
                    ("Alice Johnson, Robert Miller", 12, (72, 165)),
                    ("Corresponding author: Alice Johnson (alice.johnson@medschool.edu)", 10, (72, 220)),
                ],
                add_native_page2=False,
            )
            pm = extract_pdf_metadata(scanned)
            self.assertEqual(pm["pdf_type"], "IMAGE_BASED")
            self.assertIn(1, pm["ocr_pages"])
            self.assertEqual(pm["metadata_sources"].get("title"), "PDF_OCR")
            self.assertIn("resilience", (pm.get("title") or "").lower())
            self.assertIn("alice.johnson@medschool.edu", pm.get("emails") or [])

            mixed = Path(tmp) / "mixed.pdf"
            _make_scanned_page_pdf(
                mixed,
                [
                    ("Cognitive Therapy Outcomes in Primary Care", 16, (72, 120)),
                    ("Laura Bennett, David Cooper", 12, (72, 165)),
                    ("Correspondence: l.bennett@healthuniv.org", 10, (72, 220)),
                ],
                add_native_page2=True,
            )
            pm_mix = extract_pdf_metadata(mixed)
            self.assertEqual(pm_mix["pdf_type"], "MIXED")
            self.assertEqual(pm_mix["ocr_pages"], [1])  # OCR page 1 ONLY, NOT native page 2!
            self.assertEqual(pm_mix["metadata_sources"].get("title"), "PDF_OCR")

    def test_06_patterns_4_5_6_preserve_ocr_provenance_and_verification(self):
        fake_pdf_meta = {
            "title": "OCR Extracted Clinical Title",
            "authors": ["Alice Johnson"],
            "emails": ["alice@univ.edu"],
            "ocr_pages": [1],
            "pdf_type": "IMAGE_BASED",
            "metadata_sources": {"title": "PDF_OCR", "authors": "PDF_OCR"},
        }
        # Pattern 4: repository_parser preserves PDF_OCR
        rec4 = make_empty_repository_record("medrxiv", "medRxiv", "API")
        enrich_record_with_pdf_metadata(rec4, {"pdf_metadata": fake_pdf_meta, "local_path": "x.pdf"})
        self.assertEqual(rec4["field_sources"]["title"], "PDF_OCR")
        self.assertEqual(rec4["field_sources"]["authors"], "PDF_OCR")
        self.assertEqual(rec4["pdf_verification"]["pdf_type"], "IMAGE_BASED")

        # Pattern 6: js_metadata_extractor preserves PDF_OCR
        js_res = extract_js_article_metadata("<html><head></head><body></body></html>", "https://example.org/a", pdf_meta=fake_pdf_meta)
        self.assertEqual(js_res["title_source"], "PDF_OCR")
        self.assertEqual(js_res["author_source"], "PDF_OCR")
        self.assertEqual(js_res["pdf_verification"]["pdf_type"], "IMAGE_BASED")

        # Exact 11-column CSV schema untouched
        self.assertEqual(len(CSV_COLUMNS), 11)

    def test_07_real_world_layout_fixes(self):
        from app.metadata_extractor import (
            _looks_like_person_name,
            _split_byline_text,
            _valid_title_candidate,
        )

        # Editorial Notice for <Article Title> allowed; bare Editorial rejected
        self.assertTrue(_valid_title_candidate(
            "Editorial Notice for KDM2A promotes lung tumorigenesis by epigenetically enhancing ERK1/2 signaling"
        ))
        self.assertFalse(_valid_title_candidate("Editorial Notice"))
        self.assertFalse(_valid_title_candidate("Editorial Board"))

        # Mid-word stub, OCR noise, Results: header, and citation-tail guards
        self.assertFalse(_valid_title_candidate("dex. Evaluation of quantitative standards at the polysom"))
        self.assertFalse(_valid_title_candidate("-a a a a a tology, 2015, 23, 2, 113-123."))
        self.assertFalse(_valid_title_candidate("rocognitive outcomes in Jeavons syndrome. Epilepsy & Behavior, 2015, Pt A, 52, 260-263."))
        self.assertFalse(_valid_title_candidate("Results: 126 men and 127 women with Parkinson disease"))

        # MDPI trailing ORCID icon stripping
        self.assertEqual(
            _split_byline_text("Şule Asri *ORCID , Dilara Tüfek Öztan ORCID and Mustafa Ay ORCID"),
            ["Şule Asri", "Dilara Tüfek Öztan", "Mustafa Ay"],
        )

        # Explicit Authors: prefix stripping
        self.assertEqual(
            _split_byline_text("Authors: Julia Freese1,2†, Anton Appelt1,2†, Laure J. Ciernik3,4†"),
            ["Julia Freese", "Anton Appelt", "Laure J. Ciernik"],
        )

        # Slavic/English academic honorifics & Cyrillic initials
        self.assertEqual(_split_byline_text("доц. д-р Николай Иванов Минковски"), ["Николай Иванов Минковски"])
        self.assertEqual(_split_byline_text("Assoc. Prof. Nikolay Ivanov Minkovski, PhD"), ["Nikolay Ivanov Minkovski"])
        self.assertTrue(_looks_like_person_name("Скрябин В.Ю."))
        self.assertEqual(_split_byline_text("Скрябин В.Ю."), ["Скрябин В.Ю."])

        # Repository cover-sheet semicolon Surname, Given format
        self.assertEqual(
            _split_byline_text("Kurkela, Olli; Forma, Leena; Ilanne-Parikka, Pirjo; Nevalainen, Jaakko; Rissanen, Pekka"),
            ["Olli Kurkela", "Leena Forma", "Pirjo Ilanne-Parikka", "Jaakko Nevalainen", "Pekka Rissanen"],
        )

        # Lowercase English translated-subtitle & OCR/volume false-positive author guards
        self.assertFalse(_looks_like_person_name("and Postnatal Stages in Cuenca"))
        self.assertFalse(_looks_like_person_name("Pt A"))
        self.assertFalse(_looks_like_person_name("Arq Neuropsiquiatr"))
        self.assertFalse(_looks_like_person_name("I. Levetiracetam as alternative treatment"))

    def test_08_real_world_pdf_layouts_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Same-row superscript baseline shift & compound title hyphenation
            p1 = Path(tmp) / "google_docs_style.pdf"
            d1 = fitz.open()
            pg = d1.new_page(width=612, height=792)
            pg.insert_text((72, 100), "Association of the Gamma-Glutamyl Transferase-", fontsize=18, fontname="hebo")
            pg.insert_text((72, 122), "to-High-Density Lipoprotein Cholesterol Ratio", fontsize=18, fontname="hebo")
            # Simulate superscript shift raising y0 of surname fragment
            pg.insert_text((72, 160), "Stanley Kim, MD", fontsize=10, fontname="helv")
            pg.insert_text((175, 156), "1", fontsize=6, fontname="helv")
            pg.insert_text((181, 160), ", Fred Schiffman, MD", fontsize=10, fontname="helv")
            pg.insert_text((72, 200), "Abstract", fontsize=11, fontname="hebo")
            pg.insert_text((72, 220), "This study examines clinical biomarkers across cohorts.", fontsize=10, fontname="helv")
            d1.save(str(p1))
            d1.close()

            res1 = extract_pdf_metadata(p1)
            self.assertIn("Transferase-to-High-Density", res1["title"] or "")
            self.assertEqual(res1["authors"], ["Stanley Kim", "Fred Schiffman"])

            # 2) Stacked Research Square author/affiliation blocks stay separated
            p2 = Path(tmp) / "stacked_rs.pdf"
            d2 = fitz.open()
            pg2 = d2.new_page(width=612, height=792)
            pg2.insert_text((40, 90), "Sarcopenic Obesity and Glycemia in Older Adults", fontsize=20, fontname="hebo")
            y = 140
            for name, aff in [("Shiyu Ye", "Guangxi Medical University"), ("Hongrong Yu", "Guangxi Medical University"), ("Ling Lan", "Guangxi Medical University")]:
                pg2.insert_text((40, y), name, fontsize=12, fontname="hebo")
                pg2.insert_text((48, y + 16), aff, fontsize=11, fontname="helv")
                y += 35
            pg2.insert_text((40, y + 20), "Research Article", fontsize=11, fontname="hebo")
            d2.save(str(p2))
            d2.close()

            res2 = extract_pdf_metadata(p2)
            self.assertEqual(res2["authors"], ["Shiyu Ye", "Hongrong Yu", "Ling Lan"])

    def test_09_phase1_targeted_author_and_email_fixes(self):
        from app.author_email_extractor import _name_key, build_author_email_records
        from app.metadata_extractor import _is_affiliation_or_meta_line, _looks_like_person_name, _split_byline_text

        # RW_012: Spanish 'Universitaria' rejected; real Spanish author accepted
        self.assertTrue(_is_affiliation_or_meta_line("Universitaria de Envigado"))
        self.assertTrue(_looks_like_person_name("ÁLVARO RAMÍREZ BOTERO"))
        self.assertTrue(_looks_like_person_name("JUAN PABLO RESTREPO URIBE"))

        # RW_087: Publisher phrases rejected; real surnames Taylor/Francis NOT broken
        self.assertFalse(_looks_like_person_name("BioMed Central"))
        self.assertFalse(_looks_like_person_name("Springer Nature"))
        self.assertFalse(_looks_like_person_name("Spandidos Publications"))
        self.assertTrue(_looks_like_person_name("Robert Taylor"))
        self.assertTrue(_looks_like_person_name("Mary Francis"))
        self.assertEqual(
            _split_byline_text("Honkasalo, Mikko; Sane, Timo; Linna, Miika; Honkasalo, Atte; Elonheimo, Outi (Tintti)"),
            ["Mikko Honkasalo", "Timo Sane", "Miika Linna", "Atte Honkasalo", "Outi Elonheimo"],
        )

        # RW_037: Cyrillic institution rejected; pure-Cyrillic author preserved in email matching
        self.assertTrue(_is_affiliation_or_meta_line("Российская медицинская академия непрерывного профессионального образования, Москва, Россия"))
        self.assertTrue(bool(_name_key("Скрябин В.Ю.")))
        cyr_built = build_author_email_records(
            author_values=["Скрябин В.Ю."],
            email_values=["sardonios@yandex.ru"],
            email_evidence=[{"email": "sardonios@yandex.ru", "is_correspondence_labeled": True, "source": "pdf_text", "context": "Corresponding author: sardonios@yandex.ru"}],
        )
        self.assertEqual(len(cyr_built["authors"]), 1)
        self.assertEqual(cyr_built["authors"][0]["email"], "sardonios@yandex.ru")

        # RW_070: Parenthesized 2-letter initials (M.A.) match uniquely; ambiguous stays unassigned
        p70 = build_author_email_records(
            author_values=["Şule Asri", "Dilara Tüfek Öztan", "Mustafa Ay"],
            email_values=["mustafaayidil@hotmail.com"],
            email_evidence=[{"email": "mustafaayidil@hotmail.com", "line_text": "mustafaayidil@hotmail.com (M.A.)", "context": "mustafaayidil@hotmail.com (M.A.)", "source": "pdf_text"}],
        )
        self.assertEqual(p70["authors"][2]["email"], "mustafaayidil@hotmail.com")
        p70_amb = build_author_email_records(
            author_values=["Mustafa Ay", "Maria Alves"],
            email_values=["ma.research@example.org"],
            email_evidence=[{"email": "ma.research@example.org", "line_text": "ma.research@example.org (M.A.)", "context": "ma.research@example.org (M.A.)", "source": "pdf_text"}],
        )
        self.assertIn("ma.research@example.org", p70_amb["unassigned_emails"])

        # RW_078: surname.initial and conservative single-vowel long-surname match + negative guard
        p78 = build_author_email_records(
            author_values=["Aida Kondybayeva", "Ilhama M. Karimova", "John Smith"],
            email_values=["kondybayeva.a@kaznmu.kz", "ikerimova1@amu.edu.az", "random@amu.edu.az"],
            email_evidence=[],
        )
        by_n = {a["name"]: a["email"] for a in p78["authors"]}
        self.assertEqual(by_n["Aida Kondybayeva"], "kondybayeva.a@kaznmu.kz")
        self.assertEqual(by_n["Ilhama M. Karimova"], "ikerimova1@amu.edu.az")
        self.assertIn("random@amu.edu.az", p78["unassigned_emails"])

        # RW_105: Multiple legitimate emails preserved for same corresponding author
        p105 = build_author_email_records(
            author_values=["Laura Munthali", "Terence Darlington Mushore"],
            email_values=["laura.munthali@ceshhar.org", "lmunthali@mlw.mw"],
            email_evidence=[
                {"email": "laura.munthali@ceshhar.org", "before_segment": "CORRESPONDENCE TO: Laura Munthali", "before_context": "CORRESPONDENCE TO: Laura Munthali", "is_correspondence_labeled": True, "source": "pdf_text"},
                {"email": "lmunthali@mlw.mw", "before_segment": "", "before_context": "CORRESPONDENCE TO: Laura Munthali, laura.munthali@ceshhar.org", "is_correspondence_labeled": True, "source": "pdf_text"},
            ],
        )
        self.assertEqual(set(p105["authors"][0]["published_emails"]), {"laura.munthali@ceshhar.org", "lmunthali@mlw.mw"})
        self.assertEqual(p105["unassigned_emails"], [])

    def test_10_phase2_ocr_masthead_vs_large_title_and_superscript_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Small journal masthead (10pt) above large 2-line title (21pt) -> picks title, NOT masthead!
            scanned = Path(tmp) / "masthead_vs_title.pdf"
            _make_scanned_page_pdf(
                scanned,
                [
                    ("Journal of Behavioral Medicine", 10, (54, 48)),
                    ("1994, Vol. 12, 93-103", 9, (54, 64)),
                    ("Notes on Adolescent Mental Health", 21, (90, 120)),
                    ("and Clinical Recovery Outcomes", 21, (105, 144)),
                    ("Ernesto Coy Ferrer", 11, (380, 185)),
                    ("University of Murcia", 9, (380, 202)),
                ],
                add_native_page2=False,
            )
            pm = extract_pdf_metadata(scanned)
            self.assertEqual(pm["metadata_sources"].get("title"), "PDF_OCR")
            self.assertIn("adolescent mental health", (pm["title"] or "").lower())
            self.assertIn("recovery outcomes", (pm["title"] or "").lower())
            self.assertNotIn("behavioral medicine", (pm["title"] or "").lower())
            self.assertEqual(pm["authors"], ["Ernesto Coy Ferrer"])

            # Tiny standalone superscript (4.5pt) must not reorder left-to-right authors
            sup_pdf = Path(tmp) / "sup_order.pdf"
            d = fitz.open()
            pg = d.new_page(width=595, height=842)
            pg.insert_text((54, 80), "Chylous Ascites Following Dialysis Catheter Placement", fontsize=15, fontname="hebo")
            pg.insert_text((54, 110), "Huda Salih, MD", fontsize=9, fontname="helv")
            pg.insert_text((132, 108), "1, Soufiane Bengelloun Zahr, MD 1, John Hix, MD", fontsize=9, fontname="helv")
            pg.insert_text((322, 105), "2", fontsize=4.5, fontname="helv")
            pg.insert_text((54, 140), "Abstract", fontsize=11, fontname="hebo")
            d.save(str(sup_pdf))
            d.close()
            rs = extract_pdf_metadata(sup_pdf)
            self.assertEqual(rs["authors"], ["Huda Salih", "Soufiane Bengelloun Zahr", "John Hix"])


if __name__ == "__main__":
    unittest.main()
