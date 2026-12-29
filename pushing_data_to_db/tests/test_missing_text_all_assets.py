"""The missing-text policy on every asset type: SOT gate, JSON QA, portal load and database QA.

Text fields (not typed values, not asset_type) accept null or "N/A". The portal loaders store "N/A" for
missing required text and keep SQL NULL for nullable text; database QA accepts exactly that and nothing
else. Synthetic records only; the PostgreSQL tests need ARTWORK_TEST_PORT (a disposable server).
"""
import csv
import importlib
import json
import sys
import uuid
from pathlib import Path

import pytest

from test_loader_postgres import database, query, ROOT  # noqa: F401  (database is a fixture)
from test_collectible_v2 import collectible, run_loader

sys.path.insert(0, str(ROOT / 'barkr-database-qa'))
from src.db_verifier import verify_batches  # noqa: E402
from src.input_validator import InputBatch  # noqa: E402
from src.missing_text_policy import COMMON_TEXT_DESTINATIONS, TEXT_DESTINATIONS  # noqa: E402
from sot_checker.checker import check_sot_json  # noqa: E402
from sot_checker.loader.db_schema_verifier import allows_missing_text, load_database_schema  # noqa: E402

ASSETS = ['Artwork', 'Watch', 'Jewelry', 'Car', 'Jet', 'GPU', 'Card', 'Memorabilia']
NEW_ASSETS = ASSETS[:6]  # Card and Memorabilia have their own tests in test_collectible_v2.py
TEXT_KINDS = {'string', 'string (options)', 'string or null', 'string or list of strings'}
SCHEMA = load_database_schema(ROOT / 'sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql')
# Values that make the synthetic record valid for each asset's options, approved sources and consistency rules.
VALID = {
    'Artwork': dict(source_name="Christie's", signed='yes', dated='yes', titled='yes', medium='painting', unit='cm'),
    'Watch': dict(source_name="Christie's", condition='excellent'),
    'Jewelry': dict(source_name="Christie's"),
    'Car': dict(source_name='Mecum', year_of_manufacture='1990'),
    'Jet': dict(source_name='VREF', manufacture_year=2000, age=26),
    'GPU': dict(source_name='Goldin', system_type='rack'),
}
# Findings JSON QA already reports for any Car or GPU record (present before this policy; tracked separately).
JSON_QA_BASELINE_FINDINGS = {'Car', 'GPU'}


def guide(asset):
    path = ROOT / 'sot_checker/SOT_Guidelines' / f'DM-QA SOT Features of All Assets  - {asset}.csv'
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return [(row[0].strip(), row[1].strip().lower()) for row in list(csv.reader(handle))[1:] if row and row[0].strip()]


def synthetic(asset, **overrides):
    """A valid record in the CSV key order; no user data is copied."""
    if asset in ('Card', 'Memorabilia'):
        return collectible(asset, **overrides)
    record = {}
    for key, kind in guide(asset):
        if '[' in key:
            continue
        record[key] = ([] if kind == 'list of dictionaries' else False if kind in {'bool', 'boolean'}
                       else 1 if 'integer or null (1 or 0)' in kind else 2000 if 'integer' in kind
                       else 1.5 if 'float' in kind else 'Test value')
    record.update(ID=str(uuid.uuid4()), asset_type=asset, data_source='auction', sale_date='2026-12-25',
                  sale_id='test-sale', sale_url='https://example.test/sale', asset_url='https://example.test/lot',
                  image_url='https://example.test/image')
    record['asset_price'] = [{'pricing_type': 'low_estimate', 'currency': 'USD', 'effective_date': '2026-12-25',
                              'amount': 100.0, 'amount_usd': 100.0}]
    record.update(VALID[asset])
    record.update(overrides)
    return record


def covered_text_fields(asset):
    """Top-level fields the policy covers: declared text stored in a text column."""
    return [key for key, kind in guide(asset)
            if '[' not in key and kind in TEXT_KINDS and key not in {'ID', 'asset_type'}
            and allows_missing_text(SCHEMA, asset, key, kind)]


