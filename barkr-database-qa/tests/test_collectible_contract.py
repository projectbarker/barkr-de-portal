"""Offline and fresh-schema contracts for the supplied collectible v2 loaders."""
import json
import hashlib
import importlib.util
import re
from pathlib import Path

import pytest

from src.schema_initializer import SchemaInitializationError, _require_collectible_migration
from src.sot_validator import SOTMapping, validate_source_value
from test_artwork_loader_postgres import conn, initialize, rows

PROJECT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('expected,actual,equal', [
    ('Auction', 'auction', True), ('Marketplace', 'MARKETPLACE', True),
    ('Subscription', 'subscription', True), ('Auction', 'Marketplace', False),
    ('Auction', 'N/A', False), (None, 'N/A', False),
])
def test_data_source_readback_matches_the_loaders_case_insensitive_lookup(expected, actual, equal):
    from src.db_verifier import _values_equal
    mapping = {'db_table': 'DataSource', 'db_column': 'data_source', 'db_data_type': 'character varying(255)'}
    assert _values_equal(expected, actual, mapping) is equal


def test_case_matching_does_not_weaken_other_fields_or_missing_source_findings():
    from src.db_verifier import _values_equal
    mapping = {'db_table': 'CardEvent', 'db_column': 'event', 'db_data_type': 'character varying(255)'}
    assert not _values_equal('Event A', 'event a', mapping)
    assert not _values_equal(None, 'N/A', mapping)


@pytest.mark.parametrize('table,field', [('CardPlayer', 'player'), ('CardLeagueTeam', 'team')])
def test_v2_source_validation_accepts_multiple_names_but_checks_every_item(table, field):
    mapping = SOTMapping('Card', table, field, 'character varying(255)', field, 'string or list of strings', 'One ordered link per distinct value.')
    assert validate_source_value(['First', 'Second'], mapping).ok
    assert not validate_source_value(['First', 5], mapping).ok
    assert not validate_source_value(['First', 'X' * 256], mapping).ok


def test_card_mappings_have_v2_provenance_and_junction_destinations():
    rules = json.loads((PROJECT / 'config/sot_feature_rules/card.json').read_text(encoding='utf-8'))
    assert rules['process_workbook'] == 'Card.xlsx'
    assert rules['process_sheet'] == 'CardV2'
    assert rules['mapping_count'] == 85
    assert rules['feature_count'] == 46
    assert rules['schema_revision'] == '20261228_card_memorabilia_v2'
    assert rules['schema_source_file'] == 'Database_Updated_barkr-unified-db-v2.sql'
    assert rules['schema_reference_sha256'] == hashlib.sha256(
        (PROJECT.parent / rules['schema_reference']).read_bytes()).hexdigest()
    destinations = {(row['db_table'], row['db_column']) for row in rules['mappings']}
    assert ('CardFeaturesPlayer', 'player_order') in destinations
    assert ('CardFeaturesLeagueTeam', 'team_order') in destinations
    assert ('CardLeagueTeam', 'team') in destinations
    assert ('CardFeatures', 'player_id') not in destinations
    assert ('CardFeatures', 'league_team_id') not in destinations


def test_memorabilia_datatype_qa_accepts_null_year_and_supplied_branch_flags(tmp_path):
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules
    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([{'ID': 'd9b58837-991d-45e0-aae1-ebca3ec34edf', 'asset_type': 'Memorabilia',
                                 'memorabilia_type': 'Sports', 'year_of_issuance': None,
                                 'game_used': False, 'rookie_item': False, 'race_used': False, 'prop_used': False}]), encoding='utf-8')
    result = run_file_qa(load_json_file(path), load_rules(PROJECT / 'config/qa_rules.json'), rule_filter='datatype_validation')
    assert not result.validator_errors
    assert not result.issues, [(issue.rule_id, issue.message) for issue in result.issues]


