from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any


ASSET_TYPES = {"Artwork", "Watch", "Jewelry", "Card", "Car", "Memorabilia", "GPU", "Jet"}


@dataclass(frozen=True)
class SOTMapping:
    asset_type: str
    db_table: str
    db_column: str
    db_datatype: str | None
    json_key: str | None
    json_datatype: str | None
    process_parsing_rule: str | None
    source_row: int | None = None

    @property
    def normalized_json_key(self) -> str:
        return normalize_key(self.json_key)

    @property
    def normalized_db_column(self) -> str:
        return normalize_key(self.db_column)


@dataclass
class ValidationOutcome:
    ok: bool
    category: str
    expected_value: str
    message: str
    normalized_value: Any = None


def load_sot_mappings(rules: dict[str, Any]) -> list[SOTMapping]:
    mappings: list[SOTMapping] = []
    for asset_type, payload in rules.get("sot_feature_rules", {}).items():
        source_features = {normalize_key(config.get("json_key") or name): config
                           for name, config in payload.get("features", {}).items() if isinstance(config, dict)}
        for raw in payload.get("mappings") or _feature_mappings(payload):
            db_table = raw.get("db_table")
            db_column = raw.get("db_column")
            if not db_table or not db_column:
                continue
            source_feature = source_features.get(normalize_key(raw.get("json_key")), {})
            mappings.append(
                SOTMapping(
                    asset_type=payload.get("asset_type") or asset_type,
                    db_table=db_table,
                    db_column=db_column,
                    db_datatype=raw.get("db_data_type") or raw.get("data_type"),
                    json_key=_real_value(raw.get("json_key")),
                    json_datatype=(_real_value(raw.get("json_data_type")) or _real_value(raw.get("data_type"))
                                   or _real_value(source_feature.get("json_data_type")) or _real_value(source_feature.get("data_type"))),
                    process_parsing_rule=raw.get("process") or raw.get("definition") or raw.get("restrictions"),
                    source_row=raw.get("source_row"),
                )
            )
    return mappings


def mappings_for_source_record(rules: dict[str, Any], record: dict[str, Any]) -> list[SOTMapping]:
    asset_type = _asset_type_from_record(record)
    if not asset_type:
        return []
    record_keys = {normalize_key(key) for key in record}
    return [
        mapping
        for mapping in load_sot_mappings(rules)
        if normalize_key(mapping.asset_type) == normalize_key(asset_type)
        and mapping.normalized_json_key
        and mapping.normalized_json_key in record_keys
    ]


def schema_mappings_for_table(rules: dict[str, Any], table_name: str) -> list[SOTMapping]:
    normalized_table = normalize_key(table_name)
    return [mapping for mapping in load_sot_mappings(rules) if normalize_key(mapping.db_table) == normalized_table]


def allows_missing_text(mapping: SOTMapping) -> bool:
    """User-approved missing-text policy for every asset type; typed values and asset routing stay strict."""
    return (
        mapping.normalized_json_key != "asset_type"
        and (mapping.json_datatype or "").strip().lower() in {
            "string", "string (options)", "string or null", "string or list of strings",
        }
        and normalize_pg_type(mapping.db_datatype).split("(")[0] in {"text", "character varying"}
    )


