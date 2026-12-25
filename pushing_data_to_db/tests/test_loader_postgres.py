"""Portal loaders against a disposable PostgreSQL database.

Run with ARTWORK_TEST_PORT pointing at a temporary local PostgreSQL server (CI provides one).
Each test creates its own database from the SOT schema the loaders are written for, and drops it.
"""
import importlib
import json
import os
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql"
WATCH = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text(encoding="utf-8"))[0]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def database():
    port = os.getenv("ARTWORK_TEST_PORT")
    if not port:
        pytest.skip("Set ARTWORK_TEST_PORT to a temporary local PostgreSQL server")
    import psycopg2
    from psycopg2 import sql
    name = "loader_test_" + uuid.uuid4().hex
    config = dict(host="127.0.0.1", port=int(port), user="postgres")
    admin = psycopg2.connect(dbname="postgres", **config)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    schema = psycopg2.connect(dbname=name, **config)
    with schema, schema.cursor() as cur:
        cur.execute(SCHEMA.read_text(encoding="utf-8"))
    schema.close()
    try:
        yield dict(dbname=name, **config)
    finally:
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


def watch(**changes):
    return {**WATCH, "ID": str(uuid.uuid4()), **changes}


def run_watch_loader(monkeypatch, database, tmp_path, records):
    """Run the real watch loader; return per-record results with the round trips each one took."""
    import psycopg2
    import psycopg2.extensions
    trips = [0]

    class Cursor(psycopg2.extensions.cursor):
        def execute(self, query, params=None):
            trips[0] += 1
            return super().execute(query, params)

    class Connection(psycopg2.extensions.connection):
        def cursor(self, *args, **kwargs):
            kwargs.setdefault("cursor_factory", Cursor)
            return super().cursor(*args, **kwargs)

        def commit(self):
            trips[0] += 1
            return super().commit()

        def rollback(self):
            trips[0] += 1
            return super().rollback()

    module = importlib.import_module("pushing_data_to_db.loader.barkr_watch_db_loader")
    monkeypatch.setattr(module, "connect_db", lambda: psycopg2.connect(connection_factory=Connection, **database))
    source = tmp_path / "watch.json"
    source.write_text(json.dumps(records), encoding="utf-8")
    results, seen = [], [0]

    def collect(result):
        results.append({**result, "trips": trips[0] - seen[0]})
        seen[0] = trips[0]

    code = module.main(source, result_callback=collect)
    return code, results


def query(database, statement, params=()):
    import psycopg2
    conn = psycopg2.connect(**database)
    try:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall()
    finally:
        conn.close()


def test_each_record_is_one_transaction_with_few_round_trips(monkeypatch, database, tmp_path):
    first, repeat = watch(), watch(asset_number="Lot 58")
    # Creates a new brand lookup row, then fails validation in the same record: everything rolls back.
    rolled_back = watch(brand="Rolled Back Brand", model="One", year_manufactured="not a year")
    reuses_brand = watch(brand="Rolled Back Brand", model="One")
    # Fails inside a queued INSERT (sale_id is varchar(255)), only when the record's statements are sent.
    too_long = watch(sale_id="S" * 300)
    duplicate = {**first}
    last = watch(asset_number="Lot 59")
    records = [first, repeat, rolled_back, reuses_brand, too_long, duplicate, last]

    code, results = run_watch_loader(monkeypatch, database, tmp_path, records)

    assert code == 1
    assert [r["action"] for r in results] == ["loaded", "loaded", "failed", "loaded", "failed", "skipped", "loaded"]
    assert "year_manufactured" in results[2]["message"]
    assert "value too long" in results[4]["message"]
    loaded = {first["ID"], repeat["ID"], reuses_brand["ID"], last["ID"]}
    assert {str(row[0]) for row in query(database, 'SELECT json_id FROM "AssetProcessing"')} == loaded
    for table in ("SaleEvent", "AssetListing", "WatchFeatures"):
        assert query(database, f'SELECT count(*) FROM "{table}"') == [(4,)], table
    assert query(database, 'SELECT count(*) FROM "AssetPrice"') == [(4,)]
    # The brand created by the rolled-back record was not remembered: it was created again, once.
    brands = query(database, 'SELECT brand_model_id FROM "WatchBrandModel" WHERE brand = %s', ("Rolled Back Brand",))
    assert len(brands) == 1
    features = query(database, 'SELECT f.brand_model_id FROM "WatchFeatures" f JOIN "AssetProcessing" p USING (asset_listing_id) '
                               'WHERE p.json_id = %s', (reuses_brand["ID"],))
    assert features == brands
    # A record whose lookups are all known: duplicate check, the queued inserts, commit.
    assert results[1]["trips"] == 3
    assert results[5]["trips"] == 2  # Duplicate: check, commit.
    # The first record creates all 11 lookup rows (Source ... WatchGoldType): two trips each
    # (lock with SELECT, then INSERT ... RETURNING), plus the duplicate check, the queued inserts and commit.
    assert results[0]["trips"] == 2 * 11 + 3


def test_a_reload_skips_every_record_and_changes_nothing(monkeypatch, database, tmp_path):
    records = [watch(), watch(asset_number="Lot 58")]
    assert run_watch_loader(monkeypatch, database, tmp_path, records)[0] == 0
    before = query(database, 'SELECT count(*) FROM "AssetListing"')
    code, results = run_watch_loader(monkeypatch, database, tmp_path, records)
    assert code == 0 and [r["action"] for r in results] == ["skipped", "skipped"]
    assert query(database, 'SELECT count(*) FROM "AssetListing"') == before
