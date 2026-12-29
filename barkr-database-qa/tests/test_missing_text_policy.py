"""Documented storage conversions pass; source loss and bad references do not."""
import pytest

from src import db_verifier
from src.missing_text_policy import matches_required_text_fallback
from src.verified_report import _format_check


@pytest.mark.parametrize('asset,table,column,key', [
    ('Card', 'CardEvent', 'event', 'event'),
    ('Card', 'CardManufacturer', 'country', 'manufacture_country'),
    ('Card', 'CardGrading', 'score', 'grading_score'),
    ('Card', 'LeagueTeam', 'team', 'team'),
    ('Memorabilia', 'MemorabiliaPlayer', 'player', 'player'),
    ('Memorabilia', 'MemorabiliaFeatures', 'provenance', 'provenance'),
    ('Memorabilia', 'MemorabiliaSportFeatures', 'jersey_number', 'jersey_number'),
    ('Memorabilia', 'MemorabiliaPopCultureFeatures', 'issue_number', 'issue_number'),
    ('Watch', 'WatchBrandModel', 'brand', 'brand'),
    ('Artwork', 'Artist', 'artist_name', 'artist_name'),
    ('Jewelry', 'JewelryDiamond', 'diamond_fluorescence', 'diamond_floresence'),
    ('Car', 'CarFeatures', 'mileage', 'mileage'),
    ('Jet', 'JetUsage', 'usage', 'usage'),
    ('GPU', 'GPUSystem', 'system_type', 'system_type'),
    ('Watch', 'Source', 'source_name', 'source_name'),
])
@pytest.mark.parametrize('raw', [None, '', '  '])
def test_required_text_accepts_exact_loader_representation(asset, table, column, key, raw):
    assert matches_required_text_fallback({'asset_type': asset, key: raw},
                                          {'db_table': table, 'db_column': column, 'json_key': key}, 'N/A')


@pytest.mark.parametrize('asset,table,column,key,raw,actual', [
    ('Card', 'CardEvent', 'event', 'event', 'Actual event', 'N/A'),
    ('Card', 'CardEvent', 'event', 'event', None, 'Unknown'),
    ('Card', 'CardEvent', 'event', 'event', None, 'n/a'),
    ('Card', 'CardEvent', 'event', 'event', None, None),
    ('Card', 'CardEvent', 'event', 'event', 'null', 'N/A'),
    ('Card', 'CardEvent', 'event', 'event', 'nan', 'N/A'),
    ('Card', 'CardFeatures', 'card_name', 'card_name', None, 'N/A'),
    ('Card', 'CardFeatures', 'year_of_issuance', 'year_of_issuance', None, 'N/A'),
    ('Card', 'CardFeatures', 'rookie_card', 'rookie_card', None, 'N/A'),
    ('Memorabilia', 'MemorabiliaFeatures', 'title', 'title', None, 'N/A'),
    ('Memorabilia', 'MemorabiliaFeatures', 'year_of_issuance', 'year_of_issuance', None, 'N/A'),
    ('Memorabilia', 'MemorabiliaSportFeatures', 'game_used', 'game_used', None, 'N/A'),
    ('Memorabilia', 'MemorabiliaPopCultureFeatures', 'release_year', 'release_year', None, 'N/A'),
    ('Watch', 'CardEvent', 'event', 'event', None, 'N/A'),
    ('Card', 'WatchBrandModel', 'brand', 'brand', None, 'N/A'),
    ('Watch', 'WatchFeatures', 'reference_number', 'ref_no', None, 'N/A'),
    ('Artwork', 'ArtworkFeatures', 'provenance', 'provenance', None, 'N/A'),
    ('Jet', 'JetFeatures', 'manufacture_year', 'manufacture_year', None, 'N/A'),
    ('Car', 'CarFeatures', 'mileage', 'mileage', 'Supplied mileage', 'N/A'),
    ('GPU', 'AssetPrice', 'currency', 'currency', None, 'N/A'),
    ('Watch', 'WatchBrandModel', 'brand', 'brand', None, 'Unknown'),
    ('Unknown asset', 'Source', 'source_name', 'source_name', None, 'N/A'),
])
def test_no_blanket_null_placeholder_equivalence(asset, table, column, key, raw, actual):
    assert not matches_required_text_fallback({'asset_type': asset, key: raw},
                                              {'db_table': table, 'db_column': column, 'json_key': key}, actual)


