"""Combine retained QA CSVs into two portal reports without rerunning any checks."""
from __future__ import annotations

import argparse
import csv
import json
from collections import OrderedDict
from itertools import zip_longest
from pathlib import Path

FORMAT = "combined-v1"
DETAIL_FIELDS = ["stage", "status", "severity", "record_id", "asset_type", "column_name", "failure_type",
                 "actual_value", "expected_value", "message", "suggested_action", "rule_source", "rule_id",
                 "category", "actual_type", "record_number", "record_index", "table_name"]
GROUP_FIELDS = ["stage", "status", "severity", "failure_type", "column_name", "affected_records", "finding_count",
                "expected_value", "example_actual_values", "example_record_ids", "example_failure", "suggested_action", "rule_source"]
SOURCES = [("load_results.csv", "DATABASE_LOAD"), ("sot_findings.csv", "SOT"), ("sot_ignored.csv", "SOT"), ("sot_warnings.csv", "SOT"), ("database_qa.csv", "DATABASE_QA"),
           ("qa_findings.csv", "JSON_QA"), ("execution_failure.csv", "EXECUTION")]


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def write_rows(path, rows, fields):
    def safe(value):
        text = str(value if value is not None else "")
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: safe(value) for key, value in row.items()})


def normalized_row(row, stage, name):
    status = str(row.get("status") or "FAIL").upper()
    status = {"PASSED": "PASS", "FAILED": "FAIL", "ERROR": "FAIL", "WARN": "WARNING"}.get(status, status)
    severity = str(row.get("severity") or ("INFO" if status == "PASS" else "WARNING" if status == "WARNING" else "ERROR")).upper()
    # Older warning files sometimes omitted severity/status; their filename is explicit.
    if name == "sot_warnings.csv" and status != "INFO":
        status, severity = "WARNING", "WARNING"
    number = row.get("record_number", "")
    if not number and str(row.get("record_index", "")).isdigit():
        number = str(int(row["record_index"]) + 1)
    return {**row, "stage": stage, "status": status, "severity": severity,
            "record_id": row.get("record_id") or row.get("json_id") or "",
            "column_name": row.get("column_name") or row.get("field") or row.get("column") or "",
            "table_name": row.get("table_name") or row.get("table") or "",
            "failure_type": row.get("failure_type") or row.get("rule_name") or row.get("rule_id") or ("Execution error" if stage == "EXECUTION" else "QA check"),
            "message": row.get("message") or row.get("reason") or row.get("error_reason") or "",
            "record_number": number}


class Groups:
    def __init__(self):
        self.groups = OrderedDict()

    def add(self, row):
        key = tuple(row.get(k, "") for k in ("stage", "status", "severity", "rule_id", "column_name", "failure_type", "expected_value"))
        if key not in self.groups:
            self.groups[key] = {**{k: row.get(k, "") for k in GROUP_FIELDS}, "finding_count": 0,
                "example_failure": row.get("message", ""), "example_actual_values": [], "example_record_ids": [], "_ids": set()}
        group = self.groups[key]
        group["finding_count"] += 1
        record = row.get("record_index") or row.get("record_id")
        if record is not None and record != "":
            group["_ids"].add((row.get("table_name", ""), record))
        for field, value, cap in [("example_record_ids", row.get("record_id"), 5), ("example_actual_values", row.get("actual_value"), 3)]:
            if value and value not in group[field] and len(group[field]) < cap:
                group[field].append(str(value)[:180])

    def rows(self):
        for group in self.groups.values():
            yield {**{k: v for k, v in group.items() if k != "_ids"}, "affected_records": len(group["_ids"]),
                   "example_record_ids": "\n".join(group["example_record_ids"]), "example_actual_values": "\n".join(group["example_actual_values"])}


