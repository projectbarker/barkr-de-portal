"""Direct JSON ingestion for the portal; no SOT or database QA is executed."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

NOT_RECORDS = "JSON must contain a non-empty record object or array of record objects."
INVALID_ROWS = "Selected listing row numbers are invalid for this source file."


def stage_records(source, inputs, args, selected, normalize_asset_class):
    """Read the upload once, one record at a time, and write the chosen records to push_input/<asset>.json.

    Memory stays at one record, whatever the file size. Every record is still checked before
    anything is loaded, including records after a listing limit. Files are written under a
    temporary name and renamed only when the whole upload has been checked.
    """
    from pushing_data_to_db.loader.json_stream import InvalidRoot, iter_json_records

    inputs.mkdir(parents=True, exist_ok=True)
    files, counts = {}, {}
    rows = total = 0
    try:
        with source.open(encoding="utf-8-sig") as handle:
            try:
                for record in iter_json_records(handle):
                    rows += 1
                    if not isinstance(record, dict):
                        raise ValueError(NOT_RECORDS)
                    if (selected is not None and rows not in selected) or (args.limit and total >= args.limit):
                        continue
                    asset = normalize_asset_class(record.get("asset_type") or (args.asset if args.asset != "all" else None))
                    if args.asset != "all" and asset != args.asset:
                        if selected is not None:
                            raise ValueError("A selected listing does not match the chosen asset type.")
                        continue
                    if asset in files:
                        files[asset].write(",\n")
                    else:
                        files[asset] = (inputs / f"{asset}.json.partial").open("w", encoding="utf-8")
                        files[asset].write("[")
                        counts[asset] = 0
                    files[asset].write(json.dumps(record, ensure_ascii=False))
                    counts[asset] += 1
                    total += 1
            except InvalidRoot:
                raise ValueError(NOT_RECORDS) from None
        if not rows:
            raise ValueError(NOT_RECORDS)
        if selected is not None and max(selected) > rows:
            raise ValueError(INVALID_ROWS)
        if not total:
            raise ValueError("No records match the selected asset type.")
        for asset, handle in files.items():
            handle.write("]")
            handle.close()
            os.replace(inputs / f"{asset}.json.partial", inputs / f"{asset}.json")
        return counts, total
    finally:
        for asset, handle in files.items():
            handle.close()
            (inputs / f"{asset}.json.partial").unlink(missing_ok=True)


def run_load(args, *, emit, stage, write_csv, finalize_reports, loader_environment):
    from pushing_data_to_db.general_loader_script import normalize_asset_class, run_loader
    from src.database import load_config

    output = Path(args.output).resolve()
    source = Path(args.file).resolve() if args.file else None
    started = datetime.now(timezone.utc).isoformat()
    if source is None:
        raise ValueError("Select or upload a JSON file.")
    selected = None
    selection_file = getattr(args, "listing_rows_file", None)
    if selection_file:
        if args.limit:
            raise ValueError("Choose individual listings or a listing limit.")
        selected_rows = json.loads(Path(selection_file).read_text(encoding="utf-8"))
        if (not isinstance(selected_rows, list) or not selected_rows
                or any(type(row) is not int or row < 1 for row in selected_rows)
                or len(set(selected_rows)) != len(selected_rows)):
            raise ValueError(INVALID_ROWS)
        selected = set(selected_rows)
    inputs = output.parent / "push_input"
    groups, total = stage_records(source, inputs, args, selected, normalize_asset_class)
    stage("validation", "PASSED", f"{total} records selected for loading")
    counts = {"records": total, "checks": 0, "passed": 0, "failed": 0, "warnings": 0,
              "loaded": 0, "skipped": 0, "processed": 0}
    emit("counts", **counts)
    stage("push", "RUNNING", "Loading selected records into the database configured in root .env")
    emit("progress", stage="push", processed=0, total=total)
    rows = []
    error = None
    loader_failed = False
    config = None
    last_progress = monotonic()

    def record_result(row):
        nonlocal last_progress
        rows.append(row)
        counts["processed"] += 1
        action = row["action"]
        counts["loaded" if action == "loaded" else "skipped" if action == "skipped" else "failed"] += 1
        if counts["processed"] % 25 == 0:
            emit("counts", **counts)
        if monotonic() - last_progress >= 2:
            emit("progress", stage="push", processed=counts["processed"], total=total)
            last_progress = monotonic()

    try:
        config = load_config(Path(args.project).resolve())
        emit("database", name=config.dbname)
        with loader_environment(config):
            for asset, count in groups.items():
                emit("log", message=f"Loading {count} {asset} records")
                if run_loader(asset, inputs / f"{asset}.json", result_callback=record_result) != 0:
                    loader_failed = True
        if counts["processed"] != total:
            raise RuntimeError("The database loader did not return a result for every selected record.")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        loader_failed = True
    counts["not_processed"] = total - counts["processed"]
    emit("progress", stage="push", processed=counts["processed"], total=total)
    result = "FAILED" if loader_failed or counts["failed"] else "PASSED"
    message = f"{counts['loaded']} loaded; {counts['skipped']} duplicate IDs skipped; {counts['failed']} failed; {counts['not_processed']} not processed"
    stage("push", result, message)
    stage("reports", "RUNNING", "Writing loading results and summary")
    fields = ["record_id", "asset_type", "status", "action", "asset_listing_id", "message"]
    write_csv(output / "load_results.csv", rows, fields)
    summary = {"run_id": args.run_id, "json_filename": source.name, "mode": "load", "asset_type": args.asset,
               "start_time": started, "end_time": datetime.now(timezone.utc).isoformat(), "status": result,
               "push_status": result, **counts}
    summary["selection_mode"] = "selected" if selected is not None else "limit" if args.limit else "all"
    if selected is not None:
        summary["selected_listing_count"] = len(selected)
    if config is not None:
        summary["database_name"] = config.dbname
    if error:
        summary["error_reason"] = error
        write_csv(output / "execution_failure.csv", [summary], list(summary))
    (output / "evidence.json").write_text(json.dumps({"mode": "load", "summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    finalize_reports(output, summary)
    stage("reports", "PASSED", "Loading report ready")
    emit("result", status=result, counts=counts, **({"error": error} if error else {}))
