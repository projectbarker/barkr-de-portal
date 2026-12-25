import importlib.util
import json
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from sot_checker.checker import DEFAULT_PROJECT, DEFAULT_SCHEMA, check_sot_json
from sot_checker import confirm_sot_json
from sot_checker.loader import sot_schema_verifier as original


@pytest.fixture
def setup(tmp_path):
    row = json.loads((WORKSPACE / 'sot_checker/examples/watch_valid.json').read_text())[0]
    source = tmp_path / 'watch.json'
    source.write_text(json.dumps([row]))
    return DEFAULT_PROJECT, source, row, tmp_path / 'sot_report.json'


def check(setup, payload=None, **kwargs):
    project, source, row, output = setup
    if payload is not None:
        source.write_text(json.dumps(payload))
    report = check_sot_json(source, output, project=project, **kwargs)
    assert json.loads(output.read_text()) == report
    return report


def test_pass_uses_supplied_original_verifier_and_preserves_input(setup):
    source_bytes = setup[1].read_bytes()
    report = check(setup)
    assert report['status'] == 'PASS' and report['checks'] == 35
    assert report['database_schema'] == str(DEFAULT_SCHEMA)
    assert len(report['rules_sha256']) == 8
    assert report['validator'] == 'loader.sot_schema_verifier.verify_sot_json'
    assert json.loads(Path(report['original_report']).read_text()) == []
    assert setup[1].read_bytes() == source_bytes


def test_pass_matches_original_native_api(setup):
    expected = original.verify_sot_json(setup[1], setup[3].with_name('baseline.json'), database_schema=DEFAULT_SCHEMA)
    assert check(setup)['original_issues'] == expected


def test_loader_package_default_schema_uses_supplied_guidelines_folder(setup):
    from sot_checker.loader import verify_sot_json
    assert verify_sot_json(setup[1], setup[3]) == []


def test_existing_qa_accepts_valid_original_sot_watch_types(setup, monkeypatch):
    monkeypatch.syspath_prepend(str(DEFAULT_PROJECT))
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules
    execution = run_file_qa(load_json_file(setup[1]), load_rules(DEFAULT_PROJECT / 'config/qa_rules.json'))
    assert not execution.validator_errors
    assert not execution.issues


def test_qa_rule_merging_accepts_nullable_rule_lists(monkeypatch):
    monkeypatch.syspath_prepend(str(DEFAULT_PROJECT))
    from src.validators.common import _merge_rule_config
    merged = _merge_rule_config({'rules': None, 'allowed_values': None}, {'rules': None, 'allowed_values': ['Watch']})
    assert merged['rules'] == [] and merged['allowed_values'] == ['Watch']


@pytest.mark.parametrize('field,value', [('ID', 'invalid-uuid'), ('source_name', 'NotInTheGuide'),
    ('data_source', 'Auction'), ('sale_date', '2026-02-30'), ('year_manufactured', 2020.5),
    ('box', True), ('box', 5), ('karats', '18.0'), ('brand', 5), ('asset_type', 'Unknown'),
    ('asset_price', 'not an array'), ('asset_price', [5]), ('model', 'x' * 256)])
def test_original_rules_reject_invalid_values_with_field_evidence(setup, field, value):
    report = check(setup, [{**setup[2], field: value}])
    assert report['status'] == 'FAIL'
    assert any(issue['column_name'].startswith(field) for issue in report['issues'])


def test_nested_price_failure_maps_to_exact_reviewable_item(setup):
    row = deepcopy(setup[2])
    row['asset_price'].append({**row['asset_price'][0], 'amount': 'wrong'})
    issues = [i for i in check(setup, [row])['issues'] if i['column_name'] == 'asset_price[1].amount']
    assert issues and all(i['actual_value'] == 'wrong' and i['editable'] for i in issues)


@pytest.mark.parametrize('change', ['missing', 'extra', 'order', 'case'])
def test_key_structure_uses_original_csv_rules_and_cannot_be_fixed_by_value_edit(setup, change):
    row = dict(setup[2])
    if change == 'missing': row.pop('brand')
    if change == 'extra': row['unexpected'] = 'extra'
    if change == 'order': row['ID'] = row.pop('ID')
    if change == 'case': row = {'id' if k == 'ID' else k: v for k, v in row.items()}
    report = check(setup, [row])
    assert report['status'] == 'FAIL'
    assert any(i['rule_id'] == 'SOT-STRUCTURE' and not i['editable'] for i in report['issues'])


def test_duplicate_keys_fail(setup):
    setup[1].write_text(json.dumps([setup[2]]).replace('{"ID":', '{"ID":"first","ID":', 1))
    assert any('Duplicate key' in i['message'] for i in check(setup)['issues'])


