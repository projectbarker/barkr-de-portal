import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sot_checker.checker import DEFAULT_PROJECT, check_sot_json


@pytest.fixture
def artwork(tmp_path):
    row = {
        'ID': '76bac39a-b37f-4141-beba-90a4b9c9560c',
        'asset_type': 'Artwork', 'source_name': 'Phillips', 'data_source': 'auction',
        'sale_id': '1234', 'sale_date': '2024-11-12', 'location': 'London',
        'sale_title': 'Test Sale', 'sale_url': 'https://example.com/sale', 'asset_number': 'Lot 10',
        'asset_price': [{'pricing_type': 'hammer_price', 'currency': 'USD',
                         'effective_date': '2024-11-12', 'amount': 5000.0, 'amount_usd': 5000.0}],
        'description_block': 'Synthetic test painting', 'image_url': 'https://example.com/painting.jpg',
        'asset_url': 'https://example.com/painting', 'artist_name': 'Test Artist',
        'artist_birth': 1900, 'artist_death': 1980, 'artwork_title': 'Test Artwork',
        'medium': 'painting', 'material': 'oil on canvas', 'length': 120.0, 'width': 80.0,
        'height': 2.0, 'unit': 'cm', 'creation_year_start': 1950, 'creation_year_end': 1950,
        'signed': 'yes', 'dated': 'yes', 'titled': 'no', 'provenance': None,
        'subject_matter': 'landscape', 'item_count': 1, 'edition': None, 'authorship': 'original',
    }
    source = tmp_path / 'artwork.json'
    source.write_text(json.dumps([row]))
    return source, row, tmp_path / 'sot_report.json'


@pytest.mark.parametrize(('edition', 'provenance'), [(None, None), ('5/50', None), (None, 'Private collection'), ('Edition of 75', 'Private collection')])
def test_artwork_strings_and_null_pass_original_sot_and_database_schema(artwork, edition, provenance):
    source, row, output = artwork
    row.update(edition=edition, provenance=provenance)
    source.write_text(json.dumps([row]))
    before = source.read_bytes()
    report = check_sot_json(source, output)
    assert report['status'] == 'PASS', report['issues']
    assert report['original_issues'] == report['issues'] == []
    assert source.read_bytes() == before


@pytest.mark.parametrize('field', ['edition', 'provenance'])
@pytest.mark.parametrize('value', [123, False, [], {}])
def test_nonstring_nonnull_values_still_fail_with_clear_expected_type(artwork, field, value):
    source, row, output = artwork
    row[field] = value
    source.write_text(json.dumps([row]))
    report = check_sot_json(source, output)
    assert report['status'] == 'FAIL'
    issue = next(i for i in report['issues'] if i['column_name'] == field and i['failure_type'] == 'JSON datatype does not match SOT')
    assert issue['expected_value'] == 'string or null'


@pytest.mark.parametrize('field', ['edition', 'provenance'])
def test_nullable_keys_are_still_required_in_uploaded_json(artwork, field):
    source, row, output = artwork
    row.pop(field)
    source.write_text(json.dumps([row]))
    report = check_sot_json(source, output)
    issue = next(i for i in report['issues'] if i['column_name'] == field)
    assert report['status'] == 'FAIL'
    assert issue['failure_type'] == 'Missing required JSON key'
    assert issue['expected_value'] == 'Key present; datatype: string or null'


def test_downstream_qa_accepts_artwork_nulls_and_reports_matching_datatypes(artwork, monkeypatch):
    monkeypatch.syspath_prepend(str(DEFAULT_PROJECT))
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules
    from src.sot_validator import mappings_for_source_record, validate_source_value, validate_db_value
    source, row, _ = artwork
    rules = load_rules(DEFAULT_PROJECT / 'config/qa_rules.json')
    # Exercise all configured local validators without external URL checks.
    rules['global_rules']['source_url_validation'] = False
    execution = run_file_qa(load_json_file(source), rules)
    assert not execution.validator_errors
    assert not [i for i in execution.issues if i.column_name in {'edition', 'provenance'}]
    for mapping in mappings_for_source_record(rules, row):
        if mapping.json_key in {'edition', 'provenance'}:
            assert mapping.json_datatype == 'string or null'
            assert validate_source_value(None, mapping).ok
            assert validate_db_value(None, mapping).ok


def test_null_artwork_fields_reach_automated_db_qa_unchanged(artwork, monkeypatch):
    source, _, output = artwork
    monkeypatch.syspath_prepend(str(DEFAULT_PROJECT))
    monkeypatch.chdir(ROOT)
    from src import database, db_verifier
    from pushing_data_to_db import general_loader_script
    spec = importlib.util.spec_from_file_location('bridge_nullable_artwork', ROOT / 'barkr-qa-portal/bridge/qa_bridge.py')
    bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
    events, received = [], []
    monkeypatch.setattr(bridge, 'emit', lambda kind, **data: events.append({'type': kind, **data}))
    monkeypatch.setattr(bridge, 'check_database_connection', lambda root: 'test')  # Pre-flight probe; covered in test_qa_bridge.py.
    conn = SimpleNamespace(info=SimpleNamespace(dbname='test'), set_session=lambda **s: None, rollback=lambda: None, close=lambda: None)
    monkeypatch.setattr(database, 'load_config', lambda *a: SimpleNamespace(dbname='test', host='offline', port=5432, user='test', password=''))
    loaded = []
    monkeypatch.setattr(general_loader_script, 'run_loader', lambda asset, path, **kwargs: loaded.extend(json.loads(path.read_text())) or 0)
    monkeypatch.setattr(database, 'connect', lambda *a: conn)
    def verify(conn, batches):
        received.extend(batches[0].records)
        return SimpleNamespace(rows=[{'status': 'PASS'}], queries=[], records_found=1, missing_records=0)
    monkeypatch.setattr(db_verifier, 'verify_batches', verify)
    bridge.run(SimpleNamespace(project=str(DEFAULT_PROJECT), output=str(output.parent / 'artifacts'), file=str(source), asset='artwork', mode='check', limit=0, run_id='RUN-NULLABLE'))
    assert events[-1]['status'] == 'PASSED'
    assert received[0]['edition'] is None and received[0]['provenance'] is None
    assert loaded[0]['edition'] is None and loaded[0]['provenance'] is None
    stages = [(e.get('name'), e.get('status')) for e in events]
    assert stages.index(('sot', 'PASSED')) < stages.index(('push', 'RUNNING')) < stages.index(('push', 'PASSED')) < stages.index(('qa', 'RUNNING'))
