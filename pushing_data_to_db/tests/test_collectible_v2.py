"""End-to-end v2 contracts using synthetic records and disposable PostgreSQL."""
import csv
import importlib
import json
import sys
import uuid
from pathlib import Path

import pytest

from test_loader_postgres import database, query, ROOT

sys.path.insert(0, str(ROOT / 'barkr-database-qa'))
from src.db_verifier import verify_batches
from src.input_validator import InputBatch
from sot_checker.checker import check_sot_json
from sot_checker.loader.db_schema_verifier import load_database_schema, validate_database_record


def collectible(asset, **overrides):
    """Synthetic valid input in the exact CSV key order; no user data is copied."""
    path = ROOT / 'sot_checker/SOT_Guidelines' / f'DM-QA SOT Features of All Assets  - {asset}.csv'
    with path.open(encoding='utf-8-sig', newline='') as handle:
        fields = list(csv.reader(handle))[1:]
    record = {}
    for row in fields:
        key, kind = row[0].strip(), row[1].strip().lower()
        if not key or '[' in key:
            continue
        record[key] = ([] if kind == 'list of dictionaries' else False if kind in {'bool', 'boolean'}
                       else 2000 if 'integer' in kind else 'Test value')
    record.update(ID=str(uuid.uuid4()), asset_type=asset, source_name='Goldin', data_source='auction',
                  sale_date='2026-12-25', sale_id='test-sale', sale_url='https://example.test/sale',
                  asset_url='https://example.test/lot', image_url='https://example.test/image',
                  # A null Memorabilia year is a review-required SOT finding; Card's stays optional.
                  year_of_issuance=None if asset == 'Card' else 2001)
    record['asset_price'] = [{'pricing_type': 'low_estimate', 'currency': 'USD', 'effective_date': '2026-12-25',
                              'amount': 100.0, 'amount_usd': 100.0}]
    if asset == 'Card':
        record.update(player=['Player A', 'Player B'], team=['Team A', 'Team B'], grading_score=9.5)
    else:
        record.update(memorabilia_type='Sports')
    record.update(overrides)
    return record


def run_loader(monkeypatch, database, tmp_path, asset, records):
    import psycopg2
    module = importlib.import_module(f'pushing_data_to_db.loader.barkr_{asset.lower()}_db_loader')
    monkeypatch.setattr(module, 'connect_db', lambda: psycopg2.connect(**database))
    path = tmp_path / f'{asset}.json'
    path.write_text(json.dumps(records), encoding='utf-8')
    before = path.read_bytes()
    results = []
    code = module.main(path, result_callback=results.append)
    assert path.read_bytes() == before
    return code, results


@pytest.mark.parametrize('asset', ['Card', 'Memorabilia'])
def test_sot_accepts_v2_record_without_rewriting_input(tmp_path, asset):
    path = tmp_path / 'input.json'
    path.write_text(json.dumps([collectible(asset)]), encoding='utf-8')
    before = path.read_bytes()
    report = check_sot_json(path, tmp_path / 'report.json')
    assert report['status'] == 'PASS', report['issues']
    assert path.read_bytes() == before


@pytest.mark.parametrize('copy', ['sot_checker', 'pushing_data_to_db'])
def test_a_null_memorabilia_year_is_a_review_finding_in_both_verifier_copies(tmp_path, copy):
    module = importlib.import_module(f'{copy}.loader.sot_schema_verifier')
    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([collectible('Memorabilia', year_of_issuance=None)]), encoding='utf-8')
    issues = [i for i in module.verify_sot_json(path, tmp_path / 'native.json') if i['problematic_key'] == 'year_of_issuance']
    assert len(issues) == 1 and issues[0]['issue'].startswith('Review required:')


def test_a_null_memorabilia_year_blocks_until_qa_corrects_or_ignores_it(tmp_path):
    record = collectible('Memorabilia', year_of_issuance=None)
    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([record]), encoding='utf-8')
    before = path.read_bytes()
    report = check_sot_json(path, tmp_path / 'report.json')
    assert report['status'] == 'FAIL'
    [finding] = report['issues']
    assert (finding['column_name'], finding['failure_type'], finding['editable']) == (
        'year_of_issuance', 'Missing value needs QA review', True)
    assert finding['record_id'] == record['ID'] and 'Ignore' in finding['suggested_action']
    accepted = check_sot_json(path, tmp_path / 'accepted.json', accepted_columns={'year_of_issuance'})
    assert (accepted['status'], accepted['ignored_count'], accepted['issues']) == ('PASS', 1, [])
    assert path.read_bytes() == before


