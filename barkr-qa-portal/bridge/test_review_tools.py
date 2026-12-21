import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("review_tools", Path(__file__).with_name("review_tools.py"))
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)


@pytest.fixture(autouse=True)
def engine_path(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))


def prepare(tmp_path, payload, issues, mode="input"):
    source = tmp_path / "feed.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"issues" if mode == "input" else "rows": issues}), encoding="utf-8")
    output = tmp_path / "review.json"
    result = review.prepare(source, evidence, mode, output)
    return source, output, result


def issue(record="bad-id", field="signed", **extra):
    return {"record_id": record, "table_name": "feed", "column_name": field, "status": "FAIL", "actual_value": "yes", "expected_value": "boolean", **extra}


def test_repeated_column_names_use_bounded_cache_without_changing_normalization(monkeypatch):
    from src import file_source
    original = file_source._normalize_column_name
    calls = []

    def counted(value):
        calls.append(value)
        return original(value)

    review._normalized_text.cache_clear()
    monkeypatch.setattr(file_source, "_normalize_column_name", counted)
    try:
        for _ in range(100):
            assert review.normalized("AssetPrice") == "asset_price"
            assert review.normalized("asset-price") == "asset_price"
        assert calls == ["AssetPrice", "asset-price"]
        for value in (None, 123, ["column"]):
            assert review.normalized(value) == original(str(value))
        for number in range(5_000):
            review.normalized(f"column-{number}")
        assert review._normalized_text.cache_info().currsize == 4096
    finally:
        review._normalized_text.cache_clear()


def test_record_rendering_resolves_only_passing_checks(monkeypatch):
    payload = {"id": "one", "signed": "yes", "title": "Keep"}
    failed = {"id": "failed", "recordId": "one", "table": "feed", "field": "signed", "pointer": [0, "signed"],
              "reason": "Invalid boolean", "checks": [], "editable": True}
    checks = [{"json_id": "one", "field": "signed", "status": "FAIL"},
              {"json_id": "one", "field": "title", "status": "PASS"}]
    original = review.resolve_field
    calls = []

    def counted(record, field, mode):
        calls.append(field)
        return original(record, field, mode)

    monkeypatch.setattr(review, "resolve_field", counted)
    result = review.build_records([("feed", [0], payload)], [failed], {"rows": checks}, "check", "all", None)
    assert calls == ["title"]
    assert result[0]["failedCount"] == 1
    assert result[0]["passedCount"] == 1
    assert result[0]["fields"][1]["status"] == "FAILED"
    assert result[0]["fields"][2]["status"] == "PASSED"
    assert "status" not in failed


@pytest.mark.parametrize("mode", ["input", "check", "database"])
def test_streamed_review_preserves_all_fields_findings_and_source(tmp_path, monkeypatch, mode):
    payload = [{"id": "bad-id", "signed": "yes", "title": "Keep this", "asset_price": [{"amount": 2.0}]}]
    issues = [issue()] if mode == "input" else [{"json_id": "bad-id", "field": "signed", "status": "FAIL", "actual": "yes", "expected": True}]
    source, index, expected = prepare(tmp_path, payload, issues, mode)
    evidence = tmp_path / "evidence.json"
    original = source.read_bytes(), evidence.read_bytes()
    # The production path must not retain the expanded rows as one giant list.
    monkeypatch.setattr(review, "build_records", lambda *_a: pytest.fail("Expanded review was materialized in memory"))
    metadata = review.prepare(source, evidence, mode, tmp_path / "streamed.json", stream=True)
    assert "records" not in metadata
    assert json.loads((tmp_path / "streamed.json").read_text()) == expected
    assert (source.read_bytes(), evidence.read_bytes()) == original


