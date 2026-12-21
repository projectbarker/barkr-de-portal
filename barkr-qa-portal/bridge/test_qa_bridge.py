import csv
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = Path(__file__).with_name("qa_bridge.py")


def invoke(tmp_path, data, asset="all"):
    source = tmp_path / "portal_sample.json"
    source.write_text(data, encoding="utf-8")
    result = subprocess.run([sys.executable, str(BRIDGE), "--project", str(ROOT / "barkr-database-qa"), "--output", str(tmp_path / "reports"), "--run-id", "RUN-TEST", "--mode", "input", "--asset", asset, "--file", str(source)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    return result, [json.loads(line) for line in result.stdout.splitlines() if line]


def test_invalid_json_stops_before_qa_and_produces_failure_report(tmp_path):
    result, events = invoke(tmp_path, "{invalid")
    assert result.returncode == 0
    assert events[-1]["type"] == "result"
    assert events[-1]["status"] == "FAILED"
    assert not any(event.get("name") == "qa" and event.get("status") == "RUNNING" for event in events)
    assert (tmp_path / "reports/sot_report.json").exists()


def test_sot_blocks_invalid_uuid_and_retains_rule_snapshot(tmp_path):
    data = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())
    data[0]["ID"] = "invalid-uuid"
    result, events = invoke(tmp_path, json.dumps(data))
    assert result.returncode == 0, result.stderr + result.stdout
    assert events[-1]["type"] == "result"
    assert events[-1]["status"] == "FAILED"
    assert events[-1]["counts"]["failed"] > 0
    assert (tmp_path / "reports/rules_snapshot.json").exists()
    assert (tmp_path / "reports/run_summary.csv").exists()
    evidence = json.loads((tmp_path / "reports/evidence.json").read_text())
    assert evidence["summary"]["checks_executed"] > 0
    assert any(issue["rule_id"] == "SOT-VALUE" and issue["column_name"].lower() == "id" for issue in evidence["issues"])
    assert not any(event.get("name") == "qa" and event.get("status") == "RUNNING" for event in events)
    assert not (tmp_path / "reports/sot_gate.json").exists(), "a failed SOT check is never reusable"


def test_nonmatching_assets_cannot_produce_an_empty_pass(tmp_path):
    result, events = invoke(tmp_path, json.dumps([{"id": "one", "asset_type": "watch"}]), asset="artwork")
    assert events[-1]["status"] == "FAILED"
    assert not any(event.get("name") == "qa" and event.get("status") == "RUNNING" for event in events)


def test_csv_values_cannot_inject_spreadsheet_formulas(tmp_path):
    spec = importlib.util.spec_from_file_location("qa_bridge", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path / "test.csv"
    module.write_csv(path, [{"value": "=HYPERLINK(\"https://example.com\")"}], ["value"])
    with path.open(encoding="utf-8-sig", newline="") as handle:
        assert next(csv.DictReader(handle))["value"].startswith("'=")


def test_database_metadata_records_connected_name_and_actual_selected_count(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    monkeypatch.chdir(tmp_path)
    for name in ("QA_SOURCE_MODE", "PGCONNECT_TIMEOUT", "PGOPTIONS"):
        monkeypatch.setenv(name, "")
    from src import database, db_verifier
    spec = importlib.util.spec_from_file_location("qa_bridge_metadata", BRIDGE)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    events = []
    monkeypatch.setattr(bridge, "emit", lambda kind, **data: events.append({"type": kind, **data}))
    sessions = []
    conn = SimpleNamespace(info=SimpleNamespace(dbname="connected_qa"), set_session=lambda **settings: sessions.append(settings), rollback=lambda: None, close=lambda: None)
    monkeypatch.setattr(database, "load_config", lambda root: SimpleNamespace(dbname="configured_qa", password="never-export-this"))
    monkeypatch.setattr(database, "connect", lambda config: conn)
    monkeypatch.setattr(db_verifier, "discover_cloud_records", lambda conn, assets: [{"id": "example", "asset_type": "watch"}])
    monkeypatch.setattr(db_verifier, "verify_batches", lambda conn, batches: SimpleNamespace(rows=[{"status": "PASS"}], queries=[], records_found=1, missing_records=0))
    output = tmp_path / "reports"
    bridge.run(SimpleNamespace(project=str(ROOT / "barkr-database-qa"), output=str(output), file=None, asset="watch", mode="database", limit=50, balanced=False, run_id="RUN-METADATA"))
    assert {"type": "database", "name": "connected_qa"} in events
    assert events[-1]["counts"]["records"] == 1
    assert sessions == [{"readonly": True, "autocommit": False}]
    assert "never-export-this" not in json.dumps(events)
    with (output / "run_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    assert row["database_name"] == "connected_qa"
    assert row["records"] == "1"


@pytest.mark.parametrize("loader_exit", [0, 1])
def test_upload_runs_sot_then_loader_then_readonly_qa_and_stops_on_load_failure(tmp_path, monkeypatch, loader_exit):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    monkeypatch.chdir(tmp_path)
    from src import database, db_verifier
    from pushing_data_to_db import general_loader_script
    spec = importlib.util.spec_from_file_location("qa_bridge_loading", BRIDGE)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    events, calls = [], []
    monkeypatch.setattr(bridge, "emit", lambda kind, **data: events.append({"type": kind, **data}))
    config = SimpleNamespace(host="test-host", port=5432, dbname="test-db", user="test-user", password="secret")
    monkeypatch.setattr(database, "load_config", lambda root: config)
    monkeypatch.setenv("DB_NAME", "different-loader-db")
    monkeypatch.setenv("PGOPTIONS", "original-options")
    data = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())
    data.append({**data[0], "ID": "bc161bc2-57b3-4fc9-ad89-91de03e803d8"})
    source = tmp_path / "watch.json"
    source.write_text(json.dumps(data), encoding="utf-8")
    original = source.read_bytes()

    def load(asset, path):
        assert any(e.get("name") == "sot" and e.get("status") == "PASSED" for e in events)
        assert not any(e.get("name") == "qa" and e.get("status") == "RUNNING" for e in events)
        assert json.loads(path.read_text()) == data[:1]
        assert asset == "watch"
        assert os.environ["DB_NAME"] == config.dbname
        assert os.environ["DB_PASSWORD"] == config.password
        assert "default_transaction_read_only=off" in os.environ["PGOPTIONS"]
        calls.append("load")
        return loader_exit

    def connect(selected_config):
        assert selected_config is config
        assert calls == ["load"]
        assert "default_transaction_read_only=on" in os.environ["PGOPTIONS"]
        calls.append("connect-qa")
        return SimpleNamespace(info=SimpleNamespace(dbname=config.dbname),
                               set_session=lambda **settings: calls.append(settings), rollback=lambda: None, close=lambda: None)

    def verify(conn, batches):
        assert len(batches[0].records) == 1
        calls.append("verify")
        return SimpleNamespace(rows=[{"status": "PASS"}], queries=[], records_found=1, missing_records=0)

    monkeypatch.setattr(general_loader_script, "run_loader", load)
    monkeypatch.setattr(database, "connect", connect)
    monkeypatch.setattr(db_verifier, "verify_batches", verify)
    args = SimpleNamespace(project=str(ROOT / "barkr-database-qa"), output=str(tmp_path / "reports"),
                           file=str(source), asset="watch", mode="check", limit=1, balanced=False, run_id="RUN-LOAD")
    if loader_exit:
        monkeypatch.setattr(sys, "argv", [str(BRIDGE), "--project", args.project, "--output", args.output,
                                        "--run-id", args.run_id, "--mode", args.mode, "--asset", args.asset,
                                        "--file", args.file, "--limit", "1"])
        # main installs protocol log streams; restore pytest's streams when it returns.
        with monkeypatch.context() as streams:
            streams.setattr(sys, "stdout", sys.stdout)
            streams.setattr(sys, "stderr", sys.stderr)
            assert bridge.main() == 1
        assert calls == ["load"]
        assert any(e.get("name") == "qa" and e.get("status") == "SKIPPED" for e in events)
        assert any(e.get("name") == "push" and e.get("status") == "FAILED" for e in events)
        assert any(e.get("name") == "reports" and e.get("status") == "PASSED" for e in events)
        with (tmp_path / "reports/run_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
            summary = next(csv.DictReader(handle))
        assert summary["status"] == "FAILED"
        assert summary["qa_status"] == "SKIPPED"
        assert "Some records may already be committed" in summary["error_reason"]
    else:
        bridge.run(args)
        assert calls == ["load", "connect-qa", {"readonly": True, "autocommit": False}, "verify"]
        assert events[-1]["status"] == "PASSED"
        assert [e["name"] for e in events if e["type"] == "stage" and e["status"] == "RUNNING"] == ["validation", "sot", "push", "qa", "qa", "reports"]
        with (tmp_path / "reports/run_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
            assert next(csv.DictReader(handle))["push_status"] == "PASSED"
    assert source.read_bytes() == original
    assert os.environ["DB_NAME"] == "different-loader-db"
    assert "default_transaction_read_only=on" in os.environ["PGOPTIONS"]
    assert "secret" not in json.dumps(events)


def test_mixed_asset_push_uses_original_selected_records_and_correct_dispatcher(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    from src import database
    from pushing_data_to_db import general_loader_script
    spec = importlib.util.spec_from_file_location("qa_bridge_mixed", BRIDGE)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    monkeypatch.setattr(bridge, "emit", lambda *args, **kwargs: None)
    monkeypatch.setattr(database, "load_config", lambda root: SimpleNamespace(host="h", port=5432, dbname="d", user="u", password="p"))
    data = [{"ID": "excluded"}, {"ID": "watch", "asset_type": "Watch", "brand": None}, {"ID": "gpu", "asset_type": "GPU"}]
    source = tmp_path / "mixed.json"
    source.write_text(json.dumps(data))
    batch = SimpleNamespace(path=source, records=({**data[1], "brand": "normalized"}, data[2]), source_record_indices=(2, 3))
    calls = []
    monkeypatch.setattr(general_loader_script, "run_loader", lambda asset, path: calls.append((asset, json.loads(path.read_text()))) or 0)
    bridge.push_to_database(ROOT / "barkr-database-qa", tmp_path, batch)
    assert calls == [("watch", [data[1]]), ("gpu", [data[2]])]


def test_loader_dispatcher_imports_its_own_package(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from pushing_data_to_db import general_loader_script
    source = tmp_path / "one.json"
    source.write_text("[]")
    calls = []
    monkeypatch.setattr(general_loader_script, "import_module", lambda name: calls.append(name) or SimpleNamespace(main=lambda path: 0))
    assert general_loader_script.run_loader("GPU", source) == 0
    assert calls == ["pushing_data_to_db.loader.barkr_gpu_db_loader"]


def test_full_pipeline_preserves_selected_source_indices_after_asset_filtering(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    monkeypatch.chdir(tmp_path)
    from src import database, db_verifier
    from pushing_data_to_db import general_loader_script
    spec = importlib.util.spec_from_file_location("selected_full_bridge", BRIDGE)
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    sample = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())[0]
    data = [{"ID": "excluded-card", "asset_type": "Card"}, sample,
            {**sample, "ID": "bc161bc2-57b3-4fc9-ad89-91de03e803d8"},
            {**sample, "ID": "0780c28a-2d93-47e5-9c93-fcde771b6ff1"}]
    source = tmp_path / "watch.json"; source.write_text(json.dumps(data))
    original = source.read_bytes()
    selection = tmp_path / "rows.json"; selection.write_text("[4,3]")
    events = []; calls = []
    monkeypatch.setattr(bridge, "emit", lambda kind, **event: events.append({"type": kind, **event}))
    # Isolate record selection; separate tests run the real full-file SOT gate.
    monkeypatch.setattr(bridge, "sot_gate", lambda *a: {"status": "PASS", "warnings": []})
    config = SimpleNamespace(host="offline", port=5432, dbname="fixture", user="u", password="hidden")
    monkeypatch.setattr(database, "load_config", lambda *a: config)
    def load(asset, path):
        assert asset == "watch"
        assert json.loads(path.read_text()) == data[2:]
        calls.append("load"); return 0
    def verify(conn, batches):
        assert batches[0].source_record_indices == (3, 4)
        assert [r["ID"] for r in batches[0].records] == [r["ID"] for r in data[2:]]
        calls.append("qa")
        return SimpleNamespace(rows=[{"status": "PASS"}], queries=[], records_found=2, missing_records=0)
    monkeypatch.setattr(general_loader_script, "run_loader", load)
    monkeypatch.setattr(db_verifier, "verify_batches", verify)
    monkeypatch.setattr(database, "connect", lambda *a: SimpleNamespace(info=SimpleNamespace(dbname="fixture"),
        set_session=lambda **settings: calls.append(settings), rollback=lambda: None, close=lambda: None))
    bridge.run(SimpleNamespace(project=str(ROOT / "barkr-database-qa"), output=str(tmp_path / "reports"), file=str(source),
        asset="watch", mode="check", limit=None, balanced=False, run_id="SELECTED-FULL", listing_rows_file=str(selection)))
    assert calls == ["load", {"readonly": True, "autocommit": False}, "qa"]
    assert events[-1]["status"] == "PASSED" and events[-1]["counts"]["records"] == 2
    assert source.read_bytes() == original


def test_local_qa_uses_only_selected_rows_after_validating_the_complete_file(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    monkeypatch.chdir(tmp_path)
    from src import database, file_qa_engine
    spec = importlib.util.spec_from_file_location("selected_local_bridge", BRIDGE)
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    sample = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())[0]
    data = [sample, {**sample, "ID": "bc161bc2-57b3-4fc9-ad89-91de03e803d8"},
            {**sample, "ID": "0780c28a-2d93-47e5-9c93-fcde771b6ff1"}]
    source = tmp_path / "watch.json"; source.write_text(json.dumps(data))
    selection = tmp_path / "rows.json"; selection.write_text("[3]")
    events = []; checked = []
    monkeypatch.setattr(bridge, "emit", lambda kind, **event: events.append({"type": kind, **event}))
    original_qa = file_qa_engine.run_file_qa
    def inspect(source, rules):
        checked.extend(r["id"] for table in source.tables.values() for r in table.records)
        return original_qa(source, rules)
    monkeypatch.setattr(file_qa_engine, "run_file_qa", inspect)
    monkeypatch.setattr(database, "connect", lambda *a: pytest.fail("Local QA opened a database connection"))
    bridge.run(SimpleNamespace(project=str(ROOT / "barkr-database-qa"), output=str(tmp_path / "reports"), file=str(source),
        asset="watch", mode="input", limit=None, balanced=False, run_id="SELECTED-LOCAL", listing_rows_file=str(selection)))
    assert checked == [data[2]["ID"]]
    assert events[-1]["counts"]["records"] == 1
    assert json.loads((tmp_path / "reports/sot_report.json").read_text())["records"] == 3


def stopped_after_sot(tmp_path, monkeypatch, mode, name):
    """Run SOT for real, then stop the run in the next stage as an unreachable database would."""
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    monkeypatch.chdir(tmp_path)
    for variable in ("QA_SOURCE_MODE", "PGCONNECT_TIMEOUT", "PGOPTIONS"):
        monkeypatch.setenv(variable, "")
    from src import database, file_qa_engine
    from pushing_data_to_db import general_loader_script
    spec = importlib.util.spec_from_file_location(name, BRIDGE)
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    events = []
    monkeypatch.setattr(bridge, "emit", lambda kind, **data: events.append({"type": kind, **data}))
    monkeypatch.setattr(database, "load_config", lambda *a: SimpleNamespace(host="offline", port=5432, dbname="fixture", user="u", password="hidden"))
    source = tmp_path / "watch.json"
    source.write_text((ROOT / "sot_checker/examples/watch_valid.json").read_text(), encoding="utf-8")
    args = SimpleNamespace(project=str(ROOT / "barkr-database-qa"), output=str(tmp_path / "artifacts"), file=str(source),
                           asset="watch", mode=mode, limit=None, balanced=False, run_id="RUN-RESUME")
    def unreachable(*unused, **ignored):
        raise RuntimeError("connection refused")
    with monkeypatch.context() as first_attempt:
        first_attempt.setattr(general_loader_script, "run_loader", unreachable)
        first_attempt.setattr(file_qa_engine, "run_file_qa", unreachable)
        with pytest.raises(RuntimeError):
            bridge.run(args)
    return bridge, args, events


@pytest.mark.parametrize("mode, resume_from", [("check", "push"), ("check", "qa"), ("input", "qa")])
def test_resume_reuses_the_saved_sot_pass_and_continues_at_the_stopped_stage(tmp_path, monkeypatch, mode, resume_from):
    bridge, args, events = stopped_after_sot(tmp_path, monkeypatch, mode, f"qa_bridge_resume_{mode}_{resume_from}")
    output = Path(args.output)
    saved = json.loads((output / "sot_gate.json").read_text())
    assert (saved["status"], saved["run_id"], saved["mode"]) == ("PASS", "RUN-RESUME", mode)
    assert not {"issues", "review_records", "original_issues"} & set(saved["report"])
    (output / "execution_failure.csv").write_text("run_id,status,error_reason\nRUN-RESUME,FAILED,connection refused\n", encoding="utf-8")
    from src import database, db_verifier
    from pushing_data_to_db import general_loader_script
    calls = []
    events.clear()
    monkeypatch.setattr(bridge, "sot_gate", lambda *a: pytest.fail("SOT validation ran again"))
    monkeypatch.setattr(general_loader_script, "run_loader", lambda asset, path: calls.append("load") or 0)
    monkeypatch.setattr(database, "connect", lambda *a: calls.append("connect") or SimpleNamespace(
        info=SimpleNamespace(dbname="fixture"), set_session=lambda **settings: None, rollback=lambda: None, close=lambda: None))
    monkeypatch.setattr(db_verifier, "verify_batches", lambda conn, batches: calls.append("verify") or SimpleNamespace(
        rows=[{"status": "PASS"}], queries=[], records_found=1, missing_records=0))
    bridge.run(SimpleNamespace(**vars(args), resume_from=resume_from))
    expected = {"push": ["load", "connect", "verify"], "qa": ["connect", "verify"]}[resume_from] if mode == "check" else []
    assert calls == expected
    assert not any(e["type"] == "stage" and e["name"] == "sot" for e in events)
    assert events[-1]["type"] == "result" and events[-1]["status"] == "PASSED"
    assert not (output / "execution_failure.csv").exists()
    assert json.loads((output / "evidence.json").read_text())["sot_report"]["status"] == "PASS"
    with (output / "run_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert next(csv.DictReader(handle))["status"] == "PASSED"


def test_resume_refuses_a_changed_source_and_stops_offering_the_stale_sot_result(tmp_path, monkeypatch):
    bridge, args, _ = stopped_after_sot(tmp_path, monkeypatch, "check", "qa_bridge_resume_changed")
    from pushing_data_to_db import general_loader_script
    data = json.loads(Path(args.file).read_text())
    Path(args.file).write_text(json.dumps([{**data[0], "ID": "bc161bc2-57b3-4fc9-ad89-91de03e803d8"}]), encoding="utf-8")
    monkeypatch.setattr(general_loader_script, "run_loader", lambda *a: pytest.fail("Records were loaded without a matching SOT pass"))
    with pytest.raises(ValueError, match="changed after this run's SOT validation"):
        bridge.run(SimpleNamespace(**vars(args), resume_from="push"))
    assert not (Path(args.output) / "sot_gate.json").exists()


@pytest.mark.parametrize("mode, resume_from", [("load", "push"), ("database", "qa"), ("input", "push")])
def test_only_stages_after_a_sot_pass_can_be_resumed(tmp_path, monkeypatch, mode, resume_from):
    monkeypatch.chdir(tmp_path)
    for variable in ("QA_SOURCE_MODE", "PGCONNECT_TIMEOUT", "PGOPTIONS"):
        monkeypatch.setenv(variable, "")
    spec = importlib.util.spec_from_file_location(f"qa_bridge_no_resume_{mode}", BRIDGE)
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    events = []
    monkeypatch.setattr(bridge, "emit", lambda kind, **data: events.append({"type": kind, **data}))
    with pytest.raises(ValueError, match="cannot be resumed"):
        bridge.run(SimpleNamespace(project=str(ROOT / "barkr-database-qa"), output=str(tmp_path / "artifacts"), file=None,
                                   asset="watch", mode=mode, limit=None, balanced=False, run_id="RUN-X", resume_from=resume_from))
    assert events == []