@pytest.mark.parametrize('asset,year', [('Memorabilia', 1998), ('Card', None), ('Card', 1998)])
def test_a_supplied_year_and_card_years_need_no_review(tmp_path, asset, year):
    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([collectible(asset, year_of_issuance=year)]), encoding='utf-8')
    report = check_sot_json(path, tmp_path / 'report.json')
    assert report['status'] == 'PASS', report['issues']


def test_a_missing_memorabilia_year_key_is_still_a_structural_error(tmp_path):
    record = collectible('Memorabilia')
    record.pop('year_of_issuance')
    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([record]), encoding='utf-8')
    finding = next(i for i in check_sot_json(path, tmp_path / 'report.json')['issues'] if i['column_name'] == 'year_of_issuance')
    assert finding['failure_type'] == 'Missing required JSON key' and not finding['editable']


@pytest.mark.parametrize('asset', ['Card', 'Memorabilia'])
@pytest.mark.parametrize('marker', [None, 'N/A'])
def test_missing_collectible_strings_pass_both_gates_and_json_qa(tmp_path, asset, marker):
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules

    record = collectible(asset)
    guide = ROOT / 'sot_checker/SOT_Guidelines' / f'DM-QA SOT Features of All Assets  - {asset}.csv'
    with guide.open(encoding='utf-8-sig', newline='') as handle:
        for row in list(csv.reader(handle))[1:]:
            key, kind = row[0].strip(), row[1].strip().lower()
            if kind not in {'string', 'string (options)', 'string or null', 'string or list of strings'}:
                continue
            if key in {'ID', 'asset_type'}:
                continue
            if key.startswith('asset_price['):
                record['asset_price'][0][key[len('asset_price['):-1]] = marker
            else:
                record[key] = marker

    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([record]), encoding='utf-8')
    before = path.read_bytes()
    for copy in ['sot_checker', 'pushing_data_to_db']:
        module = importlib.import_module(f'{copy}.loader.sot_schema_verifier')
        assert module.verify_sot_json(path, tmp_path / f'{copy}.json') == []
    report = check_sot_json(path, tmp_path / 'report.json')
    assert report['status'] == 'PASS', report['issues']
    result = run_file_qa(load_json_file(path), load_rules(ROOT / 'barkr-database-qa/config/qa_rules.json'))
    assert not result.validator_errors
    assert not result.issues, [(issue.rule_id, issue.column_name, issue.message) for issue in result.issues]
    assert path.read_bytes() == before


@pytest.mark.parametrize('asset,field,value', [
    ('Card', 'team', ['Valid', None]), ('Card', 'player', ['Valid', 7]),
    ('Card', 'autograph_grade', 42), ('Card', 'rookie_card', 'N/A'),
    ('Card', 'grading_score', 'N/A'), ('Card', 'year_of_issuance', 'N/A'),
    ('Card', 'sale_date', 'N/A'), ('Card', 'ID', 'N/A'),
    ('Memorabilia', 'game_used', None), ('Memorabilia', 'game_used', 'N/A'),
])
def test_missing_text_policy_keeps_supplied_types_and_typed_columns_strict(tmp_path, asset, field, value):
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules

    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([collectible(asset, **{field: value})]), encoding='utf-8')
    for copy in ['sot_checker', 'pushing_data_to_db']:
        module = importlib.import_module(f'{copy}.loader.sot_schema_verifier')
        assert any(issue['problematic_key'] == field for issue in module.verify_sot_json(path, tmp_path / f'{copy}.json'))
    result = run_file_qa(load_json_file(path), load_rules(ROOT / 'barkr-database-qa/config/qa_rules.json'))
    assert not result.validator_errors
    assert any(issue.column_name == field.lower() for issue in result.issues), [(issue.column_name, issue.message) for issue in result.issues]


@pytest.mark.parametrize('asset', ['Card', 'Memorabilia'])
def test_nullable_text_still_requires_its_json_key(tmp_path, asset):
    record = collectible(asset)
    record.pop('asset_number')
    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([record]), encoding='utf-8')
    report = check_sot_json(path, tmp_path / 'report.json')
    assert any(issue['column_name'] == 'asset_number' and issue['failure_type'] == 'Missing required JSON key'
               for issue in report['issues'])


