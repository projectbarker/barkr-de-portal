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
    # Full-pipeline runs check the database first; tests never open a real connection.
    monkeypatch.setattr(module, "check_database_connection", lambda root: "fixture")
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


def test_accepted_value_finding_passes_without_changing_original_evidence(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    original = source.read_bytes()
    report = bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")
    assert report["status"] == "PASS"
    assert report["issues"] == [] and report["ignored_count"] == 1
    assert report["ignored_issues"][0]["status"] == "IGNORED"
    assert report["ignored_issues"][0]["severity"] == "INFO"
    assert report["warning_count"] == 0
    assert any(event.get("name") == "sot" and event.get("status") == "PASSED" for event in bridge.events)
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
    assert report["status"] == "PASS" and not report["issues"]
    assert report["ignored_count"] == 2 and report["ignored_columns"] == ["ID"]


def test_ignored_column_excludes_all_its_sot_results_from_blocking(tmp_path, bridge):
    snapshot = tmp_path / "accepted.json"
    snapshot.write_text(json.dumps([dict(problematic_key="price", issue="Invalid type", affected_ids=["old-id"])]))
    rows = [dict(native_key="price", native_issue="Invalid type", record_id=id, rule_id="SOT-VALUE", status="FAIL") for id in ["old-id", "new-id"]]
    report = dict(status="FAIL", issues=rows, original_issues=[dict(problematic_key="price", issue="Invalid type", affected_ids=["old-id", "new-id"])])
    bridge.apply_accepted_findings(SimpleNamespace(accepted_findings_file=str(snapshot)), report, tmp_path)
    assert report["status"] == "PASS" and report["issues"] == [] and report["ignored_count"] == 2


def test_another_issue_in_the_same_record_still_blocks_the_gate(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge, lambda payload: payload[0].update(year_manufactured="invalid-year"))
    assert len(native) > 1
    snapshot.write_text(json.dumps([next(row for row in native if row["problematic_key"] == "ID")]))
    assert bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start") is False
    assert bridge.events[-1]["counts"]["failed"] > 0
    assert bridge.events[-1]["counts"]["ignored"] == 1
    assert bridge.events[-1]["counts"]["warnings"] == 0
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
    assert report["status"] == "PASS" and report["issues"] == []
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
    def load(asset, path, *, result_callback=None):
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
            assert bridge.events[-1]["status"] == ("FAILED" if outcome == "qa-failure" else "PASSED")
            assert bridge.events[-1]["counts"]["ignored"] == 1
            assert any(event.get("name") == "sot" and event.get("status") == "PASSED" for event in bridge.events)
    assert source.read_bytes() == original


def test_sot_only_keeps_accepted_findings_without_running_local_json_qa(tmp_path, bridge, monkeypatch):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    from src import file_qa_engine, qa_engine
    import review_tools
    monkeypatch.setattr(file_qa_engine, "run_file_qa", lambda *args: pytest.fail("SOT only executed local JSON QA"))
    monkeypatch.setattr(qa_engine, "build_summary", lambda *args: pytest.fail("SOT only built a JSON QA result"))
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
    assert bridge.events[-1]["status"] == "PASSED"
    assert bridge.events[-1]["counts"]["failed"] == 0
    assert bridge.events[-1]["counts"]["warnings"] == 0
    assert bridge.events[-1]["counts"]["ignored"] == 1
    assert not any(event.get("name") in {"qa", "push", "connection"} for event in bridge.events)
    import csv
    rows = list(csv.DictReader((output / "detailed_report.csv").open(encoding="utf-8-sig")))
    assert any(row["status"] == "IGNORED" and row["stage"] == "SOT" for row in rows)


def test_corrupt_acceptance_snapshot_fails_closed(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    snapshot.write_text('{"invalid":true}')
    with pytest.raises(ValueError, match="accepted-findings"):
        bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")


@pytest.mark.parametrize("reviewed", [False, True])
def test_unrelated_sot_warnings_remain_visible_even_on_a_reviewed_rerun(bridge, reviewed):
    report = {"issues": [], "ignored_count": int(reviewed),
              "warnings": [{"rule_id": "SOT-OTHER", "status": "WARNING", "severity": "WARNING"}],
              "warning_summary": []}
    bridge.finish_sot_verdict(report)
    assert report["status"] == "WARNING" and report["warning_count"] == 1
    assert report["warnings"][0]["status"] == "WARNING"


def test_source_notices_without_an_ignore_review_still_warn(bridge):
    report = {"issues": [], "ignored_count": 0, "warnings": [{"rule_id": "SOT-SOURCE-LEGACY", "status": "WARNING"}]}
    bridge.finish_sot_verdict(report)
    assert report["status"] == "WARNING" and report["warning_count"] == 1


def test_large_rerun_applies_ignores_before_postprocessing_and_keeps_resume(tmp_path, bridge, monkeypatch):
    import csv
    from sot_checker.streaming import JsonRows

    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    template = json.loads(source.read_text())[0]
    source.write_text(json.dumps([{**template, "ID": f"invalid-id-{i}"} for i in range(350)]))
    before = source.read_bytes()
    publish = bridge.apply_accepted_findings

    def already_classified(args, report, output):
        assert report["issues"] == []
        assert report["ignored_count"] == 350
        assert isinstance(report["ignored_issues"], JsonRows)
        assert "applied_ignores" in report
        return publish(args, report, output)

    monkeypatch.setattr(bridge, "apply_accepted_findings", already_classified)
    report = bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")
    assert report["status"] == "PASS" and report["ignored_columns"] == ["ID"]
    with (output / "sot_ignored.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert sum(1 for row in csv.DictReader(handle) if row["status"] == "IGNORED") == 350
    raw = json.loads((output / "sot_report_original_issues.json").read_text())
    assert len(raw) == 350
    assert raw[0]["affected_ids"] == ["invalid-id-0"]
    assert raw[-1]["affected_ids"] == ["invalid-id-349"]
    assert all(row["problematic_key"] == "ID" for row in raw)
    resumed = bridge.resume_sot_result(args, output, source)
    assert resumed["ignored_count"] == resumed["records"] == 350
    assert "ignored_issues" not in resumed
    assert source.read_bytes() == before
    assert json.loads(snapshot.read_text()) == native


def test_malformed_accepted_snapshot_is_rejected_before_validation(tmp_path, bridge):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    snapshot.write_text(json.dumps(native) + " trailing")
    with pytest.raises(ValueError, match="accepted-findings"):
        bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")
    assert not (output / "sot_report.json").exists()


@pytest.mark.parametrize("mode", ["input", "check"])
def test_large_mixed_ignored_and_active_findings_keep_complete_failure_evidence(tmp_path, bridge, mode):
    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    template = json.loads(source.read_text())[0]
    records = [{**template, "ID": f"invalid-id-{i}"} for i in range(200)]
    records[-1]["year_manufactured"] = "invalid-year"
    source.write_text(json.dumps(records))
    args.mode = mode
    assert bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start") is False
    evidence = json.loads((output / "evidence.json").read_text())
    rows = evidence["issues" if mode == "input" else "rows"]
    assert sum(row["status"] == "IGNORED" for row in rows) == 200
    assert sum(row["status"] == "FAIL" for row in rows) == 2
    assert bridge.events[-1]["counts"]["ignored"] == 200
    assert bridge.events[-1]["counts"]["failed"] == 2
    assert not list(output.glob(".sot-rows-*"))


@pytest.mark.parametrize("outcome", ["complete", "evidence-error", "report-error"])
def test_working_files_are_cleaned_only_after_pipeline_reports_finish(tmp_path, bridge, monkeypatch, outcome):
    import csv
    from src import file_qa_engine, qa_engine
    import review_tools
    import pipeline_reports

    args, source, output, snapshot, native = fixture(tmp_path, bridge)
    template = json.loads(source.read_text())[0]
    # Exercise all growing arrays: ignored findings, warnings and coverage.
    source.write_text(json.dumps([{**template, "ID": f"invalid-id-{i}", "source_name": "Hindman"}
                                 for i in range(150)]))
    before, decisions = source.read_bytes(), snapshot.read_bytes()
    execution = SimpleNamespace(validator_errors=[], checks_executed=1, issues=[], validators_run=[])

    def check(*values):
        assert list(output.glob(".sot-rows-*")), "Working files removed before downstream QA"
        if outcome == "evidence-error":
            raise OSError("fixture QA stopped")
        return execution

    monkeypatch.setattr(file_qa_engine, "run_file_qa", check)
    monkeypatch.setattr(qa_engine, "build_summary", lambda *values: dict(status="PASS", checks_executed=1, passed=1, failed=0, warnings=0))
    monkeypatch.setattr(review_tools, "file_check_records", lambda *values: [])
    finalize = pipeline_reports.consolidate_reports
    if outcome == "evidence-error":
        import sot_checker.streaming as streaming
        write_json = streaming.write_json
        def interrupted_evidence(path, payload):
            if Path(path).name == "evidence.json":
                raise OSError("fixture evidence stopped")
            return write_json(path, payload)
        monkeypatch.setattr(streaming, "write_json", interrupted_evidence)
    if outcome == "report-error":
        def interrupted(*values):
            raise OSError("fixture report interrupted")
        monkeypatch.setattr(pipeline_reports, "consolidate_reports", interrupted)
    args.project, args.output, args.file = str(ROOT / "barkr-database-qa"), str(output), str(source)
    args.limit, args.balanced = 5, False
    monkeypatch.chdir(tmp_path)
    for name in ("QA_SOURCE_MODE", "PGCONNECT_TIMEOUT", "PGOPTIONS"):
        monkeypatch.setenv(name, "")

    if outcome == "evidence-error":
        # main() must publish the execution failure before cleaning SOT files.
        monkeypatch.setattr(bridge.sys, "argv", [str(bridge.__file__), "--project", args.project,
            "--output", args.output, "--file", args.file, "--mode", "input", "--asset", "watch",
            "--run-id", args.run_id, "--limit", "5", "--accepted-findings-file", str(snapshot)])
        with monkeypatch.context() as streams:
            streams.setattr(bridge.sys, "stdout", bridge.sys.stdout)
            streams.setattr(bridge.sys, "stderr", bridge.sys.stderr)
            assert bridge.main() == 1
        assert (output / "execution_failure.csv").is_file()
    elif outcome == "report-error":
        with pytest.raises(OSError, match="fixture report interrupted"):
            bridge.run(args)
        assert list(output.glob(".sot-rows-*"))
        # Once the interrupted report is safely regenerated, cleanup can retry.
        monkeypatch.setattr(pipeline_reports, "consolidate_reports", finalize)
        bridge.finalize_reports(output, {"status": "PASSED"})
    else:
        bridge.run(args)
        assert bridge.events[-1]["status"] == "PASSED"
        assert bridge.events[-1]["counts"]["warnings"] == 0
        evidence = json.loads((output / "evidence.json").read_text())
        assert len(evidence["sot_report"]["warnings"]) == 150
        assert all(row["status"] == row["severity"] == "INFO" for row in evidence["sot_report"]["warnings"])
        assert evidence["sot_report"]["ignored_count"] == 150
        with (output / "run_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
            summary = next(csv.DictReader(handle))
        assert summary["status"] == summary["sot_status"] == "PASSED"
        assert summary["detail_errors"] == summary["detail_warnings"] == "0"
        assert summary["detail_ignored"] == summary["detail_info"] == "150"
    assert not list(output.glob(".sot-rows-*"))
    assert source.read_bytes() == before and snapshot.read_bytes() == decisions
    assert json.loads((output / "applied_ignores.json").read_text())
    assert json.loads((output / "sot_gate.json").read_text())["report"]["ignored_count"] == 150
    with (output / "sot_ignored.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert sum(1 for _ in csv.DictReader(handle)) == 150
    assert (output / "run_summary.csv").stat().st_size > 0
    assert (output / "detailed_report.csv").stat().st_size > 0
    assert bridge.resume_sot_result(args, output, source)["ignored_count"] == 150
