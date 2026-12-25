"""NDJSON adapter for JSON -> SOT -> database loading -> database QA -> reports."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

PROTOCOL = sys.stdout
# A stopped run may resume at these stages; each skips only a completed SOT validation.
RESUME_POINTS = {"check": ("push", "qa"), "input": ("qa",)}
SOT_RESULT = "sot_gate.json"
SOT_DETAIL_KEYS = {"issues", "ignored_issues", "original_issues", "review_records"}


def emit(kind, **data):
    PROTOCOL.write(json.dumps({"type": kind, **data}, default=str, ensure_ascii=True) + "\n")
    PROTOCOL.flush()


class LogStream:
    def __init__(self):
        self.buffer = ""

    def write(self, value):
        self.buffer += value
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line.strip():
                emit("log", message=line[:4000])
        return len(value)

    def flush(self):
        if self.buffer.strip():
            emit("log", message=self.buffer[:4000])
        self.buffer = ""


def stage(name, status, message=""):
    emit("stage", name=name, status=status, message=message)


def cell(value):
    text = json.dumps(value, default=str, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value if value is not None else "")
    # CSV is opened in spreadsheets; prevent record text being interpreted as formulas.
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: cell(value) for key, value in row.items()})


def finalize_reports(output, summary):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from pipeline_reports import consolidate_reports
    result = consolidate_reports(output, summary)
    from sot_checker.streaming import cleanup_completed_spills
    for message in cleanup_completed_spills(output, required_reports=("run_summary.csv", "detailed_report.csv")):
        emit("log", message=message)
    return result


def selected_listing_rows(args):
    selection = getattr(args, "listing_rows_file", None)
    if not selection:
        return None
    if args.mode == "database" or args.limit:
        raise ValueError("Individual listing selection requires a JSON source without a listing limit.")
    rows = json.loads(Path(selection).read_text(encoding="utf-8"))
    if (not isinstance(rows, list) or not rows or any(type(row) is not int or row < 1 for row in rows)
            or len(set(rows)) != len(rows)):
        raise ValueError("Selected listing row numbers must be unique positive integers.")
    return set(rows)


def file_asset_counts(records, asset):
    """Records per asset type in the whole file, before any selection. A record without asset_type counts as the chosen
    asset, as in filter_source; a value that is not a supported asset type counts as "unknown"."""
    from src.schema_manifest import SUPPORTED_ASSET_TYPES, normalize_asset_type
    counts = Counter()
    for record in records:
        value = normalize_asset_type(record.get("asset_type", None if asset == "all" else asset)) if isinstance(record, dict) else None
        counts[value if value in SUPPORTED_ASSET_TYPES else "unknown"] += 1
    return dict(counts)


def streamed_records(path):
    """The file's records as SOT validation read them, one at a time, so a large file is never held in memory for this."""
    from sot_checker.loader.json_stream import iter_json_records
    with Path(path).open(encoding="utf-8-sig") as handle:
        yield from iter_json_records(handle)


def filter_source(data_source, asset, limit, selected_rows=None):
    from src.file_source import JsonTable, JsonDataSource, _table_info
    tables = {}
    remaining = limit
    found = set()
    source_offset = 0
    for name, table in data_source.tables.items():
        records = []
        for index, record in enumerate(table.records, source_offset + 1):
            if selected_rows is not None and index not in selected_rows:
                continue
            if asset == "all" or str(record.get("asset_type", asset)).lower() == asset:
                records.append(record)
                found.add(index)
        source_offset += len(table.records)
        if remaining is not None:
            records = records[:remaining]
            remaining -= len(records)
        if records:
            tables[name] = JsonTable(name, table.source_file, records)
    if selected_rows is not None and found != selected_rows:
        raise ValueError("A selected listing is missing or does not match the chosen asset type.")
    if not tables:
        raise ValueError("No records match the selected asset type. Choose another asset or All assets.")
    return JsonDataSource(tables, {name: _table_info(t) for name, t in tables.items()})


@contextmanager
def loader_environment(config):
    """Point existing loaders at the QA database, enabling writes only during loading."""
    values = {"DB_HOST": config.host, "DB_PORT": str(config.port),
              "DB_NAME": config.dbname, "DB_USER": config.user,
              "DB_PASSWORD": config.password,
              "PGOPTIONS": "-c default_transaction_read_only=off -c statement_timeout=120000"}
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def check_database_connection(root):
    """Open the configured database read-only and run SELECT 1; return the connected database name."""
    from src.database import connect, load_config
    config = load_config(root)
    conn = connect(config)
    try:
        conn.set_session(readonly=True, autocommit=True)
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return getattr(getattr(conn, "info", None), "dbname", None) or config.dbname
    finally:
        conn.close()