def validate_source_value(value: Any, mapping: SOTMapping) -> ValidationOutcome:
    if allows_missing_text(mapping) and (value is None or value == "N/A"):
        return ValidationOutcome(True, "NULLABILITY", "null or N/A allowed for missing text",
                                 "Missing text is accepted by the missing-value policy.", value)
    if mapping.db_table == "MemorabiliaType" and mapping.db_column == "memorabilia_type":
        if not isinstance(value, str):
            return ValidationOutcome(False, "DATATYPE", "Sports, Automotive, or Pop Culture", "memorabilia_type must be a category string.")
        normalized = value.strip().lower()
        categories = {"sports": "Sports", "automotive": "Automotive", "pop culture": "Pop Culture"}
        if normalized not in categories:
            return ValidationOutcome(False, "ENUM", "Sports, Automotive, or Pop Culture", "memorabilia_type is outside the workbook category set.")
        return ValidationOutcome(True, "DATATYPE", "Sports, Automotive, or Pop Culture", "Memorabilia category is valid.", categories[normalized])
    if mapping.db_table == "JetFeatures" and mapping.db_column in {"airframe_time", "apu_time"} and not is_empty(value):
        try:
            number = parse_decimal(value)
            canonical = format(number.normalize(), "f")
            if len(canonical) > (varchar_length(mapping.db_datatype) or 255):
                return ValidationOutcome(False, "LENGTH", "<= 255 character canonical decimal text", f"{mapping.json_key} exceeds VARCHAR(255) after numeric serialization.", canonical)
            return ValidationOutcome(True, "DATATYPE", "finite numeric serialized as canonical decimal text", "Value is numeric and has a deterministic text representation for the VARCHAR column.", canonical)
        except (ValueError, TypeError, InvalidOperation):
            return ValidationOutcome(False, "DATATYPE", "finite numeric value serialized as text", f"{mapping.json_key} must be a finite number before text serialization.")
    if (mapping.db_table, mapping.db_column) in {("CardPlayer", "player"), ("CardLeagueTeam", "team")}:
        values = value if isinstance(value, list) else [value]
        if any(not isinstance(item, str) for item in values):
            return ValidationOutcome(False, "DATATYPE", "string or list of strings", f"Every {mapping.json_key} value must be text.")
        maximum = varchar_length(mapping.db_datatype) or 255
        if any(len(item.strip()) > maximum for item in values):
            return ValidationOutcome(False, "LENGTH", f"<= {maximum} characters per item", f"A {mapping.json_key} value exceeds VARCHAR({maximum}).")
        normalized = list(dict.fromkeys(item.strip() for item in values if item.strip()))
        return ValidationOutcome(True, "DATATYPE", "string or list of strings", "Ordered values fit the Card v2 link schema.", normalized)
    if mapping.db_table == "LeagueTeam" and mapping.db_column == "team":
        if isinstance(value, list):
            if len(value) != 1:
                return ValidationOutcome(False, "CARDINALITY", "one player/team value", f"{mapping.json_key} supports a scalar or one-element list; multiple or empty list values cannot fit the single foreign key.")
            value = value[0]
        if not isinstance(value, str):
            return ValidationOutcome(False, "DATATYPE", "string or one-element list of strings", f"{mapping.json_key} must be text or a one-element list containing text.")
    if mapping.db_table == "CardGrading" and mapping.db_column == "score" and not is_empty(value):
        try:
            number = Decimal(str(value).strip())
            if not number.is_finite():
                raise ValueError
            normalized_score = format(number.normalize(), "f")
            return ValidationOutcome(True, "DATATYPE", "text-converted numeric score", "Numeric grading score converts deterministically to text.", normalized_score)
        except (InvalidOperation, TypeError, ValueError):
            return ValidationOutcome(False, "DATATYPE", "integer or float convertible to text", "grading_score must be a finite numeric score.")
    if is_empty(value):
        if is_required(mapping):
            return ValidationOutcome(False, "NULLABILITY", "non-null value", f"{mapping.json_key} is required by the Barkr SOT.")
        return ValidationOutcome(True, "NULLABILITY", "NULL allowed", "Value is NULL/blank and allowed by the Barkr SOT.", None)

    type_text = (mapping.json_datatype or mapping.db_datatype or "").lower()
    db_type_text = (mapping.db_datatype or "").lower()
    process = (mapping.process_parsing_rule or "").lower()
    try:
        if normalize_key(mapping.asset_type) in {"card", "memorabilia"} and db_type_text == "uuid":
            normalized = str(uuid.UUID(str(value)))
        elif "boolean" in db_type_text or "boolean" in type_text or "bool" in type_text:
            normalized = parse_boolean(value, mapping)
        elif "integer" in type_text or "bigint" in type_text or type_text in {"int", "int64"}:
            normalized = parse_integer(value)
        elif "float" in type_text or "numeric" in type_text or "decimal" in type_text or "double" in type_text:
            normalized = parse_decimal(value)
        elif "date" in type_text or "timestamp" in type_text:
            normalized = parse_datetime(value)
        elif "yyyy-mm-dd" in process:
            normalized = parse_datetime(value)
        elif "string" in type_text or "char" in type_text or "text" in type_text:
            normalized = validate_textual(value, mapping)
        elif "uuid" in type_text:
            normalized = str(uuid.UUID(str(value)))
        else:
            normalized = value
    except (ValueError, TypeError, InvalidOperation):
        return ValidationOutcome(
            False,
            "DATATYPE",
            expected_description(mapping),
            f"{mapping.json_key or mapping.db_column} cannot be parsed as {mapping.json_datatype or mapping.db_datatype}.",
        )

    if "character varying" in (mapping.db_datatype or "").lower() and isinstance(normalized, str):
        max_length = varchar_length(mapping.db_datatype) or 255
        if len(normalized) > max_length:
            return ValidationOutcome(False, "LENGTH", f"<= {max_length} characters", f"{mapping.json_key or mapping.db_column} exceeds VARCHAR({max_length}).", normalized)

    if isinstance(normalized, Decimal) and not normalized.is_finite():
        return ValidationOutcome(False, "DATATYPE", "finite numeric value", f"{mapping.json_key or mapping.db_column} must be finite.")
    if isinstance(normalized, float) and not math.isfinite(normalized):
        return ValidationOutcome(False, "DATATYPE", "finite numeric value", f"{mapping.json_key or mapping.db_column} must be finite.")
    if "integer" in type_text and not (-2147483648 <= int(normalized) <= 2147483647):
        return ValidationOutcome(False, "RANGE", "PostgreSQL INTEGER range", f"{mapping.json_key or mapping.db_column} is outside PostgreSQL INTEGER range.", normalized)

    _ = process
    return ValidationOutcome(True, "DATATYPE", expected_description(mapping), "Value matches Barkr SOT.", normalized)


