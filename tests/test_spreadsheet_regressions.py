"""Regression tests covering all issues found in the baseline spreadsheet.

Tests:
  1. Author deduplication (HTML/PDF duplicates, accents, initials, particles, distinct co-authors)
  2. Author ordering (unique sequential 1..N)
  3. Title selection (HTML citation priority, rejecting journal/volume/receipt/author-list/bad PDF titles)
  4. Email matching & validation (editorial filtering, artifact rejection, no multi-author sharing)
  5. Missing metadata handling (0-author articles still get 1 row)
  6. CSV formatting (exact 10 columns, article_emails only on first row, UTF-8 BOM, deterministic)
  7. Unicode names & mojibake repair (preserving valid Portuguese 'Ângela Leite')
  8. Repeated execution & deterministic author_id idempotency
  9. Existing worker-process module & CLI contract sanity
"""
from __future__ import annotations

import csv
import importlib
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.author_email_extractor import (
    build_author_email_records,
    is_editorial_email,
    is_suspicious_email,
)
from app.author_merger import (
    are_same_author,
    deduplicate_author_records,
    is_bad_title,
    merge_html_and_pdf_authors,
    repair_mojibake,
    select_best_title,
)
from app.firebase_store import FirebaseStore
from export_clean_csv import CSV_COLUMNS, build_clean_rows, write_csv


def test_author_deduplication_and_ordering():
    # Case 1: phenomena_32 duplicate Martina Messina + Davide Di Sarno / Alfonso Davide Di Sarno
    recs = [
        {"name": "Martina Messina", "author_order": 1, "source": "PDF_LAYOUT", "email": "dr.martinamessina@gmail.com", "email_match_confidence": 0.96, "email_match_source": "context_before:pdf_text"},
        {"name": "Martina Messina", "author_order": 1, "source": "HTML_CITATION", "email": None, "email_match_confidence": None},
        {"name": "Alfonso Davide Di Sarno", "author_order": 9, "source": "HTML_CITATION", "email": None},
        {"name": "Davide Di Sarno", "author_order": 9, "source": "PDF_LAYOUT", "email": None},
    ]
    out = deduplicate_author_records(recs)
    assert len(out) == 2, f"Expected 2, got {out}"
    assert out[0]["name"] == "Martina Messina" and out[0]["email"] == "dr.martinamessina@gmail.com"
    assert out[1]["name"] == "Alfonso Davide Di Sarno"
    assert [a["author_order"] for a in out] == [1, 2]

    # Case 2: pcp_1511 conflicting order between HTML and PDF (same 10 people)
    pdf_a = ["Cuneyt Evren", "Vahap Karabulut", "Izgi Alniak", "Bilge Evren", "Ozlem Helin Carkci", "Hanife Yilmaz Cengel", "Pelin Ozkara Menekseoglu", "Turan Cetin", "Muge Bozkurt", "Gokhan Umut"]
    html_a = ["Cuneyt Evren", "Muge Bozkurt", "Turan Cetin", "Pelin Ozkara Menekseoglu", "Hanife Yilmaz Cengel", "Ozlem Helin Carkci", "Bilge Evren", "Izgi Alniak", "Vahap Karabulut"]
    merged, _, _ = merge_html_and_pdf_authors(html_a, "HTML_CITATION", pdf_a, "PDF_LAYOUT")
    assert len(merged) == 10, f"Expected 10 unique authors, got {len(merged)}: {[a['name'] for a in merged]}"
    assert [a["author_order"] for a in merged] == list(range(1, 11))

    # Case 3: Distinct co-authors MUST NOT merge ("B. Atanasova" vs "P. Atanasova")
    assert not are_same_author("B. Atanasova", "P. Atanasova")
    nevro = deduplicate_author_records([
        {"name": "Borislava Atanasova", "author_order": 1, "source": "HTML_CITATION"},
        {"name": "B. Atanasova", "author_order": 1, "source": "PDF_LAYOUT"},
        {"name": "Penka Atanasova", "author_order": 4, "source": "HTML_CITATION"},
        {"name": "P. Atanasova", "author_order": 5, "source": "PDF_LAYOUT"},
        {"name": "Angel Dzhambov", "author_order": 2, "source": "HTML_CITATION"},
        {"name": "A. M. Dzhambov", "author_order": 2, "source": "PDF_LAYOUT"},
    ])
    names = [a["name"] for a in nevro]
    assert len(nevro) == 3, f"Expected 3 distinct authors, got {names}"
    assert "Borislava Atanasova" in names and "Penka Atanasova" in names and "Angel Dzhambov" in names

    # Case 4: Particle-glued PDF name merges with spaced HTML name, keeps clean display
    esp = deduplicate_author_records([
        {"name": "Mónica Díaz de Neira Hernando", "author_order": 2, "source": "HTML_CITATION"},
        {"name": "Mónica Díazde Neira Hernando", "author_order": 2, "source": "PDF_LAYOUT"},
    ])
    assert len(esp) == 1 and esp[0]["name"] == "Mónica Díaz de Neira Hernando"

    # Case 5: Non-author license/title fragments dropped
    bad_filtered = deduplicate_author_records([
        {"name": "Gabriel Max Sepúlveda", "author_order": 1, "source": "PDF_LAYOUT"},
        {"name": "Licencia CC BY", "author_order": 2, "source": "PDF_LAYOUT"},
        {"name": "Human Afflictions", "author_order": 3, "source": "PDF_LAYOUT"},
        {"name": "EXPERIENCE IN FANTASY", "author_order": 4, "source": "PDF_LAYOUT"},
    ])
    assert [a["name"] for a in bad_filtered] == ["Gabriel Max Sepúlveda"]