def test_missing_category_policy_still_rejects_invalid_supplied_category(tmp_path):
    from src.file_source import load_json_file
    from src.file_qa_engine import run_file_qa
    from src.rule_loader import load_rules

    path = tmp_path / 'synthetic.json'
    path.write_text(json.dumps([collectible('Memorabilia', memorabilia_type='Invalid category')]), encoding='utf-8')
    result = run_file_qa(load_json_file(path), load_rules(ROOT / 'barkr-database-qa/config/qa_rules.json'))
    assert not result.validator_errors
    assert any(issue.column_name == 'memorabilia_type' and issue.category == 'ENUM' for issue in result.issues)


@pytest.mark.parametrize('copy', ['sot_checker', 'pushing_data_to_db'])
@pytest.mark.parametrize('field', ['player', 'team'])
def test_each_card_list_element_keeps_varchar_checks(copy, field):
    module = importlib.import_module(f'{copy}.loader.db_schema_verifier')
    schema = module.load_database_schema(ROOT / 'sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql')
    issues = module.validate_database_record(collectible('Card', **{field: ['Valid', 'X' * 256]}), 'Card', schema)
    assert any(key == field and '256 characters' in message and 'item 1' in message for key, message in issues)


@pytest.mark.parametrize('asset', ['Card', 'Memorabilia'])
def test_portal_load_and_database_qa(monkeypatch, database, tmp_path, asset):
    import psycopg2
    record = collectible(asset, year_of_issuance=None)  # as loaded after QA Ignores a missing year
    code, results = run_loader(monkeypatch, database, tmp_path, asset, [record, record])
    assert code == 0
    assert [item['action'] for item in results] == ['loaded', 'skipped']
    assert query(database, f'SELECT year_of_issuance FROM "{asset}Features"') == [(None,)]
    conn = psycopg2.connect(**database)
    try:
        conn.set_session(readonly=True)
        summary = verify_batches(conn, [InputBatch(Path('synthetic.json'), (record,), {asset: 1})])
        assert summary.records_found == 1
        assert not [row for row in summary.rows if row['status'] != 'PASS'], [
            (row.get('field'), row['status'], row['message']) for row in summary.rows if row['status'] != 'PASS']
    finally:
        conn.close()


def test_card_links_preserve_distinct_source_order_and_failed_record_rolls_back(monkeypatch, database, tmp_path):
    good = collectible('Card', player=['Player B', 'Player A', 'Player B'], team=['Team B', 'Team A', 'Team B'])
    broken = collectible('Card', player=['Must roll back'], card_name='X' * 256)
    code, results = run_loader(monkeypatch, database, tmp_path, 'Card', [good, broken])
    assert code == 1
    assert [row['action'] for row in results] == ['loaded', 'failed']
    assert query(database, 'SELECT p.player, l.player_order FROM "CardFeaturesPlayer" l JOIN "CardPlayer" p USING (player_id) ORDER BY l.player_order') == [('Player B', 1), ('Player A', 2)]
    assert query(database, 'SELECT t.team, l.team_order FROM "CardFeaturesLeagueTeam" l JOIN "CardLeagueTeam" t USING (league_team_id) ORDER BY l.team_order') == [('Team B', 1), ('Team A', 2)]
    assert query(database, 'SELECT count(*) FROM "AssetListing"') == [(1,)]
    assert query(database, 'SELECT count(*) FROM "CardPlayer" WHERE player=%s', ('Must roll back',)) == [(0,)]


