from datetime import datetime, timezone
from importlib import import_module
from typing import Any
from urllib.parse import urlparse

from .file_source import JsonDataSource
from .models import QAIssue, new_run_id
from .qa_engine import QAExecution
from .rule_loader import is_enabled
from .sot_validator import allows_missing_text, load_sot_mappings, mappings_for_source_record, validate_source_value
from .validators.common import ValidatorResult, column_rule_config, configured_required_fields, make_issue, table_subset
from .validators.range import _needs_non_negative, _needs_positive
from .validators.usd_pair import _configured_pairs


FILE_VALIDATORS = {
    "required_fields": "required_fields",
    "datatype_validation": "datatype_validation",
    "null_validation": "null_validation",
    "format_validation": "format_validation",
    "range_validation": "range_validation",
    "consistency_validation": "consistency_validation",
    "duplicate_detection": "duplicate_detection",
    "url_validation": "url_validation",
    "source_url_validation": "source_url_validation",
    "usd_pair_validation": "usd_pair_validation",
}


def run_file_qa(data_source: JsonDataSource, rules: dict[str, Any], table_filter: set[str] | None = None, rule_filter: str | None = None, logger=None) -> QAExecution:
    started_at = datetime.now(timezone.utc)
    qa_run_id = new_run_id()
    schema = data_source.schema
    if table_filter:
        missing_tables = sorted(table for table in table_filter if table not in schema)
        if missing_tables:
            raise ValueError(f"Table not found in input files: {', '.join(missing_tables)}")
        schema = {name: table for name, table in schema.items() if name in table_filter}

    issues: list[QAIssue] = []
    checks = 0
    validator_errors = []
    validators_run = []

    for cli_rule, config_key in FILE_VALIDATORS.items():
        if rule_filter and rule_filter not in {cli_rule, config_key}:
            continue
        if not rule_filter and not is_enabled(rules, config_key):
            continue
        try:
            result = _run_file_validator(cli_rule, data_source, schema, rules, qa_run_id, table_filter)
            issues.extend(result.issues)
            checks += result.checks
            validator_errors.extend(result.errors)
            validators_run.append(cli_rule)
            if logger:
                logger.info("File validator completed: %s | checks=%s issues=%s errors=%s", cli_rule, result.checks, len(result.issues), len(result.errors))
        except Exception as exc:
            message = f"{cli_rule}: {exc}"
            validator_errors.append(message)
            if logger:
                logger.exception("File validator failed: %s", cli_rule)

    _attach_file_lot_urls(data_source, issues)
    return QAExecution(
        qa_run_id=qa_run_id,
        started_at=started_at,
        completed_at=datetime.now(timezone.utc),
        schema=schema,
        issues=issues,
        checks_executed=checks,
        validator_errors=validator_errors,
        validators_run=validators_run,
    )


