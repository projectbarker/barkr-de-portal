"""Regenerate Card/Memorabilia mappings from supplied guides and v2 loader changes.

Reads the original workbooks unchanged. Explicit v2 overrides supersede their
older single-player/team and non-null-year rules, retaining the original text
and workbook SHA-256 as provenance. Never connects to a database.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

from sync_artwork_process import read_rows
from generate_sot_feature_rules_from_excel import infer_rules, normalize_feature_name


def sync(workbook, asset, project):
    sys.path.insert(0, str(project))
    from src.sot_validator import SOTMapping, allows_missing_text

    workspace = project.parent
    guide_path = workspace / 'sot_checker/SOT_Guidelines' / f'DM-QA SOT Features of All Assets  - {asset}.csv'
    schema_path = workspace / 'sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql'
    ddl = schema_path.read_text(encoding='utf-8')
    tables = {m[1]: m[2] for m in re.finditer(r'CREATE TABLE public\."([^"]+)" \((.*?)\n\);', ddl, re.S)}
    with guide_path.open(encoding='utf-8-sig', newline='') as handle:
        guide = {row[0].strip(): row for row in list(csv.reader(handle))[1:] if row and row[0].strip()}
    path = project / f'config/sot_feature_rules/{asset.lower()}.json'
    previous = json.loads(path.read_text(encoding='utf-8'))
    sheet = 'CardV2' if asset == 'Card' else 'MemorabiliaV2'
    overrides = {
        ('CardPlayer', 'player_id'): 'Resolve all distinct player names; link each identity through CardFeaturesPlayer.',
        ('CardPlayer', 'player'): 'Accept a scalar or list of strings. Trim, deduplicate and preserve source order; one link per resolved player.',
        ('CardLeagueTeam', 'league_team_id'): 'Resolve every full (league, team) tuple; link through CardFeaturesLeagueTeam.',
        ('CardLeagueTeam', 'team'): 'Accept a scalar or list of strings. Trim, deduplicate and preserve source order; one link per resolved team.',
        ('CardLeagueTeam', 'league'): 'Resolve the supplied league with each team as a full lookup tuple.',
        ('MemorabiliaFeatures', 'year_of_issuance'): 'Validate a PostgreSQL integer or null; preserve null as SQL NULL, as required by the supplied v2 loader.',
    }
    mappings = []
    for row, cells in read_rows(workbook, sheet):
        original_table, column, source, process = (cells.get(key) for key in 'ABCD')
        if (original_table, column) == ('AssetListing', 'asset_price_id'):
            continue  # Unified prices are children of a listing, not one scalar pointer.
        if asset == 'Card' and original_table == 'CardFeatures' and column in {'player_id', 'league_team_id'}:
            continue  # Replaced by ordered junction rows below.
        table = 'CardLeagueTeam' if original_table == 'LeagueTeam' else original_table
        match = re.search(rf'^\s*"?{re.escape(column)}"? (.*?)(?:,)?$', tables[table], re.M)
        if not match:
            raise ValueError(f'Missing schema destination {table}.{column}')
        definition = match[1]
        dtype = re.split(r' GENERATED| CONSTRAINT| NOT NULL| PRIMARY KEY| REFERENCES| UNIQUE', definition)[0].rstrip(',')
        nullable = 'NOT NULL' not in definition and 'PRIMARY KEY' not in definition
        source_key = re.sub(r'\[\]\.([A-Za-z_]+)$', r'[\1]', source or '')
        key = source_key if source_key in guide and (not column.endswith('_id') or column in {'sale_id', 'json_id'}) else None
        effective = overrides.get((table, column), process)
        mapping = {
            'db_table': table, 'db_column': column, 'db_column_normalized': column,
            'db_data_type': dtype, 'db_nullable': nullable,
            'json_key': source if key and source.startswith('asset_price[].') else key,
            'json_key_normalized': normalize_feature_name(key) if key else None,
            'source_json_key': source, 'definition': effective, 'restrictions': effective,
            'process': effective, 'severity': 'ERROR', 'rules': [] if nullable else ['required'],
            'process_workbook': workbook.name, 'process_sheet': sheet, 'process_source_row': row,
        }
        if key:
            mapping.update(data_type=guide[key][1].strip(), json_data_type=guide[key][1].strip())
            if allows_missing_text(SOTMapping(asset, table, column, dtype, key, guide[key][1].strip(), effective)):
                mapping['missing_value'] = {
                    'allowed': True, 'representations': [None, 'N/A'],
                    'policy_source': 'User decision 2026-12-29: accept null or N/A for missing collectible text.',
                }
                mapping['rules'] = [rule for rule in mapping['rules'] if rule != 'required']
        if effective != process:
            mapping['schema_override_reason'] = 'Supplied v2 schema and loader supersede the older process workbook.'
            mapping['original_process'] = process
        mappings.append(mapping)
    if asset == 'Card':
        for table, fields in [('CardFeaturesPlayer', [('card_id', 'uuid'), ('player_id', 'bigint'), ('player_order', 'integer')]),
                              ('CardFeaturesLeagueTeam', [('card_id', 'uuid'), ('league_team_id', 'bigint'), ('team_order', 'integer')])]:
            for column, dtype in fields:
                mappings.append({'db_table': table, 'db_column': column, 'db_column_normalized': column,
                                 'db_data_type': dtype, 'db_nullable': False, 'json_key': None,
                                 'json_key_normalized': None, 'rules': ['required'], 'severity': 'ERROR',
                                 'definition': 'Generated/resolved by the supplied v2 loader; distinct links in source order starting at 1.',
                                 'mapping_source': 'barkr_card_db_loader.py:insert_asset_features'})
    features = {}
    aliases = {'auction_house': 'source_name', 'auction_title': 'sale_title', 'auction_url': 'sale_url',
               'lot_number': 'asset_number', 'lot_url': 'asset_url'}
    old = {aliases.get(key, key): value for key, value in previous['features'].items()}
    for key, row in guide.items():
        normalized = normalize_feature_name(key)
        feature = copy.deepcopy(old.get(normalized, {}))
        mapping = next((item for item in mappings if re.sub(r'\[\]\.([A-Za-z_]+)$', r'[\1]', item.get('json_key') or '') == key), None)
        if mapping:
            feature.update(mapping)
        dtype, definition = row[1].strip(), row[2].strip()
        restrictions = row[4].strip() if len(row) > 4 else ''
        feature.update(source_feature_name=key, json_key=key, json_key_normalized=normalized,
                       data_type=dtype, json_data_type=dtype, definition=definition, restrictions=restrictions,
                       rules=infer_rules(normalized, dtype, definition, restrictions),
                       source_workbook=guide_path.name, source_sheet=None, nullable='null' in dtype.casefold(),
                       sample=row[3].strip() if len(row) > 3 else None,
                       source_row=list(guide).index(key) + 2)
        feature['missing_value'] = {'allowed': feature['nullable'], 'representation': 'null' if feature['nullable'] else 'value_required'}
        if mapping and mapping.get('missing_value', {}).get('representations') == [None, 'N/A']:
            feature['nullable'] = True
            feature['missing_value'] = copy.deepcopy(mapping['missing_value'])
            feature['rules'] = [rule for rule in feature['rules'] if rule != 'required']
        if key == 'year_of_issuance' and asset == 'Memorabilia':
            feature['db_nullable'] = True
        features[normalized] = feature
    previous.update(features=features, mappings=mappings, feature_count=len(features), mapping_count=len(mappings),
                    source_workbook=guide_path.name, source_sheet=None, source_sha256=hashlib.sha256(guide_path.read_bytes()).hexdigest(),
                    process_workbook=workbook.name, process_sheet=sheet,
                    process_sha256=hashlib.sha256(workbook.read_bytes()).hexdigest(),
                    database_mapping_source=workbook.name, schema_reference=str(schema_path.relative_to(workspace)).replace('\\', '/'),
                    schema_revision='20261228_card_memorabilia_v2',
                    schema_source_file='Database_Updated_barkr-unified-db-v2.sql',
                    schema_reference_sha256=hashlib.sha256(schema_path.read_bytes()).hexdigest(),
                    schema_overrides_source=f'Database_Updated_barkr-unified-db-v2.sql and barkr_{asset.lower()}_db_loader.py supplied by user')
    path.write_text(json.dumps(previous, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    index_path = path.parent / 'index.json'
    index = json.loads(index_path.read_text(encoding='utf-8'))
    old_names = {'card process.xlsx'} if asset == 'Card' else {'Memorabili_process.xlsx'}
    index['process_workbooks'] = [workbook.name if name in old_names else name for name in index.get('process_workbooks', [])]
    old_sources = {'card.xlsx'} if asset == 'Card' else {'Memorabilia.xlsx'}
    index['source_workbooks'] = [guide_path.name if name in old_sources else name for name in index.get('source_workbooks', [])]
    index['updated_rule_files'] = list(dict.fromkeys([*index.get('updated_rule_files', []), path.name]))
    index_path.write_text(json.dumps(index, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'{asset}: {len(features)} source features; {len(mappings)} database mappings')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--asset', required=True, choices=['Card', 'Memorabilia'])
    args = parser.parse_args()
    sync(args.workbook, args.asset, Path(__file__).resolve().parents[1])
