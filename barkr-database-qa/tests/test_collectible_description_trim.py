"""Known loader whitespace conversion is distinguishable from changed source text."""
import pytest

from src import db_verifier
from src.verified_report import _format_check


def verify_description(monkeypatch, expected, actual, *, asset='Memorabilia', rows=None, error=None, source_available=True):
    record = {'ID': 'synthetic-id', 'asset_type': asset, 'description_block': expected}
    mapping = {'db_table': 'AssetListing', 'db_column': 'description_block',
               'json_key': 'description_block', 'db_data_type': 'text'}
    monkeypatch.setattr(db_verifier, '_run_select', lambda *_: (
        [{'description_block': actual}] if rows is None else rows, error))
    return db_verifier._verify_direct_field(
        object(), 'test-run', 'synthetic.json', 1, record, asset.lower(), mapping,
        {'auction_lot': {'asset_listing_id': 'synthetic-listing'}}, {'AssetListing': 'AssetListing'},
        {'AssetListing': {'asset_listing_id', 'description_block'}}, expected, 'DESCRIPTION',
        {'json_id': 'synthetic-id'}, source_available,
    )


@pytest.mark.parametrize('asset', ['Card', 'Memorabilia'])
@pytest.mark.parametrize('raw', ['Original description ', ' Original description', '\tOriginal description\r\n'])
def test_description_uses_documented_loader_trim_and_keeps_raw_evidence(monkeypatch, asset, raw):
    row = verify_description(monkeypatch, raw, 'Original description', asset=asset)
    assert row['status'] == 'PASS'
    assert row['expected_value'] == raw
    assert row['actual_value'] == 'Original description'
    assert row['comparison_method'] == 'DOCUMENTED_TEXT_TRIM'
    assert row['source_evidence']['normalized_expected_value'] == 'Original description'
    check = _format_check(row, {'ID': 'synthetic-id', 'description_block': raw}, 'synthetic.json', 1)
    assert check['json_source'] == raw
    assert check['storage_conversion']['storage_transformation'] == 'TRIM_LEADING_TRAILING_WHITESPACE'
    assert check['storage_conversion']['source_value_missing'] is False


@pytest.mark.parametrize('raw,actual', [
    ('Original description ', 'Different description'),
    ('Original  description ', 'Original description'),
    ('Original description ', 'original description'),
    ('Original description, ', 'Original description'),
    ('Original description', 'Original description '),
    ('Original description ', 'Original description  '),
    ('Original description ', None),
    (['Original description '], 'Original description'),
])
def test_content_changes_and_unexpected_database_whitespace_still_fail(monkeypatch, raw, actual):
    row = verify_description(monkeypatch, raw, actual)
    assert row['status'] == 'FAIL'
    assert row['comparison_method'] != 'DOCUMENTED_TEXT_TRIM'


@pytest.mark.parametrize('rows,error,status', [
    ([], None, 'MISSING_RECORD'), ([], 'offline', 'QUERY_ERROR'),
    ([{'description_block': 'Original description'}] * 2, None, 'DUPLICATE'),
])
def test_trim_does_not_bypass_record_integrity(monkeypatch, rows, error, status):
    row = verify_description(monkeypatch, 'Original description ', 'Original description', rows=rows, error=error)
    assert row['status'] == status
    assert not row['source_evidence'].get('storage_transformation')


def test_other_assets_and_source_free_checks_keep_their_existing_rules(monkeypatch):
    assert verify_description(monkeypatch, 'Original description ', 'Original description', asset='Watch')['status'] == 'FAIL'
    row = verify_description(monkeypatch, 'Original description ', 'Original description', source_available=False)
    assert row['comparison_method'] == 'DATABASE_VALUE_AND_REQUIREDNESS'
    assert not row['source_evidence'].get('storage_transformation')
    assert not db_verifier._values_equal('Original description ', 'Original description', {'db_data_type': 'text'})