def consolidate_reports(output, summary=None):
    """Stream all detailed findings; keep raw evidence and original CSVs intact."""
    output = Path(output).resolve()
    csv.field_size_limit(50_000_000)
    summary_path, detail_path = output / "run_summary.csv", output / "detailed_report.csv"
    original = next(read_rows(summary_path), {}) if summary_path.is_file() else {}
    sources_unchanged = detail_path.is_file() and summary_path.is_file() and all(
        (output / name).stat().st_mtime_ns <= min(detail_path.stat().st_mtime_ns, summary_path.stat().st_mtime_ns)
        for name, _ in SOURCES if (output / name).is_file())
    if summary is None and original.get("report_format") == FORMAT and sources_unchanged:
        return {"directory": str(output), "status": "already_combined"}
    overall = dict(original if summary is None else summary)
    state_path = output.parent / "run.json"
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        for key, value in state.get("counts", {}).items():
            overall.setdefault(key, value)
        for key, value in {"run_id": state.get("id"), "json_filename": state.get("filename"),
                           "start_time": state.get("startedAt"), "end_time": state.get("completedAt")}.items():
            overall.setdefault(key, value)
    overall.update(row_type="RUN", report_format=FORMAT)
    sources = [(output / name, stage) for name, stage in SOURCES if (output / name).is_file()]
    fields = list(DETAIL_FIELDS)
    for path, _ in sources:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for key in csv.DictReader(handle).fieldnames or []:
                if key not in fields:
                    fields.append(key)
    qa_groups, sot_fallback = Groups(), Groups()
    counts = {"detail_passed": 0, "detail_errors": 0, "detail_warnings": 0, "detail_ignored": 0, "detail_info": 0}
    sot_errors = sot_warnings = 0
    qa_statuses = set()

    def stream(path, stage):
        nonlocal sot_errors, sot_warnings
        for raw in read_rows(path):
            row = normalized_row(raw, stage, path.name)
            if stage == "SOT":
                if row["status"] == "WARNING": sot_warnings += 1
                elif row["status"] not in {"PASS", "INFO", "IGNORED"}: sot_errors += 1
                if not (output / ("sot_warning_summary.csv" if row["status"] == "WARNING" else "sot_failure_summary.csv")).is_file():
                    sot_fallback.add(row)
            else:
                qa_groups.add(row)
                if stage in {"DATABASE_QA", "JSON_QA"}:
                    qa_statuses.add(row["status"])
            count = "detail_ignored" if row["status"] == "IGNORED" else "detail_info" if row["status"] == "INFO" else "detail_passed" if row["status"] == "PASS" else "detail_warnings" if row["status"] == "WARNING" or row["severity"] == "WARNING" else "detail_errors"
            counts[count] += 1
            yield row

    def detailed_rows():
        # Interleave sources so errors, warnings and DB checks all appear in a bounded preview.
        for batch in zip_longest(*(stream(path, stage) for path, stage in sources)):
            for row in batch:
                if row is not None:
                    yield row

    detail_temp = detail_path.with_suffix(".csv.tmp")
    summary_temp = summary_path.with_suffix(".csv.tmp")
    try:
        write_rows(detail_temp, detailed_rows(), fields)
        groups = []
        for name, status, severity in [("sot_failure_summary.csv", "FAIL", "ERROR"), ("sot_warning_summary.csv", "WARNING", "WARNING")]:
            if (output / name).is_file():
                for row in read_rows(output / name):
                    groups.append({**row, "stage": "SOT", "status": row.get("status") or status, "severity": row.get("severity") or severity})
        groups.extend(sot_fallback.rows())
        groups.extend(qa_groups.rows())
        overall.update(counts)
        overall["sot_status"] = "FAILED" if sot_errors else "WARNING" if sot_warnings else "PASSED" if (output / "sot_findings.csv").is_file() else "NOT_RUN"
        overall["qa_status"] = "FAILED" if qa_statuses - {"PASS", "WARNING"} else "WARNING" if "WARNING" in qa_statuses else "PASSED" if qa_statuses else "SKIPPED"
        summary_fields = list(dict.fromkeys(["row_type", "report_format", *overall, *GROUP_FIELDS]))
        # Existing CLI consumers can still read the overall status from the first row.
        write_rows(summary_temp, [overall, *({**row, "row_type": "FINDING_GROUP"} for row in groups)], summary_fields)
        if original and original.get("report_format") != FORMAT:
            import shutil
            backups = output.parent / "report_backups"
            backups.mkdir(exist_ok=True)
            backup = backups / "run_summary.original.csv"
            if not backup.exists(): shutil.copy2(summary_path, backup)
        detail_temp.replace(detail_path)
        summary_temp.replace(summary_path)
    finally:
        for temp in (detail_temp, summary_temp):
            if temp.exists(): temp.unlink()
    return {"directory": str(output), "status": "combined", **counts, "groups": len(groups)}


def migrate_run(run):
    state = json.loads((run / "run.json").read_text(encoding="utf-8"))
    if state.get("status") not in {"PASSED", "FAILED", "WARNING", "CANCELLED"}:
        return {"run": run.name, "status": "active_run_skipped"}
    output = run / "artifacts"
    output.mkdir(exist_ok=True)
    summary_path = output / "run_summary.csv"
    if not summary_path.is_file():
        row = {"run_id": state.get("id"), "json_filename": state.get("filename"), "mode": state.get("mode"),
               "asset_type": state.get("asset"), "status": state.get("status"), **state.get("counts", {}), "error_reason": state.get("error", "")}
        if state.get("error") and not (output / "execution_failure.csv").is_file():
            write_rows(output / "execution_failure.csv", [row], list(row))
        return consolidate_reports(output, row)
    return consolidate_reports(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    args = parser.parse_args()
    for run in sorted(args.runtime.iterdir()):
        if run.is_dir() and (run / "run.json").is_file():
            print(json.dumps(migrate_run(run)), flush=True)
