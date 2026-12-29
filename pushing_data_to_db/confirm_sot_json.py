#!/usr/bin/env python3
"""Check a standardized JSON file, report results, and trigger QA on PASS or WARNING."""
from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from sot_checker.checker import DEFAULT_PROJECT, check_sot_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Standardized JSON to check")
    parser.add_argument("--output", type=Path, help="SOT JSON report path")
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT, help="Existing QA engine folder")
    parser.add_argument("--database-schema", type=Path, help="pg_dump schema SQL; defaults to SOT_Guidelines/barkr-unified-db-dev.sql")
    parser.add_argument("--check-only", action="store_true", help="Generate the SOT report without starting QA")
    parser.add_argument("--qa-mode", choices=("input", "check"), default="check", help="On PASS: check pushes JSON to PostgreSQL then runs DB QA; input performs SOT validation only, without database access")
    parser.add_argument("--qa-output", type=Path, help="QA report folder")
    args = parser.parse_args(argv)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = args.output or Path(__file__).parent / "reports" / f"{args.input.stem}_{stamp}" / "sot_report.json"
    try:
        report = check_sot_json(args.input, output, project=args.project, database_schema=args.database_schema)
    except (OSError, ValueError) as exc:
        print(f"SOT configuration/report error: {exc}", file=sys.stderr)
        return 2
    from sot_checker.reporting import write_reports
    write_reports(output.resolve().parent, report)
    from sot_checker.streaming import cleanup_completed_spills
    for message in cleanup_completed_spills(output.resolve().parent,
                                           required_reports=("sot_findings.csv", "sot_failure_summary.csv")):
        print(message, file=sys.stderr)
    print(f"SOT {report['status']}: {len(report['issues'])} error(s), {len(report.get('warnings', []))} warning(s). Report: {output.resolve()}", flush=True)
    if report["status"] not in {"PASS", "WARNING"}:
        print("Automated DB QA skipped because SOT validation failed.")
        return 1
    if args.check_only:
        return 0
    qa_output = (args.qa_output or output.resolve().parent / "qa").resolve()
    # The bridge repeats SOT, loads selected records in check mode, then verifies read-only.
    print(f"Starting automated QA ({args.qa_mode}). Reports: {qa_output}", flush=True)
    bridge = WORKSPACE / "barkr-qa-portal" / "bridge" / "qa_bridge.py"
    command = [sys.executable, str(bridge), "--project", str(args.project.resolve()), "--output", str(qa_output),
               "--run-id", f"SOT-{stamp}", "--mode", args.qa_mode, "--asset", "all", "--file", str(args.input.resolve()),
               "--sot-schema", str(Path(report["database_schema"]))]
    try:
        result = subprocess.run(command, cwd=WORKSPACE, check=False)
        if result.returncode:
            return 2
        # The portal adapter reports validation failures as a completed FAILED result with exit 0.
        import csv
        with (qa_output / "run_summary.csv").open(encoding="utf-8-sig", newline="") as handle:
            status = next(csv.DictReader(handle))["status"]
        return 0 if status in {"PASSED", "WARNING"} else 1
    except (OSError, KeyError, StopIteration) as exc:
        print(f"QA execution/report error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
