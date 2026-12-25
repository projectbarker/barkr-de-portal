"""Portal report adapter around the supplied loader.verify_sot_json implementation."""
from __future__ import annotations

import hashlib
import json
import re
import csv
from time import monotonic
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .loader import sot_schema_verifier as verifier
from .reporting import FailureSummary, describe_finding
from .loader.source_policy import POLICY_PATH, load_source_policy, source_decision
from .loader.json_stream import InvalidRoot, iter_json_records
from .streaming import JoinedRows, MappedRows, NativeIssues, RowWriter, mark_completed_spills, write_json

WORKSPACE = Path(__file__).resolve().parents[1]
DEFAULT_PROJECT = WORKSPACE / "barkr-database-qa"
GUIDELINES_DIR = Path(__file__).resolve().parent / "SOT_Guidelines"
DEFAULT_SCHEMA = GUIDELINES_DIR / "barkr-unified-db-dev.sql"


def _key(value):
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value))
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(input_path, *, database_schema=None):
    """Hash everything an SOT verdict depends on: the source, every guideline file, the schema and the checker code.

    A saved verdict may be reused (the portal's resume) only while this is unchanged.
    """
    schema = Path(database_schema).resolve() if database_schema else DEFAULT_SCHEMA
    package = Path(__file__).resolve().parent
    code = hashlib.sha256()
    for path in sorted([*package.glob("*.py"), *(package / "loader").glob("*.py")]):
        code.update(f"{path.relative_to(package).as_posix()}:{_hash(path)}\n".encode())
    return {"input_sha256": _hash(Path(input_path).resolve()),
            "guidelines_sha256": {path.relative_to(GUIDELINES_DIR).as_posix(): _hash(path)
                                  for path in sorted(GUIDELINES_DIR.rglob("*")) if path.is_file()},
            "schema_sha256": _hash(schema) if schema.is_file() else None,
            "checker_sha256": code.hexdigest()}


def _field_path(key, message):
    # The native report identifies a child by name and puts its list index in the message.
    nested = re.fullmatch(r"([^\[\]]+)\[([^\[\]]+)\]", key)
    index = re.search(r"[Ii]n list item (\d+)", message)
    if nested and index:
        return f"{nested[1]}[{index[1]}].{nested[2]}"
    return key


def _value(record, field):
    current = record
    for name, number in re.findall(r"([^.[\]]+)|\[(\d+)\]", field):
        if number:
            if not isinstance(current, list) or int(number) >= len(current):
                return None
            current = current[int(number)]
        else:
            if not isinstance(current, dict) or name not in current:
                return None
            current = current[name]
    return current


def _structural(message):
    return any(text in message.casefold() for text in (
        "missing required key", "unexpected key", "out of order", "duplicate key"))


