import csv
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sot_checker import confirm_sot_json
from sot_checker.checker import check_sot_json
from sot_checker.loader import sot_schema_verifier as native
from sot_checker.loader import source_policy
from sot_checker.reporting import write_reports


def watch_file(tmp_path, name, invalid=False):
    row = json.loads((ROOT / 'sot_checker/examples/watch_valid.json').read_text())[0]
    row['source_name'] = name
    if invalid:
        row['sale_date'] = '2024-02-30'
    path = tmp_path / 'watch.json'
    path.write_text(json.dumps([row]))
    return path


@pytest.mark.parametrize('name', ['Hindman', "Hindman/Freeman's", 'hindman', "Hindman/Freeman\u2019s"])
def test_historical_source_is_nonblocking_and_reported_without_changing_input(tmp_path, name):
    source = watch_file(tmp_path, name)
    before = source.read_bytes()
    report = check_sot_json(source, tmp_path / 'sot_report.json')
    assert report['status'] == 'WARNING'
    assert report['issues'] == report['original_issues'] == []
    warning, = report['warnings']
    assert warning['status'] == warning['severity'] == 'WARNING'
    assert warning['actual_value'] == name
    assert "Freeman's" in warning['message'] and 'does not block' in warning['message']
    assert warning['record_id'] == json.loads(source.read_text())[0]['ID']
    assert len(report['source_policy_sha256']) == 64
    write_reports(tmp_path, report)
    with (tmp_path / 'sot_warnings.csv').open(encoding='utf-8-sig', newline='') as handle:
        row, = csv.DictReader(handle)
    assert row['severity'] == 'WARNING' and row['record_number'] == '1'
    with (tmp_path / 'sot_warning_summary.csv').open(encoding='utf-8-sig', newline='') as handle:
        group, = csv.DictReader(handle)
    assert group['affected_records'] == '1'
    assert source.read_bytes() == before


@pytest.mark.parametrize('name', ["Freeman's", 'Freemans', 'Freeman\u2019s', 'Phillips', "Christie's", 'Christies', "Sotheby's"])
def test_current_source_names_and_identifiers_pass_without_warning(tmp_path, name):
    report = check_sot_json(watch_file(tmp_path, name), tmp_path / 'report.json')
    assert report['status'] == 'PASS' and not report['warnings'] and not report['issues']


@pytest.mark.parametrize(('asset', 'names'), [
    ('Artwork', ["Christie's", 'Phillips', "Sotheby's", "Freeman's", 'Bonhams', 'Hindman']),
    ('Jewelry', ["Christie's", 'Phillips', "Sotheby's", "Freeman's", 'Bonhams', 'Hindman']),
    ('Card', ['Fanatics_Collect', 'Memory_Lane', 'Mile_High', 'Goldin', 'Freemans', "Freeman's"]),
    ('Car', ['Gooding_Co', 'RM_Sothebys', 'Mathewsons', 'Mecum', 'Bonhams_Cars', 'Broad_Arrow']),
    ('Memorabilia', ["Christie's", 'Phillips', "Sotheby's", "Freeman's", 'Bonhams', 'RM_Sothebys', 'Mecum', 'Bonhams_Cars', 'Fanatics_Collect', 'Memory_Lane', 'RR_Auction', 'SCP_Auctions', 'Goldin', 'Gooding_Co', 'Mathewsons', 'Mile_High', 'Hindman']),
    ('Watch', ["Christie's", 'Phillips', "Sotheby's", "Freeman's", 'Bonhams', 'Hindman']),
    ('Jet', ['VREF', 'Aircraft Bluebook', 'Aircraft Post', 'Aircraft_Bluebook', 'Aircraft_Post']),
])
def test_native_verifier_accepts_user_sources_for_each_asset(tmp_path, asset, names):
    source = tmp_path / 'sources.json'
    # Other fields are intentionally absent: isolate the source rule in the real verifier.
    source.write_text(json.dumps([{'ID': str(i), 'asset_type': asset, 'source_name': name} for i, name in enumerate(names)]))
    issues = native.verify_sot_json(source, tmp_path / 'native.json')
    assert not [i for i in issues if i['problematic_key'] == 'source_name'], issues


@pytest.mark.parametrize(('asset', 'name'), [('Watch', 'Mecum'), ('Artwork', 'Goldin'), ('Car', 'Hindman'), ('Card', 'Bonhams'), ('Jet', 'Phillips'), ('Watch', 'Unlisted_Auction'), ('Watch', 123), ('Jewelry', 'n/a'), ('Memorabilia', 'NA')])
def test_wrong_asset_unknown_and_invalid_datatype_sources_still_fail(tmp_path, asset, name):
    source = tmp_path / 'invalid_source.json'
    source.write_text(json.dumps({'asset_type': asset, 'source_name': name}))
    issues = native.verify_sot_json(source, tmp_path / 'native.json')
    assert any(i['problematic_key'] == 'source_name' for i in issues)