def test_migration_backfills_legacy_links_preserving_ids_and_is_repeatable(monkeypatch, database, tmp_path):
    import psycopg2
    record = collectible('Card', player='Player A', team='Team A')
    assert run_loader(monkeypatch, database, tmp_path, 'Card', [record])[0] == 0
    ids = query(database, 'SELECT card_id, p.player_id, t.league_team_id FROM "CardFeatures" f JOIN "CardFeaturesPlayer" p USING(card_id) JOIN "CardFeaturesLeagueTeam" t USING(card_id)')
    migration = (ROOT / 'barkr-database-qa/sql/migrations/20261228_card_memorabilia_v2.sql').read_text()
    conn = psycopg2.connect(**database)
    try:
        with conn, conn.cursor() as cur:
            cur.execute('ALTER TABLE "CardFeatures" ADD COLUMN player_id bigint REFERENCES "CardPlayer"(player_id), ADD COLUMN league_team_id bigint REFERENCES "CardLeagueTeam"(league_team_id)')
            cur.execute('UPDATE "CardFeatures" f SET player_id=p.player_id, league_team_id=t.league_team_id FROM "CardFeaturesPlayer" p, "CardFeaturesLeagueTeam" t WHERE f.card_id=p.card_id AND f.card_id=t.card_id')
            cur.execute('DROP TABLE "CardFeaturesPlayer", "CardFeaturesLeagueTeam"')
            cur.execute('ALTER TABLE "CardLeagueTeam" RENAME TO "LeagueTeam"')
            cur.execute('ALTER TABLE "CardFeatures" ALTER COLUMN player_id SET NOT NULL, ALTER COLUMN league_team_id SET NOT NULL')
            cur.execute('ALTER TABLE "MemorabiliaFeatures" ALTER COLUMN year_of_issuance SET NOT NULL')
        for _ in range(2):
            with conn, conn.cursor() as cur:
                cur.execute(migration)
        assert query(database, 'SELECT card_id, p.player_id, t.league_team_id FROM "CardFeatures" f JOIN "CardFeaturesPlayer" p USING(card_id) JOIN "CardFeaturesLeagueTeam" t USING(card_id)') == ids
        assert run_loader(monkeypatch, database, tmp_path, 'Card', [collectible('Card')])[0] == 0
    finally:
        conn.close()


def test_migration_is_repeatable_when_live_v2_has_no_legacy_columns(monkeypatch, database, tmp_path):
    import psycopg2
    record = collectible('Card')
    assert run_loader(monkeypatch, database, tmp_path, 'Card', [record])[0] == 0
    migration = (ROOT / 'barkr-database-qa/sql/migrations/20261228_card_memorabilia_v2.sql').read_text()
    before = query(database, 'SELECT card_id, player_id, player_order FROM "CardFeaturesPlayer" ORDER BY player_order')
    conn = psycopg2.connect(**database)
    try:
        for _ in range(2):
            with conn, conn.cursor() as cur:
                cur.execute(migration)
        assert query(database, 'SELECT card_id, player_id, player_order FROM "CardFeaturesPlayer" ORDER BY player_order') == before
        assert query(database, "SELECT column_name FROM information_schema.columns WHERE table_name='CardFeatures' AND column_name IN ('player_id','league_team_id')") == []
    finally:
        conn.close()


@pytest.mark.parametrize('expected_target', [None, 'another_database'])
def test_exact_v2_migration_rejects_an_unconfirmed_database(database, expected_target):
    import psycopg2
    migration = (ROOT / 'barkr-database-qa/sql/migrations/20261229_card_memorabilia_exact_v2.sql').read_text()
    conn = psycopg2.connect(**database)
    try:
        with pytest.raises(psycopg2.errors.RaiseException, match='target is not authorized'):
            with conn, conn.cursor() as cur:
                if expected_target is not None:
                    cur.execute("SELECT set_config('barkr.expected_database', %s, true)", (expected_target,))
                cur.execute(migration)
        assert query(database, 'SELECT COUNT(*) FROM "CardFeatures"') == [(0,)]
    finally:
        conn.close()


