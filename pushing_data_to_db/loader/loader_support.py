"""Shared database and input helpers for the eight portal asset loaders.

Each JSON record is still one database transaction: a failed record rolls back
completely, and records committed before it stay. What changes is the number of
network round trips per record, which dominates loading time over a Cloud SQL proxy:

- A lookup row (Source, Currency, WatchBrandModel, ...) resolved by a record that
  committed is remembered for the rest of the run, so later records skip its advisory
  lock and SELECT. A lookup resolved inside a record that rolls back is forgotten.
- Each advisory lock is sent in the same round trip as the SELECT it protects.
- INSERTs that return nothing are queued and sent with the record's next statement,
  or when the record ends, before its commit.

Input files are read one record at a time, so memory does not grow with file size.
"""
from __future__ import annotations

import re
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from psycopg2 import sql

if __package__:
    from .json_stream import iter_json_records
else:  # Direct execution: python loader/barkr_<asset>_db_loader.py
    from json_stream import iter_json_records

_LOCK = sql.SQL("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0));\n")
_INSERT = re.compile(r"\s*INSERT\b", re.IGNORECASE)
_RETURNING = re.compile(r"\bRETURNING\b", re.IGNORECASE)


class RecordCursor:
    """The cursor for one record's transaction; queues INSERTs that return nothing."""

    def __init__(self, cursor, session: "LoaderSession"):
        self._cursor = cursor
        self._session = session
        self._queued: list[bytes] = []

    def execute(self, query, params=None) -> None:
        text = query.as_string(self._cursor) if isinstance(query, sql.Composable) else query
        statement = self._cursor.mogrify(text, params)
        if _INSERT.match(text) and not _RETURNING.search(text):
            self._queued.append(statement)
            return
        self._send(statement)

    def fetchone(self):
        return self._cursor.fetchone()

    def flush(self) -> None:
        """Send queued INSERTs; called when the record's work is done, before commit."""
        self._send(None)

    def _send(self, statement: bytes | None) -> None:
        batch = self._queued + ([statement] if statement is not None else [])
        self._queued = []
        if batch:
            # One round trip; the cursor keeps the result of the last statement.
            self._cursor.execute(b";\n".join(batch))

    def known_lookup(self, key):
        return self._session.known_lookup(key)

    def remember_lookup(self, key, value):
        self._session.remember_lookup(key, value)


class LoaderSession:
    """One loader run on one connection: a transaction per record, fewer round trips."""

    def __init__(self, conn):
        self.conn = conn
        self._committed: dict = {}
        self._pending: dict = {}

    @contextmanager
    def record(self) -> Iterator[RecordCursor]:
        with self.conn.cursor() as cursor:
            current = RecordCursor(cursor, self)
            yield current
            current.flush()

    def commit(self) -> None:
        self.conn.commit()
        self._committed.update(self._pending)
        self._pending.clear()

    def rollback(self) -> None:
        self._pending.clear()
        self.conn.rollback()

    def known_lookup(self, key):
        found = self._pending.get(key)
        return found if found is not None else self._committed.get(key)

    def remember_lookup(self, key, value) -> None:
        self._pending[key] = value


def _lookup_key(kind: str, table: str, pk_column: str, values: Mapping[str, Any], case_insensitive=()):
    key = (kind, table, pk_column, tuple((column, type(value).__name__, value) for column, value in values.items()),
           tuple(sorted(case_insensitive)))
    try:
        hash(key)
    except TypeError:
        return None
    return key


def _known(cur, key):
    lookup = getattr(cur, "known_lookup", None)
    return lookup(key) if lookup is not None and key is not None else None


def _remember(cur, key, value):
    remember = getattr(cur, "remember_lookup", None)
    if remember is not None and key is not None:
        remember(key, value)
    return value


def _lock_payload(table: str, values: Mapping[str, Any]) -> str:
    # Natural-key columns do not have UNIQUE constraints in the supplied Q4 SQL.
    # This advisory lock prevents concurrent executions of these loaders from
    # racing on the same lookup tuple.
    return table + "|" + "|".join(f"{k}={values[k]!r}" for k in sorted(values))