def test_streamed_review_failure_keeps_previous_complete_index(tmp_path, monkeypatch):
    source, index, _ = prepare(tmp_path, [{"id": "bad-id", "signed": "yes"}], [issue()])
    before = index.read_bytes()

    def interrupted(*_args):
        yield {"id": "partially-written-row"}
        raise OSError("simulated interrupted write")

    monkeypatch.setattr(review, "iter_records", interrupted)
    with pytest.raises(OSError, match="interrupted write"):
        review.prepare(source, tmp_path / "evidence.json", "input", index, stream=True)
    assert index.read_bytes() == before
    assert not index.with_suffix(".json.tmp").exists()


def test_legacy_native_findings_gain_exact_origins_without_changing_original_evidence(tmp_path):
    payload = [{"ID": "record-1", "asset_type": "Card", "asset_price": [{"amount": 100}]}]
    source = tmp_path / "feed.json"; source.write_text(json.dumps(payload))
    failures = [{"record_id": "record-1", "record_index": 0, "column_name": "asset_price[0].amount", "field": "asset_price[0].amount", "status": "FAIL", "message": "Readable explanation", "rule_id": "SOT-VALUE"}]
    evidence = tmp_path / "evidence.json"; evidence.write_text(json.dumps({"rows": failures}))
    original = tmp_path / "sot_report_original_issues.json"
    original.write_text(json.dumps([{"problematic_key": "asset_price[amount]", "issue": "Expected float; found integer. In list item 0.", "affected_ids": ["record-1"]}]))
    before = evidence.read_bytes(), original.read_bytes()
    result = review.prepare(source, evidence, "check", tmp_path / "review.json")
    check = result["rows"][0]["checks"][0]
    assert check["nativeKey"] == "asset_price[amount]"
    assert check["nativeIssue"] == "Expected float; found integer. In list item 0."
    assert (evidence.read_bytes(), original.read_bytes()) == before
    assert result["formatVersion"] == 3


def test_legacy_checks_on_the_same_field_keep_their_distinct_native_errors(tmp_path):
    payload = [{"ID": "record-1", "asset_type": "Card", "asset_price": [{"amount": 100}]}]
    source = tmp_path / "feed.json"; source.write_text(json.dumps(payload))
    key = "asset_price[amount]"
    messages = ["Expected float; found integer. In list item 0.", "Database compatibility: Separate database error. In list item 0."]
    reasons = ["'asset_price[0].amount' contains 100 as JSON integer; the SOT requires float. The current verifier strictly distinguishes integers from floats.", "Separate database error. In list item 0."]
    rows = [{"record_id": "record-1", "record_index": 0, "column_name": "asset_price[0].amount", "field": "asset_price[0].amount", "status": "FAIL", "message": reason, "rule_id": "SOT-VALUE"} for reason in reasons]
    evidence = tmp_path / "evidence.json"; evidence.write_text(json.dumps({"rows": rows}))
    (tmp_path / "sot_report_original_issues.json").write_text(json.dumps([{"problematic_key": key, "issue": message, "affected_ids": ["record-1"]} for message in messages]))
    result = review.prepare(source, evidence, "check", tmp_path / "review.json")
    assert len(result["rows"]) == 1
    assert [check["nativeIssue"] for check in result["rows"][0]["checks"]] == messages


def test_typed_edits_preserve_original_wrapper_casing_and_unrelated_fields(tmp_path):
    payload = {"records": [{"ID": "bad-id", "Signed": "yes", "title": "Keep this", "price": 20}], "metadata": {"batch": 7}}
    source, index, result = prepare(tmp_path, payload, [issue()])
    row = result["rows"][0]
    assert row["editable"] and row["pointer"] == ["records", 0, "Signed"]
    corrections = tmp_path / "changes.json"
    corrections.write_text(json.dumps({"changes": [{"id": row["id"], "value": True}]}))
    output = tmp_path / "corrected/feed.json"
    review.apply(source, index, corrections, output)
    assert json.loads(source.read_text()) == payload
    corrected = json.loads(output.read_text())
    assert corrected["records"][0]["Signed"] is True
    assert corrected["records"][0]["title"] == "Keep this"
    assert corrected["metadata"] == {"batch": 7}