def test_exact_v2_migration_preserves_legacy_records_and_allows_unknown_year(monkeypatch, database, tmp_path):
    import psycopg2
    use_legacy_card_layout(database)
    conn = psycopg2.connect(**database)
    with conn, conn.cursor() as cur:
        cur.execute('ALTER TABLE "LeagueTeam" RENAME CONSTRAINT "CardLeagueTeam_pkey" TO "LeagueTeam_pkey"')
        cur.execute('ALTER SEQUENCE "CardLeagueTeam_league_team_id_seq" RENAME TO "LeagueTeam_league_team_id_seq"')
        cur.execute('ALTER TABLE "MemorabiliaFeatures" ALTER COLUMN year_of_issuance SET NOT NULL')
    card = collectible('Card', player='Player A', team='Team A')
    memorabilia = collectible('Memorabilia', year_of_issuance=2001)
    assert run_loader(monkeypatch, database, tmp_path, 'Card', [card])[0] == 0
    assert run_loader(monkeypatch, database, tmp_path, 'Memorabilia', [memorabilia])[0] == 0
    card_before = query(database, "SELECT to_jsonb(cf)-ARRAY['player_id','league_team_id'] FROM \"CardFeatures\" cf")
    mem_before = query(database, 'SELECT to_jsonb(mf) FROM "MemorabiliaFeatures" mf')
    references = query(database, 'SELECT card_id,player_id,league_team_id FROM "CardFeatures"')
    migration = (ROOT / 'barkr-database-qa/sql/migrations/20261229_card_memorabilia_exact_v2.sql').read_text()
    try:
        for _ in range(2):
            with conn, conn.cursor() as cur:
                cur.execute("SELECT set_config('barkr.expected_database', %s, true)", (database['dbname'],))
                cur.execute(migration)
        assert query(database, 'SELECT to_jsonb(cf) FROM "CardFeatures" cf') == card_before
        assert query(database, 'SELECT to_jsonb(mf) FROM "MemorabiliaFeatures" mf') == mem_before
        assert query(database, 'SELECT f.card_id,p.player_id,t.league_team_id FROM "CardFeatures" f JOIN "CardFeaturesPlayer" p USING(card_id) JOIN "CardFeaturesLeagueTeam" t USING(card_id)') == references
        assert query(database, "SELECT is_nullable FROM information_schema.columns WHERE table_name='MemorabiliaFeatures' AND column_name='year_of_issuance'") == [('YES',)]
        assert query(database, "SELECT to_regclass('public.\"LeagueTeam\"'),to_regclass('public.\"CardLeagueTeam_league_team_id_seq\"')") == [(None, '"CardLeagueTeam_league_team_id_seq"')]
        assert run_loader(monkeypatch, database, tmp_path, 'Memorabilia', [collectible('Memorabilia', year_of_issuance=None)])[0] == 0
        conn.set_session(readonly=True)
        summary = verify_batches(conn, [InputBatch(Path('synthetic.json'), (card, memorabilia), {'Card': 1, 'Memorabilia': 1})])
        assert summary.records_found == 2
        assert not [row for row in summary.rows if row['status'] != 'PASS']
    finally:
        conn.close()


OWNER_ROLE = 'barkr_test_table_owner'
PORTAL_ROLE = 'DE_portal'  # the role name the exact migration grants to
PORTAL_PRIVILEGES = {'SELECT', 'INSERT', 'DELETE', 'TRUNCATE'}  # what the live portal login holds on every table