def validate_db_schema_type(actual_type: str, actual_max_length: int | None, mapping: SOTMapping) -> ValidationOutcome:
    expected = normalize_pg_type(mapping.db_datatype)
    actual = normalize_pg_type(actual_type, actual_max_length)
    if expected != actual:
        return ValidationOutcome(False, "DATATYPE", expected, f"{mapping.db_table}.{mapping.db_column} is {actual}, expected {expected}.")
    return ValidationOutcome(True, "DATATYPE", expected, f"{mapping.db_table}.{mapping.db_column} matches {expected}.")


def validate_db_value(value: Any, mapping: SOTMapping) -> ValidationOutcome:
    if is_empty(value):
        if is_required(mapping):
            return ValidationOutcome(False, "NULLABILITY", "non-null DB value", f"{mapping.db_table}.{mapping.db_column} is required by the Barkr SOT.")
        return ValidationOutcome(True, "NULLABILITY", "NULL allowed", "DB value is NULL and allowed.", None)

    type_text = (mapping.db_datatype or "").lower()
    try:
        if "integer" == type_text:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError
            normalized = value
        elif "bigint" == type_text:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError
            normalized = value
        elif "numeric" in type_text:
            normalized = parse_decimal(value, allow_text=False)
        elif "double precision" in type_text:
            normalized = parse_decimal(value, allow_text=False)
        elif "boolean" in type_text:
            if not isinstance(value, bool):
                raise ValueError
            normalized = value
        elif "uuid" in type_text:
            normalized = str(uuid.UUID(str(value)))
        elif "timestamp" in type_text or type_text == "date":
            if not isinstance(value, (datetime, date)):
                raise ValueError
            normalized = value
        elif "character varying" in type_text or type_text == "text":
            if not isinstance(value, str):
                raise ValueError
            normalized = value
        else:
            normalized = value
    except (ValueError, TypeError, InvalidOperation):
        return ValidationOutcome(False, "DATATYPE", expected_description(mapping, db_layer=True), f"{mapping.db_table}.{mapping.db_column} DB value does not match {mapping.db_datatype}.")
    return ValidationOutcome(True, "DATATYPE", expected_description(mapping, db_layer=True), "DB value matches Barkr SOT.", normalized)