# Every mode that uses the database checks it first; SOT & JSON QA ("input") runs locally and never connects.
# (mode, resume point): (when the check runs, the stages to mark if the database cannot be reached)
DATABASE_CHECKS = {
    ("check", None): ("before SOT validation", (
        ("sot", "SKIPPED", "Not started: the database could not be reached"),
        ("push", "FAILED", "The database could not be reached. It is checked before SOT validation, so nothing was validated or loaded."),
        ("qa", "SKIPPED", "Database loading did not run"))),
    # A resumed run keeps its saved SOT stage, so Resume is still offered once the database is back.
    ("check", "push"): ("before resuming at loading", (
        ("push", "FAILED", "The database could not be reached, so loading did not resume. The saved SOT result is kept."),
        ("qa", "SKIPPED", "Database loading did not run"))),
    ("check", "qa"): ("before resuming at database QA", (
        ("qa", "FAILED", "The database could not be reached, so database QA did not resume. The saved SOT result is kept."),)),
    ("database", None): ("before discovering records", (
        ("connection", "FAILED", "The database could not be reached, so no records were discovered or checked."),
        ("qa", "SKIPPED", "Database connection failed"))),
    ("load", None): ("before reading the file", (
        ("validation", "SKIPPED", "The file was not read: the database could not be reached"),
        ("push", "FAILED", "The database could not be reached. It is checked before the file is read, so nothing was loaded."))),
}


def require_database(root, mode, resume_from=None):
    """Find out in seconds that the database is down, before SOT validation or a long file read."""
    when, unreachable = DATABASE_CHECKS[(mode, resume_from)]
    emit("log", message=f"Checking the database connection {when}.")
    try:
        name = check_database_connection(root)
    except Exception:
        for stage_id, status, message in unreachable:
            stage(stage_id, status, message)
        raise
    emit("database", name=name)
    emit("log", message=f"Database {name} is reachable.")


# The Run page shows these; they never contain the host, port, user, password or the driver's own text.
DATABASE_STATUS_MESSAGES = {
    "refused": "The database or its Cloud SQL proxy is not accepting connections.",
    "timeout": "The database did not answer in time.",
    "authentication": "The database refused the configured user or password.",
    "missing_database": "The configured database does not exist on the database server.",
    "unavailable": "The database could not be reached.",
}


def database_failure_reason(exc):
    text = str(exc).lower()
    if "connection refused" in text:
        return "refused"
    if "timeout expired" in text or "timed out" in text:
        return "timeout"
    if "database" in text and "does not exist" in text:
        return "missing_database"
    if "authentication failed" in text or "no password supplied" in text or "pg_hba.conf" in text or ("role" in text and "does not exist" in text):
        return "authentication"
    return "unavailable"


def database_status(root):
    """The Run page's status: the same read-only SELECT 1 a run makes first, reduced to safe fields."""
    try:
        name = check_database_connection(root)
    except Exception as exc:
        reason = database_failure_reason(exc)
        return {"reachable": False, "reason": reason, "message": DATABASE_STATUS_MESSAGES[reason]}
    return {"reachable": True, "database": str(name)}


def push_to_database(root, output, batch):
    """Dispatch the exact selected source records, without QA normalization changes."""
    stage("push", "RUNNING", "Pushing selected JSON records to the configured database")
    try:
        from src.database import load_config
        from pushing_data_to_db.general_loader_script import run_loader

        config = load_config(root)
        with batch.path.open(encoding="utf-8-sig") as handle:
            payload = json.load(handle)
        original_records = payload if isinstance(payload, list) else [payload]
        groups = {}
        for record, index in zip(batch.records, batch.source_record_indices, strict=True):
            asset = record["asset_type"].lower()
            groups.setdefault(asset, []).append(original_records[index - 1])
        if not groups:
            raise ValueError("No selected records to push to the database.")
        # Retain the loader input separately; the operator's original upload is immutable.
        loader_inputs = output.parent / "push_input"
        loader_inputs.mkdir(exist_ok=True)
        processed, last_progress = 0, monotonic()
        emit("progress", stage="push", processed=0, total=len(batch.records))

        def record_result(row):
            nonlocal processed, last_progress
            processed += 1
            if monotonic() - last_progress >= 2:
                emit("progress", stage="push", processed=processed, total=len(batch.records))
                last_progress = monotonic()

        with loader_environment(config):
            for asset, records in groups.items():
                path = loader_inputs / f"{asset}.json"
                path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
                emit("log", message=f"general_loader_script: loading {len(records)} {asset} records")
                exit_code = run_loader(asset, path, result_callback=record_result)
                if exit_code != 0:
                    raise RuntimeError(f"The {asset} database loader failed (exit {exit_code}). "
                                       "Some records may already be committed; inspect the loader logs before retrying.")
        emit("progress", stage="push", processed=processed, total=len(batch.records))
        stage("push", "PASSED", f"{len(batch.records)} records processed; duplicate IDs retained by the loader; starting database QA")
        return config
    except Exception:
        stage("push", "FAILED", "Database loading failed; inspect the execution logs for committed and failed records")
        stage("qa", "SKIPPED", "Database loading did not complete successfully")
        raise


