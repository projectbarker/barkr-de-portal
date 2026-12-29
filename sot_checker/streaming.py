"""Disk-backed report sequences and atomic JSON output for large SOT runs."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from functools import lru_cache
from collections.abc import Sequence
from itertools import chain, islice, zip_longest
from pathlib import Path
from uuid import uuid4

from .loader.json_stream import iter_json_records

SPILL_FILES = frozenset({"issues.jsonl", "ignored_issues.jsonl", "warnings.jsonl",
                         "review_records.jsonl", "applied_ignores.jsonl"})
SPILL_MARKER = ".complete.json"
SPILL_FORMAT = "barkr-sot-spill-v1"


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


def iter_report_arrays(handle, names, *, seen=None, chunk_size=65536):
    """Read selected top-level arrays from a verified SOT report with bounded memory.

    Other report values are skipped without decoding whole arrays/objects. Array
    members use the existing strict streaming decoder. This consumes the whole
    report, so missing fields and trailing content remain detectable by callers.
    """
    seen = set() if seen is None else seen
    buffer, position = '', 0

    def peek():
        nonlocal buffer, position
        if position == len(buffer):
            buffer, position = handle.read(chunk_size), 0
        return buffer[position:position + 1]

    def take():
        nonlocal position
        char = peek()
        if char:
            position += 1
        return char

    def whitespace():
        while peek() and peek() in ' \t\r\n':
            take()

    def expect(char):
        whitespace()
        if take() != char:
            raise ValueError(f'Invalid SOT report: expected {char!r}')

    class ValueReader:
        """Expose exactly one JSON value as a stream, leaving its delimiter unread."""
        def __init__(self):
            whitespace()
            self.first = peek()
            if not self.first or self.first not in '[{"tfn-0123456789':
                raise ValueError('Invalid SOT report value')
            self.depth, self.quoted, self.escaped, self.done = 0, False, False, False
            self.primitive = self.first not in '[{"'

        def read(self, size=65536):
            chars = []
            while not self.done and len(chars) < size:
                char = peek()
                if self.primitive and (not char or char in ',}] \t\r\n'):
                    self.done = True
                    break
                if not char:
                    raise ValueError('Incomplete SOT report value')
                take()
                chars.append(char)
                if self.quoted:
                    if self.escaped:
                        self.escaped = False
                    elif char == '\\':
                        self.escaped = True
                    elif char == '"':
                        self.quoted = False
                        self.done = self.depth == 0
                elif char == '"':
                    self.quoted = True
                elif char in '[{':
                    self.depth += 1
                elif char in ']}':
                    self.depth -= 1
                    self.done = self.depth == 0
            return ''.join(chars)

    expect('{')
    whitespace()
    if peek() != '}':
        while True:
            key_reader = ValueReader()
            if key_reader.first != '"':
                raise ValueError('Invalid SOT report key')
            key_text = key_reader.read(4097)
            if not key_reader.done:
                raise ValueError('SOT report key is too long')
            key = json.loads(key_text)
            expect(':')
            value = ValueReader()
            if key in names:
                if key in seen or value.first != '[':
                    raise ValueError(f'Invalid SOT report array: {key}')
                seen.add(key)
                for row in iter_json_records(value, chunk_size=chunk_size):
                    yield key, row
            else:
                while value.read(chunk_size):
                    pass
            whitespace()
            delimiter = take()
            if delimiter == '}':
                break
            if delimiter != ',':
                raise ValueError('Invalid SOT report object delimiter')
    else:
        take()
    whitespace()
    if peek():
        raise ValueError('Unexpected trailing SOT report content')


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


def mark_completed_spills(folder, report_path):
    """Make only this check's working directory eligible for later cleanup.

    This runs after both final JSON documents have been atomically published.
    CSV/evidence consumers must finish before cleanup_completed_spills is called.
    """
    folder, report = Path(folder), Path(report_path)
    if not folder.exists():
        return
    native = report.with_name(report.stem + "_original_issues.json")
    stamps = {path.name: {"size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns}
              for path in (report, native)}
    write_json(folder / SPILL_MARKER, {"format": SPILL_FORMAT, "owner": folder.name,
                                      "report": report.name, "final_files": stamps})


def cleanup_completed_spills(output, *, required_reports):
    """Remove marked working files only after their caller finalized all reports.

    Preserve uploads, final reports, unknown files and unfinished/older spools.
    No recursive deletion or directory traversal is used. Cleanup errors become
    log messages so a successfully generated report keeps its actual QA result.
    """
    problems = []
    required_reports = tuple(required_reports)
    if not required_reports:
        return ["Kept SOT working files: no final report requirements were supplied."]
    try:
        root = Path(output).resolve(strict=True)
        for name in required_reports:
            path = root / name
            if (Path(name).name != name or path.resolve() != path.absolute()
                    or not path.is_file() or path.stat().st_size == 0):
                return problems
        for folder in root.glob(".sot-rows-*"):
            if (not re.fullmatch(r"\.sot-rows-[0-9a-f]{32}", folder.name)
                    or folder.is_symlink() or folder.resolve() != folder.absolute()
                    or folder.parent != root or not folder.is_dir()):
                continue
            marker = folder / SPILL_MARKER
            if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 8192:
                continue
            try:
                metadata = json.loads(marker.read_text(encoding="utf-8"))
                if (not isinstance(metadata, dict) or metadata.get("format") != SPILL_FORMAT
                        or metadata.get("owner") != folder.name):
                    continue
                name = metadata.get("report")
                if (not isinstance(name, str) or Path(name).name != name
                        or name in {"", ".", ".."}):
                    continue
                report = root / name
                native = report.with_name(report.stem + "_original_issues.json")
                stamps = metadata.get("final_files")
                if not isinstance(stamps, dict) or set(stamps) != {report.name, native.name}:
                    continue
                # A report replaced or truncated after validation is not proof
                # that this directory's findings have been safely retained.
                if any(path.resolve() != path.absolute() or not path.is_file()
                       or stamps[path.name] != {"size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns}
                       for path in (report, native)):
                    continue
                children = list(folder.iterdir())
                if any(path.name not in SPILL_FILES | {SPILL_MARKER} or not path.is_file()
                       or path.is_symlink() or path.resolve().parent != folder
                       for path in children):
                    problems.append(f"Kept SOT working files in {folder.name}: unexpected contents.")
                    continue
                # Every absolute target above is checked to stay in the exact
                # owned directory. Keep the marker until all working files go.
                for path in children:
                    if path.name != SPILL_MARKER:
                        path.unlink()
                marker.unlink()
                folder.rmdir()
            except (OSError, ValueError, TypeError) as exc:
                problems.append(f"Could not clean SOT working files in {folder.name}: {type(exc).__name__}.")
    except OSError as exc:
        problems.append(f"Could not check SOT working files for cleanup: {type(exc).__name__}.")
    return problems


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
