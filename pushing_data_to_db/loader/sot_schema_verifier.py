"""Validate standardized asset JSON files against the SOT CSV guidelines.

The public entry point is :func:`verify_sot_json`.  It reads each record's
``asset_type``, selects the matching CSV in ``SOT_Guidelines``, and writes a
JSON list of issues. It also validates values against the checked-in
PostgreSQL schema so loader/database failures are caught before insertion.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Optional, Union

if __package__:
    from .json_stream import InvalidRoot, iter_json_records
    from .source_policy import load_source_policy, source_decision, allowed_source_values
    from .db_schema_verifier import (
        DatabaseSchema,
        load_database_schema,
        validate_database_record,
        allows_missing_text,
    )
else:  # Preserve direct execution: python loader/sot_schema_verifier.py
    from json_stream import InvalidRoot, iter_json_records
    from source_policy import load_source_policy, source_decision, allowed_source_values
    from db_schema_verifier import (  # type: ignore
        DatabaseSchema,
        load_database_schema,
        validate_database_record,
        allows_missing_text,
    )


GUIDELINES_DIR = Path(__file__).resolve().parents[2] / "sot_checker" / "SOT_Guidelines"
DATABASE_SCHEMA_PATH = GUIDELINES_DIR / "barkr-unified-db-dev.sql"
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NESTED_KEY_PATTERN = re.compile(r"^([^\[\]]+)\[([^\[\]]+)\]$")

# Values the SOT datatype allows as null but that QA must review (user decision, 2026-12-29). The finding
# blocks loading like any SOT error until QA enters the verified value in QA Review or accepts it (Ignore).
REVIEW_WHEN_NULL = {
    ("memorabilia", "year_of_issuance"): (
        "Review required: year_of_issuance is null, so the year of issuance is missing. "
        "Enter the verified year, or Ignore this finding to load the record with an empty year."
    ),
}


class _TrackedDict(dict):
    """Dictionary that remembers duplicate keys encountered by json.load."""

    def __init__(self, pairs: Iterable[tuple[str, Any]]) -> None:
        super().__init__()
        self.duplicate_keys: list[str] = []
        for key, value in pairs:
            if key in self:
                self.duplicate_keys.append(key)
            self[key] = value


@dataclass(frozen=True)
class _Field:
    key: str
    data_type: str
    restriction: str
    position: int
    parent: Optional[str] = None

    @property
    def report_key(self) -> str:
        if self.parent is None:
            return self.key
        return f"{self.parent}[{self.key}]"


@dataclass(frozen=True)
class _Schema:
    asset_type: str
    source: Path
    fields: tuple[_Field, ...]
    children: dict[str, tuple[_Field, ...]]


def _issue(problematic_key: str, message: str, affected_id: Any) -> dict[str, Any]:
    return {
        "problematic_key": problematic_key,
        "issue": message,
        "affected_ids": [] if affected_id is None else [str(affected_id)],
    }


def _default_output_path(input_path: Path) -> Path:
    return input_path.with_name(f"{input_path.stem}_sot_report.json")


def _write_report(output_path: Path, issues: list[dict[str, Any]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as report_file:
        json.dump(issues, report_file, indent=2, ensure_ascii=False)
        report_file.write("\n")


def _consolidate_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Combine identical key/issue pairs and collect their affected IDs."""
    consolidated: list[dict[str, Any]] = []
    by_signature: dict[tuple[str, str], dict[str, Any]] = {}
    seen_ids: dict[tuple[str, str], set[str]] = {}

    for issue in issues:
        signature = (issue["problematic_key"], issue["issue"])
        entry = by_signature.get(signature)
        if entry is None:
            entry = {
                "problematic_key": issue["problematic_key"],
                "issue": issue["issue"],
                "affected_ids": [],
            }
            by_signature[signature] = entry
            seen_ids[signature] = set()
            consolidated.append(entry)

        # IDs come from _issue as strings. Keep their first-seen report order,
        # but avoid scanning an ever-growing list for every affected record.
        entry_ids = seen_ids[signature]
        for affected_id in issue["affected_ids"]:
            if affected_id not in entry_ids:
                entry_ids.add(affected_id)
                entry["affected_ids"].append(affected_id)

    return consolidated