def use_live_privileges(database):
    """Mirror barkr_qa in this disposable DB: a non-superuser owns the schema, the portal login is not the owner."""
    import psycopg2
    conn = psycopg2.connect(**database)
    try:
        with conn, conn.cursor() as cur:
            for role in (OWNER_ROLE, PORTAL_ROLE):
                cur.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,))
                if not cur.fetchone():
                    cur.execute(f'CREATE ROLE "{role}" NOLOGIN')
            cur.execute(f'ALTER SCHEMA public OWNER TO "{OWNER_ROLE}"')
            cur.execute("""SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                           WHERE n.nspname='public' AND c.relkind IN ('r','p') ORDER BY c.relname""")
            tables = [name for name, _ in cur.fetchall()]
            for table in tables:
                cur.execute(f'ALTER TABLE public."{table}" OWNER TO "{OWNER_ROLE}"')
                cur.execute(f'GRANT {", ".join(sorted(PORTAL_PRIVILEGES))} ON public."{table}" TO "{PORTAL_ROLE}"')
            cur.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                           WHERE n.nspname='public' AND c.relkind='S'""")
            for (sequence,) in cur.fetchall():
                cur.execute(f'GRANT USAGE ON SEQUENCE public."{sequence}" TO "{PORTAL_ROLE}"')
            cur.execute(f'GRANT USAGE ON SCHEMA public TO "{PORTAL_ROLE}"')
    finally:
        conn.close()


def connect_as(database, role):
    import psycopg2
    conn = psycopg2.connect(**database)
    with conn.cursor() as cur:
        cur.execute(f'SET ROLE "{role}"')
    conn.commit()
    return conn


def table_privileges(database, role, table):
    return {privilege for (privilege,) in query(database, """
        SELECT p FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
        WHERE has_table_privilege(%s, format('public.%%I', %s), p)""", (role, table))}


def test_exact_v2_migration_by_the_table_owner_keeps_the_portal_login_loading_and_checking(monkeypatch, database, tmp_path):
    """The live shape: run by the owner (not a superuser); DE_portal keeps exactly its privileges and can load v2."""
    use_legacy_card_layout(database)
    conn = connect_as(database, 'postgres')
    with conn, conn.cursor() as cur:
        cur.execute('ALTER TABLE "LeagueTeam" RENAME CONSTRAINT "CardLeagueTeam_pkey" TO "LeagueTeam_pkey"')
        cur.execute('ALTER SEQUENCE "CardLeagueTeam_league_team_id_seq" RENAME TO "LeagueTeam_league_team_id_seq"')
        cur.execute('ALTER TABLE "MemorabiliaFeatures" ALTER COLUMN year_of_issuance SET NOT NULL')
    conn.close()
    use_live_privileges(database)

    import pushing_data_to_db.loader.barkr_card_db_loader as card_loader
    import pushing_data_to_db.loader.barkr_memorabilia_db_loader as memorabilia_loader
    for module in (card_loader, memorabilia_loader):
        monkeypatch.setattr(module, 'connect_db', lambda: connect_as(database, PORTAL_ROLE))

    def load(module, records, name):
        path = tmp_path / name
        path.write_text(json.dumps(records), encoding='utf-8')
        results = []
        return module.main(path, result_callback=results.append), results

    legacy_card = collectible('Card', player='Player A', team='Team A')
    assert load(card_loader, [legacy_card], 'legacy.json')[0] == 0
    references = query(database, 'SELECT card_id, player_id, league_team_id FROM "CardFeatures"')

    migration = (ROOT / 'barkr-database-qa/sql/migrations/20261229_card_memorabilia_exact_v2.sql').read_text()
    owner = connect_as(database, OWNER_ROLE)
    try:
        for _ in range(2):
            with owner, owner.cursor() as cur:
                cur.execute("SELECT set_config('barkr.expected_database', %s, true)", (database['dbname'],))
                cur.execute(migration)
    finally:
        owner.close()

    for table in ('CardFeaturesPlayer', 'CardFeaturesLeagueTeam'):
        assert query(database, "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid=%s::regclass",
                     (f'public."{table}"',)) == [(OWNER_ROLE,)]
        assert table_privileges(database, PORTAL_ROLE, table) == PORTAL_PRIVILEGES
    assert table_privileges(database, PORTAL_ROLE, 'CardLeagueTeam') == PORTAL_PRIVILEGES
    assert query(database, 'SELECT f.card_id, p.player_id, t.league_team_id FROM "CardFeatures" f '
                           'JOIN "CardFeaturesPlayer" p USING(card_id) JOIN "CardFeaturesLeagueTeam" t USING(card_id)') == references

    v2_card = collectible('Card')  # two players and two teams
    memorabilia = collectible('Memorabilia', year_of_issuance=None)
    code, results = load(card_loader, [v2_card], 'v2.json')
    assert (code, [row['action'] for row in results]) == (0, ['loaded'])
    code, results = load(memorabilia_loader, [memorabilia], 'memorabilia.json')
    assert (code, [row['action'] for row in results]) == (0, ['loaded'])

    reader = connect_as(database, PORTAL_ROLE)
    try:
        reader.set_session(readonly=True)
        summary = verify_batches(reader, [InputBatch(Path('synthetic.json'), (legacy_card, v2_card, memorabilia),
                                                     {'Card': 2, 'Memorabilia': 1})])
        assert summary.records_found == 3
        assert [row for row in summary.rows if row['status'] != 'PASS'] == []
    finally:
        reader.close()


@pytest.mark.parametrize('asset', ['Card', 'Memorabilia'])
@pytest.mark.parametrize('schema_kind', ['unified', 'verified'])
def test_cli_reload_preserves_feature_id_and_rolls_back_failed_updates(database, asset, schema_kind):
    import logging
    import psycopg2
    from src.local_loader import load_batches
    record = collectible(asset)
    conn = psycopg2.connect(**database)
    if schema_kind == 'verified':
        from src.schema_initializer import ensure_barkr_schema
        from src.schema_manifest import required_tables_for_asset_types
        # This fixture always owns a new localhost-only database.
        with conn, conn.cursor() as cur:
            cur.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public;')
        ensure_barkr_schema(conn, ROOT / 'barkr-database-qa',
                            required_tables_for_asset_types({asset.lower()}, require_full_schema=False),
                            logging.getLogger(__name__))
    pk = 'card_id' if asset == 'Card' else 'memorabilia_id'
    def load(value):
        return load_batches(conn, [InputBatch(Path('synthetic.json'), (value,), {asset: 1})], logging.getLogger(__name__))
    try:
        assert load(record).inserted_records == 1
        feature = query(database, f'SELECT {pk} FROM "{asset}Features"')
        updated = {**record, 'year_of_issuance': 1999}
        if asset == 'Card':
            updated.update(player=['Player C'], team=['Team C'])
        assert load(updated).reused_records == 1
        assert query(database, f'SELECT {pk} FROM "{asset}Features"') == feature
        assert query(database, f'SELECT year_of_issuance FROM "{asset}Features"') == [(1999,)]
        if asset == 'Card':
            assert query(database, 'SELECT player FROM "CardFeaturesPlayer" JOIN "CardPlayer" USING(player_id)') == [('Player C',)]
            assert query(database, 'SELECT team FROM "CardFeaturesLeagueTeam" JOIN "CardLeagueTeam" USING(league_team_id)') == [('Team C',)]
        flag = 'rookie_card' if asset == 'Card' else 'autographed'
        assert load({**updated, flag: 'false', 'year_of_issuance': 2010}).failed_records == 1
        assert query(database, f'SELECT year_of_issuance FROM "{asset}Features"') == [(1999,)]
        conn.set_session(readonly=True)
        summary = verify_batches(conn, [InputBatch(Path('synthetic.json'), (updated,), {asset: 1})])
        assert not [(row.get('field'), row['message']) for row in summary.rows if row['status'] != 'PASS']
    finally:
        conn.close()


@pytest.mark.parametrize('alteration', ['missing', 'extra', 'order', 'value', 'duplicate_lookup'])
def test_card_qa_detects_changed_link_lists(monkeypatch, database, tmp_path, alteration):
    import psycopg2
    record = collectible('Card')
    assert run_loader(monkeypatch, database, tmp_path, 'Card', [record])[0] == 0
    conn = psycopg2.connect(**database)
    try:
        with conn, conn.cursor() as cur:
            if alteration == 'missing':
                cur.execute('DELETE FROM "CardFeaturesPlayer" WHERE player_order=2')
            elif alteration == 'extra':
                cur.execute('INSERT INTO "CardPlayer" (player) VALUES (%s) RETURNING player_id', ('Extra player',))
                player_id = cur.fetchone()[0]
                cur.execute('INSERT INTO "CardFeaturesPlayer" SELECT card_id,%s,3 FROM "CardFeatures"', (player_id,))
            elif alteration == 'order':
                cur.execute('UPDATE "CardFeaturesPlayer" SET player_order=3 WHERE player_order=2')
            elif alteration == 'duplicate_lookup':
                cur.execute('INSERT INTO "CardPlayer" (player) VALUES (%s)', ('Player A',))
            else:
                cur.execute('UPDATE "CardPlayer" SET player=%s WHERE player=%s', ('Changed player', 'Player B'))
        conn.set_session(readonly=True)
        summary = verify_batches(conn, [InputBatch(Path('synthetic.json'), (record,), {'Card': 1})])
        player = next(row for row in summary.rows if row.get('field') == 'player')
        assert player['status'] == ('DUPLICATE' if alteration == 'duplicate_lookup' else 'FAIL')
    finally:
        conn.close()


def use_legacy_card_layout(database):
    """Reproduce the earlier scalar layout in this disposable test DB only."""
    import psycopg2
    conn = psycopg2.connect(**database)
    try:
        with conn, conn.cursor() as cur:
            cur.execute('DROP TABLE "CardFeaturesPlayer", "CardFeaturesLeagueTeam"')
            cur.execute('ALTER TABLE "CardLeagueTeam" RENAME TO "LeagueTeam"')
            cur.execute('ALTER TABLE "CardFeatures" ADD COLUMN player_id bigint REFERENCES "CardPlayer"(player_id), ADD COLUMN league_team_id bigint REFERENCES "LeagueTeam"(league_team_id)')
            cur.execute('ALTER TABLE "CardFeatures" ALTER COLUMN player_id SET NOT NULL, ALTER COLUMN league_team_id SET NOT NULL')
    finally:
        conn.close()


@pytest.mark.parametrize('team', ['Team A', None])
def test_existing_live_card_layout_loads_and_verifies_without_migration(monkeypatch, database, tmp_path, team):
    import psycopg2
    use_legacy_card_layout(database)
    record = collectible('Card', player='Player A', team=team)
    code, results = run_loader(monkeypatch, database, tmp_path, 'Card', [record, record])
    assert code == 0
    assert [row['action'] for row in results] == ['loaded', 'skipped']
    assert query(database, 'SELECT p.player,t.team FROM "CardFeatures" f JOIN "CardPlayer" p USING(player_id) JOIN "LeagueTeam" t USING(league_team_id)') == [('Player A', team if team is not None else 'N/A')]
    assert query(database, "SELECT to_regclass('public.\"CardLeagueTeam\"')") == [(None,)]
    conn = psycopg2.connect(**database)
    try:
        conn.set_session(readonly=True)
        summary = verify_batches(conn, [InputBatch(Path('synthetic.json'), (record,), {'Card': 1})])
        findings = [(row.get('field'), row['status']) for row in summary.rows if row['status'] != 'PASS']
        assert findings == []
        if team is None:
            row = next(row for row in summary.rows if row.get('field') == 'team')
            assert row['source_evidence']['source_value_missing'] is True
            assert row['comparison_method'] == 'DOCUMENTED_REQUIRED_TEXT_FALLBACK'
    finally:
        conn.close()


def test_existing_live_card_layout_rejects_multiple_values_without_partial_rows(monkeypatch, database, tmp_path):
    use_legacy_card_layout(database)
    code, results = run_loader(monkeypatch, database, tmp_path, 'Card', [collectible('Card')])
    assert code == 1
    assert 'one player and one team' in results[0]['message']
    assert 'no source values were discarded' in results[0]['message']
    assert query(database, 'SELECT count(*) FROM "AssetListing"') == [(0,)]
    assert query(database, 'SELECT count(*) FROM "AssetProcessing"') == [(0,)]


@pytest.mark.parametrize('asset,layout', [('Card', 'legacy'), ('Card', 'v2'), ('Memorabilia', 'v2')])
def test_qa_accepts_documented_missing_text_from_actual_collectible_loader(monkeypatch, database, tmp_path, asset, layout):
    import psycopg2
    if layout == 'legacy':
        use_legacy_card_layout(database)
    record = collectible(asset)
    missing = (['player', 'team', 'sport', 'league', 'event', 'manufacturer', 'manufacture_country',
                'autograph_grade', 'autograph_type', 'grading_company', 'grading_score', 'grading_description']
               if asset == 'Card' else
               ['personality', 'authentication', 'condition', 'materials', 'manufacturer', 'sport', 'league', 'team',
                'player', 'jersey_number', 'match_event', 'driver', 'series', 'race_event', 'vehicle_model',
                'auto_memorabilia_type', 'sponsor_logos', 'franchise', 'character', 'actor_or_creator',
                'media_type', 'publisher_or_studio', 'genre', 'issue_number', 'signed_by',
                'certification_number', 'dimensions', 'edition_number', 'provenance'])
    for field in [*missing, 'location']:
        record[field] = None
    optional = 'card_name' if asset == 'Card' else 'title'
    record[optional] = None
    assert run_loader(monkeypatch, database, tmp_path, asset, [record])[0] == 0
    conn = psycopg2.connect(**database)
    try:
        conn.set_session(readonly=True)
        summary = verify_batches(conn, [InputBatch(Path('synthetic.json'), (record,), {asset: 1})])
        assert summary.records_found == 1
        assert not [(row.get('field'), row['status'], row['message']) for row in summary.rows if row['status'] != 'PASS']
        conversions = {row['field']: row for row in summary.rows if row.get('comparison_method') == 'DOCUMENTED_REQUIRED_TEXT_FALLBACK'}
        assert set(missing).issubset(conversions)
        assert all(row['source_evidence']['source_value_missing'] for row in conversions.values())
        assert all(row['expected_value'] is None for row in conversions.values())
        assert optional not in conversions and 'year_of_issuance' not in conversions
    finally:
        conn.close()


@pytest.mark.parametrize('asset,field', [('Card', 'card_name'), ('Memorabilia', 'title')])
def test_qa_rejects_placeholder_in_nullable_collectible_text(monkeypatch, database, tmp_path, asset, field):
    import psycopg2
    record = collectible(asset, **{field: None})
    assert run_loader(monkeypatch, database, tmp_path, asset, [record])[0] == 0
    conn = psycopg2.connect(**database)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(f'UPDATE "{asset}Features" SET "{field}"=%s', ('N/A',))
        conn.set_session(readonly=True)
        summary = verify_batches(conn, [InputBatch(Path('synthetic.json'), (record,), {asset: 1})])
        row = next(row for row in summary.rows if row.get('field') == field)
        assert row['status'] == 'FAIL'
        assert not row['source_evidence'].get('storage_transformation')
    finally:
        conn.close()
