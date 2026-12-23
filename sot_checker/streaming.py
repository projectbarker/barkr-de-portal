"""Disk-backed report sequences and atomic JSON output for large SOT runs."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from functools import lru_cache
from collections.abc import Sequence
from itertools import chain, islice, zip_longest
from pathlib import Path
from uuid import uuid4

from .loader.json_stream import iter_json_records


class Rows(Sequence):
    """A repeatable sequence; consumers need not materialize it to serialize it."""

    def __getitem__(self, index):
        if isinstance(index, slice):
            return list(islice(self, *index.indices(len(self))))
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        return next(islice(self, index, index + 1))

    def __eq__(self, other):
        if not isinstance(other, Sequence) or len(self) != len(other):
            return False
        missing = object()
        return all(a == b for a, b in zip_longest(self, other, fillvalue=missing))

    def __add__(self, other):
        return JoinedRows(self, other)

    def __radd__(self, other):
        return JoinedRows(other, self)


class JoinedRows(Rows):
    def __init__(self, *parts):
        self.parts = parts

    def __len__(self):
        return sum(map(len, self.parts))

    def __iter__(self):
        return chain.from_iterable(self.parts)


class MappedRows(Rows):
    def __init__(self, rows, transform):
        self.rows, self.transform = rows, transform

    def __len__(self):
        return len(self.rows)

    def __iter__(self):
        return map(self.transform, self.rows)


class JsonRows(Rows):
    def __init__(self, path, count, *, lines=True):
        self.path, self.count, self.lines = Path(path), count, lines

    def __len__(self):
        return self.count

    def __iter__(self):
        with self.path.open(encoding="utf-8") as handle:
            if self.lines:
                for line in handle:
                    yield json.loads(line)
            else:
                yield from iter_json_records(handle)


class RowWriter:
    """Keep small reports API-compatible; spill growing arrays after 128 rows."""
    def __init__(self, folder, name, *, threshold=128):
        self.path = Path(folder) / f"{name}.jsonl"
        self.threshold, self.count = threshold, 0
        self.rows, self.handle = [], None

    def append(self, row):
        if self.handle is None and len(self.rows) >= self.threshold:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.handle = self.path.open("w", encoding="utf-8", buffering=1024 * 1024)
            for item in self.rows:
                self.handle.write(json.dumps(item, ensure_ascii=True) + "\n")
            self.rows.clear()
        if self.handle is None:
            self.rows.append(row)
        else:
            self.handle.write(json.dumps(row, ensure_ascii=True) + "\n")
        self.count += 1

    def clear(self):
        if self.handle is not None:
            self.handle.close()
            self.handle = None
            self.path.unlink(missing_ok=True)
        self.rows.clear()
        self.count = 0

    def finish(self):
        if self.handle is None:
            return self.rows
        self.handle.close()
        return JsonRows(self.path, self.count)


def write_json(path, payload):
    """Write sequences incrementally, then publish the complete document atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid4().hex}.tmp")

    def dump(value, handle):
        if isinstance(value, dict):
            handle.write("{")
            for i, (key, item) in enumerate(value.items()):
                if i:
                    handle.write(",")
                handle.write(json.dumps(key) + ":")
                dump(item, handle)
            handle.write("}")
        elif isinstance(value, (list, tuple, Rows)):
            handle.write("[")
            for i, item in enumerate(value):
                if i:
                    handle.write(",")
                dump(item, handle)
            handle.write("]")
        else:
            handle.write(json.dumps(value, ensure_ascii=True, default=str))

    try:
        with temporary.open("w", encoding="utf-8", buffering=1024 * 1024) as handle:
            dump(payload, handle)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class NativeIssues:
    """Group and deduplicate affected IDs on local temp disk, not in RAM/GCS."""
    def __init__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="sot-issues-")
        self.db = sqlite3.connect(str(Path(self.temporary.name) / "issues.sqlite"))
        self.db.execute("PRAGMA cache_size=-2048")
        self.db.executescript("""
            CREATE TABLE groups (id INTEGER PRIMARY KEY, field TEXT, message TEXT,
                                 UNIQUE(field, message));
            CREATE TABLE affected (position INTEGER PRIMARY KEY, group_id INTEGER,
                                   identifier TEXT, UNIQUE(group_id, identifier));
            CREATE INDEX affected_order ON affected(group_id,position);
        """)
        self.group_id = lru_cache(maxsize=1024)(self._group_id)

    def _group_id(self, field, message):
        self.db.execute("INSERT OR IGNORE INTO groups(field,message) VALUES (?,?)", (field, message))
        return self.db.execute("SELECT id FROM groups WHERE field=? AND message=?", (field, message)).fetchone()[0]

    def add(self, issue):
        signature = issue["problematic_key"], issue["issue"]
        group_id = self.group_id(*signature)
        self.db.executemany("INSERT OR IGNORE INTO affected(group_id,identifier) VALUES (?,?)",
                            ((group_id, identifier) for identifier in issue["affected_ids"]))

    def clear(self):
        self.db.execute("DELETE FROM affected")
        self.db.execute("DELETE FROM groups")
        self.group_id.cache_clear()

    def signatures(self):
        yield from self.db.execute("SELECT field,message FROM groups ORDER BY id")

    def save(self, path):
        db = self.db

        class Ids(Rows):
            def __init__(self, group_id):
                self.group_id = group_id

            def __len__(self):
                return db.execute("SELECT COUNT(*) FROM affected WHERE group_id=?", (self.group_id,)).fetchone()[0]

            def __iter__(self):
                return (row[0] for row in db.execute("SELECT identifier FROM affected WHERE group_id=? ORDER BY position", (self.group_id,)))

        count = db.execute("SELECT COUNT(*) FROM groups").fetchone()[0]

        class Groups(Rows):
            def __len__(self):
                return count

            def __iter__(self):
                for group_id, field, message in db.execute("SELECT id,field,message FROM groups ORDER BY id"):
                    yield {"problematic_key": field, "issue": message, "affected_ids": Ids(group_id)}

        write_json(path, Groups())
        # Small reports retain the historical list return type.
        if Path(path).stat().st_size <= 1024 * 1024:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        return JsonRows(path, count, lines=False)

    def close(self):
        self.db.close()
        self.temporary.cleanup()