def without_text(asset, marker, *, prices=True):
    record = synthetic(asset)
    for key in covered_text_fields(asset):
        record[key] = marker
    if prices:
        for key, kind in guide(asset):
            if key.startswith('asset_price[') and kind in TEXT_KINDS:
                record['asset_price'][0][key[len('asset_price['):-1]] = marker
    return record


def json_qa_findings(path):
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules
    result = run_file_qa(load_json_file(path), load_rules(ROOT / 'barkr-database-qa/config/qa_rules.json'))
    assert not result.validator_errors
    return {(issue.rule_id, issue.column_name) for issue in result.issues}


def gate_findings(path, tmp_path):
    findings = []
    for copy in ('sot_checker', 'pushing_data_to_db'):
        module = importlib.import_module(f'{copy}.loader.sot_schema_verifier')
        findings.append(sorted({issue['problematic_key'] for issue in module.verify_sot_json(path, tmp_path / f'{copy}.json')}))
    assert findings[0] == findings[1], 'the two verifier copies disagree'
    return findings[0]


def write(tmp_path, record, name='synthetic.json'):
    path = tmp_path / name
    path.write_text(json.dumps([record]), encoding='utf-8')
    return path


@pytest.mark.parametrize('asset', ASSETS)
@pytest.mark.parametrize('marker', [None, 'N/A'])
def test_missing_text_passes_the_sot_gate_and_adds_no_json_qa_finding(tmp_path, asset, marker):
    assert len(covered_text_fields(asset)) >= 10
    valid = write(tmp_path, synthetic(asset), 'valid.json')
    assert gate_findings(valid, tmp_path) == []
    baseline = json_qa_findings(valid)
    assert asset in JSON_QA_BASELINE_FINDINGS or baseline == set()

    path = write(tmp_path, without_text(asset, marker))
    before = path.read_bytes()
    assert gate_findings(path, tmp_path) == []
    report = check_sot_json(path, tmp_path / 'report.json')
    assert report['status'] == 'PASS', report['issues']
    assert json_qa_findings(path) <= baseline
    assert path.read_bytes() == before


@pytest.mark.parametrize('asset,field,value', [
    ('Watch', 'year_manufactured', 'N/A'), ('Watch', 'box', 'N/A'), ('Watch', 'karats', 'N/A'),
    ('Artwork', 'artist_birth', 'N/A'), ('Artwork', 'length', 'N/A'),
    ('Artwork', 'signed', None), ('Artwork', 'dated', 'N/A'),  # yes/no text stored as a boolean
    ('Jewelry', 'total_item_weight_measurement', 'N/A'),
    ('Car', 'matching_numbers', 'N/A'), ('Car', 'year_of_manufacture', 'N/A'),  # text stored as an integer
    ('Jet', 'manufacture_year', 'N/A'), ('GPU', 'rack_count', 'N/A'),
    *[(asset, field, 'N/A') for asset in NEW_ASSETS for field in ('ID', 'sale_date')],
    *[(asset, 'asset_type', None) for asset in NEW_ASSETS],
])
def test_typed_values_and_asset_routing_stay_strict(tmp_path, asset, field, value):
    path = write(tmp_path, synthetic(asset, **{field: value}))
    assert field in gate_findings(path, tmp_path)
    assert check_sot_json(path, tmp_path / 'report.json')['status'] == 'FAIL'