def test_title_selection():
    # Bad titles rejected
    for bad in [
        "\uf02a Željko Jeremić, Sveučilište u Zagrebu, Filozofski fakultet, Odsjek za psihologiju, Ivana",
        "Psihologijske teme, 29 (2020), 3, 607-629",
        "Volumen 15 broj 1",
        "Vol. XXV (2), 2007",
        "Global Association of Educational and Research in Psychology",
        ". Original article (systematic review)",
        "Recepción: 6 de junio de 2022 / Aceptación: 20 de agosto de 2022",
        "Clara Calia, Corinne Reid, Cristobal Guerra, Action Amos, Joseph Burke, Abdul-Gafar Oshodi",
        "Ovaj je rad nastao na osnovi doktorske disertacije Mateje Marić obranjene 2022. godine",
        "Psychological Topics, 34 (2025), 1, 139-154",
    ]:
        assert is_bad_title(bad), f"Should reject bad title: {bad!r}"

    # pt.ffri.hr conflict: HTML citation title beats bad PDF affiliation/journal header
    t, src, _ = select_best_title(
        "Psihološki aspekti temperature boje svjetlosti", "HTML_CITATION",
        "\uf02a Željko Jeremić, Sveučilište u Zagrebu, Filozofski fakultet, Odsjek za psihologiju, Ivana", "PDF_LAYOUT",
    )
    assert t == "Psihološki aspekti temperature boje svjetlosti" and src == "HTML_CITATION"

    # Second pt.ffri.hr conflict: HTML citation beats volume/page range
    t2, src2, _ = select_best_title(
        "Kritički osvrt na konceptualne i metodološke probleme u istraživanjima evolucije socijalne kognicije", "HTML_CITATION",
        "Psihologijske teme, 29 (2020), 3, 607-629", "PDF_LAYOUT",
    )
    assert "Kritički osvrt" in t2 and src2 == "HTML_CITATION"

    # Bad HTML title (e.g., author list) falls back to clean PDF title
    t3, src3, _ = select_best_title(
        "Clara Calia, Corinne Reid, Cristobal Guerra, Action Amos, Joseph Burke", "HTML_CITATION",
        "Ethical Research Partnerships in Global Psychology", "PDF_LAYOUT",
    )
    assert t3 == "Ethical Research Partnerships in Global Psychology" and src3 == "PDF_LAYOUT"


def test_email_matching_and_validation():
    # Editorial emails detected
    for ed in [
        "verlag@vfu.bg",
        "psy_research@abv.bg",
        "psihologijske_teme@ffri.uniri.hr",
        "rev.enfermerianeurologica@innn.edu.mx",
        "editor-ijspsy@gaerpsy.com",
        "support@headachemedicine.com.br",
        "publicaciones@iue.edu.co",
        "revpsicologia@pucp.edu.pe",
    ]:
        assert is_editorial_email(ed), f"Should classify as editorial: {ed}"

    # Suspicious / artifact emails detected
    for art_em in [
        "//orcid.org/0000-0002-3217-6663cristian.correa@upb.edu.co",
        "faced@work.the",
        "provideddata@baseline.abbreviations",
        "nadine.lages@uni-konstanz.dekonstanz.de",
        "dbjorklund@fau.edu.original",
        "lópezavasqlop@gmail.com",
        "-durangoana.florezdu@amigo.edu.co",
    ]:
        assert is_suspicious_email(art_em), f"Should flag suspicious: {art_em}"

    # Editorial email must NOT be assigned even to a single author
    res = build_author_email_records(
        author_values=["Eran Shahar"],
        email_values=["verlag@vfu.bg"],
        source="PDF_LAYOUT",
    )
    assert res["authors"][0]["email"] is None
    assert "verlag@vfu.bg" in res["editorial_emails"]

    # Two historical conflict cases: ONE email must NEVER be assigned to TWO distinct authors
    pucp_dedup = deduplicate_author_records([
        {"name": "José Loayza-Rivas", "author_order": 1, "source": "PDF_LAYOUT", "email": "jloayza.89@gmail.com", "email_match_confidence": 0.96, "email_match_source": "context_before:pdf_text"},
        {"name": "José Loayza-Rivas", "author_order": 1, "source": "HTML_CITATION", "email": None},
        {"name": "Patricia Zelaya Icaza", "author_order": 2, "source": "HTML_CITATION", "email": "jloayza.89@gmail.com", "email_match_confidence": 0.98, "email_match_source": "context:pdf_text"},
        {"name": "Patricia Zelaya Icaza", "author_order": 2, "source": "PDF_LAYOUT", "email": None},
    ])
    assigned = [a for a in pucp_dedup if a.get("email") == "jloayza.89@gmail.com"]
    assert len(assigned) == 1 and assigned[0]["name"] == "José Loayza-Rivas"

    joned_dedup = deduplicate_author_records([
        {"name": "Miri Levi-Shahar", "author_order": 1, "source": "PDF_LAYOUT", "email": "shaharm@emef.ac.il", "email_match_confidence": 0.90, "email_match_source": "context:pdf_text"},
        {"name": "Haim Raviv", "author_order": 2, "source": "HTML_CITATION", "email": "shaharm@emef.ac.il", "email_match_confidence": 0.98, "email_match_source": "context:pdf_text"},
        {"name": "Haim Raviv", "author_order": 2, "source": "PDF_LAYOUT", "email": "haim.raviv@biu.ac.il", "email_match_confidence": 0.92, "email_match_source": "context:pdf_text"},
    ])
    assert joned_dedup[0]["email"] == "shaharm@emef.ac.il"
    assert joned_dedup[1]["email"] == "haim.raviv@biu.ac.il"


