"""Exact-match SOT reuse never repeats loading/QA or bypasses a failed gate."""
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
    spec = importlib.util.spec_from_file_location("reuse_bridge", Path(__file__).with_name("qa_bridge.py"))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    module.events = []
    monkeypatch.setattr(module, "emit", lambda kind, **data: module.events.append({"type": kind, **data}))
    # Full-pipeline runs check the database first; tests never open a real connection.
    monkeypatch.setattr(module, "check_database_connection", lambda root: "fixture")
    return module


def attempt(tmp_path, number, *, failed=False, owner="qa@example.test", candidates=(), mode="input", payload=None):
    run_id = f"RUN-{number:08X}"
    run = tmp_path / "runtime" / run_id
    output = run / "artifacts"; output.mkdir(parents=True)
    source = run / "input/watch.json"; source.parent.mkdir()
    if payload is None:
        payload = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())
        if failed: payload[0]["ID"] = "invalid-id"
    source.write_text(json.dumps(payload), encoding="utf-8")
    scope = run / "sot_reuse_candidates.json"
    scope.write_text(json.dumps({"owner": owner, "runs": list(candidates)}), encoding="utf-8")
    args = SimpleNamespace(run_id=run_id, mode=mode, asset="watch", file=str(source), output=str(output),
        project=str(ROOT / "barkr-database-qa"), limit=None, balanced=False, sot_reuse_candidates=str(scope), accepted_findings_file=None)
    return args, output, source