def _run_file_validator(cli_rule: str, data_source: JsonDataSource, schema: dict, rules: dict[str, Any], qa_run_id: str, table_filter: set[str] | None) -> ValidatorResult:
    if cli_rule == "source_url_validation":
        module = import_module("src.validators.source_url")
        return module.validate(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "required_fields":
        return _validate_required(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "datatype_validation":
        return _validate_datatypes(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "null_validation":
        return _validate_null_empty(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "format_validation":
        return _validate_format(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "range_validation":
        return _validate_range(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "url_validation":
        return _validate_urls(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "usd_pair_validation":
        return _validate_usd_pairs(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "duplicate_detection":
        return _validate_duplicates(data_source, schema, rules, qa_run_id, table_filter)
    if cli_rule == "consistency_validation":
        return _validate_consistency(data_source, schema, rules, qa_run_id, table_filter)
    return ValidatorResult([], 0, [])


def _validate_required(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    missing_text_columns = _missing_text_columns(rules)
    for table in table_subset(schema, table_filter).values():
        required_columns = configured_required_fields(rules, table.name)
        for column in sorted(required_columns):
            if column not in table.columns:
                continue
            checks += table.row_count
            for record in data_source.records_for(table.name):
                actual = record.get(column)
                if _is_empty(actual) and not _accepted_missing_text(record, column, missing_text_columns):
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "REQ-001", "Required field must be populated", "REQUIRED_FIELD", "required_field", actual, "non-null and non-empty", f"{table.name}.{column} is required but is null or empty."))
    return ValidatorResult(issues, checks, [])


def _validate_datatypes(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    for table in table_subset(schema, table_filter).values():
        for record in data_source.records_for(table.name):
            if str(record.get("asset_type", "")).strip().lower() == "jet":
                price_array = record.get("asset_price")
                if price_array is not None and not isinstance(price_array, list):
                    checks += 1
                    issues.append(make_issue(qa_run_id, rules, table.name, "asset_price", _record_id(table, record), "JET-ASSET-PRICE-SHAPE-001", "Jet asset_price must be an array", "DATATYPE", "datatype", price_array, "array of price objects", "Each asset_price[] element creates an AssetPrice row; the supplied value is not an array."))
                elif isinstance(price_array, list):
                    for price_index, price_item in enumerate(price_array):
                        if not isinstance(price_item, dict):
                            checks += 1
                            issues.append(make_issue(qa_run_id, rules, table.name, f"asset_price[{price_index}]", _record_id(table, record), "JET-ASSET-PRICE-ITEM-001", "Jet price entries must be objects", "DATATYPE", "datatype", price_item, "price object", "Each asset_price[] element must be an object that can become one AssetPrice row."))
                manufacture_year = record.get("manufacture_year")
                age = record.get("age")
                sale_date = record.get("sale_date")
                if manufacture_year is not None and age is not None and sale_date is not None:
                    try:
                        sale_year = int(str(sale_date).strip()[:4])
                        expected_age = sale_year - int(manufacture_year)
                        if int(age) != expected_age:
                            checks += 1
                            issues.append(make_issue(qa_run_id, rules, table.name, "age", _record_id(table, record), "JET-AGE-CONSISTENCY-001", "Supplied Jet age should agree with manufacture and sale years", "CONSISTENCY", "consistency", age, expected_age, f"Supplied age {age} differs from sale year {sale_year} minus manufacture year {manufacture_year}. Preserve the supplied age and flag for review; do not recompute it."))
                    except (TypeError, ValueError):
                        pass
            if str(record.get("asset_type", "")).strip().lower() == "memorabilia":
                checks += 1
                if any(type(record.get(field)) is not bool for field in ('game_used', 'rookie_item', 'race_used', 'prop_used')):
                    issues.append(make_issue(qa_run_id, rules, table.name, "memorabilia_type", _record_id(table, record), "MEMORABILIA-SCHEMA-CONFLICT-001", "Memorabilia category branches must be loadable", "SCHEMA_CONFLICT", "required_field", record.get("memorabilia_type"), "native booleans for all required category branch flags", "All three category branches require boolean flags. Missing values or N/A text cannot be represented as booleans; resolve those source values without inventing true/false defaults."))
            mappings = mappings_for_source_record(rules, record)
            if not mappings:
                mappings = _legacy_table_mappings(rules, table.name, table.columns)
            for mapping in mappings:
                column = mapping.normalized_json_key
                if column not in table.columns:
                    continue
                actual = record.get(column)
                checks += 1
                outcome = validate_source_value(actual, mapping)
                if outcome.ok:
                    continue
                issue = make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "TYPE-001", "Value must match Barkr SOT datatype", outcome.category, "datatype", actual, outcome.expected_value, outcome.message)
                issue.actual_runtime_type = type(actual).__name__
                issue.expected_db_datatype = mapping.db_datatype
                issue.expected_json_datatype = mapping.json_datatype
                issue.source_json_key = mapping.json_key
                issue.normalization_rule = mapping.process_parsing_rule
                issue.normalized_database_value = outcome.normalized_value
                issues.append(issue)
    return ValidatorResult(issues, checks, [])


def _legacy_table_mappings(rules, table_name, columns):
    from .sot_validator import SOTMapping

    mappings = []
    for column in columns:
        config = column_rule_config(rules, table_name, column)
        expected_type = config.get("json_data_type") or config.get("data_type")
        if expected_type:
            mappings.append(
                SOTMapping(
                    asset_type="",
                    db_table=table_name,
                    db_column=column,
                    db_datatype=config.get("db_data_type") or expected_type,
                    json_key=column,
                    json_datatype=expected_type,
                    process_parsing_rule=config.get("definition") or config.get("restrictions"),
                )
            )
    return mappings


def _validate_null_empty(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    for table in table_subset(schema, table_filter).values():
        for column, info in table.columns.items():
            if info.data_type != "text":
                continue
            column_rules = column_rule_config(rules, table.name, column)
            configured_rules = column_rules.get("rules", [])
            checks += table.row_count
            for record in data_source.records_for(table.name):
                actual = record.get(column)
                if actual is None:
                    continue
                text = str(actual)
                if text.strip() == "":
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "NULL-001", "Empty string check", "NULL_EMPTY", "null_empty", actual, "meaningful value or NULL", f"{table.name}.{column} contains an empty or whitespace-only string."))
                if "trimmed" in configured_rules and text != text.strip():
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "NULL-002", "Text value must be trimmed", "NULL_EMPTY", "null_empty", actual, "no leading or trailing whitespace", f"{table.name}.{column} contains leading or trailing whitespace."))
    return ValidatorResult(issues, checks, [])


def _validate_format(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    missing_text_columns = _missing_text_columns(rules)
    config_cache = {}
    for table in table_subset(schema, table_filter).values():
        for column in table.columns:
            for record in data_source.records_for(table.name):
                asset = str(record.get("asset_type", "")).strip().lower()
                scope = asset if asset in {"card", "memorabilia"} else None
                cache_key = (table.name, column, scope)
                if cache_key not in config_cache:
                    config_cache[cache_key] = column_rule_config(rules, table.name, column, asset_type=scope)
                column_rules = config_cache[cache_key]
                configured = column_rules.get("rules", [])
                checks_currency = "currency_code" in configured or column == "currency_code"
                allowed_values = column_rules.get("allowed_values")
                if not checks_currency and not allowed_values:
                    continue
                checks += 1
                actual = record.get(column)
                if actual is None or _accepted_missing_text(record, column, missing_text_columns):
                    continue
                if checks_currency and not _is_currency(actual):
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "FORMAT-001", "Currency code must be ISO-like", "FORMAT", "format", actual, "three uppercase letters", f"{table.name}.{column} is not a three-letter uppercase currency code."))
                if allowed_values and str(actual) not in set(map(str, allowed_values)):
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "FORMAT-002", "Value must match configured controlled vocabulary", "FORMAT", "format", actual, allowed_values, f"{table.name}.{column} is not in the configured allowed values."))
    return ValidatorResult(issues, checks, [])


def _validate_range(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    current_year = datetime.now().year
    for table in table_subset(schema, table_filter).values():
        for column, info in table.columns.items():
            if info.data_type not in {"integer", "bigint", "numeric", "double precision"}:
                continue
            checks += table.row_count
            for record in data_source.records_for(table.name):
                actual = record.get(column)
                number = _to_number(actual)
                if number is None:
                    continue
                if _needs_non_negative(rules, table.name, column) and number < 0:
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "RANGE-001", "Numeric value must be non-negative", "RANGE", "range", actual, ">= 0", f"{table.name}.{column} violates range rule >= 0."))
                if _needs_positive(rules, table.name, column) and number <= 0:
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "RANGE-003", "Numeric value must be positive", "RANGE", "range", actual, "> 0", f"{table.name}.{column} violates range rule > 0."))
                if ("year" in column.lower() or column in {"artist_birth", "artist_death"}) and (number < 1000 or number > current_year):
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "RANGE-002", "Year must be realistic", "RANGE", "range", actual, f"1000..{current_year}", f"{table.name}.{column} is outside the configured realistic year range."))
    return ValidatorResult(issues, checks, [])