def test_missing_mapping_or_source_key_is_not_converted():
    assert not matches_required_text_fallback({'asset_type': 'Card'},
                                              {'db_table': 'CardEvent', 'db_column': 'event', 'json_key': 'event'}, 'N/A')
    assert not matches_required_text_fallback({'asset_type': 'Card'},
                                              {'db_table': 'CardEvent', 'db_column': 'event'}, 'N/A')


def verify_event(monkeypatch, result, error=None, *, raw=None, source_available=True):
    monkeypatch.setattr(db_verifier, '_run_select', lambda *_: (result, error))
    mapping = {'db_table': 'CardEvent', 'db_column': 'event', 'json_key': 'event', 'rules': ['required']}
    return db_verifier._verify_foreign_key_field(
        object(), 'test-run', 'synthetic.json', 1, {'ID': 'test-id', 'asset_type': 'Card', 'event': raw},
        mapping, {'auction_lot': {'asset_listing_id': 'test-listing'}},
        {'CardFeatures': 'CardFeatures', 'CardEvent': 'CardEvent'}, {},
        ('CardFeatures', 'event_id', 'event_id', ('event',)), raw, 'FIELD-CARD-EVENT', {'json_id': 'test-id'},
        source_available=source_available)


def test_fallback_report_keeps_raw_null_and_explains_conversion(monkeypatch):
    row = verify_event(monkeypatch, [{'foreign_key_value': 7, 'referenced_record_id': 7,
                                     'referenced_row': {'event_id': 7, 'event': 'N/A'}}])
    assert row['status'] == row['value_status'] == 'PASS'
    assert row['expected_value'] is None and row['actual_value'] == 'N/A'
    assert row['source_evidence']['source_value_missing'] is True
    assert row['comparison_method'] == 'DOCUMENTED_REQUIRED_TEXT_FALLBACK'
    assert 'source information remains missing' in row['message']
    check = _format_check(row, {'ID': 'test-id', 'event': None}, 'synthetic.json', 1)
    assert check['json_source'] is None
    assert check['storage_conversion']['normalized_expected_value'] == 'N/A'
    assert check['storage_conversion']['source_value_missing'] is True


@pytest.mark.parametrize('rows,error,status', [
    ([{'foreign_key_value': 7, 'referenced_record_id': None, 'referenced_row': None}], None, 'ORPHAN_FOREIGN_KEY'),
    ([{'foreign_key_value': None, 'referenced_record_id': None, 'referenced_row': None}], None, 'FAIL'),
    ([], None, 'MISSING_RECORD'), ([], 'unavailable', 'QUERY_ERROR'),
    ([{'foreign_key_value': 7, 'referenced_record_id': 7, 'referenced_row': {'event': 'N/A'}}] * 2, None, 'DUPLICATE'),
    ([{'foreign_key_value': 7, 'referenced_record_id': 7, 'referenced_row': {'event': 'Wrong event'}}], None, 'FAIL'),
])
def test_fallback_does_not_bypass_fk_integrity(monkeypatch, rows, error, status):
    row = verify_event(monkeypatch, rows, error)
    assert row['status'] == status
    assert not row['source_evidence'].get('storage_transformation')


def test_database_only_verification_does_not_claim_a_source_conversion(monkeypatch):
    row = verify_event(monkeypatch, [{'foreign_key_value': 7, 'referenced_record_id': 7,
                                     'referenced_row': {'event': 'N/A'}}], source_available=False)
    assert row['status'] == 'PASS'
    assert row['comparison_method'] == 'FOREIGN_KEY_INTEGRITY_WITHOUT_SOURCE'
    assert row['source_evidence']['original_json_available'] is False
    assert not row['source_evidence'].get('storage_transformation')