@pytest.mark.parametrize('asset', ['Artwork', 'Watch', 'Jewelry', 'Car', 'Jet', 'GPU', 'Card', 'Memorabilia'])
@pytest.mark.parametrize('name', [None, 'N/A'])
def test_a_missing_source_name_follows_the_missing_text_policy(tmp_path, asset, name):
    # null or exactly "N/A" means the source name is missing; the loader stores N/A. Any other name is checked.
    source = tmp_path / 'missing_source.json'
    source.write_text(json.dumps({'asset_type': asset, 'source_name': name}))
    issues = native.verify_sot_json(source, tmp_path / 'native.json')
    assert not [i for i in issues if i['problematic_key'] == 'source_name'], issues


def test_missing_policy_fails_closed(tmp_path, monkeypatch):
    source = watch_file(tmp_path, 'Phillips')
    monkeypatch.setattr(source_policy, 'POLICY_PATH', tmp_path / 'missing.json')
    report = check_sot_json(source, tmp_path / 'report.json')
    assert report['status'] == 'FAIL'
    assert any(i['column_name'] == '$file' for i in report['issues'])


@pytest.mark.parametrize(('invalid', 'db_status', 'result'), [(False, 'PASS', 'WARNING'), (False, 'FAIL', 'FAILED'), (True, 'PASS', 'FAILED')])
def test_warning_continues_to_readonly_database_and_errors_still_block(tmp_path, monkeypatch, invalid, db_status, result):
    source = watch_file(tmp_path, 'Hindman', invalid)
    monkeypatch.syspath_prepend(str(ROOT / 'barkr-database-qa'))
    monkeypatch.chdir(ROOT)
    from src import database, db_verifier
    spec = importlib.util.spec_from_file_location('bridge_warning_test', ROOT / 'barkr-qa-portal/bridge/qa_bridge.py')
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    events, sessions, consumed = [], [], []
    monkeypatch.setattr(bridge, 'emit', lambda kind, **data: events.append({'type': kind, **data}))
    # Only the read-only SELECT 1 pre-flight runs before SOT; loading and QA connections still wait for a pass.
    probes = []
    monkeypatch.setattr(bridge, 'check_database_connection', lambda root: probes.append(len(events)) or 'test')
    conn = SimpleNamespace(info=SimpleNamespace(dbname='test'), set_session=lambda **s: sessions.append(s), rollback=lambda: None, close=lambda: None)
    from pushing_data_to_db import general_loader_script
    loaded = []
    monkeypatch.setattr(general_loader_script, 'run_loader', lambda asset, path, **kwargs: loaded.extend(json.loads(path.read_text())) or 0)
    monkeypatch.setattr(database, 'load_config', lambda *a: SimpleNamespace(dbname='test', host='offline', port=5432, user='test', password=''))
    monkeypatch.setattr(database, 'connect', lambda *a: conn if not invalid else pytest.fail('Connected after SOT error'))
    def verify(conn, batches):
        consumed.extend(batches[0].records)
        return SimpleNamespace(rows=[{'status': db_status}], queries=[], records_found=1, missing_records=0)
    monkeypatch.setattr(db_verifier, 'verify_batches', verify)
    output = tmp_path / 'artifacts'
    bridge.run(SimpleNamespace(project=str(ROOT / 'barkr-database-qa'), output=str(output), file=str(source), asset='watch', mode='check', limit=0, run_id='RUN-WARNING'))
    assert events[-1]['status'] == result
    assert events[-1]['counts']['warnings'] == 1
    assert sessions == ([] if invalid else [{'readonly': True, 'autocommit': False}])
    sot_started = next(i for i, e in enumerate(events) if (e.get('name'), e.get('status')) == ('sot', 'RUNNING'))
    assert len(probes) == 1 and probes[0] < sot_started
    if not invalid:
        sequence = [(e.get('name'), e.get('status')) for e in events]
        assert sequence.index(('sot', 'WARNING')) < sequence.index(('push', 'RUNNING')) < sequence.index(('push', 'PASSED')) < sequence.index(('qa', 'RUNNING'))
        assert loaded[0]['source_name'] == 'Hindman'
        assert consumed[0]['auction_house'] == 'Hindman'
        evidence = json.loads((output / 'evidence.json').read_text())
        assert evidence['sot_report']['warnings'][0]['actual_value'] == 'Hindman'
        assert len(evidence['rows']) == 1  # Warnings must not become failed DB checks.


def test_cli_warning_triggers_database_qa_and_exits_successfully(tmp_path, monkeypatch):
    source = watch_file(tmp_path, 'Hindman')
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        output = Path(command[command.index('--output') + 1]); output.mkdir(parents=True)
        (output / 'run_summary.csv').write_text('status\nWARNING\n')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(confirm_sot_json.subprocess, 'run', run)
    assert confirm_sot_json.main(['--input', str(source), '--output', str(tmp_path / 'report.json')]) == 0
    assert calls[0][calls[0].index('--mode') + 1] == 'check'


def test_vref_is_no_longer_rejected_by_local_qa_after_source_approval(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'barkr-database-qa'))
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    source = tmp_path / 'jet.json'
    source.write_text(json.dumps([{'asset_type': 'Jet', 'source_name': 'VREF', 'asset_price': []}]))
    execution = run_file_qa(load_json_file(source), {'global_rules': {'datatype_validation': True}, 'severities': {'datatype': 'ERROR', 'format': 'ERROR'}})
    assert not execution.validator_errors
    assert not execution.issues