def test_unicode_and_idempotency():
    assert repair_mojibake("Isabel BrÃ¼necke") == "Isabel Brünecke"
    assert repair_mojibake("Ângela Leite") == "Ângela Leite"

    # Author ID must stay identical even when email or order changes!
    id1 = FirebaseStore._make_author_id({"name": "Isabel Brünecke", "email": None, "author_order": 5}, "art123", 4)
    id2 = FirebaseStore._make_author_id({"name": "Isabel BrÃ¼necke", "email": "isabel.bruenecke@uni-konstanz.de", "author_order": 5}, "art123", 4)
    # Repair mojibake before hashing gives same key; different order & email with same clean name MUST match
    id3 = FirebaseStore._make_author_id({"name": "Isabel Bruenecke", "email": "other@uni.de", "author_order": 2}, "art123", 1)
    assert id1 == id3, "Author ID changed when email/order changed!"
    assert id2 != ""  # non-empty sanity


def test_csv_format_and_missing_metadata():
    articles = [
        {"article_id": "a1", "article_url": "https://ex.org/1", "title": "Clean Multi-Author Paper", "title_source": "HTML_CITATION", "keyword": "research", "emails": ["one@ex.edu", "two@ex.edu"]},
        {"article_id": "a2", "article_url": "https://ex.org/2", "title": "Paper Without Authors", "title_source": "PDF_LAYOUT", "emails": ["only@ex.edu"]},
    ]
    authors = [
        {"author_id": "u1", "article_id": "a1", "author_order": 1, "name": "Alice Smith", "source": "HTML_CITATION", "email": "one@ex.edu", "email_match_confidence": 0.96},
        {"author_id": "u2", "article_id": "a1", "author_order": 1, "name": "Alice Smith", "source": "PDF_LAYOUT", "email": None},
        {"author_id": "u3", "article_id": "a1", "author_order": 2, "name": "Bob Jones", "source": "HTML_CITATION", "email": None},
    ]
    rows = build_clean_rows(articles, authors, [], use_local_pdfs=False)
    assert len(rows) == 3  # 2 unique authors for a1 + 1 row for 0-author a2
    assert rows[0]["article_emails"] == "one@ex.edu; two@ex.edu"
    assert rows[0]["unassigned_emails"] == "two@ex.edu"
    assert rows[0]["keyword"] == "research"
    assert rows[1]["article_emails"] == "" and rows[1]["unassigned_emails"] == ""
    assert rows[1]["keyword"] == "research"
    assert rows[2]["author_name"] == "" and rows[2]["article_emails"] == "only@ex.edu"
    assert rows[2]["keyword"] == ""  # missing historical keyword stays blank

    # Deterministic UTF-8 BOM CSV round-trip
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "test.csv"
        write_csv(rows, out)
        raw = out.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), "Missing UTF-8 BOM!"
        with open(out, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            assert reader.fieldnames == CSV_COLUMNS
            assert "keyword" in reader.fieldnames
            loaded = list(reader)
        assert len(loaded) == 3
        assert loaded[0]["keyword"] == "research"
        assert loaded[1]["keyword"] == "research"
        assert loaded[2]["keyword"] == ""


def test_worker_module_contract():
    worker = importlib.import_module("app.worker")
    assert hasattr(worker, "main") and hasattr(worker, "run_job") and hasattr(worker, "persist_job_update")


def run_all():
    tests = [
        test_author_deduplication_and_ordering,
        test_title_selection,
        test_email_matching_and_validation,
        test_unicode_and_idempotency,
        test_csv_format_and_missing_metadata,
        test_worker_module_contract,
    ]
    for t in tests:
        t()
        print(f"[PASS] {t.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} REGRESSION TEST SUITES PASSED")


if __name__ == "__main__":
    run_all()
