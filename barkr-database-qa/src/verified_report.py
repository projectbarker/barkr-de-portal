from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
from typing import Any, Iterable
from .report_status import normalize_report_statuses


FAIL_STATUSES = {
    "FAIL", "TYPE_ERROR", "MISSING_RECORD", "MISSING_DB_RECORD",
    "ORPHAN_FOREIGN_KEY", "DUPLICATE", "QUERY_ERROR",
}


def write_verified_report(
    output_path: Path,
    source_file: str,
    source_records: Iterable[dict[str, Any]],
    rows: list[dict[str, Any]],
    summary: dict[str, Any],
) -> None:
    """Write a per-source JSON report in the team's human-readable hierarchy."""
    records = list(source_records)
    rows_by_index: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        rows_by_index[int(row.get("record_index") or 0)].append(row)

    report_records = []
    for record_index, source_record in enumerate(records, start=1):
        json_id = source_record.get("ID") or source_record.get("id")
        record_rows = rows_by_index.get(record_index, [])
        source_available = next((bool(row["source_evidence"]["original_json_available"])
            for row in record_rows if row.get("source_evidence") is not None
            and "original_json_available" in row["source_evidence"]), True)
        source_index = next((row["source_evidence"]["original_record_index"] for row in record_rows
                             if (row.get("source_evidence") or {}).get("original_record_index") is not None), record_index)
        table_groups: dict[str, list[dict[str, Any]]] = {}
        for row in record_rows:
            table_groups.setdefault(_table_label(row), []).append(
                _format_check(row, source_record, source_file, record_index)
            )
        report_records.append({
            "record_index": record_index,
            "id": json_id,
            "source_locator": {
                "source_file": source_file,
                "record_index": source_index,
                "json_path": f"$[{source_index - 1}]",
                "search_text": f'"ID": "{json_id}"' if json_id is not None else None,
                "source_record_status": "FOUND" if source_available else "NOT_AVAILABLE",
            },
            "tables": [
                {"table": table_name, "fields": fields}
                for table_name, fields in table_groups.items()
            ],
        })

    status_counts = Counter(str(row.get("status") or "UNKNOWN") for row in rows)
    report = {
        "report_type": "TEAM_VERIFIED_DATABASE_QA",
        "format_version": 1,
        "file": source_file,
        "total_records": len(records),
        "overall_status": summary.get("overall_status", "UNKNOWN"),
        "summary": {
            "total_checks": len(rows),
            "passed_checks": status_counts.get("PASS", 0),
            "failed_checks": sum(count for status, count in status_counts.items() if status in FAIL_STATUSES),
            "status_counts": dict(status_counts),
        },
        "records": report_records,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(normalize_report_statuses(report), indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def _format_check(row: dict[str, Any], source_record: dict[str, Any], source_file: str, record_index: int) -> dict[str, Any]:
    field = row.get("field") or _friendly_check_name(row.get("check_id"))
    category = str(row.get("check_category") or "")
    check: dict[str, Any] = {
        "field": field,
        "check_id": row.get("check_id"),
        "check_category": row.get("check_category"),
    }
    for key in ("price_row_results", "price_business_key", "price_lookup", "foreign_key_evaluation", "verification_scope", "workbook_rule", "evaluation_mode", "formula_inputs", "rule_expected_value"):
        if key in row:
            check[key] = row[key]

    if category == "FOREIGN_KEY_RESOLUTION":
        source_table = row.get("source_table")
        source_column = row.get("source_column")
        referenced_table = row.get("referenced_table")
        referenced_column = row.get("referenced_column")
        referenced_id = row.get("referenced_record_identifier")
        check["corresponding_id_number"] = referenced_id
        resolved_column = row.get("resolved_column")
        resolved_value = row.get("resolved_value")
        check["database_key"] = {
            "table": source_table,
            "column": source_column,
            "value": row.get("foreign_key_value"),
        }
        check["resolved_key"] = {
            "table": referenced_table,
            "column": referenced_column,
            "value": referenced_id,
        }
        check["database_value"] = {
            "table": referenced_table,
            "column": resolved_column,
            "value": resolved_value,
        }
        if "foreign_key_evaluation" in row:
            for key in ("database_key", "resolved_key", "database_value"):
                check[key]["evaluation"] = row["foreign_key_evaluation"]
    else:
        check["database_key"] = {
            "table": row.get("table"),
            "column": row.get("column"),
        }
        check["database_value"] = row.get("actual_value")

    source_value = row.get("expected_value")
    if source_value is None:
        source_value = _source_value(source_record, row.get("field"))
    check["json_source"] = source_value
    evidence = row.get('source_evidence') or {}
    if evidence.get('storage_transformation'):
        check['storage_conversion'] = {key: evidence[key] for key in
                                       ('source_value_missing', 'loading_policy', 'storage_transformation', 'normalized_expected_value')
                                       if key in evidence}
    status = str(row.get("status") or "UNKNOWN")
    check["status"] = status
    if row.get("mapping_status") not in (None, "NOT_APPLICABLE"):
        check["mapping_status"] = row.get("mapping_status")
    if row.get("value_status") not in (None, "NOT_APPLICABLE"):
        check["value_status"] = row.get("value_status")
    check["remarks"] = row.get("message") or row.get("reason") or "No additional remarks."
    json_id = source_record.get("ID") or source_record.get("id")
    source_index = (row.get("source_evidence") or {}).get("original_record_index", record_index)
    check["source_locator"] = {
        "source_file": source_file,
        "record_index": source_index,
        "json_path": f"$[{source_index - 1}]",
        "search_text": f'"ID": "{json_id}"' if json_id is not None else None,
        "source_record_status": "FOUND" if (row.get("source_evidence") or {}).get("original_json_available", True) else "NOT_AVAILABLE",
    }
    return check


def _table_label(row: dict[str, Any]) -> str:
    actual_mapping = row.get("actual_mapping") or {}
    expected_mapping = row.get("expected_mapping") or {}
    candidates = (
        row.get("source_table"),
        actual_mapping.get("table"),
        expected_mapping.get("table"),
        row.get("table"),
    )
    return next((str(value) for value in candidates if value), "Database Checks")


def _source_value(record: dict[str, Any], field: Any) -> Any:
    if not field:
        return None
    if field in record:
        return record[field]
    wanted = str(field).casefold()
    for key, value in record.items():
        if str(key).casefold() == wanted:
            return value
    return None


def _friendly_check_name(check_id: Any) -> str:
    if not check_id:
        return "Database Check"
    return str(check_id).replace("_", " ").replace("-", " ").title()
