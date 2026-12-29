"""Explain original SOT findings and summarize repeated failures without changing rules."""
from __future__ import annotations

import csv
import json
import re
from collections import OrderedDict
from decimal import Decimal, InvalidOperation

from .loader import sot_schema_verifier as verifier
from .loader.source_policy import POLICY_PATH, allowed_source_values

MISSING = object()
DETAIL_FIELDS = ["record_id", "column_name", "failure_type", "actual_value", "actual_type", "expected_value",
                 "message", "suggested_action", "rule_source", "asset_type", "record_number", "status",
                 "rule_id", "category", "record_index", "table_name", "severity"]
SUMMARY_FIELDS = ["failure_type", "column_name", "affected_records", "finding_count", "expected_value",
                  "example_actual_values", "example_record_ids", "example_failure", "suggested_action",
                  "rule_source", "asset_type", "severity", "status"]


def value_at(record, field):
    current = record
    for name, number in re.findall(r"([^.[\]]+)|\[(\d+)\]", field):
        if number:
            if not isinstance(current, list) or int(number) >= len(current):
                return MISSING
            current = current[int(number)]
        else:
            if not isinstance(current, dict) or name not in current:
                return MISSING
            current = current[name]
    return current


def value_type(value):
    if value is MISSING:
        return "missing key"
    return verifier._json_type_name(value)


def display_value(value, actual_type=None):
    if value is MISSING or actual_type == "missing key":
        return "[KEY NOT PRESENT]"
    return json.dumps(value, ensure_ascii=False)


