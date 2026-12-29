import csv
import json
from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sot_checker.checker import check_sot_json
from sot_checker.reporting import FailureSummary, csv_row, write_reports

SAMPLE = Path(__file__).resolve().parents[1] / "examples/watch_valid.json"


def report_for(tmp_path, changes=None, missing=None):
    row = deepcopy(json.loads(SAMPLE.read_text())[0])
    if changes:
        row.update(changes)
    if missing:
        row.pop(missing)
    source = tmp_path / "input.json"
    source.write_text(json.dumps([row]))
    return check_sot_json(source, tmp_path / "sot_report.json")


def test_unapproved_source_clearly_states_the_key_is_present(tmp_path):
    report = report_for(tmp_path, {"source_name": "Unlisted_Auction"})
    issue = next(i for i in report["issues"] if i["column_name"] == "source_name")
    assert issue["failure_type"] == "Source is not in the allowed list"
    assert 'is present with value "Unlisted_Auction"' in issue["message"]
    assert issue["actual_type"] == "string"
    assert issue["expected_value"].startswith("Allowed values:")
    assert issue["expected_value"] != issue["message"]
    assert "allowed-source list" in issue["suggested_action"]


def test_missing_null_and_empty_string_have_distinct_csv_values(tmp_path):
    missing = next(i for i in report_for(tmp_path, missing="brand")["issues"] if i["column_name"] == "brand")
    # Text such as brand accepts null (missing-text policy); a date still does not.
    null = next(i for i in report_for(tmp_path, {"sale_date": None})["issues"] if i["column_name"] == "sale_date")
    assert csv_row(missing)["actual_value"] == "[KEY NOT PRESENT]"
    assert csv_row(null)["actual_value"] == "null"
    assert csv_row({**null, "actual_value": "", "actual_type": "string"})["actual_value"] == '""'
    assert missing["failure_type"] == "Missing required JSON key"
    assert null["failure_type"] == "Null is not allowed by the SOT datatype"


def test_invalid_date_and_strict_numeric_rules_include_actionable_explanations(tmp_path):
    report = report_for(tmp_path, {"sale_date": "N11781", "year_manufactured": "2020"})
    date = next(i for i in report["issues"] if i["failure_type"] == "Invalid date")
    assert '"N11781"' in date["message"] and "YYYY-MM-DD" in date["expected_value"]
    year = next(i for i in report["issues"] if i["column_name"] == "year_manufactured" and i["failure_type"] == "JSON datatype does not match SOT")
    assert "without quotation marks" in year["suggested_action"]
    assert "2020" in year["suggested_action"]


def test_strict_integer_price_is_not_described_as_a_missing_value(tmp_path):
    prices = json.loads(SAMPLE.read_text())[0]["asset_price"]
    prices[0]["amount"] = 50000
    report = report_for(tmp_path, {"asset_price": prices})
    issue = next(i for i in report["issues"] if i["column_name"] == "asset_price[0].amount")
    assert issue["failure_type"] == "Strict float rule rejects an integer"
    assert "50000.0" in issue["suggested_action"]
    assert issue["actual_type"] == "integer"


def test_summary_counts_findings_and_unique_records_separately_and_caps_samples():
    summary = FailureSummary()
    for index in range(8):
        for item in range(2):
            summary.add({"column_name": f"asset_price[{item}].amount", "asset_type": "Artwork", "failure_type": "Bad datatype",
                         "record_index": index, "record_id": str(index), "actual_value": "500", "actual_type": "string", "expected_value": "float"})
    group, = summary.rows()
    assert group["column_name"] == "asset_price[].amount"
    assert group["finding_count"] == 16
    assert group["affected_records"] == 8
    assert len(group["example_record_ids"]) == 5


def test_written_reports_keep_complete_findings_and_a_separate_grouped_summary(tmp_path):
    report = report_for(tmp_path, {"source_name": "Unlisted_Auction", "brand": None})
    write_reports(tmp_path, report)
    with (tmp_path / "sot_findings.csv").open(encoding="utf-8-sig", newline="") as handle:
        details = list(csv.DictReader(handle))
    with (tmp_path / "sot_failure_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
        groups = list(csv.DictReader(handle))
    assert len(details) == len(report["issues"])
    assert sum(int(g["finding_count"]) for g in groups) == len(details)
    assert all(row["record_number"] == "1" for row in details)
    assert next(row for row in details if row["column_name"] == "source_name")["actual_value"] == '"Unlisted_Auction"'


def test_refreshing_a_saved_report_preserves_original_and_never_runs_validation(tmp_path, monkeypatch):
    from sot_checker import refresh_reports
    from sot_checker.checker import _hash
    from sot_checker.loader import sot_schema_verifier
    run = tmp_path / 'RUN-OLD'
    artifacts = run / 'artifacts'; artifacts.mkdir(parents=True)
    (run / 'input').mkdir()
    row = json.loads(SAMPLE.read_text())[0]; row['source_name'] = 'Unlisted_Auction'
    source = run / 'input/watch.json'; source.write_text(json.dumps([row]))
    report = check_sot_json(source, artifacts / 'sot_report.json')
    native = report['original_issues'][0]
    old_csv = artifacts / 'sot_findings.csv'
    with old_csv.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=['table_name','record_index','record_id','column_name','rule_id','category','status','actual_value','expected_value','message'])
        writer.writeheader()
        writer.writerow({'table_name':'watch','record_index':0,'record_id':row['ID'],'column_name':'source_name','rule_id':'SOT-VALUE',
                         'category':'SOT','status':'FAIL','actual_value':'Unlisted_Auction','expected_value':native['issue'],'message':native['issue']})
    original_bytes = old_csv.read_bytes(); input_bytes = source.read_bytes()
    (run / 'run.json').write_text(json.dumps({'id':'RUN-OLD','status':'FAILED','fileSha256':_hash(source),'counts':{'failed':1}}))
    monkeypatch.setattr(sot_schema_verifier, 'verify_sot_json', lambda *a, **k: (_ for _ in ()).throw(AssertionError('Validation must not be rerun')))
    result = refresh_reports.refresh(run)
    assert result['findings'] == 1 and result['failure_groups'] == 1
    assert Path(result['original_backup']).read_bytes() == original_bytes
    assert source.read_bytes() == input_bytes
    with old_csv.open(encoding='utf-8-sig', newline='') as handle:
        current, = csv.DictReader(handle)
    assert current['failure_type'] == 'Source is not in the allowed list'
    assert 'is present' in current['message']


def test_new_sot_csvs_keep_formula_like_record_ids_as_text(tmp_path):
    report = report_for(tmp_path, {'source_name':'Unlisted_Auction'})
    report['issues'][0]['record_id'] = '=1+1'
    report.pop('failure_summary')
    write_reports(tmp_path, report)
    with (tmp_path / 'sot_findings.csv').open(encoding='utf-8-sig', newline='') as handle:
        row, = csv.DictReader(handle)
    assert row['record_id'] == "'=1+1"