def test_duplicates_and_passing_fields_cannot_be_edited(tmp_path):
    source, index, result = prepare(tmp_path, [{"id": "bad-id", "signed": "yes"}, {"id": "bad-id", "signed": "yes"}], [issue(), issue(field="title", status="PASS")])
    assert len(result["rows"]) == 1 and not result["rows"][0]["editable"]
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps({"changes": [{"id": result["rows"][0]["id"], "value": True}]}))
    with pytest.raises(ValueError, match="uniquely identified"):
        review.apply(source, index, changes, tmp_path / "corrected.json")


def test_same_field_findings_are_grouped_and_nested_values_resolve(tmp_path):
    source, index, result = prepare(tmp_path, [{"id": "bad-id", "asset_price": [{"amount": "wrong"}]}], [issue(field="asset_price[0].amount"), issue(field="asset_price[0].amount", rule_id="TYPE-002")])
    assert result["findingCount"] == 2 and len(result["rows"]) == 1
    assert len(result["rows"][0]["checks"]) == 2
    assert result["rows"][0]["pointer"] == [0, "asset_price", 0, "amount"]


def test_sot_key_structure_findings_require_source_edit_instead_of_value_edit(tmp_path):
    reason = "Correct JSON keys/order in the source and upload it again."
    source, index, result = prepare(tmp_path, [{"id": "bad-id", "signed": "yes"}],
                                    [issue(editable=False, edit_reason=reason)])
    assert not result["rows"][0]["editable"]
    assert result["rows"][0]["pointer"] is None
    assert result["rows"][0]["editReason"] == reason


def test_check_json_aliases_use_actual_source_keys_and_database_findings_stay_read_only(tmp_path):
    source, index, result = prepare(tmp_path, {"data": [{"ID": "record-1", "source_name": "Source"}]}, [{"json_id": "record-1", "field": "auction_house", "status": "FAIL"}], mode="check")
    assert result["rows"][0]["pointer"] == ["data", 0, "source_name"]
    evidence = tmp_path / "evidence.json"
    result = review.prepare(None, evidence, "database", tmp_path / "database-review.json")
    assert not result["rows"][0]["editable"]
    assert result["rows"][0]["editReason"] == "Database-only finding"


def test_changed_originals_and_unrecognized_ids_are_rejected(tmp_path):
    source, index, result = prepare(tmp_path, [{"id": "bad-id", "signed": "yes"}], [issue()])
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps({"changes": [{"id": "invented-id", "value": True}]}))
    with pytest.raises(ValueError, match="uniquely identified"):
        review.apply(source, index, changes, tmp_path / "corrected.json")
    source.write_text('[{"id":"changed"}]')
    with pytest.raises(ValueError, match="original file changed"):
        review.apply(source, index, changes, tmp_path / "corrected.json")


def test_table_wrappers_and_missing_values_keep_exact_record_locations(tmp_path):
    source, index, result = prepare(tmp_path, {"Artwork Records": [{"id": "bad-id", "signed": None}]}, [issue(table_name="artwork_records"), issue(table_name="artwork_records", field="title")])
    assert result["rows"][0]["pointer"] == ["Artwork Records", 0, "signed"]
    assert result["rows"][1]["originalMissing"] is True
    assert result["rows"][1]["pointer"] == ["Artwork Records", 0, "title"]