def na_destinations(db):
    """Every (table, column) holding the exact text N/A in this disposable database."""
    import psycopg2
    from psycopg2 import sql
    conn = psycopg2.connect(**db)
    found = set()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT table_name, column_name FROM information_schema.columns
                           WHERE table_schema='public' AND data_type IN ('text', 'character varying')""")
            for table, column in cur.fetchall():
                cur.execute(sql.SQL('SELECT 1 FROM {} WHERE {} = %s LIMIT 1').format(sql.Identifier(table), sql.Identifier(column)), ('N/A',))
                if cur.fetchone():
                    found.add((table, column))
    finally:
        conn.close()
    return found


def database_qa(db, record, asset):
    import psycopg2
    conn = psycopg2.connect(**db)
    try:
        conn.set_session(readonly=True)
        return verify_batches(conn, [InputBatch(Path('synthetic.json'), (record,), {asset: 1})])
    finally:
        conn.close()


@pytest.mark.parametrize('asset', ASSETS)
def test_portal_load_stores_na_only_where_database_qa_accepts_it(monkeypatch, database, tmp_path, asset):
    record = without_text(asset, None, prices=False)
    code, results = run_loader(monkeypatch, database, tmp_path, asset, [record])
    assert (code, [row['action'] for row in results]) == (0, ['loaded']), results

    stored = na_destinations(database)
    accepted = COMMON_TEXT_DESTINATIONS | TEXT_DESTINATIONS[asset.lower()]
    if asset in NEW_ASSETS:
        assert stored == accepted  # the policy lists exactly where this loader writes N/A
    else:
        assert stored <= accepted  # the Card list also names the legacy LeagueTeam layout

    summary = database_qa(database, record, asset)
    assert summary.records_found == 1
    problems = [(row.get('field'), row['status'], row['message']) for row in summary.rows if row['status'] != 'PASS']
    if asset == 'GPU':
        # GPUV2 rows 50/56: a missing system_type is not verifiable, exactly as a NULL one is.
        assert [(field, status) for field, status, _ in problems] == [('system_type', 'NOT_VERIFIABLE')]
    else:
        assert problems == []
    conversions = [row for row in summary.rows if row.get('comparison_method') == 'DOCUMENTED_REQUIRED_TEXT_FALLBACK']
    assert len(conversions) >= len(TEXT_DESTINATIONS[asset.lower()] & stored)
    assert all(row['source_evidence']['source_value_missing'] and row['expected_value'] is None for row in conversions)


@pytest.mark.parametrize('asset,field,column', [
    ('Watch', 'ref_no', 'reference_number'), ('Artwork', 'provenance', 'provenance'),
    ('Jewelry', 'product_name', 'product_name'), ('Car', 'chassis_number', 'chassis_number'),
    ('Jet', 'serial_number', 'serial_number'), ('GPU', 'cpu', 'cpu'),
])
def test_database_qa_rejects_na_in_nullable_text(monkeypatch, database, tmp_path, asset, field, column):
    import psycopg2
    record = synthetic(asset, **{field: None})
    assert run_loader(monkeypatch, database, tmp_path, asset, [record])[0] == 0
    assert query(database, f'SELECT "{column}" FROM "{asset}Features"') == [(None,)]
    conn = psycopg2.connect(**database)
    with conn, conn.cursor() as cur:
        cur.execute(f'UPDATE "{asset}Features" SET "{column}" = %s', ('N/A',))
    conn.close()
    row = next(row for row in database_qa(database, record, asset).rows if row.get('field') == field)
    assert row['status'] == 'FAIL'
    assert not row['source_evidence'].get('storage_transformation')


@pytest.mark.parametrize('asset,table,column,field', [
    ('Watch', 'WatchDialColor', 'dial_color', 'dial_color'),
    ('Jewelry', 'JewelryCountry', 'country_of_origin', 'country_of_origin'),
    ('Car', 'CarFeatures', 'mileage', 'mileage'),
])
def test_database_qa_accepts_only_the_exact_na_for_missing_text(monkeypatch, database, tmp_path, asset, table, column, field):
    import psycopg2
    record = synthetic(asset, **{field: None})
    assert run_loader(monkeypatch, database, tmp_path, asset, [record])[0] == 0
    row = next(row for row in database_qa(database, record, asset).rows if row.get('field') == field)
    assert (row['status'], row['comparison_method']) == ('PASS', 'DOCUMENTED_REQUIRED_TEXT_FALLBACK')
    conn = psycopg2.connect(**database)
    with conn, conn.cursor() as cur:
        cur.execute(f'UPDATE "{table}" SET "{column}" = %s WHERE "{column}" = %s', ('Unknown', 'N/A'))
    conn.close()
    row = next(row for row in database_qa(database, record, asset).rows if row.get('field') == field)
    assert row['status'] == 'FAIL'