def test_memorabilia_conditions_do_not_inherit_watch_options_in_mixed_input(tmp_path):
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules
    path = tmp_path / 'mixed.json'
    path.write_text(json.dumps([
        {'ID': 'memorabilia-example', 'asset_type': 'Memorabilia', 'condition': 'worn'},
        {'ID': 'watch-example', 'asset_type': 'Watch', 'condition': 'worn'},
    ]), encoding='utf-8')
    rules = load_rules(PROJECT / 'config/qa_rules.json')
    result = run_file_qa(load_json_file(path), rules, rule_filter='format_validation')
    assert not result.validator_errors
    assert [(issue.record_id, issue.column_name, issue.rule_id) for issue in result.issues] == [
        ('watch-example', 'condition', 'FORMAT-002')]
    rules.setdefault('table_rules', {})['mixed'] = {'condition': {'allowed_values': ['excellent']}}
    result = run_file_qa(load_json_file(path), rules, rule_filter='format_validation')
    assert not result.validator_errors
    assert {issue.record_id for issue in result.issues} == {'memorabilia-example', 'watch-example'}


def test_existing_legacy_card_schema_requires_explicit_migration():
    class NeverConnect:
        def cursor(self):
            pytest.fail('Must reject legacy table names before querying or writing')
    with pytest.raises(SchemaInitializationError, match='20261228_card_memorabilia_v2.sql'):
        _require_collectible_migration(NeverConnect(), {'LeagueTeam', 'CardFeatures'}, ('CardFeatures',))


def test_fresh_verified_schema_contains_collectible_v2_tables(conn):
    assert initialize(conn).coverage.is_ready
    assert rows(conn, "SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name IN ('CardFeaturesPlayer','CardFeaturesLeagueTeam','CardLeagueTeam') ORDER BY table_name") == [('CardFeaturesLeagueTeam',), ('CardFeaturesPlayer',), ('CardLeagueTeam',)]
    assert rows(conn, "SELECT is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name='MemorabiliaFeatures' AND column_name='year_of_issuance'") == [('YES',)]
    assert rows(conn, "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='CardFeatures' AND column_name IN ('player_id','league_team_id','auction_lot_id')") == []
    assert rows(conn, "SELECT is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name='MemorabiliaFeatures' AND column_name IN ('asset_listing_id','memorabilia_type_id') ORDER BY column_name") == [('NO',), ('NO',)]
    assert not initialize(conn).initialized


def test_fresh_collectible_ddl_matches_the_supplied_v2_contract_and_sync_is_repeatable(tmp_path):
    spec = importlib.util.spec_from_file_location('sync_collectible_schema', PROJECT / 'scripts/sync_collectible_schema.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = PROJECT.parent / 'sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql'
    supplied = source.read_text(encoding='utf-8')
    verified = (PROJECT / 'verified-barkr-database.sql').read_text(encoding='utf-8')
    for match in module.TABLE.finditer(supplied):
        if module.collectible(match[1]):
            assert match[0] in verified, match[1]
    for table in ['CardFeaturesPlayer', 'CardFeaturesLeagueTeam']:
        assert re.search(r'ALTER TABLE ONLY public\."' + table + r'"\s+ADD CONSTRAINT "[^"]+" FOREIGN KEY \(card_id\).*?ON DELETE CASCADE;', verified)
    assert 'UNIQUE (card_id, player_order)' not in verified
    assert 'UNIQUE (card_id, team_order)' not in verified

    project = tmp_path / 'engine'
    (project / 'sql').mkdir(parents=True)
    (tmp_path / 'sot_checker/SOT_Guidelines').mkdir(parents=True)
    (project / 'verified-barkr-database.sql').write_text(verified, encoding='utf-8')
    module.sync(source, project)
    files = [project / 'verified-barkr-database.sql', project / 'sql/schema.sql',
             tmp_path / 'sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql']
    before = [path.read_bytes() for path in files]
    module.sync(source, project)
    assert [path.read_bytes() for path in files] == before
    assert files[0].read_bytes() == files[1].read_bytes()