def accepted_sot_columns(args):
    """Read saved column decisions before validation, one report group at a time."""
    snapshot = getattr(args, "accepted_findings_file", None)
    if not snapshot:
        return None
    from sot_checker.loader.json_stream import iter_json_records
    accepted_columns = set()
    try:
        with Path(snapshot).open(encoding="utf-8-sig") as handle:
            first = handle.read(1)
            while first and first.isspace():
                first = handle.read(1)
            if first != "[":
                raise ValueError("Expected a list.")
            handle.seek(0)
            for entry in iter_json_records(handle):
                if (not isinstance(entry, dict) or not isinstance(entry.get("problematic_key"), str)
                        or not isinstance(entry.get("issue"), str) or not isinstance(entry.get("affected_ids"), list)
                        or any(not isinstance(identifier, str) for identifier in entry["affected_ids"])):
                    raise ValueError("Invalid accepted finding.")
                field = entry["problematic_key"]
                if field.strip() and not field.startswith("$"):
                    accepted_columns.add(field)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"Invalid accepted-findings snapshot: {exc}") from exc
    return accepted_columns


def apply_accepted_findings(args, report, output):
    """Publish decisions already applied during streaming validation.

    The fallback supports callers supplying a legacy, in-memory report.
    """
    if not getattr(args, "accepted_findings_file", None):
        return
    if "applied_ignores" in report:
        applied = report.pop("applied_ignores")
        from sot_checker.reporting import DETAIL_FIELDS, csv_row
        from sot_checker.streaming import write_json
        if report["ignored_count"]:
            write_csv(output / "sot_ignored.csv", (csv_row(row) for row in report["ignored_issues"]), DETAIL_FIELDS)
            emit("log", message=f"QA accepted {len(report['ignored_columns'])} SOT columns for this rerun; {report['ignored_count']} findings marked IGNORED; {len(report['issues'])} findings remain active.")
        write_json(output / "applied_ignores.json", applied)
        return
    accepted_columns = accepted_sot_columns(args)
    ignored, active = [], []
    applied = set()
    for row in report["issues"]:
        signature = (row.get("native_key"), row.get("native_issue"))
        if (signature[0] in accepted_columns and isinstance(signature[1], str)
                and row.get("rule_id") in {"SOT-VALUE", "SOT-STRUCTURE"}):
            ignored.append({**row, "status": "IGNORED", "severity": "INFO"})
            applied.add(signature)
        else:
            active.append(row)
    report["issues"] = active
    report["ignored_issues"] = ignored
    report["ignored_count"] = len(ignored)
    report["ignored_groups"] = len(applied)
    report["ignored_columns"] = sorted({field for field, _ in applied})
    if ignored:
        report["status"] = "FAIL" if active else "WARNING" if report.get("warnings") else "PASS"
        report.pop("failure_summary", None)
        from sot_checker.reporting import DETAIL_FIELDS, csv_row
        write_csv(output / "sot_ignored.csv", (csv_row(row) for row in ignored), DETAIL_FIELDS)
        emit("log", message=f"QA accepted {len(report['ignored_columns'])} SOT columns for this rerun; {len(ignored)} findings marked IGNORED; {len(active)} findings remain active.")
    temporary = output / "applied_ignores.json.tmp"
    temporary.write_text(json.dumps([{"problematic_key": field, "issue": issue} for field, issue in sorted(applied)]), encoding="utf-8")
    os.replace(temporary, output / "applied_ignores.json")


