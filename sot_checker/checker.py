"""Portal report adapter around the supplied loader.verify_sot_json implementation."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .loader import sot_schema_verifier as verifier
from .reporting import FailureSummary, describe_finding
from .loader.source_policy import POLICY_PATH, load_source_policy, source_decision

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


def check_sot_json(input_path, output_path, *, project=DEFAULT_PROJECT, database_schema=None):
    """Use the original CSV/SQL verifier and adapt its findings for reports and QA Review.

    `project` selects the downstream QA engine only. The SOT source is always the
    supplied SOT_Guidelines directory, with no fallback to the QA engine's JSON rules.
    """
    source, output = Path(input_path).resolve(), Path(output_path).resolve()
    schema = Path(database_schema).resolve() if database_schema else DEFAULT_SCHEMA
    native = output.with_name(output.stem + "_original_issues.json")
    protected = [GUIDELINES_DIR.resolve(), Path(verifier.__file__).resolve().parent, Path(project).resolve() / "config"]
    for target in (output, native):
        if target in {source, schema} or any(target.is_relative_to(folder) for folder in protected):
            raise ValueError("Report path must not overwrite input, schema, or SOT configuration.")
    report = {"status": "FAIL", "validator": "loader.sot_schema_verifier.verify_sot_json",
              "input_file": str(source), "input_sha256": None, "database_schema": str(schema),
              "guidelines_directory": str(GUIDELINES_DIR), "rules_sha256": {}, "source_policy_sha256": None,
              "checked_at": datetime.now(timezone.utc).isoformat(), "records": 0, "checks": 0,
              "check_unit": "fields_inspected", "issues": [], "warnings": [], "review_records": [],
              "original_report": str(native)}
    # The original function performs only offline verification. Asset DB loaders are never called here.
    issues = verifier.verify_sot_json(source, native, database_schema=schema)
    report["original_issues"] = issues
    payload = None
    schemas = {}
    source_policy = None
    try:
        source_policy = load_source_policy()
        report["source_policy_sha256"] = _hash(POLICY_PATH)
        report["input_sha256"] = _hash(source)
        if schema.is_file():
            report["schema_sha256"] = _hash(schema)
        report["rules_sha256"] = {path.name: _hash(path) for path in sorted(GUIDELINES_DIR.glob("*.csv"))}
        with source.open(encoding="utf-8-sig") as handle:
            payload = json.load(handle, object_pairs_hook=verifier._TrackedDict,
                                parse_constant=verifier._reject_nonstandard_number)
        if not any(issue["problematic_key"] == "$file" for issue in issues):
            schemas = verifier._load_schemas()
    except (OSError, ValueError, TypeError) as exc:
        if not any(issue["problematic_key"] == "$file" for issue in issues):
            report["issues"].append({"table_name": source.stem, "record_index": None, "record_id": None,
                "column_name": "$file", "rule_id": "SOT-INPUT", "rule_name": "SOT report coverage",
                "category": "SOT", "severity": "ERROR", "status": "FAIL", "actual_value": None,
                "expected_value": "Readable input and guidelines", "message": f"Unable to prepare SOT evidence: {exc}", "editable": False})

    records = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
    by_id = {}
    for index, record in enumerate(records):
        report["records"] += 1
        if not isinstance(record, dict):
            continue
        native_id = str(verifier._affected_id(record, index))
        portal_id = next((str(v) for k, v in record.items() if _key(k) == "id"), native_id)
        by_id.setdefault(native_id, []).append((index, record, portal_id))
        guide = schemas.get(str(record.get("asset_type", "")).casefold())
        decision = source_decision(source_policy, record.get("asset_type"), record.get("source_name")) if source_policy and guide else None
        if decision and decision["legacy"]:
            current = decision["current_name"]
            report["warnings"].append({"table_name": source.stem, "record_index": index, "record_id": portal_id,
                "column_name": "source_name", "rule_id": "SOT-SOURCE-LEGACY", "category": "SOURCE_NAME",
                "severity": "WARNING", "status": "WARNING", "actual_value": record["source_name"], "actual_type": "string",
                "asset_type": guide.asset_type, "failure_type": "Accepted historical source name",
                "expected_value": f"Current name: {current}. Historical name accepted with a warning.",
                "message": f"source_name '{record['source_name']}' is accepted as '{current}'. This historical name does not block database QA; other SOT errors still block the pipeline.",
                "suggested_action": f"Review the source naming and use {current} for new standardized records. No change is required to pass this source rule.",
                "rule_source": f"{POLICY_PATH.name}: {guide.asset_type}.source_name / legacy_aliases", "editable": False})
        checked = [field.key for field in guide.fields if field.key in record] if guide else []
        report["checks"] += len(checked)
        if guide:
            report["checks"] += sum(sum(field.key in item for field in children)
                for key, children in guide.children.items() for item in (record.get(key) if isinstance(record.get(key), list) else [])
                if isinstance(item, dict))
        normalized = {_key(k): v for k, v in record.items()}
        fingerprint = hashlib.sha256(json.dumps(normalized, sort_keys=True, ensure_ascii=True, default=str).encode()).hexdigest()
        report["review_records"].append({"table": source.stem, "recordId": portal_id,
                                          "fingerprint": fingerprint, "checkedFields": [_key(k) for k in checked]})

    for issue in issues:
        key, message = issue["problematic_key"], issue["issue"]
        field = _field_path(key, message)
        matches = []
        for identifier in issue["affected_ids"]:
            matches.extend(by_id.get(identifier, [(None, {}, identifier)]))
        if not matches:
            matches = [(None, {}, None)]
        for index, record, identifier in matches:
            structural = _structural(message)
            row = {"table_name": source.stem, "record_index": index,
                "record_id": identifier, "column_name": field, "rule_id": "SOT-STRUCTURE" if structural else "SOT-VALUE",
                "native_key": key, "native_issue": message,
                "rule_name": "Original CSV SOT and database compatibility", "category": "STRUCTURE" if structural else "SOT",
                "severity": "ERROR", "status": "FAIL", "actual_value": _value(record, field),
                "expected_value": message, "message": message, "editable": not structural and not key.startswith("$"),
                "edit_reason": "Correct JSON keys/order in the source and upload it again." if structural else ""}
            guide = schemas.get(str(record.get("asset_type", "")).casefold())
            row.update(describe_finding(field, key, message, record, guide, schema.name, source_policy))
            report["issues"].append(row)

    # The original function permits an empty list. A pipeline with no records must not trigger QA.
    if isinstance(payload, list) and not payload and not report["issues"]:
        report["issues"].append({"table_name": source.stem, "record_index": None, "record_id": None,
            "column_name": "$root", "rule_id": "SOT-EMPTY", "rule_name": "Non-empty pipeline input",
            "category": "STRUCTURE", "severity": "ERROR", "status": "FAIL", "actual_value": [],
            "expected_value": "At least one record", "message": "No records were supplied; automated QA cannot run.", "editable": False})
    report["status"] = "FAIL" if report["issues"] else "WARNING" if report["warnings"] else "PASS"
    summary = FailureSummary()
    for row in report["issues"]:
        summary.add(row)
    report["failure_summary"] = summary.rows()
    warning_summary = FailureSummary()
    for row in report["warnings"]:
        warning_summary.add(row)
    report["warning_summary"] = warning_summary.rows()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return report


def verify_sot_json(input_json_path, output_json_path=None, *, database_schema=None, project=DEFAULT_PROJECT):
    """Compatibility entry point preserving the original consolidated issue-list format."""
    return verifier.verify_sot_json(input_json_path, output_json_path, database_schema=database_schema or DEFAULT_SCHEMA)
