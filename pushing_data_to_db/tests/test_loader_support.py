"""The shared loader session and streaming input, without a database."""
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pushing_data_to_db.loader import loader_support  # noqa: E402
from pushing_data_to_db.loader.loader_support import LoaderSession, count_json_array, iter_json_array  # noqa: E402


class FakeCursor:
    """Records each round trip; mogrify renders parameters like psycopg2 would, as bytes."""

    def __init__(self):
        self.sent = []

    def mogrify(self, text, params=None):
        return (text % tuple(repr(p) for p in params) if params else text).encode()

    def execute(self, query):
        self.sent.append(query.decode())

    def fetchone(self):
        return ("row",)


def session_with(cursor):
    calls = []
    conn = SimpleNamespace(cursor=lambda: nullcontext(cursor), commit=lambda: calls.append("commit"),
                           rollback=lambda: calls.append("rollback"))
    return LoaderSession(conn), calls


def test_inserts_that_return_nothing_travel_with_the_next_statement_or_the_record_end():
    raw = FakeCursor()
    session, _ = session_with(raw)
    with session.record() as cur:
        cur.execute('\n  INSERT INTO "SaleEvent" (id) VALUES (%s)', (1,))
        cur.execute('INSERT INTO "AssetListing" (id) VALUES (%s)', (2,))
        assert raw.sent == []
        cur.execute('SELECT id FROM "Source" WHERE name = %s', ("x",))
        assert cur.fetchone() == ("row",)
        cur.execute('INSERT INTO "Source" (name) VALUES (%s) RETURNING id', ("y",))
        cur.execute('INSERT INTO "AssetProcessing" (id) VALUES (%s)', (3,))
    assert raw.sent == [
        '\n  INSERT INTO "SaleEvent" (id) VALUES (1);\nINSERT INTO "AssetListing" (id) VALUES (2);\nSELECT id FROM "Source" WHERE name = \'x\'',
        'INSERT INTO "Source" (name) VALUES (\'y\') RETURNING id',
        'INSERT INTO "AssetProcessing" (id) VALUES (3)',
    ]


def test_a_failed_record_sends_none_of_its_queued_inserts():
    raw = FakeCursor()
    session, _ = session_with(raw)
    with pytest.raises(ValueError):
        with session.record() as cur:
            cur.execute('INSERT INTO "SaleEvent" (id) VALUES (%s)', (1,))
            raise ValueError("invalid value")
    assert raw.sent == []


def test_lookups_are_remembered_only_once_their_record_commits():
    session, calls = session_with(FakeCursor())
    key = ("identity", "Source", "source_name_id", (("source_name", "str", "Phillips"),), ())
    with session.record() as cur:
        cur.remember_lookup(key, 7)
        assert cur.known_lookup(key) == 7  # Visible inside the same transaction.
    session.rollback()
    assert session.known_lookup(key) is None  # The row may not exist after a rollback.
    with session.record() as cur:
        cur.remember_lookup(key, 8)
    session.commit()
    assert session.known_lookup(key) == 8
    assert calls == ["rollback", "commit"]


def test_lookup_keys_distinguish_value_types_and_skip_unhashable_values():
    assert loader_support._lookup_key("identity", "T", "id", {"a": 1}) != loader_support._lookup_key("identity", "T", "id", {"a": True})
    assert loader_support._lookup_key("identity", "T", "id", {"a": ["list"]}) is None


class InputError(ValueError):
    pass


def test_input_is_streamed_record_by_record_and_checked_like_before(tmp_path):
    records = [{"ID": str(n), "value": "x" * n} for n in range(50)]
    source = tmp_path / "records.json"
    source.write_text(json.dumps(records), encoding="utf-8")
    assert count_json_array(source, InputError) == 50
    assert list(iter_json_array(source, InputError)) == records
    single = tmp_path / "single.json"
    single.write_text('{"ID": "1"}', encoding="utf-8")
    with pytest.raises(InputError, match="must contain a top-level JSON array"):
        count_json_array(single, InputError)
    mixed = tmp_path / "mixed.json"
    mixed.write_text('[{"ID": "1"}, 2]', encoding="utf-8")
    with pytest.raises(InputError, match="item 1 is not a JSON object"):
        count_json_array(mixed, InputError)
    broken = tmp_path / "broken.json"
    broken.write_text('[{"ID": "1"}, {"ID": ', encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        count_json_array(broken, InputError)


@pytest.mark.parametrize("asset", ["artwork", "car", "card", "gpu", "jet", "jewelry", "memorabilia", "watch"])
def test_a_bad_input_file_fails_before_connecting(tmp_path, monkeypatch, asset):
    import importlib
    module = importlib.import_module(f"pushing_data_to_db.loader.barkr_{asset}_db_loader")
    monkeypatch.setattr(module, "connect_db", lambda: pytest.fail("Connected before the whole file was checked"))
    source = tmp_path / "input.json"
    source.write_text('[{"ID": "1"}, "not a record"]', encoding="utf-8")
    with pytest.raises(module.ValidationError, match="item 1 is not a JSON object"):
        module.main(source)


def test_card_storage_reports_missing_schema_usage_before_accessing_tables():
    class Cursor:
        statements = []
        def execute(self, statement):
            self.statements.append(statement)
        def fetchone(self):
            return ('example_database', 'curator', False)
    cursor = Cursor()
    with pytest.raises(ValueError, match='example_database.*curator.*USAGE'):
        loader_support.card_storage(cursor)
    assert len(cursor.statements) == 1
    assert 'to_regclass' not in cursor.statements[0]


@pytest.mark.parametrize('layout', [(False, True, True, False), (False, False, False, False)])
def test_card_storage_refuses_partial_or_missing_schema(layout):
    class Cursor:
        def __init__(self):
            self.rows = iter([('example_database', 'curator', True), layout])
        def execute(self, statement):
            assert not statement.lstrip().upper().startswith(('INSERT', 'UPDATE', 'ALTER', 'CREATE'))
        def fetchone(self):
            return next(self.rows)
    with pytest.raises(ValueError, match='incomplete Card schema'):
        loader_support.card_storage(Cursor())
