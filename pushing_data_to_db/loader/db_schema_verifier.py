"""Offline database-compatibility checks for standardized asset records.

The PostgreSQL schema is parsed from the checked-in pg_dump.  JSON fields are
matched to the columns used by the asset loaders so that values which satisfy
the SOT guide but cannot be inserted into PostgreSQL are reported before a
load is attempted.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Union


_CREATE_TABLE_PATTERN = re.compile(
    r'CREATE TABLE public\."(?P<table>[^"]+)"\s*\((?P<body>.*?)\n\);',
    re.DOTALL,
)
_COLUMN_PATTERN = re.compile(r'^\s*(?:"(?P<quoted>[^"]+)"|(?P<plain>\w+))\s+(?P<definition>.+?)\s*,?\s*$')
_VARCHAR_PATTERN = re.compile(r"^character varying\((\d+)\)", re.IGNORECASE)

_INTEGER_MIN = -(2**31)
_INTEGER_MAX = 2**31 - 1
_BIGINT_MIN = -(2**63)
_BIGINT_MAX = 2**63 - 1


@dataclass(frozen=True)
class DatabaseColumn:
    table: str
    name: str
    data_type: str
    nullable: bool
    max_length: Optional[int] = None

    @property
    def qualified_name(self) -> str:
        return f"{self.table}.{self.name}"


@dataclass(frozen=True)
class DatabaseSchema:
    source: Path
    tables: Mapping[str, Mapping[str, DatabaseColumn]]

    def column(self, table: str, column: str) -> DatabaseColumn:
        try:
            return self.tables[table][column]
        except KeyError as exc:
            raise ValueError(
                f"Database mapping references missing column {table}.{column} "
                f"in {self.source}"
            ) from exc


# These scopes mirror the tables touched by each loader. Generated key columns
# are deliberately absent from the JSON-to-column matching performed below.
_COMMON_TABLES = (
    "AssetType",
    "Source",
    "AssetListing",
    "SaleEvent",
    "Location",
    "DataSource",
    "PricingType",
    "Currency",
    "AssetPrice",
    "AssetProcessing",
)

_ASSET_TABLES = {
    "artwork": ("Artist", "ArtworkFeatures", "ArtworkMaterial", "ArtworkMedium", "ArtworkUnit", "Authorship"),
    "car": (
        "CarBody", "CarCoachBuilder", "CarColor", "CarCondition", "CarEngine",
        "CarFeatures", "CarManufacturer", "CarTire", "CarTransmission", "CarWheel",
    ),
    "card": (
        "CardAutograph", "CardEvent", "CardFeatures", "CardGrading",
        "CardManufacturer", "CardPlayer", "CardLeagueTeam", "Sport",
        "CardFeaturesPlayer", "CardFeaturesLeagueTeam",
    ),
    "gpu": ("GPUFeatures", "GPUManufacturer", "GPUModel", "GPUName", "GPUSystem"),
    "jet": ("JetCountry", "JetEngine", "JetFeatures", "JetMakeModel", "JetType", "JetUsage", "VREFRating"),
    "jewelry": (
        "JewelryBrand", "JewelryCollection", "JewelryCountry", "JewelryDiamond",
        "JewelryEnamel", "JewelryFeatures", "JewelryGemstone", "JewelryModel",
        "JewelryPearl", "JewelryPrimary",
    ),
    "memorabilia": (
        "MemorabiliaActorCreator", "MemorabiliaAuthentication",
        "MemorabiliaAutomobiliaType", "MemorabiliaAutomotiveFeature",
        "MemorabiliaCharacter", "MemorabiliaCondition", "MemorabiliaDriver",
        "MemorabiliaType", "MemorabiliaFeatures", "MemorabiliaFranchise",
        "MemorabiliaGenre", "MemorabiliaLeagueTeam", "MemorabiliaManufacturer",
        "MemorabiliaMaterials", "MemorabiliaMediaType", "MemorabiliaPersonality",
        "MemorabiliaPlayer", "MemorabiliaPopCultureFeatures",
        "MemorabiliaPublisherStudio", "MemorabiliaSeriesRace",
        "MemorabiliaSponsorLogo", "MemorabiliaSport",
        "MemorabiliaSportFeatures", "MemorabiliaVehicleModel",
    ),
    "watch": (
        "WatchBandMaterial", "WatchBrandModel", "WatchCaseMaterial",
        "WatchDialColor", "WatchFeatures", "WatchGoldType",
    ),
}

# Fields whose JSON names differ from their destination column names.
_COMMON_ALIASES = {
    "ID": (("AssetProcessing", "json_id"),),
    "asset_price[currency]": (("Currency", "currency_code"),),
}

_ASSET_ALIASES = {
    "artwork": {
        "length": (("ArtworkFeatures", "depth"),),
    },
    "card": {
        "manufacture_country": (("CardManufacturer", "country"),),
        "grading_company": (("CardGrading", "company"),),
        "grading_score": (("CardGrading", "score"),),
        "grading_description": (("CardGrading", "description"),),
    },
    "jet": {
        "exterior_condition": (("JetFeatures", "exterior_configuration"),),
    },
    "jewelry": {
        "diamond_floresence": (("JewelryDiamond", "diamond_fluorescence"),),
        "diamond_fluorescence": (("JewelryDiamond", "diamond_fluorescence"),),
    },
    "watch": {
        "ref_no": (("WatchFeatures", "reference_number"),),
    },
}


def _parse_data_type(definition: str) -> tuple[str, Optional[int]]:
    varchar_match = _VARCHAR_PATTERN.match(definition)
    if varchar_match:
        return "character varying", int(varchar_match.group(1))

    for data_type in (
        "timestamp without time zone",
        "double precision",
        "bigint",
        "integer",
        "numeric",
        "boolean",
        "uuid",
        "text",
    ):
        if definition.casefold().startswith(data_type):
            return data_type, None
    raise ValueError(f"Unsupported database column definition: {definition!r}")


def load_database_schema(path: Union[str, Path]) -> DatabaseSchema:
    """Parse PostgreSQL CREATE TABLE column restrictions from a pg_dump."""
    source = Path(path)
    sql_text = source.read_text(encoding="utf-8")
    tables: dict[str, dict[str, DatabaseColumn]] = {}

    for table_match in _CREATE_TABLE_PATTERN.finditer(sql_text):
        table_name = table_match.group("table")
        columns: dict[str, DatabaseColumn] = {}
        for raw_line in table_match.group("body").splitlines():
            if not raw_line.strip():
                continue
            column_match = _COLUMN_PATTERN.match(raw_line)
            if column_match is None:
                raise ValueError(
                    f"Unable to parse column in {source}, table {table_name}: {raw_line.strip()}"
                )
            column_name = column_match.group("quoted") or column_match.group("plain")
            definition = column_match.group("definition")
            data_type, max_length = _parse_data_type(definition)
            columns[column_name] = DatabaseColumn(
                table=table_name,
                name=column_name,
                data_type=data_type,
                nullable=not bool(re.search(r"\bNOT\s+NULL\b", definition, re.IGNORECASE)),
                max_length=max_length,
            )
        tables[table_name] = columns

    if not tables:
        raise ValueError(f"No CREATE TABLE statements found in database schema: {source}")

    schema = DatabaseSchema(source=source, tables=tables)
    _validate_mapping_targets(schema)
    return schema


def _validate_mapping_targets(schema: DatabaseSchema) -> None:
    for tables in _ASSET_TABLES.values():
        for table in (*_COMMON_TABLES, *tables):
            if table not in schema.tables:
                raise ValueError(f"Database mapping references missing table {table} in {schema.source}")
    alias_groups: Iterable[Mapping[str, tuple[tuple[str, str], ...]]] = (
        _COMMON_ALIASES,
        *_ASSET_ALIASES.values(),
    )
    for aliases in alias_groups:
        for targets in aliases.values():
            for table, column in targets:
                schema.column(table, column)


def _targets_for_field(
    schema: DatabaseSchema,
    asset_type: str,
    report_key: str,
) -> tuple[DatabaseColumn, ...]:
    normalized_asset_type = asset_type.casefold()
    aliases = _ASSET_ALIASES.get(normalized_asset_type, {})
    target_names = aliases.get(report_key) or _COMMON_ALIASES.get(report_key)
    if target_names is not None:
        return tuple(schema.column(table, column) for table, column in target_names)

    column_name = report_key
    if report_key.startswith("asset_price[") and report_key.endswith("]"):
        column_name = report_key[len("asset_price["):-1]

    table_scope = (*_COMMON_TABLES, *_ASSET_TABLES.get(normalized_asset_type, ()))
    return tuple(
        schema.tables[table][column_name]
        for table in table_scope
        if column_name in schema.tables[table]
    )


def allows_missing_text(
    schema: DatabaseSchema, asset_type: str, report_key: str, json_datatype: str,
) -> bool:
    """Accept null/N/A for declared text on every asset type, never for typed columns.

    The portal loaders store "N/A" for missing required text and keep SQL NULL for nullable text.
    """
    if report_key == "asset_type":
        return False
    if json_datatype.strip().casefold() not in {
        "string", "string (options)", "string or null", "string or list of strings",
    }:
        return False
    targets = _targets_for_field(schema, asset_type, report_key)
    return bool(targets) and all(column.data_type in {"character varying", "text"} for column in targets)


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _integer_value(value: Any) -> int:
    if isinstance(value, bool) or _is_missing(value):
        raise ValueError("requires an integer")
    try:
        decimal_value = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("requires an integer") from exc
    if not decimal_value.is_finite() or decimal_value != decimal_value.to_integral_value():
        raise ValueError("requires a whole integer")
    return int(decimal_value)


def _numeric_value(value: Any) -> Union[float, Decimal, None]:
    if _is_missing(value):
        return None
    if isinstance(value, bool):
        raise ValueError("requires a numeric value, not a boolean")
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("requires a numeric value") from exc


def _boolean_value(asset_type: str, report_key: str, value: Any) -> Optional[bool]:
    if asset_type.casefold() == "artwork" and report_key in {"signed", "dated", "titled"}:
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().casefold() in {"yes", "no"}:
            return value.strip().casefold() == "yes"
        raise ValueError("requires 'yes' or 'no'")

    if asset_type.casefold() == "watch" and report_key in {
        "box", "papers", "gold_present", "diamonds",
    }:
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and not isinstance(value, bool) and value in {0, 1}:
            return bool(value)
        if isinstance(value, str) and value.strip() in {"0", "1"}:
            return value.strip() == "1"
        raise ValueError("requires 0 or 1 (or a JSON boolean)")

    if isinstance(value, bool):
        return value
    if value is None:
        return None
    raise ValueError("requires a JSON boolean true or false")


def _text_value(report_key: str, value: Any, column: DatabaseColumn) -> Optional[str]:
    if report_key in {"player", "team"} and isinstance(value, list):
        if len(value) > 1:
            raise ValueError(
                f"has {len(value)} values, but {column.qualified_name} has one foreign-key value"
            )
        value = value[0] if value else None

    if report_key == "grading_score":
        if _is_missing(value):
            return "N/A"
        numeric = _numeric_value(value)
        assert numeric is not None
        rendered = format(numeric, "f")
        return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered

    if report_key in {"airframe_time", "apu_time"}:
        numeric = _numeric_value(value)
        if numeric is None:
            return None
        rendered = format(numeric, "f")
        return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered

    if _is_missing(value):
        return None if column.nullable else "N/A"
    if isinstance(value, (dict, list, tuple, set)):
        raise ValueError("requires scalar text")
    return str(value).strip()


def _converted_value(
    asset_type: str,
    report_key: str,
    value: Any,
    column: DatabaseColumn,
) -> Any:
    if column.data_type == "uuid":
        if _is_missing(value):
            return None
        try:
            return uuid.UUID(str(value).strip())
        except (ValueError, AttributeError, TypeError) as exc:
            raise ValueError("requires a valid UUID") from exc

    if column.data_type == "timestamp without time zone":
        if _is_missing(value):
            return None
        if not isinstance(value, str):
            raise ValueError("requires an ISO date or timestamp")
        try:
            timestamp = datetime.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError("requires an ISO date or timestamp") from exc
        if timestamp.tzinfo is not None:
            raise ValueError("cannot contain timezone information")
        return timestamp

    if column.data_type in {"integer", "bigint"}:
        if _is_missing(value):
            return None
        integer = _integer_value(value)
        lower, upper = (
            (_INTEGER_MIN, _INTEGER_MAX)
            if column.data_type == "integer"
            else (_BIGINT_MIN, _BIGINT_MAX)
        )
        if not lower <= integer <= upper:
            raise ValueError(
                f"is outside the PostgreSQL {column.data_type} range {lower} to {upper}"
            )
        return integer

    if column.data_type in {"numeric", "double precision"}:
        return _numeric_value(value)

    if column.data_type == "boolean":
        return _boolean_value(asset_type, report_key, value)

    if column.data_type in {"character varying", "text"}:
        return _text_value(report_key, value, column)

    raise ValueError(f"has unsupported destination type {column.data_type}")


def _render_value(value: Any) -> str:
    rendered = repr(value)
    return rendered if len(rendered) <= 120 else f"{rendered[:117]}..."


def _validate_value(
    asset_type: str,
    report_key: str,
    value: Any,
    column: DatabaseColumn,
) -> list[tuple[str, str]]:
    try:
        converted = _converted_value(asset_type, report_key, value, column)
    except ValueError as exc:
        return [(
            report_key,
            f"Database compatibility: {column.qualified_name} {exc}; found {_render_value(value)}.",
        )]

    if converted is None and not column.nullable:
        return [(
            report_key,
            f"Database compatibility: {column.qualified_name} is NOT NULL; found null or blank value.",
        )]

    if (
        converted is not None
        and column.max_length is not None
        and len(converted) > column.max_length
    ):
        return [(
            report_key,
            (
                f"Database compatibility: value has {len(converted)} characters, but "
                f"{column.qualified_name} is character varying({column.max_length})."
            ),
        )]
    return []


def validate_database_record(
    record: Mapping[str, Any],
    asset_type: str,
    schema: DatabaseSchema,
) -> list[tuple[str, str]]:
    """Return ``(problematic_key, message)`` database compatibility issues."""
    issues: list[tuple[str, str]] = []

    for key, value in record.items():
        if key == "asset_price":
            if not isinstance(value, list):
                continue
            for item_index, item in enumerate(value):
                if not isinstance(item, Mapping):
                    continue
                for child_key, child_value in item.items():
                    report_key = f"asset_price[{child_key}]"
                    for column in _targets_for_field(schema, asset_type, report_key):
                        child_issues = _validate_value(
                            asset_type, report_key, child_value, column
                        )
                        issues.extend(
                            (problematic_key, f"{message} In list item {item_index}.")
                            for problematic_key, message in child_issues
                        )
            continue

        for column in _targets_for_field(schema, asset_type, key):
            if asset_type.casefold() == "card" and key in {"player", "team"} and isinstance(value, list):
                # Each source element is stored in its own lookup/link row.
                # Keep type and varchar checks for every value, including later items.
                for index, element in enumerate(value):
                    issues.extend((field, f"{message} In list item {index}.")
                                  for field, message in _validate_value(asset_type, key, element, column))
            else:
                issues.extend(_validate_value(asset_type, key, value, column))

    return issues
