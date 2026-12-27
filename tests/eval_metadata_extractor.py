"""Repeatable evaluator for PDF title and author extraction (no OCR needed)."""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.metadata_extractor import extract_pdf_metadata

DATASET_PATH = ROOT / "tests" / "golden_metadata_dataset.json"
PDF_DIR = ROOT / "data" / "pdfs"


def norm_str(value: str | None) -> str:
    value = unicodedata.normalize("NFKC", value or "")
    value = value.casefold()
    value = re.sub(r"[\u2010-\u2015]", "-", value)
    value = re.sub(r"[\u2018\u2019]", "'", value)
    value = re.sub(r"\s+", " ", value).strip(" .,:;")
    return value


def norm_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold()
    return " ".join(re.findall(r"[a-z0-9]+", value))


def evaluate() -> dict:
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    title_good = 0
    title_sims = []
    auth_tp = auth_fp = auth_fn = 0
    full_author_exact = 0
    passed = 0

    for case in cases:
        pdf_path = PDF_DIR / case["pdf_file"]
        res = extract_pdf_metadata(pdf_path)

        got_title = res.get("title") or ""
        exp_title = case["expected_title"]
        sim = SequenceMatcher(None, norm_str(got_title), norm_str(exp_title)).ratio()
        title_sims.append(sim)
        t_ok = sim >= 0.90
        if t_ok:
            title_good += 1

        got_authors = res.get("authors") or []
        exp_authors = case["expected_authors"]

        got_set = [norm_name(a) for a in got_authors]
        exp_set = [norm_name(a) for a in exp_authors]

        tp = sum(1 for g in got_set if g in exp_set)
        fp = sum(1 for g in got_set if g not in exp_set)
        fn = sum(1 for e in exp_set if e not in got_set)
        auth_tp += tp
        auth_fp += fp
        auth_fn += fn

        a_exact = (got_set == exp_set)
        if a_exact:
            full_author_exact += 1

        ok = t_ok and a_exact
        if ok:
            passed += 1
        tag = "PASS" if ok else "FAIL"
        print(f"[{tag}] {case['id']:20s} | title_sim={sim:.2f} | authors TP={tp}/{len(exp_set)} FP={fp} FN={fn} exact={a_exact}")
        if not t_ok:
            print(f"    got title: {got_title!r}")
            print(f"    exp title: {exp_title!r}")
        if not a_exact:
            print(f"    got auths: {got_authors}")
            print(f"    exp auths: {exp_authors}")

    ap = auth_tp / (auth_tp + auth_fp) if (auth_tp + auth_fp) else 0.0
    ar = auth_tp / (auth_tp + auth_fn) if (auth_tp + auth_fn) else 0.0
    af1 = 2 * ap * ar / (ap + ar) if (ap + ar) else 0.0
    avg_sim = sum(title_sims) / len(title_sims) if title_sims else 0.0

    print("\n" + "=" * 75)
    print(f"TITLE ACCURACY  : {title_good} / {len(cases)} (sim>=0.90) | avg_sim={avg_sim:.3f}")
    print(f"AUTHOR EXTRACTION: TP={auth_tp} FP={auth_fp} FN={auth_fn}")
    print(f"                   Precision={ap:.3f}  Recall={ar:.3f}  F1={af1:.3f}")
    print(f"FULL AUTHOR LIST: {full_author_exact} / {len(cases)} exact (ordered)")
    print(f"CASES PASSED    : {passed} / {len(cases)}")
    print("=" * 75)

    return {
        "title_good": title_good,
        "avg_title_sim": round(avg_sim, 4),
        "auth_precision": round(ap, 4),
        "auth_recall": round(ar, 4),
        "auth_f1": round(af1, 4),
        "full_author_exact": full_author_exact,
        "passed": passed,
        "total": len(cases),
    }


if __name__ == "__main__":
    evaluate()