@pytest.mark.parametrize('payload', [[], [42], 'wrong', {'records': []}])
def test_empty_or_unsupported_input_never_triggers_a_pass(setup, payload):
    assert check(setup, payload)['status'] == 'FAIL'


def test_single_record_is_supported(setup):
    assert check(setup, setup[2])['status'] == 'PASS'


def test_malformed_json_and_missing_schema_fail_with_reports(setup):
    setup[1].write_text('{invalid')
    assert check(setup)['status'] == 'FAIL'
    setup[1].write_text(json.dumps([setup[2]]))
    assert check(setup, database_schema=setup[3].parent / 'missing.sql')['status'] == 'FAIL'


def test_missing_csv_guidelines_do_not_fall_back_to_engine_rules(setup, monkeypatch):
    monkeypatch.setattr(original, 'GUIDELINES_DIR', setup[3].parent / 'missing-guidelines')
    assert check(setup)['status'] == 'FAIL'


def test_cannot_overwrite_input_or_supplied_guidelines(setup):
    with pytest.raises(ValueError, match='overwrite'):
        check_sot_json(setup[1], setup[1])
    with pytest.raises(ValueError, match='overwrite'):
        check_sot_json(setup[1], DEFAULT_SCHEMA)


def test_cli_never_starts_qa_after_failure(setup, monkeypatch):
    setup[1].write_text('[{"asset_type":"Watch"}]')
    monkeypatch.setattr(confirm_sot_json.subprocess, 'run', lambda *a, **k: pytest.fail('QA started after SOT failure'))
    assert confirm_sot_json.main(['--input', str(setup[1]), '--output', str(setup[3])]) == 1