def _validate_urls(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    missing_text_columns = _missing_text_columns(rules)
    for table in table_subset(schema, table_filter).values():
        url_columns = [name for name, col in table.columns.items() if col.data_type == "text" and ("url" in name.lower() or "url" in column_rule_config(rules, table.name, name).get("rules", []))]
        for column in url_columns:
            checks += table.row_count
            for record in data_source.records_for(table.name):
                actual = record.get(column)
                if _is_empty(actual) or _accepted_missing_text(record, column, missing_text_columns):
                    continue
                parsed = urlparse(str(actual))
                if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                    issues.append(make_issue(qa_run_id, rules, table.name, column, _record_id(table, record), "URL-001", "URL must be valid HTTP or HTTPS", "URL", "url", actual, "http(s)://host/path", f"{table.name}.{column} is not a valid HTTP/HTTPS URL."))
    return ValidatorResult(issues, checks, [])


def _validate_usd_pairs(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    for table in table_subset(schema, table_filter).values():
        for source_column, usd_column, rule_id, rule_name in _configured_pairs(rules):
            if source_column not in table.columns or usd_column not in table.columns:
                continue
            checks += table.row_count
            for record in data_source.records_for(table.name):
                source_value = record.get(source_column)
                usd_value = record.get(usd_column)
                if not _is_empty(source_value) and _is_empty(usd_value):
                    issues.append(make_issue(qa_run_id, rules, table.name, usd_column, _record_id(table, record), rule_id, rule_name, "USD_PAIR", "usd_pair", usd_value, f"non-null when {source_column} is {source_value}", f"{table.name}.{usd_column} is missing while {source_column} has a value."))
    return ValidatorResult(issues, checks, [])


def _validate_duplicates(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    for table in table_subset(schema, table_filter).values():
        configured_rules = list(rules.get("duplicate_rules", {}).get(table.name, []))
        configured_rules.extend(rules.get("table_rules", {}).get(table.name, {}).get("_potential_duplicates", []))
        for rule in configured_rules:
            fields = [field for field in rule.get("fields", []) if field in table.columns]
            if not fields:
                continue
            checks += table.row_count
            grouped = {}
            for record in data_source.records_for(table.name):
                key = tuple(record.get(field) for field in fields)
                grouped.setdefault(key, 0)
                grouped[key] += 1
            for values, count in grouped.items():
                if count <= 1:
                    continue
                duplicate_type = rule.get("duplicate_type", "POTENTIAL")
                issues.append(make_issue(qa_run_id, rules, table.name, ",".join(fields), None, rule.get("rule_id", "DUP-001"), rule.get("rule_name", "Configured duplicate detection"), "DUPLICATE", "duplicate_exact" if duplicate_type == "EXACT" else "duplicate_potential", dict(zip(fields, map(str, values))), "unique combination", f"{table.name} has {count} records sharing configured duplicate fields: {', '.join(fields)}."))
    return ValidatorResult(issues, checks, [])


def _validate_consistency(data_source, schema, rules, qa_run_id, table_filter) -> ValidatorResult:
    issues = []
    checks = 0
    missing_text_columns = _missing_text_columns(rules)
    for table in table_subset(schema, table_filter).values():
        for rule in rules.get("table_rules", {}).get(table.name, {}).get("_consistency", []):
            left = rule["left_column"]
            right = rule["right_column"]
            operator = rule.get("operator", "<=")
            if left not in table.columns or right not in table.columns:
                continue
            checks += table.row_count
            for record in data_source.records_for(table.name):
                left_value = record.get(left)
                right_value = record.get(right)
                if _is_empty(left_value) or _is_empty(right_value):
                    continue
                if (_accepted_missing_text(record, left, missing_text_columns)
                        or _accepted_missing_text(record, right, missing_text_columns)):
                    continue
                if not _compare_values(left_value, right_value, operator):
                    issues.append(make_issue(qa_run_id, rules, table.name, left, _record_id(table, record), rule.get("rule_id", "CONSIST-001"), rule.get("rule_name", "Configured consistency rule"), "CONSISTENCY", "consistency", left_value, f"{operator} {right} ({right_value})", f"{table.name}.{left} failed configured consistency check against {right}."))
    return ValidatorResult(issues, checks, [])


def _attach_file_lot_urls(data_source: JsonDataSource, issues: list[QAIssue]) -> None:
    for issue in issues:
        if issue.lot_url:
            continue
        for record in data_source.records_for(issue.table_name):
            if _record_id(data_source.schema[issue.table_name], record) == issue.record_id:
                issue.lot_url = record.get("lot_url")
                break


def _record_id(table, record: dict[str, Any]) -> str:
    for key in table.primary_keys:
        if not _is_empty(record.get(key)):
            return str(record.get(key))
    for key in ("id", "record_id", "lot_number", "lot_url"):
        if not _is_empty(record.get(key)):
            return str(record.get(key))
    return str(abs(hash(tuple(sorted((key, str(value)) for key, value in record.items())))))


# Listing fields every asset writes to the same shared tables. Some generated mappings (Jet) omit them,
# so a text field mapped to one of these tables for any asset counts as text for all of them.
SHARED_LISTING_TABLES = frozenset({"Source", "DataSource", "Location", "SaleEvent", "AssetListing"})
SHARED = "*"


def _missing_text_columns(rules):
    columns = {SHARED: set()}
    for mapping in load_sot_mappings(rules):
        if allows_missing_text(mapping):
            columns.setdefault(mapping.asset_type.strip().lower(), set()).add(mapping.normalized_json_key)
            if mapping.db_table in SHARED_LISTING_TABLES:
                columns[SHARED].add(mapping.normalized_json_key)
    return columns


def _accepted_missing_text(record, column, columns):
    value = record.get(column)
    asset = str(record.get("asset_type", "")).strip().lower()
    return ((value is None or value == "N/A")
            and (column in columns.get(asset, set()) or column in columns[SHARED]))


def _is_empty(value) -> bool:
    return value is None or str(value).strip() == ""


def _is_currency(value) -> bool:
    text = str(value)
    return len(text) == 3 and text.isupper() and text.isalpha()


def _to_number(value):
    if _is_empty(value):
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def _compare_values(left, right, operator: str) -> bool:
    left_number = _to_number(left)
    right_number = _to_number(right)
    left_value = left_number if left_number is not None and right_number is not None else str(left)
    right_value = right_number if left_number is not None and right_number is not None else str(right)
    if operator == "<=":
        return left_value <= right_value
    if operator == ">=":
        return left_value >= right_value
    if operator == "<":
        return left_value < right_value
    if operator == ">":
        return left_value > right_value
    return left_value == right_value