@pytest.mark.parametrize("failed", [False, True])
def test_matching_complete_pass_or_failure_reuses_byte_identical_evidence(tmp_path, monkeypatch, bridge, failed):
    import sot_checker.checker as checker
    from sot_checker.reuse import file_hash
    first, output, source = attempt(tmp_path, 1, failed=failed)
    original = bridge.sot_gate(first, ROOT / "barkr-database-qa", output, source, "start")
    manifest = json.loads((output / "sot_reuse.json").read_text())
    assert manifest["status"] == ("FAIL" if failed else "PASS")
    child, target, same_source = attempt(tmp_path, 2, failed=failed, candidates=[first.run_id])
    monkeypatch.setattr(checker, "check_sot_json", lambda *a, **k: pytest.fail("SOT validation was repeated"))
    bridge.events.clear()
    result = bridge.sot_gate(child, ROOT / "barkr-database-qa", target, same_source, "new-start")
    assert (result is False) == failed
    for name in ["sot_report.json", "sot_report_original_issues.json", "sot_findings.csv"]:
        assert file_hash(output / name) == file_hash(target / name)
    assert any("Reused" in event.get("message", "") for event in bridge.events)
    assert json.loads((target / "sot_reuse.json").read_text())["validated_run_id"] == first.run_id
    if failed:
        assert original is False and bridge.events[-1]["status"] == "FAILED"
        assert not any(event.get("name") in {"qa", "push", "connection"} for event in bridge.events)
        assert file_hash(output / "evidence.json") == file_hash(target / "evidence.json")
        import csv
        with (target / "run_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
            assert next(csv.DictReader(handle))["run_id"] == child.run_id
    else:
        saved = json.loads((target / "sot_gate.json").read_text())
        assert saved["run_id"] == child.run_id and saved["status"] == "PASS"
        assert bridge.resume_sot_result(child, target, same_source)["status"] == "PASS"


@pytest.mark.parametrize('kind,count,expected_status', [
    ('pass', 1, 'PASSED'), ('pass', 150, 'PASSED'),
    ('warning', 1, 'WARNING'), ('ignored', 150, 'PASSED'),
])
def test_complete_sot_only_cached_run_retains_review_evidence_and_finishes(
        tmp_path, monkeypatch, bridge, kind, count, expected_status):
    import uuid
    import sot_checker.checker as checker
    from src import database, file_qa_engine

    sample = json.loads((ROOT / 'sot_checker/examples/watch_valid.json').read_text())[0]
    payload = [{**sample, 'ID': f'invalid-{index}' if kind == 'ignored' else str(uuid.uuid4()),
                'source_name': 'Hindman' if kind == 'warning' else sample['source_name']}
               for index in range(count)]
    first, output, source = attempt(tmp_path, 1, payload=payload)
    if kind == 'ignored':
        bridge.sot_gate(first, ROOT / 'barkr-database-qa', output, source, 'initial')
        accepted = tmp_path / 'accepted.json'
        accepted.write_bytes((output / 'sot_report_original_issues.json').read_bytes())
        first, output, source = attempt(tmp_path, 2, payload=payload)
        first.accepted_findings_file = str(accepted)
    original_source = source.read_bytes()
    monkeypatch.setattr(database, 'connect', lambda *a: pytest.fail('SOT-only run connected to a database'))
    monkeypatch.setattr(file_qa_engine, 'run_file_qa', lambda *a: pytest.fail('SOT-only run executed JSON QA'))
    bridge.run(first)
    fresh = json.loads((output / 'evidence.json').read_text())
    assert len(fresh['review_records']) == count
    child, target, same_source = attempt(tmp_path, 3, payload=payload, candidates=[first.run_id])
    child.accepted_findings_file = first.accepted_findings_file
    monkeypatch.setattr(checker, 'check_sot_json', lambda *a, **k: pytest.fail('Cached SOT was revalidated'))
    bridge.events.clear()
    original_read = Path.read_text
    def bounded_read(path, *args, **kwargs):
        assert path.name not in {'sot_report.json', 'evidence.json', 'sot_report_original_issues.json'}, 'Large cached evidence loaded into memory'
        return original_read(path, *args, **kwargs)
    with monkeypatch.context() as bounded:
        bounded.setattr(Path, 'read_text', bounded_read)
        bridge.run(child)
    assert bridge.events[-1]['type'] == 'result' and bridge.events[-1]['status'] == expected_status
    assert any('Reused matching SOT' in e.get('message', '') for e in bridge.events)
    assert not any(e.get('name') in {'qa', 'connection', 'push'} for e in bridge.events)
    assert bridge.events[-1]['counts']['checks'] > 0
    evidence = json.loads((target / 'evidence.json').read_text())
    assert evidence['review_records'] == fresh['review_records']
    assert evidence['issues'] == fresh['issues']
    assert bridge.events[-1]['counts']['ignored'] == (count if kind == 'ignored' else 0)
    assert not list(target.glob('.sot-rows-*'))
    assert source.read_bytes() == same_source.read_bytes() == original_source


@pytest.mark.parametrize('missing', [True, False])
def test_incomplete_cached_review_coverage_falls_back_without_leaking_spools(tmp_path, monkeypatch, bridge, missing):
    import uuid
    import sot_checker.checker as checker
    from sot_checker.reuse import file_hash
    sample = json.loads((ROOT / 'sot_checker/examples/watch_valid.json').read_text())[0]
    payload = [{**sample, 'ID': str(uuid.uuid4())} for _ in range(150)]
    first, output, source = attempt(tmp_path, 1, payload=payload)
    bridge.run(first)
    raw = json.loads((output / 'sot_report.json').read_text())
    if missing:
        raw.pop('review_records')
    else:
        raw['review_records'].pop()
    (output / 'sot_report.json').write_text(json.dumps(raw))
    manifest = json.loads((output / 'sot_reuse.json').read_text())
    manifest['files']['sot_report.json'] = file_hash(output / 'sot_report.json')
    (output / 'sot_reuse.json').write_text(json.dumps(manifest))
    original_check = checker.check_sot_json
    calls = []
    def check(*args, **kwargs):
        calls.append(True)
        return original_check(*args, **kwargs)
    monkeypatch.setattr(checker, 'check_sot_json', check)
    child, target, same_source = attempt(tmp_path, 2, payload=payload, candidates=[first.run_id])
    bridge.run(child)
    assert calls == [True]
    assert bridge.events[-1]['status'] == 'PASSED'
    assert len(json.loads((target / 'evidence.json').read_text())['review_records']) == 150
    assert not list(target.glob('.sot-rows-*'))
    assert not list(target.glob('.sot-reuse-*.tmp'))


@pytest.mark.parametrize("change", ["file", "rules", "checker", "ignores", "owner", "mode", "filename", "corrupt-manifest", "corrupt-report", "missing-report"])
def test_mismatches_or_incomplete_artifacts_run_fresh_validation(tmp_path, monkeypatch, bridge, change):
    import sot_checker.checker as checker
    first, output, source = attempt(tmp_path, 1, failed=True)
    bridge.sot_gate(first, ROOT / "barkr-database-qa", output, source, "start")
    child, target, same_source = attempt(tmp_path, 2, failed=True, candidates=[first.run_id])
    if change == "file": same_source.write_text(source.read_text() + " ")
    elif change == "owner": Path(child.sot_reuse_candidates).write_text(json.dumps({"owner": "other@example.test", "runs": [first.run_id]}))
    elif change == "mode": child.mode = "check"
    elif change == "filename":
        renamed = same_source.with_name("renamed.json"); same_source.rename(renamed); same_source = renamed
    elif change == "ignores":
        accepted = target.parent / "ignored.json"
        accepted.write_text((output / "sot_report_original_issues.json").read_text())
        child.accepted_findings_file = str(accepted)
    elif change == "corrupt-manifest": (output / "sot_reuse.json").write_text("{broken")
    elif change == "corrupt-report": (output / "sot_findings.csv").write_text("corrupted")
    elif change == "missing-report": (output / "evidence.json").unlink()
    else:
        original_fingerprint = bridge.sot_fingerprint
        def changed(*args):
            value = original_fingerprint(*args)
            value["schema_sha256" if change == "rules" else "checker_sha256"] = "changed"
            return value
        monkeypatch.setattr(bridge, "sot_fingerprint", changed)
    calls = []
    original_check = checker.check_sot_json
    def fresh(*args, **kwargs): calls.append(True); return original_check(*args, **kwargs)
    monkeypatch.setattr(checker, "check_sot_json", fresh)
    bridge.events.clear()
    result = bridge.sot_gate(child, ROOT / "barkr-database-qa", target, same_source, "new-start")
    assert calls == [True]
    assert not list(target.glob(".sot-reuse-*.tmp"))
    assert (result is not False) == (change == "ignores")


def test_large_failure_cache_streams_artifacts_without_deserializing_rows(tmp_path, monkeypatch, bridge):
    payload = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())
    payload = [{**payload[0], "ID": f"invalid-{i}"} for i in range(450)]
    first, output, source = attempt(tmp_path, 1, payload=payload)
    assert bridge.sot_gate(first, ROOT / "barkr-database-qa", output, source, "start") is False
    child, target, same_source = attempt(tmp_path, 2, payload=payload, candidates=[first.run_id])
    original_read = Path.read_text
    def bounded(path, *args, **kwargs):
        assert path.name not in {"sot_report.json", "evidence.json", "sot_report_original_issues.json"}, "Large evidence loaded into RAM"
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", bounded)
    assert bridge.sot_gate(child, ROOT / "barkr-database-qa", target, same_source, "new-start") is False
    assert bridge.events[-1]["counts"]["failed"] == 450
    assert not list(output.glob(".sot-rows-*")) and not list(target.glob(".sot-rows-*"))


