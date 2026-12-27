"""Repeatable evaluator for email extraction and author-email association."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.author_email_extractor import (
    extract_pdf_email_evidence,
    build_author_email_records,
)

DATASET_PATH = ROOT / "tests" / "golden_email_dataset.json"
PDF_DIR = ROOT / "data" / "pdfs"


def evaluate() -> dict:
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    email_tp = email_fp = email_fn = 0
    forbidden_hits = 0
    match_correct = match_wrong = match_missing = 0
    case_results = []

    for case in cases:
        pdf_path = PDF_DIR / case["pdf_file"]
        extracted = extract_pdf_email_evidence(pdf_path)
        built = build_author_email_records(
            author_values=case["authors"],
            email_values=extracted["emails"],
            email_evidence=extracted["email_evidence"],
            source="PDF_TEST",
        )

        got_emails = set(extracted["emails"])
        exp_emails = set(e.lower() for e in case["expected_author_emails"])
        forbidden = set(e.lower() for e in case.get("forbidden_emails", []))

        tp = len(got_emails & exp_emails)
        fp = len(got_emails - exp_emails)
        fn = len(exp_emails - got_emails)
        bad = got_emails & forbidden

        email_tp += tp
        email_fp += fp
        email_fn += fn
        forbidden_hits += len(bad)

        got_map = {a["name"]: a.get("email") for a in built["authors"]}
        exp_map = {k: v.lower() for k, v in case["expected_matches"].items()}

        c_ok = c_wrong = c_miss = 0
        for author, exp_email in exp_map.items():
            got_email = (got_map.get(author) or "").lower() or None
            if got_email == exp_email:
                c_ok += 1
            elif got_email is None:
                c_miss += 1
            else:
                c_wrong += 1

        # Also count false assignments to authors who shouldn't have one
        for author, got_email in got_map.items():
            if got_email and author not in exp_map:
                c_wrong += 1

        match_correct += c_ok
        match_wrong += c_wrong
        match_missing += c_miss

        status = "PASS" if (fp == 0 and fn == 0 and c_wrong == 0 and c_miss == 0) else "FAIL"
        print(f"[{status}] {case['id']:22s} | emails TP={tp} FP={fp} FN={fn} | match OK={c_ok} MISS={c_miss} WRONG={c_wrong}")
        if status == "FAIL":
            if got_emails - exp_emails:
                print(f"    extra emails : {sorted(got_emails - exp_emails)}")
            if exp_emails - got_emails:
                print(f"    missing email: {sorted(exp_emails - got_emails)}")
            for a, exp_e in exp_map.items():
                got_e = got_map.get(a)
                if (got_e or "").lower() != exp_e:
                    print(f"    unmatched/bad: {a} -> got={got_e!r}, expected={exp_e!r}")
            for a, got_e in got_map.items():
                if got_e and a not in exp_map:
                    print(f"    false assign : {a} -> {got_e!r}")

        case_results.append({
            "id": case["id"],
            "status": status,
            "email_tp": tp, "email_fp": fp, "email_fn": fn,
            "match_correct": c_ok, "match_missing": c_miss, "match_wrong": c_wrong,
        })

    email_p = email_tp / (email_tp + email_fp) if (email_tp + email_fp) else 0.0
    email_r = email_tp / (email_tp + email_fn) if (email_tp + email_fn) else 0.0
    email_f1 = 2 * email_p * email_r / (email_p + email_r) if (email_p + email_r) else 0.0

    match_total_exp = match_correct + match_missing
    match_p = match_correct / (match_correct + match_wrong) if (match_correct + match_wrong) else 0.0
    match_r = match_correct / (match_total_exp) if match_total_exp else 0.0

    print("\n" + "=" * 70)
    print(f"EMAIL EXTRACTION : TP={email_tp} FP={email_fp} FN={email_fn} (forbidden hits={forbidden_hits})")
    print(f"                   Precision={email_p:.3f}  Recall={email_r:.3f}  F1={email_f1:.3f}")
    print(f"AUTHOR MATCHING  : OK={match_correct} MISS={match_missing} WRONG={match_wrong}")
    print(f"                   Precision={match_p:.3f}  Recall={match_r:.3f}")
    print(f"CASES PASSED     : {sum(1 for r in case_results if r['status'] == 'PASS')} / {len(case_results)}")
    print("=" * 70)

    return {
        "email_tp": email_tp, "email_fp": email_fp, "email_fn": email_fn,
        "forbidden_hits": forbidden_hits,
        "email_precision": round(email_p, 4),
        "email_recall": round(email_r, 4),
        "email_f1": round(email_f1, 4),
        "match_correct": match_correct, "match_missing": match_missing, "match_wrong": match_wrong,
        "match_precision": round(match_p, 4),
        "match_recall": round(match_r, 4),
    }


if __name__ == "__main__":
    evaluate()