def check_sot_json(input_path, output_path, *, project=DEFAULT_PROJECT, database_schema=None,
                   accepted_columns=None, progress=None):
    """Validate every record once, applying reviewed columns before retaining rows.

    Rules and raw grouped evidence are unchanged. Large detail arrays are backed
    by disk sequences; callers should iterate them or use streaming.write_json.
    The listing selection still applies only after the complete SOT gate passes.
    """
    source, output = Path(input_path).resolve(), Path(output_path).resolve()
    schema = Path(database_schema).resolve() if database_schema else DEFAULT_SCHEMA
    native = output.with_name(output.stem + "_original_issues.json")
    protected = [GUIDELINES_DIR.resolve(), Path(verifier.__file__).resolve().parent,
                 Path(project).resolve() / "config"]
    for target in (output, native):
        if target in {source, schema} or any(target.is_relative_to(folder) for folder in protected):
            raise ValueError("Report path must not overwrite input, schema, or SOT configuration.")
    accepted = {field for field in (accepted_columns or ()) if field.strip() and not field.startswith("$")}
    folder = output.parent / (".sot-rows-" + uuid4().hex)
    writers = {name: RowWriter(folder, name) for name in ("issues", "ignored_issues", "warnings", "review_records")}
    report = {"status": "FAIL", "validator": "loader.sot_schema_verifier.verify_sot_json",
              "input_file": str(source), "input_sha256": None, "database_schema": str(schema),
              "guidelines_directory": str(GUIDELINES_DIR), "rules_sha256": {}, "source_policy_sha256": None,
              "checked_at": datetime.now(timezone.utc).isoformat(), "records": 0, "checks": 0,
              "check_unit": "fields_inspected", "original_report": str(native)}
    failures, warnings = FailureSummary(ordered_records=True), FailureSummary(ordered_records=True)
    raw_failures = FailureSummary(ordered_records=True)
    applied_fields = set()
    original = NativeIssues()
    decisions = None
    last_progress = monotonic()

    def report_progress(*, complete=False):
        nonlocal last_progress
        if progress is not None and (complete or (report["records"] % 250 == 0 and monotonic() - last_progress >= 2)):
            progress(report["records"], report["records"] if complete else None)
            last_progress = monotonic()

    def finding(issue, index=None, record=None, identifier=None, guide=None):
        record = record or {}
        key, message = issue["problematic_key"], issue["issue"]
        field = _field_path(key, message)
        structural = _structural(message)
        row = {"table_name": source.stem, "record_index": index, "record_id": identifier,
               "column_name": field, "rule_id": "SOT-STRUCTURE" if structural else "SOT-VALUE",
               "native_key": key, "native_issue": message,
               "rule_name": "Original CSV SOT and database compatibility",
               "category": "STRUCTURE" if structural else "SOT", "severity": "ERROR", "status": "FAIL",
               "actual_value": _value(record, field), "expected_value": message, "message": message,
               "editable": not structural and not key.startswith("$"),
               "edit_reason": "Correct JSON keys/order in the source and upload it again." if structural else ""}
        row.update(describe_finding(field, key, message, record, guide, schema.name, source_policy))
        raw_failures.add(row)
        if key in accepted and not key.startswith("$"):
            row.update(status="IGNORED", severity="INFO")
            writers["ignored_issues"].append(row)
            applied_fields.add(key)
        else:
            writers["issues"].append(row)
            failures.add(row)

    source_policy = None
    try:
        try:
            if progress is not None:
                progress(0, None)
            source_policy = load_source_policy()
            report["source_policy_sha256"] = _hash(POLICY_PATH)
            report["input_sha256"] = _hash(source)
            if schema.is_file():
                report["schema_sha256"] = _hash(schema)
            report["rules_sha256"] = {path.name: _hash(path) for path in sorted(GUIDELINES_DIR.glob("*.csv"))}
            schemas = verifier._load_schemas()
            database = verifier.load_database_schema(schema)
            with source.open(encoding="utf-8-sig") as handle:
                records = iter_json_records(handle, object_pairs_hook=verifier._TrackedDict,
                                            parse_constant=verifier._reject_nonstandard_number)
                for index, record in enumerate(records):
                    report["records"] += 1
                    if not isinstance(record, dict):
                        issue = verifier._issue("$record", f"Record at index {index} must be a dictionary; found {verifier._json_type_name(record)}.", f"record_index:{index}")
                        original.add(issue)
                        finding(issue, identifier=f"record_index:{index}")
                        report_progress()
                        continue
                    native_id = str(verifier._affected_id(record, index))
                    portal_id = next((str(v) for k, v in record.items() if _key(k) == "id"), native_id)
                    guide = schemas.get(str(record.get("asset_type", "")).casefold())
                    decision = source_decision(source_policy, record.get("asset_type"), record.get("source_name")) if guide else None
                    if decision and decision["legacy"]:
                        current = decision["current_name"]
                        warning = {"table_name": source.stem, "record_index": index, "record_id": portal_id,
                            "column_name": "source_name", "rule_id": "SOT-SOURCE-LEGACY", "category": "SOURCE_NAME",
                            "severity": "WARNING", "status": "WARNING", "actual_value": record["source_name"], "actual_type": "string",
                            "asset_type": guide.asset_type, "failure_type": "Accepted historical source name",
                            "expected_value": f"Current name: {current}. Historical name accepted with a warning.",
                            "message": f"source_name '{record['source_name']}' is accepted as '{current}'. This historical name does not block database QA; other SOT errors still block the pipeline.",
                            "suggested_action": f"Review the source naming and use {current} for new standardized records. No change is required to pass this source rule.",
                            "rule_source": f"{POLICY_PATH.name}: {guide.asset_type}.source_name / legacy_aliases", "editable": False}
                        writers["warnings"].append(warning)
                        warnings.add(warning)
                    checked = [field.key for field in guide.fields if field.key in record] if guide else []
                    report["checks"] += len(checked)
                    if guide:
                        report["checks"] += sum(sum(field.key in item for field in children)
                            for key, children in guide.children.items()
                            for item in (record.get(key) if isinstance(record.get(key), list) else []) if isinstance(item, dict))
                    normalized = {_key(k): v for k, v in record.items()}
                    digest = hashlib.sha256(json.dumps(normalized, sort_keys=True, ensure_ascii=True, default=str).encode()).hexdigest()
                    writers["review_records"].append({"table": source.stem, "recordId": portal_id,
                                                       "fingerprint": digest, "checkedFields": [_key(k) for k in checked]})
                    seen = set()
                    for issue in verifier._validate_record(record, index, schemas, database, source_policy):
                        signature = issue["problematic_key"], issue["issue"]
                        if signature in seen:
                            continue
                        seen.add(signature)
                        original.add(issue)
                        finding(issue, index, record, portal_id, guide)
                    report_progress()
            report_progress(complete=True)
        except (OSError, UnicodeError, csv.Error, ValueError, TypeError) as exc:
            # No partial verdict may pass when a later record or delimiter is invalid.
            original.clear()
            for writer in writers.values():
                writer.clear()
            failures, warnings = FailureSummary(ordered_records=True), FailureSummary(ordered_records=True)
            raw_failures = FailureSummary(ordered_records=True)
            applied_fields.clear()
            report.update(records=0, checks=0)
            issue = verifier._issue("$root" if isinstance(exc, InvalidRoot) else "$file",
                                    str(exc) if isinstance(exc, InvalidRoot) else f"Unable to validate input: {exc}", None)
            original.add(issue)
            finding(issue)
        if not report["records"] and not writers["issues"].count:
            row = {"table_name": source.stem, "record_index": None, "record_id": None,
                "column_name": "$root", "rule_id": "SOT-EMPTY", "rule_name": "Non-empty pipeline input",
                "category": "STRUCTURE", "severity": "ERROR", "status": "FAIL", "actual_value": [],
                "expected_value": "At least one record", "message": "No records were supplied; automated QA cannot run.", "editable": False}
            writers["issues"].append(row)
            failures.add(row)
            raw_failures.add(row)
        decisions = RowWriter(folder, "applied_ignores")
        if accepted_columns is not None:
            for field, message in original.signatures():
                if field in applied_fields:
                    decisions.append({"problematic_key": field, "issue": message})
        applied = decisions.finish()
        report.update({name: writer.finish() for name, writer in writers.items()})
        report["original_issues"] = original.save(native)
        report["failure_summary"] = failures.rows()
        report["warning_summary"] = warnings.rows()
        report["status"] = "FAIL" if report["issues"] else "WARNING" if report["warnings"] else "PASS"
        # Keep raw evidence in the pre-existing report format. Accepted details
        # are only reclassified in the effective verdict and derived CSVs.
        raw = {**report, "issues": JoinedRows(report["issues"], MappedRows(report["ignored_issues"],
                                                        lambda row: {**row, "status": "FAIL", "severity": "ERROR"}))}
        raw.pop("ignored_issues")
        raw["failure_summary"] = raw_failures.rows()
        if report["ignored_issues"]:
            raw["status"] = "FAIL"
        write_json(output, raw)
        mark_completed_spills(folder, output)
        if accepted_columns is not None:
            report.update(ignored_count=len(report["ignored_issues"]), ignored_groups=len(applied),
                          ignored_columns=sorted(applied_fields), applied_ignores=applied)
        elif not report["ignored_issues"]:
            report.pop("ignored_issues")
        return report
    finally:
        original.close()
        if decisions is not None and decisions.handle is not None:
            decisions.handle.close()
        for writer in writers.values():
            if writer.handle is not None:
                writer.handle.close()


def verify_sot_json(input_json_path, output_json_path=None, *, database_schema=None, project=DEFAULT_PROJECT):
    """Compatibility entry point preserving the original consolidated issue-list format."""
    return verifier.verify_sot_json(input_json_path, output_json_path, database_schema=database_schema or DEFAULT_SCHEMA)
