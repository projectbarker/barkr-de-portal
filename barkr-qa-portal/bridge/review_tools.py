"""Build an editable index of failed JSON fields and materialize reviewed copies."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalized(value):
    return _normalized_text(str(value))


@lru_cache(maxsize=4096)
def _normalized_text(value):
    # Millions of findings reuse the same column names. Cache names only,
    # with a bound, rather than walking their characters for every lookup.
    from src.file_source import _normalize_column_name
    return _normalize_column_name(value)


def records(payload, stem, mode):
    if isinstance(payload, list):
        yield from ((stem, [index], record) for index, record in enumerate(payload) if isinstance(record, dict))
    elif isinstance(payload, dict):
        for key in (("records", "data") if mode == "check" else ("records", "data", "items", "rows")):
            if isinstance(payload.get(key), list):
                yield from ((stem, [key, index], record) for index, record in enumerate(payload[key]) if isinstance(record, dict))
                return
        if mode == "input":
            tables = [(key, value) for key, value in payload.items() if isinstance(value, list) and all(isinstance(item, dict) for item in value)]
            if tables:
                for key, values in tables:
                    yield from ((normalized(key), [key, index], record) for index, record in enumerate(values))
                return
        yield stem, [], payload


def record_id(record):
    values = {normalized(key): value for key, value in record.items()}
    for key in ("id", "uuid", "record_id", "lot_number", "lot_url"):
        value = values.get(key)
        if value is not None and str(value).strip():
            return str(value)
    return None


def fingerprint(record):
    values = {normalized(key): value for key, value in record.items()}
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=True, default=str).encode()).hexdigest()


def file_check_records(source, execution, rules):
    """Record check coverage without running a validator twice or inferring new rules."""
    from src.file_qa_engine import _record_id, _legacy_table_mappings
    from src.sot_validator import mappings_for_source_record
    from src.validators.common import configured_required_fields, column_rule_config
    from src.validators.range import _needs_non_negative, _needs_positive
    result = []
    validators = set(execution.validators_run) if not execution.validator_errors else set()
    for name, table in source.schema.items():
        for record in source.records_for(name):
            checked = set()
            if "null_validation" in validators:
                checked.update(column for column, info in table.columns.items() if info.data_type == "text")
            if "required_fields" in validators:
                checked.update(column for column in configured_required_fields(rules, name) if column in table.columns)
            if "datatype_validation" in validators:
                mappings = mappings_for_source_record(rules, record) or _legacy_table_mappings(rules, name, table.columns)
                checked.update(mapping.normalized_json_key for mapping in mappings if mapping.normalized_json_key in table.columns)
            for column, info in table.columns.items():
                value = record.get(column)
                config = column_rule_config(rules, name, column)
                if "format_validation" in validators and value is not None and (config.get("allowed_values") or "currency_code" in config.get("rules", []) or column == "currency_code"):
                    checked.add(column)
                if "url_validation" in validators and value not in (None, "") and info.data_type == "text" and ("url" in column.lower() or "url" in config.get("rules", [])):
                    checked.add(column)
                if "range_validation" in validators and info.data_type in {"integer", "bigint", "numeric", "double precision"} and value is not None and (_needs_non_negative(rules, name, column) or _needs_positive(rules, name, column) or "year" in column.lower() or column in {"artist_birth", "artist_death"}):
                    checked.add(column)
            result.append({"table": name, "recordId": _record_id(table, record), "fingerprint": fingerprint(record), "checkedFields": sorted(checked)})
    return result


def resolve_field(record, field, mode):
    if not isinstance(field, str) or not re.fullmatch(r"[\w -]+(?:\[\d+\]|\.[\w -]+)*", field):
        return None
    tokens = re.findall(r"([^.[\]]+)|\[(\d+)\]", field)
    current = record
    pointer = []
    aliases = {"auction_house": "source_name", "auction_title": "sale_title", "auction_url": "sale_url", "lot_number": "asset_number", "lot_url": "asset_url"}
    for index, (key, array_index) in enumerate(tokens):
        last = index == len(tokens) - 1
        if array_index:
            number = int(array_index)
            if not isinstance(current, list) or number >= len(current):
                return None
            pointer.append(number)
            current = current[number]
        else:
            if not isinstance(current, dict):
                return None
            wanted = normalized(key)
            matches = [candidate for candidate in current if normalized(candidate) == wanted]
            if not matches and mode == "check" and wanted in aliases:
                matches = [candidate for candidate in current if normalized(candidate) == aliases[wanted]]
            if len(matches) != 1:
                if not matches and last and mode == "input":
                    return pointer + [key], None, True
                return None
            pointer.append(matches[0])
            current = current[matches[0]]
    return pointer, current, False


def iter_records(contexts, failed_rows, evidence, mode, asset, limit):
    """Full source rows with explicit pass/fail coverage; unknown checks stay neutral."""
    import copy
    from collections import deque
    if mode == "database":
        grouped = {}
        for index, check in enumerate(evidence.get("rows", [])):
            identifier = str(check.get("json_id") or "Unresolved")
            group = grouped.setdefault(identifier, {"id": "database-" + hashlib.sha256(identifier.encode()).hexdigest()[:24], "recordId": identifier, "rowNumber": len(grouped) + 1, "table": "Database", "status": "PASSED", "failedCount": 0, "passedCount": 0, "fields": []})
            status = "PASSED" if str(check.get("status")).upper() in {"PASS", "PASSED"} else "FAILED"
            group["fields"].append({"id": f"database-{index}", "recordId": identifier, "table": check.get("table", ""), "field": check.get("field") or check.get("column") or "Record",
                                    "originalValue": None, "actualValue": check.get("actual_value", check.get("actual")), "expectedValue": check.get("expected_value", check.get("expected")),
                                    "reason": str(check.get("reason") or check.get("message") or "") if status == "FAILED" else "", "checks": [], "editable": False, "editReason": "Database-only finding", "pointer": None, "originalMissing": False, "status": status})
            group["failedCount" if status == "FAILED" else "passedCount"] += 1
            if status == "FAILED":
                group["status"] = "FAILED"
        yield from grouped.values()
        return
    by_pointer = {json.dumps(row["pointer"]): row for row in failed_rows if row["pointer"] is not None}
    attached = set()
    trace = evidence.get("review_records")
    trace_pool = {}
    for entry in trace or []:
        trace_pool.setdefault((entry["table"].casefold(), entry["fingerprint"]), deque()).append(entry)
    legacy_null = "null_validation" in evidence.get("validators", []) and not evidence.get("summary", {}).get("validator_errors")
    checks = evidence.get("rows", []) if mode != "input" else []
    checks_by_id = {}
    for check in checks:
        checks_by_id.setdefault(str(check.get("json_id")), []).append(check)
    context_paths = {tuple(path) for _, path, _ in contexts}
    failures_by_path = {}
    unresolved_by_id = {}
    for finding in failed_rows:
        pointer = finding["pointer"]
        if pointer is not None:
            for length in range(len(pointer) - 1, -1, -1):
                parent = tuple(pointer[:length])
                if parent in context_paths:
                    failures_by_path.setdefault(parent, []).append(finding)
                    break
        else:
            unresolved_by_id.setdefault((finding["table"].casefold() if mode == "input" else "", str(finding["recordId"])), []).append(finding)
    remaining = limit
    for number, (table, path, record) in enumerate(contexts, 1):
        identifier = record_id(record)
        values = {normalized(key): value for key, value in record.items()}
        if mode == "input" and trace is not None:
            pool = trace_pool.get((table.casefold(), fingerprint(record)), [])
            if not pool:
                continue
            entry = pool.popleft()
            checked = set(entry["checkedFields"])
        else:
            related = checks_by_id.get(str(identifier), [])
            if mode == "check" and checks and not related:
                continue
            if mode == "input" and asset != "all" and str(values.get("asset_type", asset)).lower() != asset:
                continue
            if remaining is not None and not (mode == "check" and checks):
                if remaining <= 0:
                    continue
                remaining -= 1
            checked = {normalized(key) for key, value in record.items() if isinstance(value, str)} if mode == "input" and legacy_null else set()
        related = checks_by_id.get(str(identifier), [])
        record_failures = failures_by_path.get(tuple(path), []) + unresolved_by_id.get((table.casefold() if mode == "input" else "", str(identifier)), [])
        if mode == "check" and checks and not related:
            continue
        passed = {}
        derived = []
        for check in related:
            if str(check.get("status")).upper() in {"PASS", "PASSED"}:
                # Failed checks already have their source pointers in failed_rows.
                # Resolve only the passing checks used for positive coverage here.
                resolved = resolve_field(record, check.get("field"), mode)
                if resolved is not None:
                    passed[json.dumps(path + resolved[0])] = check
                elif check.get("field"):
                    derived.append(check)
        fields = []
        for key, value in record.items():
            location = path + [key]
            identity = json.dumps(location)
            if identity in by_pointer:
                field = copy.deepcopy(by_pointer[identity])
                field["status"] = "FAILED"
                attached.add(field["id"])
            else:
                positive = passed.get(identity)
                field = {"id": "value-" + hashlib.sha256(identity.encode()).hexdigest()[:24], "recordId": str(identifier or f"Row {number}"), "table": table,
                         "field": key, "originalValue": value, "actualValue": positive.get("actual_value", positive.get("actual")) if positive else value if mode == "input" else None,
                         "expectedValue": positive.get("expected_value", positive.get("expected")) if positive else None, "reason": "", "checks": [],
                         "editable": False, "editReason": "", "pointer": None, "originalMissing": False,
                         "status": "PASSED" if normalized(key) in checked or positive else "NOT_CHECKED"}
            field["sourceColumn"] = key
            nested = [row for row in record_failures if row["pointer"] is not None and len(row["pointer"]) > len(location) and row["pointer"][:len(location)] == location]
            if nested:
                field["status"] = "FAILED"
                field["reason"] = "Contains a failed value: " + ", ".join(str(row["field"]) for row in nested)
            fields.append(field)
        for finding in record_failures:
            belongs = finding["pointer"] is not None and finding["pointer"][:len(path)] == path and (len(path) > 0 or str(finding["recordId"]) == str(identifier))
            if finding["pointer"] is None:
                belongs = str(finding["recordId"]) == str(identifier) and (mode != "input" or finding["table"].casefold() == table.casefold())
            if belongs and finding["id"] not in attached:
                field = copy.deepcopy(finding)
                field["status"] = "FAILED"
                fields.append(field)
                attached.add(field["id"])
        for index, check in enumerate(derived):
            fields.append({"id": f"check-{number}-{index}", "recordId": str(identifier), "table": check.get("table", table), "field": check.get("field"),
                           "originalValue": None, "actualValue": check.get("actual_value", check.get("actual")), "expectedValue": check.get("expected_value", check.get("expected")),
                           "reason": "", "checks": [], "editable": False, "editReason": "", "pointer": None, "originalMissing": False, "status": "PASSED"})
        failed = sum(field["status"] == "FAILED" for field in fields)
        passed_count = sum(field["status"] == "PASSED" for field in fields)
        yield {"id": hashlib.sha256(json.dumps(path).encode()).hexdigest()[:24], "recordId": str(identifier or f"Row {number}"), "rowNumber": number,
               "table": table, "status": "FAILED" if failed else "PASSED" if passed_count else "NOT_CHECKED", "failedCount": failed, "passedCount": passed_count, "fields": fields}
    for finding in failed_rows:
        if finding["id"] not in attached:
            field = copy.deepcopy(finding)
            field["status"] = "FAILED"
            yield {"id": "unresolved-" + finding["id"], "recordId": finding["recordId"], "rowNumber": None, "table": finding["table"], "status": "FAILED", "failedCount": 1, "passedCount": 0, "fields": [field]}


def build_records(contexts, failed_rows, evidence, mode, asset, limit):
    return list(iter_records(contexts, failed_rows, evidence, mode, asset, limit))


def original_findings(path):
    """Stream one original finding at a time, including its bounded ID group."""
    decoder = json.JSONDecoder()
    with Path(path).open(encoding="utf-8-sig") as handle:
        buffer, started, ended = "", False, False
        while True:
            buffer = buffer.lstrip()
            if not started:
                if not buffer:
                    buffer = handle.read(65536)
                    if not buffer: raise ValueError("Incomplete original report")
                    continue
                if buffer[0] != "[": raise ValueError("Original report must be an array")
                buffer, started = buffer[1:], True
                continue
            buffer = buffer.lstrip()
            if buffer.startswith(","): buffer = buffer[1:].lstrip()
            if buffer.startswith("]"): return
            try:
                value, offset = decoder.raw_decode(buffer)
            except ValueError:
                chunk = handle.read(65536)
                if not chunk: raise ValueError("Incomplete original report") from None
                buffer += chunk
                continue
            yield value
            buffer = buffer[offset:]


def attach_native_origins(failures, contexts, evidence):
    """Upgrade older evidence in memory, without rewriting source reports."""
    native = Path(evidence).with_name("sot_report_original_issues.json")
    if not native.is_file() or all(row.get("native_key") is not None for row in failures): return
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from sot_checker.checker import _field_path
    from sot_checker.loader import sot_schema_verifier as verifier
    from sot_checker.reporting import describe_finding
    from sot_checker.loader.source_policy import load_source_policy
    by_position = {}
    for row in failures:
        by_position.setdefault((row.get("record_index"), row.get("column_name", row.get("field"))), []).append(row)
    source_rows = {}
    for index, (_, pointer, record) in enumerate(contexts):
        position = pointer[0] if pointer and isinstance(pointer[0], int) else index
        source_rows.setdefault(str(verifier._affected_id(record, position)), []).append((position, record))
    schemas, policy = None, None
    for finding in original_findings(native):
        field = _field_path(finding["problematic_key"], finding["issue"])
        records = [item for identifier in finding["affected_ids"] for item in source_rows.get(str(identifier), [(None, {})])] or [(None, {})]
        for position, record in records:
            candidates = [row for row in by_position.get((position, field), []) if row.get("native_key") is None]
            if not candidates: continue
            if len(candidates) > 1:
                if schemas is None:
                    schemas = verifier._load_schemas(); policy = load_source_policy()
                guide = schemas.get(str(record.get("asset_type", "")).casefold())
                description = describe_finding(field, finding["problematic_key"], finding["issue"], record, guide, "barkr-unified-db-dev.sql", policy)
                candidates = [row for row in candidates if row.get("message") in (description["message"], finding["issue"], finding["issue"].removeprefix("Database compatibility: "))]
            if candidates:
                candidates[0]["native_key"], candidates[0]["native_issue"] = finding["problematic_key"], finding["issue"]


def prepare(source, evidence, mode, output, asset="all", limit=None, *, stream=False):
    data = json.loads(Path(evidence).read_text(encoding="utf-8")) if Path(evidence).is_file() else {}
    findings = data.get("issues", data.get("rows", []))
    failures = [row for row in findings if str(row.get("status", "")).upper() not in {"PASS", "PASSED"}]
    payload = None
    index = {}
    contexts = []
    if source is not None:
        with Path(source).open(encoding="utf-8-sig") as handle:
            payload = json.load(handle)
        for table, pointer, record in records(payload, Path(source).stem, mode):
            contexts.append((table, pointer, record))
            identifier = record_id(record)
            if identifier is not None:
                index.setdefault((table.casefold() if mode == "input" else "", identifier), []).append((pointer, record))
    attach_native_origins(failures, contexts, evidence)
    rows = []
    by_pointer = {}
    for number, issue in enumerate(failures):
        identifier = issue.get("record_id", issue.get("json_id"))
        field = (issue.get("source_json_key") or issue.get("column_name")) if mode == "input" else issue.get("field")
        table = str(issue.get("table_name", issue.get("table")) or "")
        candidates = index.get((table.casefold() if mode == "input" else "", str(identifier)), [])
        resolved = resolve_field(candidates[0][1], field, mode) if len(candidates) == 1 and issue.get("editable", True) else None
        editable = resolved is not None and source is not None
        pointer = candidates[0][0] + resolved[0] if editable else None
        identity = json.dumps(pointer, ensure_ascii=True) if editable else f"uneditable:{number}"
        reason = str(issue.get("message") or issue.get("reason") or "QA check failed")
        expected = issue.get("expected_value", issue.get("expected"))
        actual = issue.get("actual_value", issue.get("actual"))
        if editable and identity in by_pointer:
            existing = by_pointer[identity]
            existing["checks"].append({"rule": issue.get("rule_id", issue.get("check_id")), "reason": reason, "expected": expected, "nativeKey": issue.get("native_key"), "nativeIssue": issue.get("native_issue")})
            continue
        row = {"id": hashlib.sha256(identity.encode()).hexdigest()[:24], "recordId": str(identifier or "Unresolved"), "table": table,
               "field": field or issue.get("column") or "Record", "originalValue": resolved[1] if editable else actual,
               "actualValue": actual, "expectedValue": expected, "reason": reason, "severity": issue.get("severity", "ERROR"),
               "editable": editable, "pointer": pointer, "originalMissing": resolved[2] if editable else False,
               "checks": [{"rule": issue.get("rule_id", issue.get("check_id")), "reason": reason, "expected": expected, "nativeKey": issue.get("native_key"), "nativeIssue": issue.get("native_issue")}],
               "editReason": "" if editable else issue.get("edit_reason") or ("Database-only finding" if source is None else "No unique source field could be resolved")}
        rows.append(row)
        if editable:
            by_pointer[identity] = row
    result = {"formatVersion": 3, "sourceHash": file_hash(source) if source is not None else None, "findingCount": len(failures), "rows": rows}
    if not stream:
        result["records"] = build_records(contexts, rows, data, mode, asset, limit)
    target = Path(output)
    temporary = target.with_suffix(".json.tmp")
    try:
        with temporary.open("w", encoding="utf-8", buffering=1024 * 1024) as handle:
            if stream:
                # Keep one expanded source row in memory, rather than millions
                # of field dictionaries plus a second giant serialized string.
                handle.write("{")
                for key, value in result.items():
                    json.dump(key, handle); handle.write(":")
                    if key == "rows":
                        handle.write("[")
                        separator = ""
                        for row in value:
                            handle.write(separator)
                            handle.write(json.dumps(row, ensure_ascii=False, default=str, separators=(",", ":")))
                            separator = ","
                        handle.write("]")
                    else:
                        json.dump(value, handle, ensure_ascii=False, default=str, separators=(",", ":"))
                    handle.write(",")
                handle.write('"records":[')
                separator = ""
                for record in iter_records(contexts, rows, data, mode, asset, limit):
                    handle.write(separator)
                    handle.write(json.dumps(record, ensure_ascii=False, default=str, separators=(",", ":")))
                    separator = ","
                handle.write("]}")
            else:
                json.dump(result, handle, ensure_ascii=False, default=str)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return result


def prepare_origins(source, evidence, mode, output):
    """Upgrade legacy check provenance without rebuilding or serializing full source rows."""
    data = json.loads(Path(evidence).read_text(encoding="utf-8")) if Path(evidence).is_file() else {}
    failures = [row for row in data.get("issues", data.get("rows", [])) if str(row.get("status", "")).upper() not in {"PASS", "PASSED"}]
    contexts, lookup = [], {}
    if source is not None:
        with Path(source).open(encoding="utf-8-sig") as handle:
            payload = json.load(handle)
        contexts = list(records(payload, Path(source).stem, mode))
        for table, pointer, record in contexts:
            identifier = record_id(record)
            if identifier is not None:
                lookup.setdefault((table.casefold() if mode == "input" else "", identifier), []).append((pointer, record))
    attach_native_origins(failures, contexts, evidence)
    origins = {}
    for number, issue in enumerate(failures):
        identifier = issue.get("record_id", issue.get("json_id"))
        field = (issue.get("source_json_key") or issue.get("column_name")) if mode == "input" else issue.get("field")
        table = str(issue.get("table_name", issue.get("table")) or "")
        candidates = lookup.get((table.casefold() if mode == "input" else "", str(identifier)), [])
        resolved = resolve_field(candidates[0][1], field, mode) if len(candidates) == 1 and issue.get("editable", True) else None
        pointer = candidates[0][0] + resolved[0] if resolved is not None and source is not None else None
        identity = json.dumps(pointer, ensure_ascii=True) if pointer is not None else f"uneditable:{number}"
        if issue.get("native_key") is not None and issue.get("native_issue") is not None:
            key = hashlib.sha256(identity.encode()).hexdigest()[:24]
            reason = str(issue.get("message") or issue.get("reason") or "QA check failed")
            origins.setdefault(key, []).append({"reasonHash": hashlib.sha256(reason.encode()).hexdigest(), "nativeKey": issue["native_key"], "nativeIssue": issue["native_issue"]})
    result = {"formatVersion": 1, "origins": origins}
    target = Path(output)
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, target)
    return {"fields": len(origins)}


def apply(source, review, corrections, output):
    index = json.loads(Path(review).read_text(encoding="utf-8"))
    changes = json.loads(Path(corrections).read_text(encoding="utf-8"))["changes"]
    if file_hash(source) != index.get("sourceHash"):
        raise ValueError("The original file changed since QA ran. Start a new run before applying corrections.")
    allowed = {row["id"]: row for row in index["rows"] if row["editable"]}
    with Path(source).open(encoding="utf-8-sig") as handle:
        payload = json.load(handle)
    seen = set()
    for change in changes:
        row = allowed.get(change.get("id"))
        if row is None or change["id"] in seen or "value" not in change:
            raise ValueError("Only uniquely identified failed JSON fields can be corrected.")
        seen.add(change["id"])
        current = payload
        for token in row["pointer"][:-1]:
            current = current[token]
        leaf = row["pointer"][-1]
        missing = isinstance(current, dict) and leaf not in current
        previous = None if missing else current[leaf]
        if missing != row["originalMissing"] or json.dumps(previous, sort_keys=True) != json.dumps(row["originalValue"], sort_keys=True):
            raise ValueError("A source value no longer matches its failed check.")
        current[leaf] = change["value"]
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, allow_nan=False, indent=2)
        handle.write("\n")
    os.replace(temporary, target)
    return {"changedFields": len(changes), "correctedHash": file_hash(target)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "origins", "apply"))
    parser.add_argument("--project", required=True)
    parser.add_argument("--source")
    parser.add_argument("--evidence")
    parser.add_argument("--mode", choices=("input", "check", "database"))
    parser.add_argument("--review")
    parser.add_argument("--corrections")
    parser.add_argument("--output", required=True)
    parser.add_argument("--asset", default="all")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(args.project).resolve()))
    try:
        if args.action == "prepare":
            result = prepare(args.source, args.evidence, args.mode, args.output, args.asset, args.limit, stream=True)
        elif args.action == "origins":
            result = prepare_origins(args.source, args.evidence, args.mode, args.output)
        else:
            result = apply(args.source, args.review, args.corrections, args.output)
        print(json.dumps({key: value for key, value in result.items() if key not in {"rows", "records"}}))
        return 0
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
