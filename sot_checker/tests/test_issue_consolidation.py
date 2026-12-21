"""Report grouping must preserve evidence without quadratic ID-list scans."""
import importlib
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


@pytest.fixture(params=["sot_checker", "pushing_data_to_db"])
def verifier(request):
    return importlib.import_module(f"{request.param}.loader.sot_schema_verifier")


def test_grouping_preserves_first_seen_order_and_original_evidence(verifier, tmp_path):
    issues = [
        {"problematic_key": "$file", "issue": "Unreadable file", "affected_ids": []},
        {"problematic_key": "year", "issue": "Invalid type", "affected_ids": ["b", "a", "b"]},
        {"problematic_key": "price", "issue": "Invalid type", "affected_ids": ["a"]},
        {"problematic_key": "year", "issue": "Invalid type", "affected_ids": ["a", "c"]},
        {"problematic_key": "year", "issue": "Out of range", "affected_ids": ["b"]},
        {"problematic_key": "$file", "issue": "Unreadable file", "affected_ids": []},
    ]
    original = deepcopy(issues)
    expected = [
        {"problematic_key": "$file", "issue": "Unreadable file", "affected_ids": []},
        {"problematic_key": "year", "issue": "Invalid type", "affected_ids": ["b", "a", "c"]},
        {"problematic_key": "price", "issue": "Invalid type", "affected_ids": ["a"]},
        {"problematic_key": "year", "issue": "Out of range", "affected_ids": ["b"]},
    ]
    destination = tmp_path / "report.json"
    assert verifier._finalize_report(destination, issues) == expected
    assert json.loads(destination.read_text(encoding="utf-8")) == expected
    assert issues == original
    assert verifier._consolidate_issues([]) == []


def test_affected_id_membership_does_not_scan_all_previous_records(verifier):
    class CountedId(str):
        comparisons = 0

        def __hash__(self):
            # Unique, deterministic hashes avoid timing- or hash-seed assertions.
            return int(self)

        def __eq__(self, other):
            type(self).comparisons += 1
            return str.__eq__(self, other)

    count = 2_000
    issues = [
        {"problematic_key": "year", "issue": "Invalid type", "affected_ids": [CountedId(str(i))]}
        for i in range(count)
    ]
    issues += [
        {"problematic_key": "year", "issue": "Invalid type", "affected_ids": [CountedId(str(i))]}
        for i in range(count)
    ]
    grouped = verifier._consolidate_issues(issues)
    comparisons = CountedId.comparisons
    assert len(grouped) == 1
    assert list(map(str, grouped[0]["affected_ids"])) == [str(i) for i in range(count)]
    assert comparisons <= count * 2