def finish_sot_verdict(report):
    """Reviewed findings are informational; unrelated warnings remain warnings."""
    from sot_checker.streaming import MappedRows
    if report.get("ignored_count") and not report["issues"]:
        # These source names are already approved by policy. Retain the notice
        # without keeping a fully reviewed rerun in Warning.
        def advisory(row):
            if (row.get("rule_id") == "SOT-SOURCE-LEGACY"
                    or row.get("failure_type") == "Accepted historical source name"):
                return {**row, "status": "INFO", "severity": "INFO"}
            return row
        report["warnings"] = MappedRows(report.get("warnings", []), advisory)
        if "warning_summary" in report:
            report["warning_summary"] = [advisory(row) for row in report["warning_summary"]]
    report["warning_count"] = sum(row.get("status", "WARNING") == "WARNING" for row in report.get("warnings", []))
    report["status"] = "FAIL" if report["issues"] else "WARNING" if report["warning_count"] else "PASS"


def sot_fingerprint(args, input_path):
    """Everything the SOT verdict depends on, including this run's accepted findings."""
    from sot_checker.checker import _hash, fingerprint
    result = fingerprint(input_path, database_schema=getattr(args, "sot_schema", None))
    accepted = getattr(args, "accepted_findings_file", None)
    result["accepted_findings_sha256"] = _hash(Path(accepted)) if accepted else None
    result["bridge_sha256"] = _hash(Path(__file__))
    return result


def publish_sot_reuse(args, output, input_path, fingerprint, report, *, copied=None):
    from sot_checker.reuse import publish
    try:
        if publish(args, output, input_path, fingerprint, report, copied=copied):
            emit("sot_cache", ready=True)
    except (OSError, ValueError, TypeError):
        emit("log", message="SOT reuse metadata could not be saved; this validation result is unchanged.")


def finish_reused_sot_failure(args, output, input_path, started, fingerprint, reused):
    counts = {"passed": 0, **reused["counts"]}
    stage("sot", "FAILED", f"Reused matching SOT validation; {counts['failed']} SOT findings; automated QA blocked")
    stage("push" if args.mode == "check" else "connection", "SKIPPED", "SOT validation failed")
    stage("qa", "SKIPPED", "SOT validation failed")
    stage("reports", "RUNNING", "Preparing this run's reports from verified SOT evidence")
    summary = {"run_id": args.run_id, "json_filename": input_path.name, "mode": args.mode, "asset_type": args.asset,
               "start_time": started, "end_time": datetime.now(timezone.utc).isoformat(), "status": "FAILED", **counts}
    finalize_reports(output, summary)
    report = {"status": "FAIL", "records": counts["records"], "checks": counts["checks"],
              "failure_count": counts["failed"], "warning_count": counts["warnings"], "ignored_count": counts["ignored"],
              "validated_run_id": reused["validated_run_id"]}
    publish_sot_reuse(args, output, input_path, fingerprint, report, copied=reused["files"])
    stage("reports", "PASSED", "SOT reports ready to preview and download")
    emit("counts", records=counts["records"])
    emit("result", status="FAILED", counts=counts)
    return False


def save_sot_result(args, output, report, fingerprint):
    """Keep a passed SOT verdict so a stopped run can resume without repeating the check."""
    result = {"format": 1, "run_id": args.run_id, "mode": args.mode, "status": report["status"],
              "fingerprint": fingerprint, "report": {k: v for k, v in report.items() if k not in SOT_DETAIL_KEYS}}
    from sot_checker.streaming import write_json
    write_json(output / SOT_RESULT, result)


def resume_sot_result(args, output, input_path):
    """Reuse this run's saved SOT pass, only while the source, rules and checker are unchanged."""
    path = output / SOT_RESULT
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("This run has no saved SOT validation result to reuse. Rerun it from the start.") from None
    if (not isinstance(saved, dict) or saved.get("format") != 1 or saved.get("run_id") != args.run_id
            or saved.get("mode") != args.mode or saved.get("status") not in {"PASS", "WARNING"}
            or not isinstance(saved.get("report"), dict)):
        raise ValueError("This run's saved SOT validation result cannot be reused. Rerun it from the start.")
    if saved.get("fingerprint") != sot_fingerprint(args, input_path):
        # The verdict no longer describes this source and these rules, so stop offering it.
        path.unlink(missing_ok=True)
        raise ValueError("The source file, SOT rules or SOT checker changed after this run's SOT validation. Rerun it from the start.")
    # This attempt writes its own outcome; the stopped attempt's error row must not reach its reports.
    (output / "execution_failure.csv").unlink(missing_ok=True)
    emit("log", message="Resuming: reusing this run's SOT validation result; the source file, SOT rules and checker are unchanged.")
    return saved["report"]