def test_reuse_never_skips_loading_or_database_qa_and_reapplies_the_listing_limit(tmp_path, monkeypatch, bridge):
    from src import database, db_verifier
    from pushing_data_to_db import general_loader_script
    import sot_checker.checker as checker
    payload = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())
    payload.append({**payload[0], "ID": "bc161bc2-57b3-4fc9-ad89-91de03e803d8"})
    calls = []
    config = SimpleNamespace(host="fixture", port=5544, dbname="fixture_only", user="fixture", password="unused")
    monkeypatch.setattr(database, "load_config", lambda *a: config)
    def load(asset, source, *, result_callback):
        records = json.loads(source.read_text()); calls.append(("load", len(records)))
        for row in records: result_callback({"record_id": row["ID"], "status": "PASS", "action": "loaded"})
        return 0
    monkeypatch.setattr(general_loader_script, "run_loader", load)
    monkeypatch.setattr(database, "connect", lambda *a: SimpleNamespace(info=SimpleNamespace(dbname="fixture_only"), set_session=lambda **k: None, rollback=lambda: None, close=lambda: None))
    def verify(conn, batches):
        count = len(batches[0].records); calls.append(("qa", count))
        return SimpleNamespace(rows=[{"status": "PASS"}] * count, queries=[], records_found=count, missing_records=0)
    monkeypatch.setattr(db_verifier, "verify_batches", verify)
    monkeypatch.chdir(tmp_path)
    first, output, source = attempt(tmp_path, 1, mode="check", payload=payload); first.limit = 1
    bridge.run(first)
    child, target, same_source = attempt(tmp_path, 2, mode="check", payload=payload, candidates=[first.run_id]); child.limit = 2
    monkeypatch.setattr(checker, "check_sot_json", lambda *a, **k: pytest.fail("SOT validation was repeated"))
    bridge.run(child)
    assert calls == [("load", 1), ("qa", 1), ("load", 2), ("qa", 2)]
    assert bridge.events[-1]["status"] == "PASSED" and bridge.events[-1]["counts"]["records"] == 2