def describe_finding(field, native_key, original_message, record, guide=None, schema_name="PostgreSQL schema", source_policy=None):
    value = value_at(record, field)
    actual_type = value_type(value)
    shown = display_value(value)
    brief = shown if len(shown) <= 180 else shown[:177] + "..."
    asset = str(record.get("asset_type") or (guide.asset_type if guide else "Unknown"))
    definitions = {f.report_key: f for f in guide.fields} if guide else {}
    if guide:
        definitions.update({f.report_key: f for children in guide.children.values() for f in children})
    definition = definitions.get(native_key)
    expected = definition.data_type if definition else "The supplied SOT schema"
    rule_source = f"{guide.source.name}: {native_key}" if guide else "SOT input validation"
    problem, why = "SOT validation failure", original_message
    action = "Review this field against the indicated SOT rule and correct the source data."
    lower = original_message.casefold()

    if "missing required key" in lower:
        problem = "Missing required JSON key"
        expected = f"Key present; datatype: {expected}"
        why = f"The JSON record does not contain '{field}'. The {asset} SOT requires this key."
        action = f"Add '{field}' in the guide's key order. Use null only when the SOT datatype permits it."
        if field in {"creation_year_start", "creation_year_end"} and "year_of_creation" in record:
            why += f" The record has 'year_of_creation' = {display_value(record['year_of_creation'])} instead."
            action = "Map the verified creation year or year range to creation_year_start and creation_year_end. Preserve uncertain or missing years according to the SOT; do not guess."
    elif "unexpected key" in lower:
        problem = "JSON key is not defined in SOT"
        expected = f"Only keys defined in the {asset} SOT"
        why = f"'{field}' is present, but it is not a key defined in the {asset} SOT guide."
        action = "Check the field name and mapping. Rename or remove the key only after confirming the correct SOT destination."
        if field == "year_of_creation":
            action = "Map the verified year or year range into creation_year_start and creation_year_end, then remove year_of_creation from the standardized output."
    elif "duplicate key" in lower:
        problem = "Duplicate JSON key"
        expected = "One occurrence of this key in each JSON object"
        why = f"Duplicate key '{field}': it occurs more than once in a JSON object."
        action = "Resolve the duplicate from the source evidence and retain one verified value."
    elif "out of order" in lower:
        problem = "JSON key is in the wrong order"
        expected = "Key order defined by the SOT CSV"
        why = original_message
        action = "Reorder the JSON keys to match the SOT CSV. This failure concerns key order, not the field's value."
    elif "is not allowed; expected one of:" in original_message:
        allowed = verifier._restriction_values(definition.restriction) if definition else None
        if field == "source_name" and source_policy is not None:
            policy_values = allowed_source_values(source_policy, asset)
            if policy_values is not None:
                allowed = policy_values
                rule_source = f"{POLICY_PATH.name}: {asset}.source_name"
        expected = "Allowed values: " + ", ".join(display_value(v) for v in allowed) if allowed else original_message.split("expected one of:", 1)[1].strip()
        problem = "Source is not in the allowed list" if field == "source_name" else "Value is not in the allowed list"
        why = f"'{field}' is present with value {brief}, but this value is not in the {asset} SOT allowed list."
        action = "Confirm whether this source is approved. Correct a verified naming/mapping error, or update the SOT allowed-source list if this source should be supported." if field == "source_name" else "Use a verified allowed value, or review the SOT option list if this value should be supported."
    elif original_message.startswith("Expected "):
        problem = "JSON datatype does not match SOT"
        why = f"'{field}' contains {brief} as JSON {actual_type}; the SOT requires {expected}."
        action = f"Provide a verified value with datatype {expected}."
        if value is None:
            problem = "Null is not allowed by the SOT datatype"
            action = "Populate a verified value, or review the SOT null policy if a missing value is legitimate."
        elif actual_type == "string" and any(word in expected.casefold() for word in ("integer", "float")):
            action = "Convert verified numeric text to a JSON number without quotation marks. Use null for missing values only if the SOT permits it."
            try:
                numeric = Decimal(value)
                if numeric.is_finite() and ("integer" not in expected.casefold() or numeric == numeric.to_integral_value()):
                    example = str(int(numeric)) if "integer" in expected.casefold() else repr(float(numeric))
                    action += f" Example format for this value: {example}."
            except (InvalidOperation, ValueError, OverflowError):
                pass
        elif actual_type == "integer" and expected.casefold().startswith("float"):
            problem = "Strict float rule rejects an integer"
            why += " The current verifier strictly distinguishes integers from floats."
            action = f"Serialize this numeric value with a decimal point (for example {value}.0), or review the SOT if integer JSON numbers should also be accepted."
    elif original_message.startswith("Review required:"):
        problem = "Missing value needs QA review"
        expected = f"A verified {field}, or QA's decision (Ignore) to load the record without it"
        why = original_message.removeprefix("Review required: ")
        action = (f"Enter the verified {field} in QA Review if the source has it, or Ignore this finding to accept "
                  f"the missing value; the record then loads with {field} empty (the database column must allow NULL).")
    elif "valid calendar date" in lower:
        problem = "Invalid date"
        expected = "A real calendar date in YYYY-MM-DD format"
        why = f"'{field}' contains {brief}, which is not a valid YYYY-MM-DD date."
        action = "Verify the date-field mapping and retrieve the actual date from the source. A sale ID or other identifier cannot be used as a date."
    elif "integer value must be 0 or 1" in lower:
        problem = "Invalid binary flag"
        expected = "JSON integer 0 or 1 (or null when permitted)"
        why = f"'{field}' contains {brief}; this SOT flag accepts only 0 or 1."
        action = "Map the verified flag to integer 0 or 1, following the SOT null policy."
    elif original_message.startswith("Database compatibility:"):
        rule_source = schema_name
        problem = "Value is incompatible with the database column"
        why = original_message.removeprefix("Database compatibility: ")
        expected = "A value accepted by the mapped PostgreSQL column"
        action = "Correct the source value or review the mapped database column. These are offline SQL-schema compatibility checks."
        length = re.search(r"value has (\d+) characters, but (\w+\.\w+) is character varying\((\d+)\)", original_message)
        target = re.search(r"\b([A-Z]\w*\.\w+)\b", original_message)
        if target:
            rule_source += ": " + target[1]
        if length:
            problem = "Text exceeds the database length limit"
            expected = f"At most {length[3]} characters"
            why = f"'{field}' has {int(length[1]):,} characters. {length[2]} permits at most {length[3]}."
            action = "Check whether unrelated scraped text entered this field. Supply the verified field value within the column limit, or review the schema if the longer value is legitimate."
        elif "ISO date or timestamp" in original_message or "timezone information" in original_message:
            problem = "Date is incompatible with the database column"
            expected = "An ISO date/timestamp without timezone information"
            action = "Verify the source date and its mapping. Supply a valid date/timestamp supported by the mapped SQL column."
        elif "valid UUID" in original_message:
            expected = "A valid UUID"
            action = "Retrieve the correct record UUID; do not replace it with an unrelated record ID."
        elif "requires 'yes' or 'no'" in original_message:
            expected = '"yes" or "no" for this mapped flag'
            action = "Use the verified flag value and the SOT's documented default when applicable."
        elif "is NOT NULL" in original_message:
            expected = "A non-null, non-blank value"
            action = "Provide the verified required value or review the schema's null policy."
        elif "integer" in original_message:
            expected = "A whole integer within the PostgreSQL column range"
            action = "Verify the numeric value and SQL range. Do not convert approximate text such as 'circa 1620' into an exact year without a defined rule."
    elif field.startswith("$"):
        problem = "Input or SOT configuration could not be validated"
        expected = "A readable, non-empty JSON record/list and available SOT/SQL files"
        action = "Read the failure reason, fix the indicated input/configuration problem, then rerun SOT."

    return {"failure_type": problem, "actual_type": actual_type, "expected_value": expected,
            "message": why, "suggested_action": action, "rule_source": rule_source, "asset_type": asset}


