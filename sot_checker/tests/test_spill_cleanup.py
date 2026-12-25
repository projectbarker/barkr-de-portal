"""Remove only owned working files, and only after reports finish successfully."""
import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sot_checker.checker import check_sot_json
from sot_checker.reporting import write_reports
from sot_checker.streaming import SPILL_MARKER, cleanup_completed_spills

CSV_REPORTS = ("sot_findings.csv", "sot_failure_summary.csv")


@pytest.fixture
def spilled(tmp_path):
    source = tmp_path / "source.json"
    row = json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())[0]
    source.write_text(json.dumps([{**row, "ID": f"{i:08x}-0000-4000-8000-000000000000",
                                  "year_manufactured": "invalid-year"} for i in range(150)]))
    output = tmp_path / "artifacts"
    output.mkdir()
    report = check_sot_json(source, output / "sot_report.json")
    folder, = output.glob(".sot-rows-*")
    assert (folder / SPILL_MARKER).is_file()
    return source, output, report, folder


def clean(output):
    return cleanup_completed_spills(output, required_reports=CSV_REPORTS)


def test_cleanup_waits_for_complete_reports_and_preserves_source_and_evidence(spilled):
    source, output, report, folder = spilled
    retained = {path: path.read_bytes() for path in [source, output / "sot_report.json",
                                                    output / "sot_report_original_issues.json"]}
    assert clean(output) == [] and folder.exists()
    write_reports(output, report)
    (output / "sot_failure_summary.csv").write_text("")
    assert clean(output) == [] and folder.exists()
    write_reports(output, report)
    retained.update({output / name: (output / name).read_bytes() for name in CSV_REPORTS})
    assert clean(output) == []
    assert not folder.exists()
    assert all(path.read_bytes() == before for path, before in retained.items())
    assert clean(output) == []  # Idempotent after cleanup.


def test_cleanup_cannot_bypass_final_report_requirements(spilled):
    source, output, report, folder = spilled
    assert cleanup_completed_spills(output, required_reports=())
    assert folder.exists() and (folder / "issues.jsonl").exists()


@pytest.mark.parametrize("change", ["missing-report", "replaced-report", "missing-native", "unmarked", "corrupt-marker", "wrong-owner", "foreign-report"])
def test_incomplete_or_unrecognized_spills_are_retained(spilled, change):
    source, output, report, folder = spilled
    write_reports(output, report)
    if change == "missing-report":
        (output / "sot_report.json").unlink()
    elif change == "replaced-report":
        (output / "sot_report.json").write_text("{}")
    elif change == "missing-native":
        (output / "sot_report_original_issues.json").unlink()
    elif change == "unmarked":
        (folder / SPILL_MARKER).unlink()
    elif change == "corrupt-marker":
        (folder / SPILL_MARKER).write_text("{invalid")
    else:
        path = folder / SPILL_MARKER
        metadata = json.loads(path.read_text())
        metadata.update({"owner": "another-directory"} if change == "wrong-owner" else {"report": "../source.json"})
        path.write_text(json.dumps(metadata))
    clean(output)
    assert folder.exists() and (folder / "issues.jsonl").exists()
    assert source.is_file()


def test_unknown_files_are_never_deleted(spilled):
    source, output, report, folder = spilled
    write_reports(output, report)
    unexpected = folder / "keep-this.txt"
    unexpected.write_text("outside the generated working-file contract")
    assert any("unexpected contents" in message for message in clean(output))
    assert unexpected.read_text() == "outside the generated working-file contract"
    assert (folder / "issues.jsonl").exists()


def test_redirected_directory_is_never_followed_for_cleanup(spilled, monkeypatch):
    source, output, report, folder = spilled
    write_reports(output, report)
    resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        if path == folder:
            return output.parent / "outside-the-run"
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirected)
    assert clean(output) == []
    assert (folder / "issues.jsonl").is_file()


def test_cleanup_failure_is_retryable_and_keeps_completed_reports(spilled, monkeypatch):
    source, output, report, folder = spilled
    write_reports(output, report)
    unlink = Path.unlink

    def denied(path, *args, **kwargs):
        if path == folder / "issues.jsonl":
            raise PermissionError("fixture file lock")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", denied)
        assert any("PermissionError" in message for message in clean(output))
    assert (folder / SPILL_MARKER).is_file()
    assert json.loads((output / "sot_report.json").read_text())["records"] == 150
    assert clean(output) == [] and not folder.exists()


@pytest.mark.parametrize("package", ["sot_checker", "pushing_data_to_db"])
def test_standalone_check_cleans_working_files_after_csv_output(spilled, package):
    source, output, report, folder = spilled
    # The existing first check is a separate attempt in the same output folder.
    # Its evidence gets replaced, so its marker must not authorize deletion.
    before = source.read_bytes()
    cli = importlib.import_module(f"{package}.confirm_sot_json")
    assert cli.main(["--input", str(source), "--output", str(output / "sot_report.json"), "--check-only"]) == 1
    assert source.read_bytes() == before
    assert list(output.glob(".sot-rows-*")) == [folder]
    assert len(json.loads((output / "sot_report.json").read_text())["issues"]) == 300
    assert all((output / name).stat().st_size > 0 for name in CSV_REPORTS)