def test_cache_write_failure_does_not_change_a_real_sot_verdict(tmp_path, monkeypatch, bridge):
    import sot_checker.reuse as reuse
    args, output, source = attempt(tmp_path, 1)
    monkeypatch.setattr(reuse, "publish", lambda *a, **k: (_ for _ in ()).throw(OSError("fixture cache unavailable")))
    assert bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start")["status"] == "PASS"
    assert not any(event.get("type") == "sot_cache" for event in bridge.events)


def test_accepted_findings_keep_their_ignore_history_on_a_matching_reuse(tmp_path, monkeypatch, bridge):
    import sot_checker.checker as checker
    import csv
    first, output, source = attempt(tmp_path, 1, failed=True)
    assert bridge.sot_gate(first, ROOT / "barkr-database-qa", output, source, "start") is False
    accepted = tmp_path / "accepted.json"; accepted.write_text((output / "sot_report_original_issues.json").read_text())
    second, reviewed, same_source = attempt(tmp_path, 2, failed=True, candidates=[first.run_id])
    second.accepted_findings_file = str(accepted)
    assert bridge.sot_gate(second, ROOT / "barkr-database-qa", reviewed, same_source, "reviewed")["status"] == "PASS"
    third, target, again = attempt(tmp_path, 3, failed=True, candidates=[second.run_id]); third.accepted_findings_file = str(accepted)
    monkeypatch.setattr(checker, "check_sot_json", lambda *a, **k: pytest.fail("SOT validation was repeated"))
    result = bridge.sot_gate(third, ROOT / "barkr-database-qa", target, again, "again")
    assert result["ignored_count"] == 1 and result["warning_count"] == 0 and result["status"] == "PASS"
    with (target / "sot_ignored.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert next(csv.DictReader(handle))["status"] == "IGNORED"
    assert json.loads((target / "sot_report.json").read_text())["status"] == "FAIL"
    assert json.loads((target / "applied_ignores.json").read_text())


def test_invalid_candidate_paths_are_not_followed(tmp_path, monkeypatch, bridge):
    args, output, source = attempt(tmp_path, 1, failed=True, candidates=["../outside"])
    assert bridge.sot_gate(args, ROOT / "barkr-database-qa", output, source, "start") is False
    assert not (output / "sot_reuse.json").exists()


def test_a_corrupt_newer_candidate_does_not_hide_an_older_valid_match(tmp_path, monkeypatch, bridge):
    import sot_checker.checker as checker
    first, first_output, first_source = attempt(tmp_path, 1)
    bridge.sot_gate(first, ROOT / "barkr-database-qa", first_output, first_source, "first")
    second, second_output, second_source = attempt(tmp_path, 2)
    bridge.sot_gate(second, ROOT / "barkr-database-qa", second_output, second_source, "second")
    (second_output / "sot_findings.csv").write_text("corrupted")
    third, target, source = attempt(tmp_path, 3, candidates=[second.run_id, first.run_id])
    monkeypatch.setattr(checker, "check_sot_json", lambda *a, **k: pytest.fail("A valid saved result was available"))
    assert bridge.sot_gate(third, ROOT / "barkr-database-qa", target, source, "third")["status"] == "PASS"
    assert json.loads((target / "sot_reuse.json").read_text())["validated_run_id"] == first.run_id
    assert not list(target.glob(".sot-reuse-*.tmp"))