def test_cli_pass_triggers_same_file_db_qa_and_propagates_qa_failure(setup, monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        output = Path(command[command.index('--output') + 1]); output.mkdir(parents=True)
        (output / 'run_summary.csv').write_text('status\nFAILED\n')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(confirm_sot_json.subprocess, 'run', run)
    assert confirm_sot_json.main(['--input', str(setup[1]), '--output', str(setup[3])]) == 1
    assert calls[0][calls[0].index('--file') + 1] == str(setup[1].resolve())
    assert calls[0][calls[0].index('--mode') + 1] == 'check'
    assert calls[0][calls[0].index('--sot-schema') + 1] == str(DEFAULT_SCHEMA)


@pytest.mark.parametrize('valid', [False, True])
def test_bridge_connects_to_read_only_db_only_after_original_sot_pass(setup, monkeypatch, valid):
    project, source, row, output = setup
    if not valid: source.write_text(json.dumps([{**row, 'box': 'wrong'}]))
    spec = importlib.util.spec_from_file_location('sot_bridge_test', WORKSPACE / 'barkr-qa-portal/bridge/qa_bridge.py')
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    monkeypatch.syspath_prepend(str(project))
    monkeypatch.chdir(WORKSPACE)
    from src import database, db_verifier
    sessions = []
    conn = SimpleNamespace(info=SimpleNamespace(dbname='test'), set_session=lambda **s: sessions.append(s), rollback=lambda: None, close=lambda: None)
    from pushing_data_to_db import general_loader_script
    loaded = []
    monkeypatch.setattr(general_loader_script, 'run_loader', lambda asset, path, **kwargs: loaded.extend(json.loads(path.read_text())) or 0)
    monkeypatch.setattr(database, 'load_config', lambda *a: SimpleNamespace(dbname='test', host='offline', port=5432, user='test', password=''))
    monkeypatch.setattr(database, 'connect', lambda *a: conn if valid else pytest.fail('Database connected after SOT failure'))
    verified = []
    def verify(conn, batches):
        verified.extend((batch.path, record['ID']) for batch in batches for record in batch.records)
        return SimpleNamespace(rows=[{'status': 'PASS'}], queries=[], records_found=1, missing_records=0)
    monkeypatch.setattr(db_verifier, 'verify_batches', verify)
    events, probes = [], []
    monkeypatch.setattr(bridge, 'emit', lambda kind, **data: events.append({'type': kind, **data}))
    # Only the read-only SELECT 1 pre-flight runs before SOT; loading and QA connections still wait for a pass.
    monkeypatch.setattr(bridge, 'check_database_connection', lambda root: probes.append(len(events)) or 'test')
    bridge.run(SimpleNamespace(project=str(project), output=str(output.parent / 'artifacts'), file=str(source), asset='all', mode='check', limit=None, run_id='SOT-TEST'))
    assert events[-1]['status'] == ('PASSED' if valid else 'FAILED')
    sot_started = next(i for i, e in enumerate(events) if (e.get('name'), e.get('status')) == ('sot', 'RUNNING'))
    assert len(probes) == 1 and probes[0] < sot_started
    assert sessions == ([{'readonly': True, 'autocommit': False}] if valid else [])
    assert verified == ([(source, row['ID'])] if valid else [])
    assert [record['ID'] for record in loaded] == ([row['ID']] if valid else [])
    sequence = [(event['name'], event['status']) for event in events if event['type'] == 'stage']
    if valid:
        assert sequence.index(('sot', 'PASSED')) < sequence.index(('push', 'RUNNING'))
        assert sequence.index(('push', 'PASSED')) < sequence.index(('qa', 'RUNNING'))
        assert sequence.index(('qa', 'PASSED')) < sequence.index(('reports', 'RUNNING'))
    else:
        assert ('qa', 'RUNNING') not in sequence
        assert ('push', 'RUNNING') not in sequence


def test_sot_checks_the_whole_upload_before_any_qa_listing_limit(setup, monkeypatch):
    project, source, row, output = setup
    source.write_text(json.dumps([row, {**row, 'ID': '98400d17-6635-4dd7-9874-df79128ad251', 'box': 'bad'}]))
    spec = importlib.util.spec_from_file_location('sot_full_upload', WORKSPACE / 'barkr-qa-portal/bridge/qa_bridge.py')
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    monkeypatch.syspath_prepend(str(project)); monkeypatch.chdir(WORKSPACE)
    from src import database, db_verifier
    monkeypatch.setattr(database, 'connect', lambda *a: pytest.fail('Database started before the entire upload passed SOT'))
    monkeypatch.setattr(db_verifier, 'verify_batches', lambda *a: pytest.fail('QA started after SOT failure'))
    events, probes = [], []
    monkeypatch.setattr(bridge, 'emit', lambda kind, **data: events.append({'type': kind, **data}))
    # The read-only pre-flight is the only database contact allowed before the entire upload passes SOT.
    monkeypatch.setattr(bridge, 'check_database_connection', lambda root: probes.append(len(events)) or 'test')
    bridge.run(SimpleNamespace(project=str(project), output=str(output.parent / 'artifacts'), file=str(source),
                               asset='watch', mode='check', limit=1, run_id='SOT-LIMIT'))
    assert events[-1]['status'] == 'FAILED'
    sot_started = next(i for i, e in enumerate(events) if (e.get('name'), e.get('status')) == ('sot', 'RUNNING'))
    assert len(probes) == 1 and probes[0] < sot_started
    report = json.loads((output.parent / 'artifacts/sot_report.json').read_text())
    assert report['records'] == 2
    assert report['status'] == 'FAIL'


def test_fingerprint_changes_with_the_source_schema_or_any_guideline_file(setup, tmp_path, monkeypatch):
    from sot_checker import checker
    _, source, row, _ = setup
    first = checker.fingerprint(source)
    assert first == checker.fingerprint(source)
    assert set(first) == {'input_sha256', 'guidelines_sha256', 'schema_sha256', 'checker_sha256'}
    assert {'source_name_policy.json', 'barkr-unified-db-dev.sql'} <= set(first['guidelines_sha256'])
    assert sum(name.endswith('.csv') for name in first['guidelines_sha256']) == 8
    # Same hashing as the report, so a saved verdict describes exactly what was checked.
    report = check(setup)
    assert first['input_sha256'] == report['input_sha256'] and first['schema_sha256'] == report['schema_sha256']
    source.write_text(json.dumps([{**row, 'ID': 'bc161bc2-57b3-4fc9-ad89-91de03e803d8'}]))
    assert checker.fingerprint(source)['input_sha256'] != first['input_sha256']
    other_schema = tmp_path / 'other.sql'
    other_schema.write_text(DEFAULT_SCHEMA.read_text(encoding='utf-8') + '\n-- changed\n', encoding='utf-8')
    assert checker.fingerprint(source, database_schema=other_schema)['schema_sha256'] != first['schema_sha256']
    guidelines = tmp_path / 'guidelines'
    guidelines.mkdir()
    for path in checker.GUIDELINES_DIR.iterdir():
        (guidelines / path.name).write_bytes(path.read_bytes())
    monkeypatch.setattr(checker, 'GUIDELINES_DIR', guidelines)
    unchanged = checker.fingerprint(source)['guidelines_sha256']
    (guidelines / 'source_name_policy.json').write_text('{}', encoding='utf-8')
    assert checker.fingerprint(source)['guidelines_sha256'] != unchanged