def parse_integer(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError
    number = Decimal(str(value).strip())
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError
    return int(number)


def parse_decimal(value: Any, allow_text: bool = True) -> Decimal:
    if isinstance(value, bool):
        raise ValueError
    if not allow_text and isinstance(value, str):
        raise ValueError
    number = Decimal(str(value).strip())
    if not number.is_finite():
        raise ValueError
    return number


def parse_boolean(value: Any, mapping: SOTMapping) -> bool:
    json_type = (mapping.json_datatype or "").lower()
    process = (mapping.process_parsing_rule or "").lower()
    if "integer" in json_type and "1 or 0" in json_type:
        if value in {0, 1}:
            return bool(value)
        raise ValueError
    if "yes" in process and "true" in process and "false" in process:
        text = str(value).strip().lower()
        if text in {"yes", "true", "1"}:
            return True
        if text in {"no", "false", "0"}:
            return False
        raise ValueError
    if isinstance(value, bool):
        return value
    raise ValueError


def validate_textual(value: Any, mapping: SOTMapping) -> str:
    if not isinstance(value, str):
        raise ValueError
    text = value.strip() if "trim" in (mapping.process_parsing_rule or "").lower() else value
    return text


def parse_datetime(value: Any) -> datetime:
    text = str(value).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        return datetime.fromisoformat(text)
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def expected_description(mapping: SOTMapping, db_layer: bool = False) -> str:
    datatype = mapping.db_datatype if db_layer else (mapping.json_datatype or mapping.db_datatype)
    type_text = (datatype or "").lower()
    if "integer" in type_text or "bigint" in type_text:
        return "integer-compatible value" if not db_layer else datatype or "integer"
    if "numeric" in type_text or "double" in type_text or "float" in type_text:
        return "finite numeric value" if not db_layer else datatype or "numeric"
    if "boolean" in type_text or "bool" in type_text:
        return "boolean-compatible value" if not db_layer else datatype or "boolean"
    if "timestamp" in type_text or "date" in type_text:
        return "date/timestamp-compatible value" if not db_layer else datatype or "timestamp"
    return f"{datatype}-compatible value" if datatype and not db_layer else (datatype or "SOT-compatible value")


def is_required(mapping: SOTMapping) -> bool:
    process = (mapping.process_parsing_rule or "").lower()
    if _allows_null_from_process(process):
        return False
    db_type_text = (mapping.db_datatype or "").lower()
    if "text" in db_type_text or "character varying" in db_type_text or "varchar" in db_type_text:
        return False
    return "not null" in process or "required" in process or "reject missing" in process or "reject absent" in process


def _allows_null_from_process(process: str) -> bool:
    return bool(
        re.search(r"\bmap\s+(?:json\s+)?null(?:/missing)?\s+to\s+sql\s+null\b", process)
        or re.search(r"\bload\s+sql\s+null\s+if\s+(?:absent|null|missing)", process)
        or "sql null if absent" in process
        or "sql null where permitted" in process
        or "preserve null" in process
        or "null/missing" in process
        or "absent/null" in process
    )


def normalize_pg_type(data_type: str | None, max_length: int | None = None) -> str:
    text = (data_type or "").strip().lower()
    if text in {"int", "int4"}:
        return "integer"
    if text in {"int8"}:
        return "bigint"
    if text in {"bool"}:
        return "boolean"
    if text.startswith("character varying"):
        length = varchar_length(text) or max_length
        return f"character varying({length})" if length else "character varying"
    if text == "varchar":
        return f"character varying({max_length})" if max_length else "character varying"
    if text in {"timestamp"}:
        return "timestamp without time zone"
    return text


def varchar_length(data_type: str | None) -> int | None:
    match = re.search(r"\((\d+)\)", data_type or "")
    return int(match.group(1)) if match else None


def normalize_key(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", text)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _asset_type_from_record(record: dict[str, Any]) -> str | None:
    for key, value in record.items():
        if normalize_key(key) == "asset_type" and value:
            text = str(value).strip()
            for asset_type in ASSET_TYPES:
                if normalize_key(asset_type) == normalize_key(text):
                    return asset_type
            return text
    return None


def _feature_mappings(payload: dict[str, Any]) -> list[dict[str, Any]]:
    mappings = []
    for feature, config in payload.get("features", {}).items():
        if isinstance(config, dict):
            config = dict(config)
            config.setdefault("json_key", feature)
            config.setdefault("db_column", feature)
            mappings.append(config)
    return mappings


def _real_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in {"", "n/a", "na", "none", "null", "-"}:
        return None
    return text