def test_full_row_has_failed_passed_and_unchecked_columns_without_inventing_checks(tmp_path):
    source, index, result = prepare(tmp_path, [{"id": "bad-id", "signed": "yes", "title": "Keep this", "count": 10}], [issue()])
    evidence = tmp_path / "evidence.json"
    data = json.loads(evidence.read_text())
    data["validators"] = ["null_validation"]
    evidence.write_text(json.dumps(data))
    result = review.prepare(source, evidence, "input", index)
    complete = result["records"][0]
    assert complete["rowNumber"] == 1 and complete["status"] == "FAILED"
    fields = {field["field"]: field for field in complete["fields"]}
    assert set(fields) == {"id", "signed", "title", "count"}
    assert fields["signed"]["status"] == "FAILED" and fields["signed"]["editable"]
    assert fields["title"]["status"] == "PASSED" and not fields["title"]["editable"]
    assert fields["count"]["status"] == "NOT_CHECKED"
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps({"changes": [{"id": fields["title"]["id"], "value": "tamper"}]}))
    with pytest.raises(ValueError, match="uniquely identified"):
        review.apply(source, index, changes, tmp_path / "corrected.json")


def test_record_coverage_includes_passing_selected_rows_and_keeps_limits_exact(tmp_path):
    payload = [{"id": "one", "title": "First"}, {"id": "two", "title": "Second"}, {"id": "three", "title": "Unselected"}]
    source, index, result = prepare(tmp_path, payload, [])
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"issues": [], "review_records": [{"table": "feed", "recordId": record["id"], "fingerprint": review.fingerprint(record), "checkedFields": ["id", "title"]} for record in payload[:2]]}))
    result = review.prepare(source, evidence, "input", index)
    assert [record["recordId"] for record in result["records"]] == ["one", "two"]
    assert all(record["status"] == "PASSED" for record in result["records"])
    assert result["records"][0]["fields"][1]["originalValue"] == "First"


def test_database_rows_show_real_pass_and_fail_checks(tmp_path):
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"rows": [{"json_id": "one", "field": "title", "status": "PASS", "actual_value": "Title"}, {"json_id": "one", "field": "signed", "status": "FAIL", "actual_value": "yes", "message": "Invalid boolean"}, {"json_id": "two", "field": "title", "status": "PASS", "actual_value": "Other"}]}))
    result = review.prepare(None, evidence, "database", tmp_path / "index.json")
    assert [row["status"] for row in result["records"]] == ["FAILED", "PASSED"]
    assert [field["status"] for field in result["records"][0]["fields"]] == ["PASSED", "FAILED"]
    assert not any(field["editable"] for row in result["records"] for field in row["fields"])


def test_legacy_origins_upgrade_keeps_stable_field_ids_without_rebuilding_full_rows(tmp_path, monkeypatch):
    import hashlib
    payload = [{"ID": "record-1", "asset_type": "Card", "asset_price": [{"amount": 100}]}]
    source = tmp_path / "feed.json"; source.write_text(json.dumps(payload))
    failures = [{"record_id": "record-1", "record_index": 0, "column_name": "asset_price[0].amount", "field": "asset_price[0].amount", "status": "FAIL", "message": "Price’s type must be float", "rule_id": "SOT-VALUE"}]
    evidence = tmp_path / "evidence.json"; evidence.write_text(json.dumps({"rows": failures}))
    native = tmp_path / "sot_report_original_issues.json"
    native.write_text(json.dumps([{"problematic_key": "asset_price[amount]", "issue": "Expected float; found integer. In list item 0.", "affected_ids": ["record-1"]}]))
    complete = review.prepare(source, evidence, "check", tmp_path / "index.json")
    before = source.read_bytes(), evidence.read_bytes(), native.read_bytes()
    monkeypatch.setattr(review, "build_records", lambda *args: pytest.fail("provenance must not rebuild source rows"))
    output = tmp_path / "origins.json"; review.prepare_origins(source, evidence, "check", output)
    origins = json.loads(output.read_text())["origins"]
    row = complete["rows"][0]; check = origins[row["id"]][0]
    assert check["nativeKey"] == "asset_price[amount]"
    assert check["nativeIssue"] == "Expected float; found integer. In list item 0."
    assert check["reasonHash"] == hashlib.sha256(row["reason"].encode()).hexdigest()
    assert before == (source.read_bytes(), evidence.read_bytes(), native.read_bytes())