def sot_gate(args, root, output, input_path, started):
    """Fail closed before any QA validator or database connection is started."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from sot_checker.checker import check_sot_json
    stage("sot", "RUNNING", "Checking the complete JSON against its SOT datatypes and rules")
    try:
        fingerprint = sot_fingerprint(args, input_path)
    except OSError:
        fingerprint = None  # The check reports the unreadable input; this run just cannot be resumed.
    from sot_checker.reuse import restore
    reused = restore(args, output, input_path, fingerprint, notice=lambda message: emit("log", message=message))
    if reused:
        emit("log", message=f"Reused SOT evidence from {reused['source_run_id']}; file, rules, checker and Ignore decisions match. Loading and QA are not reused.")
        if reused["status"] == "FAIL":
            return finish_reused_sot_failure(args, output, input_path, started, fingerprint, reused)
        report = reused["report"]
        report["issues"] = []
        report["validated_run_id"] = reused["validated_run_id"]
    else:
        report = check_sot_json(input_path, output / "sot_report.json", project=root,
                            database_schema=getattr(args, "sot_schema", None),
                            accepted_columns=accepted_sot_columns(args),
                            progress=lambda processed, total: emit("progress", stage="sot", processed=processed,
                                                                   **({"total": total} if total is not None else {})))
        apply_accepted_findings(args, report, output)
        finish_sot_verdict(report)
    rows = report["issues"]
    from sot_checker.reporting import write_reports
    if not reused:
        write_reports(output, report)
    if report["status"] in {"PASS", "WARNING"}:
        if fingerprint is not None:
            save_sot_result(args, output, report, fingerprint)
        copied = {name: digest for name, digest in reused["files"].items() if name != SOT_RESULT} if reused else None
        publish_sot_reuse(args, output, input_path, fingerprint, report, copied=copied)
        warning_count = report["warning_count"]
        next_stage = "database loading" if args.mode == "check" else "automated JSON QA"
        accepted = f"QA accepted {len(report.get('ignored_columns', []))} ignored columns; " if report.get("ignored_count") else ""
        warning_message = f"{warning_count} warnings; " if warning_count else ""
        prefix = "Reused matching SOT validation; " if reused else ""
        stage("sot", "WARNING" if warning_count else "PASSED", f"{prefix}{report['records']} records; {accepted}no active SOT failures; {report.get('ignored_count', 0)} accepted findings; {warning_message}starting {next_stage}")
        return report
    stage("sot", "FAILED", f"{len(rows)} SOT findings; automated QA blocked")
    stage("push" if args.mode == "check" else "connection", "SKIPPED", "SOT validation failed")
    stage("qa", "SKIPPED", "SOT validation failed")
    stage("reports", "RUNNING", "Writing SOT failure evidence")
    counts = {"records": report["records"], "checks": report["checks"], "passed": 0, "failed": len(rows), "warnings": report["warning_count"], "ignored": report.get("ignored_count", 0)}
    summary = {"status": "FAIL", "checks_executed": report["checks"], "validator_errors": []}
    if args.mode == "input":
        evidence = {"summary": summary, "issues": rows + report.get("ignored_issues", []), "validators": [], "sot_report": {k: v for k, v in report.items() if k not in {"issues", "ignored_issues", "original_issues", "review_records"}},
                    "review_records": report["review_records"]}
    else:
        from sot_checker.streaming import MappedRows
        evidence = {"rows": MappedRows(rows + report.get("ignored_issues", []),
                    lambda row: {**row, "json_id": row["record_id"], "field": row["column_name"], "table": row["table_name"]}), "queries": [],
                    "sot_report": {k: v for k, v in report.items() if k not in {"issues", "ignored_issues", "original_issues", "review_records"}}}
    from sot_checker.streaming import write_json
    write_json(output / "evidence.json", evidence)
    summary_row = {"run_id": args.run_id, "json_filename": input_path.name, "mode": args.mode, "asset_type": args.asset,
                   "start_time": started, "end_time": datetime.now(timezone.utc).isoformat(), "status": "FAILED", **counts}
    finalize_reports(output, summary_row)
    publish_sot_reuse(args, output, input_path, fingerprint, report)
    stage("reports", "PASSED", "SOT report ready to preview and download")
    emit("counts", records=report["records"])
    emit("result", status="FAILED", counts=counts)
    return False


def prepare_environment(root):
    """Engine imports, working directory and read-only database defaults, for runs and the status check alike."""
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    os.chdir(root)
    os.environ["QA_SOURCE_MODE"] = "READ_ONLY"
    os.environ["PGCONNECT_TIMEOUT"] = "10"
    os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on -c statement_timeout=120000"


def run(args):
    root = Path(args.project).resolve()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    prepare_environment(root)
    started = datetime.now(timezone.utc).isoformat()
    input_path = Path(args.file).resolve() if args.file else None
    resume_from = getattr(args, "resume_from", None)
    if resume_from and resume_from not in RESUME_POINTS.get(args.mode, ()):
        raise ValueError("This run cannot be resumed at that stage. Rerun it from the start.")
    stage("validation", "RUNNING", "Inspecting the selected source")
    if args.mode == "load":
        if input_path is None:
            raise ValueError("Select or upload a JSON file.")
        require_database(root, "load")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from load_pipeline import run_load
        return run_load(args, emit=emit, stage=stage, write_csv=write_csv,
                        finalize_reports=finalize_reports, loader_environment=loader_environment)
    from src.rule_loader import load_rules
    rules = load_rules(root / "config" / "qa_rules.json")
    digest = hashlib.sha256((root / "config" / "qa_rules.json").read_bytes()).hexdigest()
    (output / "rules_snapshot.json").write_text(json.dumps(rules, indent=2), encoding="utf-8")
    selected = ("artwork", "card", "watch", "jewelry", "jet", "memorabilia", "car", "gpu") if args.asset == "all" else (args.asset,)
    records_total = 0
    database_name = None
    sot_report = None
    listing_rows = selected_listing_rows(args)
    if args.mode in {"input", "check"}:
        if input_path is None:
            raise ValueError("Select or upload a JSON file.")
        stage("validation", "PASSED", "JSON source selected")
        if args.mode == "check":
            require_database(root, "check", resume_from)
        if resume_from:
            sot_report = resume_sot_result(args, output, input_path)
        else:
            sot_report = sot_gate(args, root, output, input_path, started)
            if not sot_report:
                return
        if args.mode == "check":
            # The portal files a file that passed SOT under its asset type's Pending folder, so it needs the whole file's types.
            emit("assets", counts=file_asset_counts(streamed_records(input_path), args.asset))
    if args.mode == "input":
        if input_path is None:
            raise ValueError("Select or upload a JSON file.")
        from src.file_source import load_json_file
        data = load_json_file(input_path)
        # The portal files a file that passed SOT under its asset type's Pending folder, so it needs the whole file's types.
        emit("assets", counts=file_asset_counts((record for table in data.tables.values() for record in table.records), args.asset))
        source = filter_source(data, args.asset, args.limit, listing_rows)
        records_total = sum(t.row_count for t in source.schema.values())
        emit("counts", records=records_total)
        stage("validation", "PASSED", f"{records_total} records selected")
        stage("connection", "SKIPPED", "Input JSON QA runs locally")
        stage("qa", "RUNNING", "Executing configured file validators")
        from src.file_qa_engine import run_file_qa
        from src.qa_engine import build_summary
        execution = run_file_qa(source, rules)
        summary = build_summary(execution, rules)
        if execution.validator_errors or execution.checks_executed == 0:
            summary["status"] = "FAIL"
        rows = [issue.to_dict() for issue in execution.issues]
        counts = {"records": records_total, "checks": summary["checks_executed"], "passed": summary["passed"], "failed": summary["failed"], "warnings": summary["warnings"]}
        result = "FAILED" if summary["status"] in {"FAIL", "CRITICAL"} else "WARNING" if summary["status"] == "WARNING" else "PASSED"
        for error in execution.validator_errors:
            emit("log", message=f"Validator error: {error}")
        stage("qa", result, f"{counts['checks']} checks; {counts['failed']} findings")
        stage("reports", "RUNNING", "Writing findings, evidence and run summary")
        fields = ["qa_run_id", "table_name", "record_id", "column_name", "rule_id", "rule_name", "category", "severity", "status", "actual_value", "expected_value", "message"]
        write_csv(output / "qa_findings.csv", rows, fields)
        from review_tools import file_check_records
        evidence = {"summary": summary, "issues": rows, "validators": execution.validators_run, "rules_sha256": digest,
                    "review_records": file_check_records(source, execution, rules)}
    else:
        from src.input_validator import InputBatch, load_and_validate_input_file
        from src.db_pipeline import _normalize_check_cloud_record
        from src.db_verifier import discover_cloud_records, verify_batches, FAILURE_STATUSES
        from src.source_selection import select_balanced_asset_batches
        from src.database import load_config, connect
        batches = []
        if args.mode == "check":
            if input_path is None:
                raise ValueError("Select or upload an expected JSON file.")
            batch = load_and_validate_input_file(input_path, allowed_asset_types=set(selected), default_asset_type=None if args.asset == "all" else args.asset)
            pairs = [(record, index) for record, index in zip(batch.records, batch.source_record_indices, strict=True)
                     if listing_rows is None or index in listing_rows]
            if listing_rows is not None and {index for _, index in pairs} != listing_rows:
                raise ValueError("A selected listing is missing or does not match the chosen asset type.")
            if args.limit:
                pairs = pairs[:args.limit]
            records = tuple(_normalize_check_cloud_record(record) for record, _ in pairs)
            if not records:
                raise ValueError("No matching asset records found in this file.")
            batches = [replace(batch, records=records, source_record_indices=tuple(index for _, index in pairs),
                               asset_type_counts=dict(Counter(r["asset_type"] for r in records)), source_available=True)]
            records_total = len(records)
            emit("counts", records=records_total)
        stage("validation", "PASSED", f"{records_total} expected records" if batches else "Database discovery selected")
        if args.mode == "check":
            if resume_from == "qa":
                emit("log", message="The stopped attempt finished loading these records, so none are pushed again.")
                config = load_config(root)
            else:
                config = push_to_database(root, output, batches[0])
            stage("qa", "RUNNING", "Connecting for read-only verification of the loaded records")
        else:
            require_database(root, "database")
            stage("connection", "RUNNING", "Connecting to configured PostgreSQL database")
            config = load_config(root)
        conn = connect(config)
        try:
            conn.set_session(readonly=True, autocommit=False)
            database_name = getattr(getattr(conn, "info", None), "dbname", None) or config.dbname
            emit("database", name=database_name)
            if args.mode == "database":
                stage("connection", "PASSED", "Read-only database session established")
            stage("qa", "RUNNING", "Discovering and checking stored records" if args.mode == "database" else "Comparing JSON fields with stored records")
            if args.mode == "database":
                replay = getattr(args, "selection_file", None)
                if replay:
                    discovered = json.loads(Path(replay).read_text(encoding="utf-8"))["records"]
                else:
                    discovered = discover_cloud_records(conn, selected, include_source=True) if args.balanced else discover_cloud_records(conn, selected)
                if args.limit and not replay:
                    discovered = discovered[:args.limit]
                if not discovered:
                    emit("counts", records=0)
                    raise ValueError("No matching records were found in the database. No checks were performed.")
                batch = InputBatch(path=Path("database_discovery.json"), records=tuple(discovered), asset_type_counts=dict(Counter(r["asset_type"] for r in discovered)), source_available=False, source_name="GOOGLE_CLOUD_SQL")
                batches = select_balanced_asset_batches([batch]) if args.balanced and not replay else [batch]
                records_total = sum(len(b.records) for b in batches)
                (output / "selection.json").write_text(json.dumps({"records": [record for batch in batches for record in batch.records]}, default=str), encoding="utf-8")
                emit("counts", records=records_total)
            verification = verify_batches(conn, batches)
            rows = verification.rows
        finally:
            conn.rollback()
            conn.close()
        failed = sum(r.get("status") in FAILURE_STATUSES for r in rows)
        # An incomplete/unverified check must remain visible as a failure.
        incomplete = sum(r.get("status") != "PASS" and r.get("status") not in FAILURE_STATUSES for r in rows)
        result = "FAILED" if failed or incomplete or not rows else "PASSED"
        counts = {"records": records_total, "checks": len(rows), "passed": sum(r.get("status") == "PASS" for r in rows), "failed": failed + incomplete, "warnings": sum(str(r.get("severity")).upper() == "WARNING" for r in rows)}
        stage("qa", result, f"{len(rows)} checks; {counts['failed']} failed or unverified")
        stage("reports", "RUNNING", "Writing database QA evidence and CSV reports")
        fields = list(dict.fromkeys(["json_id", "asset_type", "table", "column", "field", "status", "severity", "expected_value", "actual_value", "message", "reason"] + [key for row in rows for key in row]))
        write_csv(output / "database_qa.csv", rows, fields)
        evidence = {"rows": rows, "queries": verification.queries, "records_found": verification.records_found, "missing_records": verification.missing_records, "source_json_available": args.mode == "check", "rules_sha256": digest}
    if sot_report is not None:
        counts["ignored"] = sot_report.get("ignored_count", 0)
        counts["warnings"] += sot_report.get("warning_count", len(sot_report.get("warnings", [])))
        if counts["warnings"] and result == "PASSED":
            result = "WARNING"
        evidence["sot_report"] = {k: v for k, v in sot_report.items() if k not in {"issues", "ignored_issues", "original_issues", "review_records"}}
    if database_name is not None:
        evidence["database_name"] = database_name
    from sot_checker.streaming import write_json
    write_json(output / "evidence.json", evidence)
    summary_row = {"run_id": args.run_id, "json_filename": input_path.name if input_path else "Database discovery", "mode": args.mode, "asset_type": args.asset, "start_time": started, "end_time": datetime.now(timezone.utc).isoformat(), "status": result, **counts}
    if args.mode == "check":
        summary_row["push_status"] = "PASSED"
    if database_name is not None:
        summary_row["database_name"] = database_name
    finalize_reports(output, summary_row)
    stage("reports", "PASSED", "Reports ready to preview and download")
    emit("result", status=result, counts=counts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--check-database", action="store_true", help="Only report whether the configured database is reachable, as one JSON line")
    parser.add_argument("--output")
    parser.add_argument("--run-id")
    parser.add_argument("--mode", choices=("load", "input", "check", "database"))
    parser.add_argument("--asset", choices=("all", "artwork", "watch", "jewelry", "card", "car", "jet", "memorabilia", "gpu"), default="all")
    parser.add_argument("--file")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--balanced", action="store_true")
    parser.add_argument("--selection-file", help="Portal-owned snapshot for repeating the same database record selection")
    parser.add_argument("--listing-rows-file", help="Portal-owned list of one-based source row numbers to load")
    parser.add_argument("--accepted-findings-file", help="Portal-owned accepted finding and affected-ID snapshot for a rerun")
    parser.add_argument("--resume-from", choices=("push", "qa"), help="Portal-owned: continue a stopped run at this stage, reusing its saved SOT result")
    parser.add_argument("--sot-reuse-candidates", help="Portal-owned, owner-scoped list of completed runs eligible for matching SOT reuse")
    parser.add_argument("--sot-schema", help="Schema SQL for the SOT gate; defaults to sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql")
    args = parser.parse_args()
    if args.check_database:
        root = Path(args.project).resolve()
        prepare_environment(root)
        result_stream, sys.stdout = sys.stdout, sys.stderr  # Nothing else may reach the one result line.
        try:
            result = database_status(root)
        finally:
            sys.stdout = result_stream
        print(json.dumps(result), flush=True)
        return 0
    missing = [flag for flag, value in (("--output", args.output), ("--run-id", args.run_id), ("--mode", args.mode)) if not value]
    if missing:
        parser.error("the following arguments are required: " + ", ".join(missing))
    sys.stdout = sys.stderr = LogStream()
    try:
        if args.limit is not None and args.limit <= 0:
            raise ValueError("Listing limit must be positive.")
        if args.balanced and (args.mode != "database" or args.limit):
            raise ValueError("Balanced sampling is available only for Database QA, without another limit.")
        run(args)
        sys.stdout.flush()
        return 0
    except Exception as exc:
        sys.stdout.flush()
        message = f"{type(exc).__name__}: {exc}"
        if "connection refused" in message.lower():
            message = "Database connection is not ready. Start the database or Cloud SQL proxy configured in the workspace-root .env, then retry.\n" + message
        try:
            output = Path(args.output).resolve()
            output.mkdir(parents=True, exist_ok=True)
            row = {"run_id": args.run_id, "mode": args.mode, "asset_type": args.asset, "status": "FAILED", "error_reason": message}
            stage("reports", "RUNNING", "Writing execution failure report")
            write_csv(output / "execution_failure.csv", [row], list(row))
            finalize_reports(output, row)
            stage("reports", "PASSED", "Failure report ready to preview and download")
        except OSError:
            pass
        emit("error", message=message)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
