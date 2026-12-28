"""Unit tests for cross-repository deduplication preserving multi-repository provenance."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repository_deduplication import deduplicate_repository_records


def test_dedup_by_doi_pmcid_url_and_title_similarity():
    records = [
        {
            "repository_id": "pmc",
            "title": "Neuroplasticity After Cognitive Rehabilitation in Stroke Patients",
            "doi": "10.1000/ABC.2026.1",
            "external_ids": {"pmcid": "PMC123456"},
            "authors": [{"name": "Elena Varela", "author_order": 1}],
            "affiliations": ["Hospital A"],
            "emails": [],
        },
        {
            "repository_id": "europepmc",
            "title": "Neuroplasticity After Cognitive Rehabilitation in Stroke Patients",
            "doi": "https://doi.org/10.1000/abc.2026.1",
            "external_ids": {"pmcid": "PMC123456", "pmid": "40000001"},
            "authors": [{"name": "Elena Varela", "author_order": 1}],
            "affiliations": ["Hospital B"],
            "emails": ["elena@hospital.org"],
        },
        {
            "repository_id": "medrxiv",
            "title": "Neuroplasticity after cognitive rehabilitation in stroke patients!",
            "doi": None,
            "external_ids": {},
            "authors": [{"name": "Elena Varela", "author_order": 1}],
        },
        {
            "repository_id": "zenodo",
            "title": "Neuroplasticity After Cognitive Rehabilitation in Stroke Patients",
            "doi": "10.5281/zenodo.99999",
            "authors": [{"name": "Completely Different Author", "author_order": 1}],
        },
    ]
    unique, stats = deduplicate_repository_records(records)
    assert stats["unique_count"] == 2
    assert stats["duplicates_merged"] == 2
    assert stats["by_doi"] == 1
    assert stats["by_title_author"] == 1
    merged = unique[0]
    assert merged["repositories"] == ["pmc", "europepmc", "medrxiv"]
    assert merged["external_ids"]["pmid"] == "40000001"
    assert merged["affiliations"] == ["Hospital A", "Hospital B"]
    assert merged["emails"] == ["elena@hospital.org"]
    # Distinct author with same title MUST NOT be merged.
    assert unique[1]["repositories"] == ["zenodo"]


def test_version_aware_and_title_only_safeguards():
    records = [
        {"repository_id": "preprints_org", "title": "Biomarkers of Early Dementia Progression", "doi": "10.20944/preprints202601.100.v1", "authors": [{"name": "Sara Bell", "author_order": 1}]},
        {"repository_id": "preprints_org", "title": "Biomarkers of Early Dementia Progression", "doi": "10.20944/preprints202601.100.v2", "authors": [{"name": "Sara Bell", "author_order": 1}]},
        # Same title, missing authors -> MUST NOT merge solely on title!
        {"repository_id": "zenodo", "title": "Biomarkers of Early Dementia Progression", "doi": None, "authors": []},
    ]
    unique, stats = deduplicate_repository_records(records)
    assert stats["unique_count"] == 3
    assert stats["distinct_versions_preserved"] == 1


def main():
    test_dedup_by_doi_pmcid_url_and_title_similarity()
    print("PASS: test_dedup_by_doi_pmcid_url_and_title_similarity")
    test_version_aware_and_title_only_safeguards()
    print("PASS: test_version_aware_and_title_only_safeguards")
    print("\nALL 2/2 REPOSITORY DEDUPLICATION TESTS PASSED")


if __name__ == "__main__":
    main()
