import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    spec = importlib.util.spec_from_file_location("rerun_ignore_bridge", Path(__file__).with_name("qa_bridge.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.events = []
    monkeypatch.setattr(module, "emit", lambda kind, **data: module.events.append({"type": kind, **data}))
    return module


def fixture(tmp_path, bridge, mutate=None):
    payload = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())
    payload[0]["ID"] = "accepted-invalid-id"
    if mutate:
        mutate(payload)
    source = tmp_path / "source.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    output = tmp_path / "parent"
    output.mkdir()
    args = SimpleNamespace(mode="input", run_id="RUN-PARENT", asset="watch", accepted_findings_file=None)
    assert bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start") is False
    native = json.loads((output / "sot_report_original_issues.json").read_text())
    snapshot = tmp_path / "accepted.json"
    snapshot.write_text(json.dumps(native), encoding="utf-8")
    args.accepted_findings_file = str(snapshot)
    child = tmp_path / "child"
    child.mkdir()
    bridge.events.clear()
    return args, source, child, snapshot, native


def test_accepted_value_finding_becomes_warning_without_changing_original_evidence(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    original = source.read_bytes()
    report = bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")
    assert report["status"] == "WARNING"
    assert report["issues"] == [] and report["ignored_count"] == 1
    assert report["ignored_issues"][0]["status"] == "IGNORED"
    assert json.loads((output / "sot_report.json").read_text())["status"] == "FAIL"
    assert json.loads((output / "sot_report_original_issues.json").read_text()) == native
    assert json.loads((output / "applied_ignores.json").read_text()) == [{"problematic_key": native[0]["problematic_key"], "issue": native[0]["issue"]}]
    assert source.read_bytes() == original
    assert not any(event.get("status") == "FAILED" for event in bridge.events)


def test_ignored_column_covers_its_sot_findings_throughout_the_rerun_file(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    payload = json.loads(source.read_text())
    payload.append({**payload[0], "ID": "new-invalid-id"})
    source.write_text(json.dumps(payload))
    report = bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")
    assert report["status"] == "WARNING" and not report["issues"]
    assert report["ignored_count"] == 2 and report["ignored_columns"] == ["ID"]


def test_ignored_column_excludes_all_its_sot_results_from_blocking(tmp_path, bridge):
    snapshot = tmp_path / "accepted.json"
    snapshot.write_text(json.dumps([dict(problematic_key="price", issue="Invalid type", affected_ids=["old-id"])]))
    rows = [dict(native_key="price", native_issue="Invalid type", record_id=id, rule_id="SOT-VALUE", status="FAIL") for id in ["old-id", "new-id"]]
    report = dict(status="FAIL", issues=rows, original_issues=[dict(problematic_key="price", issue="Invalid type", affected_ids=["old-id", "new-id"])])
    bridge.apply_accepted_findings(SimpleNamespace(accepted_findings_file=str(snapshot)), report, tmp_path)
    assert report["status"] == "WARNING" and report["issues"] == [] and report["ignored_count"] == 2


def test_another_issue_in_the_same_record_still_blocks_the_gate(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge, lambda payload: payload[0].update(year_manufactured="invalid-year"))
    assert len(native) > 1
    snapshot.write_text(json.dumps([next(row for row in native if row["problematic_key"] == "ID")]))
    assert bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start") is False
    assert bridge.events[-1]["counts"]["failed"] > 0
    assert bridge.events[-1]["counts"]["ignored"] == 1
    evidence = json.loads((output / "evidence.json").read_text())
    assert any(row["status"] == "IGNORED" for row in evidence["issues"])
    assert any(row["status"] == "FAIL" for row in evidence["issues"])


@pytest.mark.parametrize("kind", ["changed-message", "structure"])
def test_qa_accepted_column_covers_other_sot_rules_for_that_column(tmp_path, bridge, kind):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    if kind == "changed-message":
        native[0]["issue"] += " changed"
        snapshot.write_text(json.dumps(native))
    else:
        payload = json.loads(source.read_text())
        del payload[0]["brand"]
        source.write_text(json.dumps(payload))
        from sot_checker.checker import check_sot_json
        report = check_sot_json(source, tmp_path / "structure.json")
        snapshot.write_text(json.dumps(report["original_issues"]))
    report = bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")
    assert report["status"] == "WARNING" and report["issues"] == []
    assert report["ignored_count"] == (1 if kind == "changed-message" else 2)


@pytest.mark.parametrize("kind", ["fresh-run", "malformed-json", "empty-json"])
def test_unaccepted_or_nonwaivable_failures_remain_blocking(tmp_path, bridge, kind):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    if kind == "fresh-run":
        args.accepted_findings_file = None
    else:
        source.write_text("{invalid" if kind == "malformed-json" else "[]")
        snapshot.write_text(json.dumps([{"problematic_key": "$file", "issue": "Invalid JSON", "affected_ids": []}]))
    assert bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start") is False
    assert bridge.events[-1]["status"] == "FAILED"
    assert not any(event.get("name") == "qa" and event.get("status") == "RUNNING" for event in bridge.events)


@pytest.mark.parametrize("outcome", ["pass", "load-failure", "qa-failure", "unignored-column"])
def test_reviewed_sot_report_allows_loading_then_database_qa_only_when_accepted(tmp_path, bridge, monkeypatch, outcome):
    def missing_brand(payload):
        payload[0]["ID"] = "0f29d414-8f83-47c6-9be7-a6f666fa8a21"
        del payload[0]["brand"]
    args, source, output, snapshot, native = fixture(tmp_path, bridge, missing_brand)
    original = source.read_bytes()
    if outcome == "unignored-column":
        payload = json.loads(source.read_text())
        payload[0]["year_manufactured"] = "invalid-year"
        source.write_text(json.dumps(payload))
        original = source.read_bytes()
    from src import database, db_verifier
    from pushing_data_to_db import general_loader_script
    calls = []
    config = SimpleNamespace(host="fixture-host", port=55432, dbname="fixture_only", user="fixture", password="fixture-only")
    monkeypatch.setattr(database, "load_config", lambda root: config)
    def load(asset, path):
        assert "brand" not in json.loads(path.read_text())[0]
        calls.append("load")
        return 1 if outcome == "load-failure" else 0
    def connect(value):
        assert value is config and calls == ["load"]
        calls.append("connect")
        return SimpleNamespace(info=SimpleNamespace(dbname=config.dbname), set_session=lambda **settings: calls.append(settings), rollback=lambda: None, close=lambda: None)
    def verify(conn, batches):
        calls.append("verify")
        return SimpleNamespace(rows=[dict(status="FAIL" if outcome == "qa-failure" else "PASS")], queries=[], records_found=1, missing_records=0)
    monkeypatch.setattr(general_loader_script, "run_loader", load)
    monkeypatch.setattr(database, "connect", connect)
    monkeypatch.setattr(db_verifier, "verify_batches", verify)
    for name in ("QA_SOURCE_MODE", "PGCONNECT_TIMEOUT", "PGOPTIONS"):
        monkeypatch.setenv(name, "")
    monkeypatch.chdir(tmp_path)
    args.mode="check"; args.project=str(ROOT / "barkr-database-qa"); args.file=str(source)
    args.output=str(output); args.limit=None; args.balanced=False
    if outcome == "load-failure":
        with pytest.raises(RuntimeError, match="database loader failed"):
            bridge.run(args)
        assert calls == ["load"]
        assert any(event.get("name") == "qa" and event.get("status") == "SKIPPED" for event in bridge.events)
    else:
        bridge.run(args)
        if outcome == "unignored-column":
            assert calls == [] and bridge.events[-1]["status"] == "FAILED"
        else:
            assert calls == ["load", "connect", dict(readonly=True, autocommit=False), "verify"]
            assert bridge.events[-1]["status"] == ("FAILED" if outcome == "qa-failure" else "WARNING")
            assert bridge.events[-1]["counts"]["ignored"] == 1
            assert any(event.get("name") == "sot" and event.get("status") == "WARNING" for event in bridge.events)
    assert source.read_bytes() == original


def test_accepted_findings_do_not_turn_a_rerun_into_an_unqualified_pass(tmp_path, bridge, monkeypatch):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    from src import file_qa_engine, qa_engine
    import review_tools
    monkeypatch.setattr(file_qa_engine, "run_file_qa", lambda *args: SimpleNamespace(validator_errors=[], checks_executed=1, issues=[], validators_run=[]))
    monkeypatch.setattr(qa_engine, "build_summary", lambda *args: dict(status="PASS", checks_executed=1, passed=1, failed=0, warnings=0))
    monkeypatch.setattr(review_tools, "file_check_records", lambda *args: [])
    args.project = str(ROOT / "barkr-database-qa")
    args.output = str(output)
    args.file = str(source)
    args.limit = None
    args.balanced = False
    monkeypatch.chdir(tmp_path)
    for name in ("QA_SOURCE_MODE", "PGCONNECT_TIMEOUT", "PGOPTIONS"):
        monkeypatch.setenv(name, "")
    bridge.run(args)
    assert bridge.events[-1]["status"] == "WARNING"
    assert bridge.events[-1]["counts"]["failed"] == 0
    assert bridge.events[-1]["counts"]["ignored"] == 1
    assert any(event.get("name") == "qa" and event.get("status") == "RUNNING" for event in bridge.events)
    import csv
    rows = list(csv.DictReader((output / "detailed_report.csv").open(encoding="utf-8-sig")))
    assert any(row["status"] == "IGNORED" and row["stage"] == "SOT" for row in rows)


def test_corrupt_acceptance_snapshot_fails_closed(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    snapshot.write_text('{"invalid":true}')
    with pytest.raises(ValueError, match="accepted-findings"):
        bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")