class FailureSummary:
    def __init__(self, *, ordered_records=False):
        self.groups = OrderedDict()
        self.ordered_records = ordered_records

    def add(self, row):
        field = re.sub(r"\[\d+\]", "[]", row.get("column_name", ""))
        signature = (row.get("asset_type", ""), field, row.get("failure_type", "SOT validation failure"), row.get("expected_value", ""))
        if signature not in self.groups:
            self.groups[signature] = {"asset_type": signature[0], "column_name": field, "failure_type": signature[2],
                "severity": row.get("severity", "ERROR"), "status": row.get("status", "FAIL"),
                "expected_value": signature[3], "finding_count": 0, "_records": set(),
                "_last_record": None, "_record_count": 0,
                "example_record_ids": [], "example_actual_values": [], "example_failure": row.get("message", ""),
                "suggested_action": row.get("suggested_action", "Review the SOT rule."), "rule_source": row.get("rule_source", "")}
        group = self.groups[signature]
        group["finding_count"] += 1
        index = row.get("record_index")
        if index is not None or row.get("record_id") is not None:
            identifier = index if index is not None else row["record_id"]
            if self.ordered_records:
                if identifier != group["_last_record"]:
                    group["_record_count"] += 1
                    group["_last_record"] = identifier
            else:
                group["_records"].add(identifier)
        identifier = row.get("record_id")
        if identifier and len(group["example_record_ids"]) < 5 and identifier not in group["example_record_ids"]:
            group["example_record_ids"].append(identifier)
        shown = display_value(row.get("actual_value"), row.get("actual_type"))
        shown = shown if len(shown) <= 180 else shown[:177] + "..."
        if len(group["example_actual_values"]) < 3 and shown not in group["example_actual_values"]:
            group["example_actual_values"].append(shown)

    def rows(self):
        rows = []
        for group in self.groups.values():
            row = {key: value for key, value in group.items() if not key.startswith("_")}
            row["affected_records"] = group["_record_count"] if self.ordered_records else len(group["_records"])
            rows.append(row)
        return sorted(rows, key=lambda row: (-row["affected_records"], -row["finding_count"], row["column_name"]))


def csv_row(row):
    return {**row, "actual_value": display_value(row.get("actual_value"), row.get("actual_type")),
            "record_number": row["record_index"] + 1 if isinstance(row.get("record_index"), int) else ""}


def summary_csv_row(row):
    return {**row, "example_record_ids": "\n".join(row["example_record_ids"]),
            "example_actual_values": "\n".join(row["example_actual_values"])}


def write_csv(path, rows, fields):
    def safe(value):
        text = str(value if value is not None else "")
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: safe(value) for key, value in row.items() if key in fields})


def write_reports(output, report):
    groups = report.get("failure_summary")
    if groups is None:
        summary = FailureSummary()
        for row in report["issues"]:
            summary.add(row)
        groups = summary.rows()
    report["failure_summary"] = groups
    write_csv(output / "sot_findings.csv", (csv_row(row) for row in report["issues"]), DETAIL_FIELDS)
    write_csv(output / "sot_failure_summary.csv", (summary_csv_row(row) for row in groups), SUMMARY_FIELDS)
    warning_groups = report.get("warning_summary")
    if warning_groups is None:
        warning_summary = FailureSummary()
        for row in report.get("warnings", []):
            warning_summary.add(row)
        warning_groups = warning_summary.rows()
    if warning_groups or (output / "sot_warnings.csv").exists():
        write_csv(output / "sot_warnings.csv", (csv_row(row) for row in report.get("warnings", [])), DETAIL_FIELDS)
        write_csv(output / "sot_warning_summary.csv", (summary_csv_row(row) for row in warning_groups), SUMMARY_FIELDS)
    return groups
