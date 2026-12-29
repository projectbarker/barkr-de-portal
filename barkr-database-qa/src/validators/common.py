from dataclasses import dataclass
from typing import Any

from psycopg2 import sql

from ..models import new_issue
from ..rule_loader import severity
from ..schema_inspector import TableInfo


@dataclass
class ValidatorResult:
    issues: list
    checks: int
    errors: list[str]


def empty_result() -> ValidatorResult:
    return ValidatorResult([], 0, [])


def record_id_expression(table: TableInfo):
    if table.primary_keys:
        parts = []
        for index, column in enumerate(table.primary_keys):
            if index:
                parts.append(sql.Literal("|"))
            parts.append(sql.SQL("COALESCE({}::text, '<NULL>')").format(sql.Identifier(column)))
        return sql.Composed(parts)
    return sql.SQL("ctid::text")


def table_subset(schema: dict[str, TableInfo], table_filter: set[str] | None) -> dict[str, TableInfo]:
    if not table_filter:
        return schema
    return {name: table for name, table in schema.items() if name in table_filter}


def make_issue(qa_run_id, rules, table, column, record_id, rule_id, rule_name, category, severity_key, actual, expected, message):
    return new_issue(
        qa_run_id=qa_run_id,
        table_name=table,
        column_name=column,
        record_id=record_id,
        rule_id=rule_id,
        rule_name=rule_name,
        category=category,
        severity=severity(rules, severity_key),
        actual_value=actual,
        expected_value=expected,
        message=message,
    )


def column_rule_config(rules: dict[str, Any], table_name: str, column_name: str, *, asset_type: str | None = None) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for config in _matching_sot_feature_configs(rules, column_name, asset_type=asset_type):
        merged = _merge_rule_config(merged, config)
    table_config = rules.get("table_rules", {}).get(table_name, {}).get(column_name, {})
    if isinstance(table_config, dict):
        merged = _merge_rule_config(merged, table_config)
    return merged


def configured_required_fields(rules: dict[str, Any], table_name: str) -> set[str]:
    table_rules = rules.get("table_rules", {}).get(table_name, {})
    required = {column for column, config in table_rules.items() if isinstance(config, dict) and "required" in config.get("rules", [])}
    for sot_rules in rules.get("sot_feature_rules", {}).values():
        for config in sot_rules.get("mappings", []):
            if isinstance(config, dict) and _config_requires_value(config):
                required.add(config.get("json_key_normalized") or config.get("db_column_normalized") or config.get("db_column"))
        for feature_name, config in sot_rules.get("features", {}).items():
            if isinstance(config, dict) and _config_requires_value(config):
                required.add(config.get("json_key_normalized") or config.get("db_column_normalized") or feature_name)
    return required


def _matching_sot_feature_configs(rules: dict[str, Any], column_name: str, *, asset_type: str | None = None) -> list[dict[str, Any]]:
    normalized = _normalize_key(column_name)
    matches = []
    for asset_name, sot_rules in rules.get("sot_feature_rules", {}).items():
        if asset_type is not None and _normalize_key(sot_rules.get("asset_type") or asset_name) != _normalize_key(asset_type):
            continue
        configs = list(sot_rules.get("mappings", []))
        configs.extend(
            dict(config, source_feature_name=feature_name)
            for feature_name, config in sot_rules.get("features", {}).items()
            if isinstance(config, dict)
        )
        for config in configs:
            if not isinstance(config, dict):
                continue
            feature_name = config.get("source_feature_name")
            names = {
                _normalize_key(feature_name),
                _normalize_key(config.get("db_column")),
                _normalize_key(config.get("json_key")),
                _normalize_key(config.get("source_feature_name")),
            }
            if normalized in names:
                matches.append(config)
    return matches


def _merge_rule_config(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    merged["rules"] = list(dict.fromkeys([*(base.get("rules") or []), *(incoming.get("rules") or [])]))
    for key, value in incoming.items():
        if key == "rules":
            continue
        if key == "allowed_values":
            existing = merged.get(key) or []
            merged[key] = list(dict.fromkeys([*existing, *value])) if isinstance(value, list) else value
        elif key not in merged or merged[key] in (None, "", []):
            merged[key] = value
    return merged


def _normalize_key(value: Any) -> str:
    import re

    if value is None:
        return ""
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")


def _config_requires_value(config: dict[str, Any]) -> bool:
    if "required" not in config.get("rules", []):
        return False
    process = str(config.get("definition") or config.get("restrictions") or "").lower()
    if _allows_null_from_process(process):
        return False
    db_type_text = str(config.get("db_data_type") or "").lower()
    if "text" in db_type_text or "character varying" in db_type_text or "varchar" in db_type_text:
        return False
    return True


def _allows_null_from_process(process: str) -> bool:
    import re

    return bool(
        re.search(r"\bmap\s+(?:json\s+)?null(?:/missing)?\s+to\s+sql\s+null\b", process)
        or re.search(r"\bload\s+sql\s+null\s+if\s+(?:absent|null|missing)", process)
        or "sql null if absent" in process
        or "sql null where permitted" in process
        or "preserve null" in process
        or "null/missing" in process
        or "absent/null" in process
    )
