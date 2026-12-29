"""Import the supplied v2 schema into project SQL references; never connects to a DB.

The SOT reference uses the complete supplied schema. The CLI's verified schema
keeps its other asset/legacy tables and imports only Card/Memorabilia definitions,
constraints and indexes. Existing databases require a separate explicit migration.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path


TABLE = re.compile(r'CREATE TABLE public\."([^"]+)" \(.*?\n\);', re.S)
CONSTRAINT = re.compile(
    r'(?:^--[^\n]*\n|^\n)*ALTER TABLE ONLY public\."([^"]+)"\s+'
    r'ADD CONSTRAINT "[^"]+"\s+.*?;', re.M | re.S,
)
INDEX = re.compile(r'(?:^--[^\n]*\n|^\n)*CREATE (?:UNIQUE )?INDEX "[^"]+" ON public\."([^"]+)" .*?;', re.M | re.S)
IDENTITY = re.compile(
    r'(?:^--[^\n]*\n|^\n)*ALTER TABLE public\."([^"]+)" ALTER COLUMN [^\s]+ ADD GENERATED .*?;',
    re.M | re.S,
)


def statement(match):
    return re.sub(r'^--[^\n]*\n?', '', match[0], flags=re.M).strip()


def collectible(table):
    return table.startswith(('Card', 'Memorabilia'))


def sync(source: Path, project: Path):
    supplied = source.read_text(encoding='utf-8-sig')
    tables = {match[1]: match[0] for match in TABLE.finditer(supplied) if collectible(match[1])}
    required = {'CardFeatures', 'CardLeagueTeam', 'CardFeaturesPlayer', 'CardFeaturesLeagueTeam', 'MemorabiliaFeatures'}
    if not required.issubset(tables):
        raise ValueError('The source must contain the complete Card/Memorabilia v2 schema.')
    verified_path = project / 'verified-barkr-database.sql'
    verified = verified_path.read_text(encoding='utf-8')
    existing = {match[1] for match in TABLE.finditer(verified) if collectible(match[1])}
    if existing != set(tables):
        raise ValueError(f'Collectible table inventory differs: {sorted(existing ^ set(tables))}')
    verified = TABLE.sub(lambda match: tables.get(match[1], match[0]), verified)
    verified = CONSTRAINT.sub(lambda match: '' if collectible(match[1]) else match[0], verified)
    verified = INDEX.sub(lambda match: '' if collectible(match[1]) else match[0], verified)
    verified = IDENTITY.sub(lambda match: '' if collectible(match[1]) else match[0], verified)
    verified = verified.replace('"LeagueTeam_league_team_id_seq"', '"CardLeagueTeam_league_team_id_seq"')
    verified = verified.replace(
        '-- Card/Memorabilia v2, reconciled from the supplied loaders (2026-12-28).',
        '-- Card/Memorabilia v2, aligned with the supplied v2 SQL schema.',
    )
    # Remove our old generated marker before appending its replacement on reruns.
    marker = '-- Collectible constraints and indexes from Database_Updated_barkr-unified-db-v2.sql.'
    verified = verified.replace(marker, '').rstrip()
    constraints = [statement(match) for match in CONSTRAINT.finditer(supplied) if collectible(match[1])]
    identities = [statement(match) for match in IDENTITY.finditer(supplied) if collectible(match[1])]
    indexes = [statement(match) for match in INDEX.finditer(supplied) if collectible(match[1])]
    # The CLI filters missing-table initialization by pg_dump TOC blocks. Give
    # each imported statement its own block so identities/indexes follow their table.
    blocks = [f'-- TOC entry {950000 + index} (class 0 OID 0)\n{text}'
              for index, text in enumerate([*identities, *constraints, *indexes])]
    verified += '\n\n' + marker + '\n\n' + '\n\n'.join(blocks) + '\n'
    (project.parent / 'sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql').write_text(supplied, encoding='utf-8', newline='\n')
    verified_path.write_text(verified, encoding='utf-8', newline='\n')
    (project / 'sql/schema.sql').write_text(verified, encoding='utf-8', newline='\n')
    print(f'Imported {len(tables)} collectible tables and {len(constraints)} constraints; no database connection made.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('schema', type=Path)
    args = parser.parse_args()
    sync(args.schema, Path(__file__).resolve().parents[1])