def _finalize_report(
    output_path: Path, issues: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    consolidated = _consolidate_issues(issues)
    _write_report(output_path, consolidated)
    return consolidated


def _read_guide(path: Path) -> _Schema:
    fields: list[_Field] = []
    child_fields: dict[str, list[_Field]] = {}
    asset_type = ""

    with path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        rows = csv.reader(csv_file)
        try:
            next(rows)
        except StopIteration as exc:
            raise ValueError(f"SOT guide is empty: {path}") from exc

        top_position = 0
        child_positions: dict[str, int] = {}
        for row_number, row in enumerate(rows, start=2):
            if not row or not any(cell.strip() for cell in row):
                continue

            key = row[0].strip() if row else ""
            data_type = row[1].strip() if len(row) > 1 else ""
            sample = row[3].strip() if len(row) > 3 else ""
            restriction = row[4].strip() if len(row) > 4 else ""

            if not key:
                continue
            if not data_type:
                raise ValueError(
                    f"Missing data type in {path.name}, CSV row {row_number}."
                )
            if key == "asset_type":
                asset_type = sample

            nested_match = _NESTED_KEY_PATTERN.fullmatch(key)
            if nested_match:
                parent, child = nested_match.groups()
                position = child_positions.get(parent, 0)
                child_positions[parent] = position + 1
                child_fields.setdefault(parent, []).append(
                    _Field(child, data_type, restriction, position, parent)
                )
            else:
                fields.append(
                    _Field(key, data_type, restriction, top_position)
                )
                top_position += 1

    if not asset_type:
        # Current filenames end in " - <Asset>.csv".  This fallback keeps the
        # loader useful if the asset_type sample cell is temporarily blank.
        asset_type = path.stem.rsplit(" - ", 1)[-1].strip()
    if not fields:
        raise ValueError(f"No schema fields found in SOT guide: {path}")

    return _Schema(
        asset_type=asset_type,
        source=path,
        fields=tuple(fields),
        children={key: tuple(value) for key, value in child_fields.items()},
    )


def _load_schemas() -> dict[str, _Schema]:
    if not GUIDELINES_DIR.is_dir():
        raise FileNotFoundError(f"SOT guidelines directory not found: {GUIDELINES_DIR}")

    schemas: dict[str, _Schema] = {}
    guide_paths = sorted(GUIDELINES_DIR.glob("*.csv"))
    if not guide_paths:
        raise FileNotFoundError(f"No CSV guides found in: {GUIDELINES_DIR}")

    for guide_path in guide_paths:
        schema = _read_guide(guide_path)
        lookup_key = schema.asset_type.casefold()
        if lookup_key in schemas:
            raise ValueError(
                f"Multiple SOT guides resolve to asset type {schema.asset_type!r}."
            )
        schemas[lookup_key] = schema
    return schemas


def _json_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if type(value) is int:
        return "integer"
    if type(value) is float:
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dictionary"
    return type(value).__name__


def _is_string_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _matches_data_type(value: Any, data_type: str, allow_null: bool) -> bool:
    normalized = " ".join(data_type.casefold().split())

    if value is None and allow_null:
        return True
    if normalized in {"string", "string (options)", "string (yyyy-mm-dd)"}:
        return isinstance(value, str)
    if normalized == "string or null":
        return value is None or isinstance(value, str)
    if normalized == "float":
        return type(value) is float
    if normalized == "float or null":
        return value is None or type(value) is float
    if normalized == "integer or null":
        return value is None or type(value) is int
    if normalized == "integer or null (1 or 0)":
        return value is None or type(value) is int
    if normalized == "integer or float or null":
        return value is None or type(value) in {int, float}
    if normalized in {"bool", "boolean"}:
        return isinstance(value, bool)
    if normalized == "string or list of strings":
        return isinstance(value, str) or _is_string_list(value)
    if normalized == "list of dictionaries":
        return isinstance(value, list) and all(isinstance(item, dict) for item in value)
    return False


def _restriction_values(restriction: str) -> Optional[list[Any]]:
    """Translate the restriction styles used by the current SOT CSVs."""
    text = restriction.strip()
    if not text:
        return None

    lowered = text.casefold()
    if "rack" in lowered and "server" in lowered and "null" in lowered:
        return ["rack", "server", None]

    is_parenthesized = text.startswith("(") and text.endswith(")")
    if is_parenthesized:
        text = text[1:-1]
    elif "," not in text:
        return None

    values: list[Any] = []
    for part in text.rstrip(".").split(","):
        cleaned = re.sub(r"^\s*(?:or|and)\s+", "", part).strip()
        if not cleaned:
            continue
        values.append(None if cleaned.casefold() == "null" else cleaned)
    return values or None


def _validate_field_value(
    field: _Field,
    value: Any,
    affected_id: Any,
    context: str = "",
    source_rule: Optional[dict] = None,
    missing_text_allowed: bool = False,
) -> list[dict[str, Any]]:
    if missing_text_allowed and (value is None or value == "N/A"):
        return []
    issues: list[dict[str, Any]] = []
    allowed_values = _restriction_values(field.restriction)
    allow_null = allowed_values is not None and None in allowed_values
    normalized_type = " ".join(field.data_type.casefold().split())
    value_type_is_valid = _matches_data_type(value, field.data_type, allow_null)

    if not value_type_is_valid:
        suffix = f" {context}" if context else ""
        found_type = _json_type_name(value)
        if normalized_type == "list of dictionaries" and isinstance(value, list):
            invalid_indices = [
                str(index)
                for index, item in enumerate(value)
                if not isinstance(item, dict)
            ]
            found_type = (
                "list with non-dictionary item(s) at index/indices "
                + ", ".join(invalid_indices)
            )
        elif normalized_type == "string or list of strings" and isinstance(value, list):
            invalid_indices = [
                str(index)
                for index, item in enumerate(value)
                if not isinstance(item, str)
            ]
            found_type = (
                "list with non-string item(s) at index/indices "
                + ", ".join(invalid_indices)
            )
        issues.append(
            _issue(
                field.report_key,
                f"Expected {field.data_type}; found {found_type}.{suffix}".strip(),
                affected_id,
            )
        )
        return issues

    if normalized_type == "string (yyyy-mm-dd)" and value is not None:
        is_valid_date = bool(_DATE_PATTERN.fullmatch(value))
        if is_valid_date:
            try:
                date.fromisoformat(value)
            except ValueError:
                is_valid_date = False
        if not is_valid_date:
            suffix = f" {context}" if context else ""
            issues.append(
                _issue(
                    field.report_key,
                    f"Value must be a valid calendar date in YYYY-MM-DD format.{suffix}".strip(),
                    affected_id,
                )
            )

    if normalized_type == "integer or null (1 or 0)" and value not in {None, 0, 1}:
        issues.append(
            _issue(
                field.report_key,
                f"Integer value must be 0 or 1; found {value!r}.",
                affected_id,
            )
        )

    if source_rule is not None:
        allowed_values = source_rule["allowed_values"]
    is_allowed = source_rule["allowed"] if source_rule is not None else allowed_values is None or value in allowed_values
    if not is_allowed:
        rendered_values = ", ".join(
            "null" if item is None else repr(item) for item in allowed_values
        )
        suffix = f" {context}" if context else ""
        issues.append(
            _issue(
                field.report_key,
                f"Value {value!r} is not allowed; expected one of: {rendered_values}.{suffix}".strip(),
                affected_id,
            )
        )

    return issues


def _minimally_misordered_keys(
    expected_keys: list[str], actual_keys: list[str]
) -> set[str]:
    """Return keys outside one longest correctly ordered subsequence.

    This prevents one moved key from incorrectly marking every key that it
    crossed as misplaced.
    """
    expected_positions = {key: index for index, key in enumerate(expected_keys)}
    positions = [expected_positions[key] for key in actual_keys]
    if not positions:
        return set()

    lengths = [1] * len(positions)
    previous = [-1] * len(positions)
    best_end = 0
    for current in range(len(positions)):
        for candidate in range(current):
            if (
                positions[candidate] < positions[current]
                and lengths[candidate] + 1 > lengths[current]
            ):
                lengths[current] = lengths[candidate] + 1
                previous[current] = candidate
        if lengths[current] > lengths[best_end]:
            best_end = current

    ordered_indices: set[int] = set()
    cursor = best_end
    while cursor != -1:
        ordered_indices.add(cursor)
        cursor = previous[cursor]
    return {
        key for index, key in enumerate(actual_keys) if index not in ordered_indices
    }


def _validate_key_set_and_order(
    obj: dict[str, Any],
    fields: tuple[_Field, ...],
    affected_id: Any,
    asset_type: str,
    parent: Optional[str] = None,
    item_index: Optional[int] = None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    expected_keys = [field.key for field in fields]
    expected_set = set(expected_keys)
    actual_keys = list(obj.keys())
    location = f" in list item {item_index}" if item_index is not None else ""

    duplicate_keys = getattr(obj, "duplicate_keys", [])
    for key in duplicate_keys:
        report_key = f"{parent}[{key}]" if parent else key
        issues.append(
            _issue(
                report_key,
                f"Duplicate key{location}; JSON object keys must be unique.",
                affected_id,
            )
        )

    for field in fields:
        if field.key not in obj:
            issues.append(
                _issue(
                    field.report_key,
                    f"Missing required key{location}. Expected schema position {field.position + 1}.",
                    affected_id,
                )
            )

    for key in actual_keys:
        if key not in expected_set:
            report_key = f"{parent}[{key}]" if parent else key
            issues.append(
                _issue(
                    report_key,
                    f"Unexpected key{location}; it is not defined in the {asset_type} SOT guide.",
                    affected_id,
                )
            )

    # Ignore missing and unexpected keys for this comparison so they do not
    # create a cascade of false ordering errors.
    actual_known = [key for key in actual_keys if key in expected_set]
    expected_present = [key for key in expected_keys if key in obj]
    if actual_known != expected_present:
        misordered_keys = _minimally_misordered_keys(expected_present, actual_known)
        expected_positions = {key: index for index, key in enumerate(expected_present)}
        for actual_position, key in enumerate(actual_known):
            expected_position = expected_positions[key]
            if key in misordered_keys:
                report_key = f"{parent}[{key}]" if parent else key
                issues.append(
                    _issue(
                        report_key,
                        (
                            f"Key is out of order{location}; expected position "
                            f"{expected_position + 1} among present schema keys, found "
                            f"at position {actual_position + 1}."
                        ),
                        affected_id,
                    )
                )

    return issues


def _affected_id(record: dict[str, Any], record_index: int) -> Any:
    value = record.get("ID")
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return value
    return f"record_index:{record_index}"


def _validate_record(
    record: dict[str, Any],
    record_index: int,
    schemas: dict[str, _Schema],
    database_schema: DatabaseSchema,
    source_policy: Optional[dict] = None,
) -> list[dict[str, Any]]:
    affected_id = _affected_id(record, record_index)
    asset_type = record.get("asset_type")

    if not isinstance(asset_type, str):
        if "asset_type" not in record:
            message = "Missing asset_type; unable to select an SOT guide."
        else:
            message = (
                "asset_type must be a string to select an SOT guide; found "
                f"{_json_type_name(asset_type)}."
            )
        return [_issue("asset_type", message, affected_id)]

    schema = schemas.get(asset_type.casefold())
    if schema is None:
        available = ", ".join(sorted(item.asset_type for item in schemas.values()))
        return [
            _issue(
                "asset_type",
                f"No SOT guide exists for {asset_type!r}. Available asset types: {available}.",
                affected_id,
            )
        ]

    issues = _validate_key_set_and_order(
        record, schema.fields, affected_id, schema.asset_type
    )
    fields_by_key = {field.key: field for field in schema.fields}

    for key, field in fields_by_key.items():
        if key not in record:
            continue
        value = record[key]
        source_rule = source_decision(source_policy, schema.asset_type, value) if key == "source_name" and source_policy is not None else None
        if source_rule is not None:
            source_rule["allowed_values"] = allowed_source_values(source_policy, schema.asset_type)
        issues.extend(_validate_field_value(
            field, value, affected_id, source_rule=source_rule,
            missing_text_allowed=allows_missing_text(database_schema, schema.asset_type, field.report_key, field.data_type),
        ))
        review = REVIEW_WHEN_NULL.get((schema.asset_type.casefold(), key))
        if review is not None and value is None:
            issues.append(_issue(key, review, affected_id))

        nested_fields = schema.children.get(key)
        if not nested_fields or not isinstance(value, list):
            continue
        for item_index, item in enumerate(value):
            if not isinstance(item, dict):
                # The parent field's list-of-dictionaries type issue already
                # identifies malformed list members.
                continue
            issues.extend(
                _validate_key_set_and_order(
                    item,
                    nested_fields,
                    affected_id,
                    schema.asset_type,
                    parent=key,
                    item_index=item_index,
                )
            )
            for nested_field in nested_fields:
                if nested_field.key in item:
                    issues.extend(
                        _validate_field_value(
                            nested_field,
                            item[nested_field.key],
                            affected_id,
                            context=f"In list item {item_index}.",
                            missing_text_allowed=allows_missing_text(
                                database_schema, schema.asset_type, nested_field.report_key, nested_field.data_type,
                            ),
                        )
                    )

    for problematic_key, message in validate_database_record(
        record, schema.asset_type, database_schema
    ):
        issues.append(_issue(problematic_key, message, affected_id))

    return issues


def _reject_nonstandard_number(token: str) -> None:
    raise ValueError(f"Non-standard JSON number {token!r} is not allowed")


def verify_sot_json(
    input_json: Union[str, Path],
    output_json: Optional[Union[str, Path]] = None,
    database_schema: Optional[Union[str, Path]] = None,
) -> list[dict[str, Any]]:
    """Validate a standardized JSON file and write its SOT/DB issue report.

    Args:
        input_json: JSON file containing one record object or a list of records.
        output_json: Report destination.  When omitted, ``_sot_report.json`` is
            appended to the input filename stem in the same directory.
        database_schema: PostgreSQL schema dump used for database restrictions.
            Defaults to the repository's ``barkr-unified-db-dev.sql``.

    Returns:
        The same consolidated list of issue dictionaries that is written to
        the report. Identical issues share an ``affected_ids`` list.
        A fully valid input produces an empty list.
    """
    input_path = Path(input_json)
    output_path = Path(output_json) if output_json is not None else _default_output_path(input_path)
    database_schema_path = (
        Path(database_schema) if database_schema is not None else DATABASE_SCHEMA_PATH
    )
    issues: list[dict[str, Any]] = []

    try:
        schemas = _load_schemas()
        source_policy = load_source_policy()
        parsed_database_schema = load_database_schema(database_schema_path)
        with input_path.open("r", encoding="utf-8-sig") as input_file:
            records = iter_json_records(input_file, object_pairs_hook=_TrackedDict,
                                        parse_constant=_reject_nonstandard_number)

            def record_issues():
                for record_index, record in enumerate(records):
                    if not isinstance(record, dict):
                        yield _issue("$record", f"Record at index {record_index} must be a dictionary; found {_json_type_name(record)}.",
                                     f"record_index:{record_index}")
                    else:
                        yield from _validate_record(record, record_index, schemas, parsed_database_schema, source_policy)

            # Group as the iterator advances instead of keeping every per-record
            # issue in a list before consolidation. No partial report is published.
            return _finalize_report(output_path, record_issues())
    except InvalidRoot as exc:
        return _finalize_report(output_path, [_issue("$root", str(exc), None)])
    except (OSError, UnicodeError, csv.Error, json.JSONDecodeError, ValueError) as exc:
        issues.append(_issue("$file", f"Unable to validate input: {exc}", None))
        return _finalize_report(output_path, issues)

def _main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate standardized JSON against its SOT and PostgreSQL schemas."
    )
    parser.add_argument("input_json", help="Standardized JSON file to validate")
    parser.add_argument(
        "output_json",
        nargs="?",
        help="Optional report path (default: <input_stem>_sot_report.json)",
    )
    parser.add_argument(
        "--database-schema",
        default=str(DATABASE_SCHEMA_PATH),
        help="PostgreSQL schema dump (default: barkr-unified-db-dev.sql)",
    )
    args = parser.parse_args()

    issues = verify_sot_json(
        args.input_json, args.output_json, database_schema=args.database_schema
    )
    report_path = (
        Path(args.output_json)
        if args.output_json is not None
        else _default_output_path(Path(args.input_json))
    )
    print(f"Wrote {len(issues)} issue(s) to {report_path}")
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(_main())