def get_or_create_identity(
    cur,
    table: str,
    pk_column: str,
    values: Mapping[str, Any],
    *,
    case_insensitive_columns: Iterable[str] = (),
) -> int:
    ci = set(case_insensitive_columns)
    key = _lookup_key("identity", table, pk_column, values, ci)
    known = _known(cur, key)
    if known is not None:
        return known

    conditions = []
    params: list[Any] = []
    for column, value in values.items():
        ident = sql.Identifier(column)
        if column in ci and value is not None:
            conditions.append(sql.SQL("LOWER({}) = LOWER(%s)").format(ident))
        else:
            conditions.append(sql.SQL("{} IS NOT DISTINCT FROM %s").format(ident))
        params.append(value)

    query = sql.SQL("SELECT {} FROM {} WHERE {} LIMIT 1").format(
        sql.Identifier(pk_column),
        sql.Identifier(table),
        sql.SQL(" AND ").join(conditions),
    )
    cur.execute(_LOCK + query, [_lock_payload(table, values), *params])
    row = cur.fetchone()
    if row:
        return _remember(cur, key, int(row[0]))

    columns = list(values.keys())
    insert = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING {}").format(
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, columns)),
        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
        sql.Identifier(pk_column),
    )
    cur.execute(insert, [values[c] for c in columns])
    return _remember(cur, key, int(cur.fetchone()[0]))


def get_or_create_uuid_pk(
    cur,
    table: str,
    pk_column: str,
    values: Mapping[str, Any],
) -> uuid.UUID:
    key = _lookup_key("uuid", table, pk_column, values)
    known = _known(cur, key)
    if known is not None:
        return known

    conditions = [
        sql.SQL("{} IS NOT DISTINCT FROM %s").format(sql.Identifier(column))
        for column in values
    ]
    select = sql.SQL("SELECT {} FROM {} WHERE {} LIMIT 1").format(
        sql.Identifier(pk_column),
        sql.Identifier(table),
        sql.SQL(" AND ").join(conditions),
    )
    cur.execute(_LOCK + select, [_lock_payload(table, values), *values.values()])
    row = cur.fetchone()
    if row:
        return _remember(cur, key, row[0])

    new_id = uuid.uuid4()
    columns = [pk_column, *values.keys()]
    insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, columns)),
        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
    )
    cur.execute(insert, [new_id, *values.values()])
    return _remember(cur, key, new_id)


def acquire_json_lock_and_check_duplicate(cur, json_id: uuid.UUID) -> uuid.UUID | None:
    cur.execute(
        _LOCK + sql.SQL('SELECT asset_listing_id FROM "AssetProcessing" WHERE json_id = %s LIMIT 1'),
        ("AssetProcessing.json_id|" + str(json_id), json_id),
    )
    row = cur.fetchone()
    return row[0] if row else None


def card_storage(cur) -> tuple[bool, str]:
    """Choose the complete live Card layout; never create or rename tables."""
    key = ('schema', 'card_storage')
    known = _known(cur, key)
    if known is not None:
        return known
    cur.execute("SELECT current_database(), current_user, has_schema_privilege(current_user, 'public', 'USAGE')")
    database, user, usage = cur.fetchone()
    if not usage:
        raise ValueError(f'Database {database}: user {user} needs USAGE on schema public before loading Card records.')
    cur.execute('''SELECT
        to_regclass('public."LeagueTeam"') IS NOT NULL,
        to_regclass('public."CardLeagueTeam"') IS NOT NULL,
        to_regclass('public."CardFeaturesPlayer"') IS NOT NULL,
        to_regclass('public."CardFeaturesLeagueTeam"') IS NOT NULL''')
    legacy, modern, players, teams = cur.fetchone()
    if modern and players and teams:
        storage = (True, 'CardLeagueTeam')
    elif legacy and not (modern or players or teams):
        storage = (False, 'LeagueTeam')
    else:
        raise ValueError(f'Database {database} has an incomplete Card schema. Use the existing LeagueTeam/scalar layout '
                         'or apply the complete Card v2 migration; no automatic schema changes were made.')
    return _remember(cur, key, storage)


def iter_json_array(path: Path, error=ValueError) -> Iterator[dict[str, Any]]:
    """Yield the records of a top-level JSON array one at a time; `error` is the loader's ValidationError."""
    with path.open("r", encoding="utf-8") as handle:
        first = handle.read(1)
        while first and first.isspace():
            first = handle.read(1)
        if first != "[":
            raise error(f"{path} must contain a top-level JSON array")
        handle.seek(0)
        for index, item in enumerate(iter_json_records(handle)):
            if not isinstance(item, dict):
                raise error(f"{path} item {index} is not a JSON object")
            yield item


def count_json_array(path: Path, error=ValueError) -> int:
    """Check a whole input file before anything is loaded, without keeping its records."""
    return sum(1 for _ in iter_json_array(path, error))
