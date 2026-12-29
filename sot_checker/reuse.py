"""Reuse complete, owner-scoped SOT artifacts without retaining another data copy."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from uuid import uuid4

FORMAT = "barkr-sot-reuse-v1"
MANIFEST = "sot_reuse.json"
CHECKPOINT = "sot_gate.json"
BASE_FILES = {"sot_report.json", "sot_report_original_issues.json", "sot_findings.csv", "sot_failure_summary.csv"}
OPTIONAL_FILES = {"sot_warnings.csv", "sot_warning_summary.csv", "sot_ignored.csv", "applied_ignores.json"}
ALLOWED_FILES = BASE_FILES | OPTIONAL_FILES | {CHECKPOINT, "evidence.json"}
RUN_ID = re.compile(r"RUN-[A-Z0-9]{8}")


def small_json(path, maximum=1024 * 1024):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > maximum:
        raise ValueError("Invalid SOT reuse metadata")
    return json.loads(path.read_text(encoding="utf-8"))


def scope(args, output):
    supplied = getattr(args, "sot_reuse_candidates", None)
    if not supplied:
        return None
    output = Path(output).resolve()
    path = Path(supplied)
    # The backend writes this file inside the new run, never from a browser path.
    if path.is_symlink() or path.resolve() != output.parent / "sot_reuse_candidates.json":
        raise ValueError("Invalid SOT reuse scope")
    value = small_json(path)
    if (not isinstance(value, dict) or not isinstance(value.get("owner"), str) or not value["owner"]
            or not isinstance(value.get("runs"), list) or len(value["runs"]) > 20
            or any(not isinstance(item, str) or not RUN_ID.fullmatch(item) for item in value["runs"])):
        raise ValueError("Invalid SOT reuse candidates")
    return value


def identity(args, source, fingerprint):
    # SOT covers the whole upload. Listing limits/selections are reapplied later.
    # Mode and filename also match because retained evidence contains those labels.
    return {"validation": fingerprint, "input_name": Path(source).name, "mode": args.mode}


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def regular_artifact(output, name):
    path = output / name
    if (name not in ALLOWED_FILES or path.is_symlink() or path.resolve() != path.absolute()
            or not path.is_file()):
        raise ValueError("Invalid SOT reuse artifact")
    return path


def publish(args, output, source, fingerprint, report, *, copied=None):
    """Publish only after all files needed for this SOT outcome are complete."""
    output = Path(output).resolve()
    owner = scope(args, output)
    if owner is None or fingerprint is None:
        return
    status = report["status"]
    if status not in {"PASS", "WARNING", "FAIL"}:
        raise ValueError("Incomplete SOT result")
    required = BASE_FILES | ({"evidence.json"} if status == "FAIL" else {CHECKPOINT})
    names = required | {name for name in OPTIONAL_FILES if (output / name).exists()}
    hashes = {}
    for name in sorted(names):
        path = regular_artifact(output, name)
        hashes[name] = (copied or {}).get(name) or file_hash(path)
    counts = {"records": report["records"], "checks": report["checks"],
              "failed": report.get("failure_count", len(report.get("issues", []))),
              "warnings": report.get("warning_count", 0), "ignored": report.get("ignored_count", 0)}
    payload = {"format": FORMAT, "owner": owner["owner"], "run_id": args.run_id,
               "validated_run_id": report.get("validated_run_id", args.run_id),
               "key": identity(args, source, fingerprint), "status": status, "counts": counts, "files": hashes}
    from .streaming import write_json
    write_json(output / MANIFEST, payload)
    return True


def restore(args, output, source, fingerprint, *, notice=lambda message: None):
    """A miss/corrupt candidate falls back to real validation; it never passes a gate."""
    output = Path(output).resolve()
    try:
        owner = scope(args, output)
    except (OSError, ValueError, TypeError):
        notice("SOT reuse metadata is unavailable; running fresh validation.")
        return None
    if owner is None or fingerprint is None:
        return None
    root = output.parent.parent
    for run_id in owner["runs"]:
        if run_id == args.run_id:
            continue
        candidate = root / run_id / "artifacts"
        temporary = []
        committed = []
        details = None
        try:
            if candidate.is_symlink() or candidate.resolve() != candidate.absolute():
                continue
            saved = small_json(candidate / MANIFEST)
            if (not isinstance(saved, dict) or saved.get("format") != FORMAT or saved.get("owner") != owner["owner"]
                    or saved.get("run_id") != run_id or saved.get("key") != identity(args, source, fingerprint)
                    or saved.get("status") not in {"PASS", "WARNING", "FAIL"}):
                continue
            files, counts = saved.get("files"), saved.get("counts")
            required = BASE_FILES | ({"evidence.json"} if saved["status"] == "FAIL" else {CHECKPOINT})
            if (not isinstance(files, dict) or not required <= set(files) or not set(files) <= required | OPTIONAL_FILES
                    or not isinstance(counts, dict) or set(counts) != {"records", "checks", "failed", "warnings", "ignored"}
                    or any(type(value) is not int or value < 0 for value in counts.values())
                    or (saved["status"] == "FAIL" and counts["failed"] == 0)
                    or (saved["status"] != "FAIL" and counts["failed"] != 0)):
                continue
            report = None
            if saved["status"] != "FAIL":
                # Resume already uses this compact report. Bound its size here;
                # unusually large warning metadata simply disables this fast path.
                checkpoint_path = regular_artifact(candidate, CHECKPOINT)
                checkpoint = small_json(checkpoint_path, 32 * 1024 * 1024)
                if (checkpoint.get("format") != 1 or checkpoint.get("fingerprint") != fingerprint or checkpoint.get("run_id") != run_id
                        or checkpoint.get("mode") != args.mode or checkpoint.get("status") != saved["status"]
                        or not isinstance(checkpoint.get("report"), dict)):
                    continue
                report = checkpoint["report"]
                if (report.get("status") != saved["status"] or report.get("records") != counts["records"]
                        or report.get("checks") != counts["checks"]):
                    continue
            for name, expected in files.items():
                if (output / name).exists():
                    raise ValueError("SOT output already exists")
                if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
                    raise ValueError("Invalid SOT artifact checksum")
                original = regular_artifact(candidate, name)
                destination = output / (".sot-reuse-" + uuid4().hex + ".tmp")
                temporary.append((destination, output / name))
                digest = hashlib.sha256()
                with original.open("rb") as reader, destination.open("xb") as writer:
                    while chunk := reader.read(1024 * 1024):
                        digest.update(chunk); writer.write(chunk)
                if digest.hexdigest() != expected:
                    raise ValueError("SOT artifact checksum changed")
            if args.mode == 'input' and report is not None:
                # Checkpoints deliberately omit large arrays. Restore them from
                # the complete report only after its retained bytes are verified.
                raw_report = next(path for path, destination in temporary if destination.name == 'sot_report.json')
                details = _restore_review_details(raw_report, counts, output)
                report.update(details['values'])
            # Commit only after every retained artifact is verified. The raw
            # evidence remains byte-for-byte the original validation evidence.
            for temporary_path, destination in temporary:
                os.replace(temporary_path, destination)
                committed.append(destination)
            if details is not None:
                from .streaming import mark_completed_spills
                mark_completed_spills(details['folder'], output / 'sot_report.json')
            return {"status": saved["status"], "counts": counts, "report": report,
                    "files": files, "source_run_id": run_id, "validated_run_id": saved.get("validated_run_id", run_id)}
        except (OSError, ValueError, TypeError, AttributeError):
            if details is not None:
                _discard_review_details(details)
            for destination in committed:
                destination.unlink(missing_ok=True)
            notice("A saved SOT result could not be verified; trying another match or fresh validation.")
        finally:
            for temporary_path, _ in temporary:
                temporary_path.unlink(missing_ok=True)
    return None


def _discard_review_details(details):
    for writer in details['writers'].values():
        writer.clear()
    folder = details['folder']
    if folder.exists():
        (folder / '.complete.json').unlink(missing_ok=True)
        folder.rmdir()


def _restore_review_details(path, counts, output):
    from .streaming import RowWriter, iter_report_arrays
    folder = output / ('.sot-rows-' + uuid4().hex)
    writers = {name: RowWriter(folder, name) for name in ('review_records', 'ignored_issues')}
    details = {'folder': folder, 'writers': writers}
    seen = set()
    try:
        with path.open(encoding='utf-8') as handle:
            for name, row in iter_report_arrays(handle, {'review_records', 'issues'}, seen=seen):
                if not isinstance(row, dict):
                    raise ValueError('Invalid saved SOT review evidence')
                if name == 'issues':
                    # A reusable PASS/WARNING has no active errors: raw failures
                    # in its immutable report are the accepted Ignore findings.
                    writers['ignored_issues'].append({**row, 'status': 'IGNORED', 'severity': 'INFO'})
                else:
                    writers['review_records'].append(row)
        if (seen != {'review_records', 'issues'}
                or writers['review_records'].count != counts['records']
                or writers['ignored_issues'].count != counts['ignored']):
            raise ValueError('Incomplete saved SOT review evidence')
        details['values'] = {name: writer.finish() for name, writer in writers.items()}
        return details
    except Exception:
        _discard_review_details(details)
        raise
