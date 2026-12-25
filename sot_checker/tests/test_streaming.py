"""Large SOT files retain strict rules and complete evidence with bounded RAM."""
import importlib
import io
import json
import sys
import tracemalloc
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sot_checker.checker import check_sot_json
from sot_checker.loader import sot_schema_verifier as verifier
from sot_checker.streaming import JsonRows, NativeIssues, Rows, write_json
from sot_checker.reporting import write_reports


@pytest.fixture(params=["sot_checker", "pushing_data_to_db"])
def stream(request):
    return importlib.import_module(f"{request.param}.loader.json_stream")


@pytest.mark.parametrize("chunk_size", [1, 2, 3, 7, 64, 65536])
def test_boundaries_preserve_types_escapes_order_and_duplicate_keys(stream, chunk_size):
    text = '[{"ID":"first","ID":"last","text":"bracket ] \\\" \\u00e9", "values":[1,1.0,-2.5e+10,true,null]}, {"ID":"second"}]'
    records = list(stream.iter_json_records(io.StringIO(text), chunk_size=chunk_size,
                   object_pairs_hook=verifier._TrackedDict, parse_constant=verifier._reject_nonstandard_number))
    expected = json.loads(text, object_pairs_hook=verifier._TrackedDict)
    assert records == expected
    assert records[0].duplicate_keys == ["ID"]
    assert list(records[0]) == ["ID", "text", "values"]
    assert type(records[0]["values"][0]) is int
    assert type(records[0]["values"][1]) is float


def test_yields_before_reading_the_complete_file(stream):
    class Chunked(io.StringIO):
        def read(self, size=-1):
            assert 0 < size <= 65536, "Unbounded source read"
            return super().read(size)

    text = json.dumps([{"ID": str(i), "text": "x" * 1000} for i in range(300)])
    handle = Chunked(text)
    records = stream.iter_json_records(handle)
    assert next(records)["ID"] == "0"
    assert handle.tell() < len(text)
    assert sum(1 for _ in records) == 299


def test_progress_streams_completed_records_without_guessing_the_total(tmp_path, monkeypatch):
    import sot_checker.checker as checker
    payload = json.loads((ROOT / 'sot_checker/examples/watch_valid.json').read_text())
    source = tmp_path / 'source.json'
    source.write_text(json.dumps(payload * 501), encoding='utf-8')
    ticks = iter(range(0, 1000, 3))
    monkeypatch.setattr(checker, 'monotonic', lambda: next(ticks))
    updates = []
    report = checker.check_sot_json(source, tmp_path / 'report.json', progress=lambda processed, total: updates.append((processed, total)))
    assert updates == [(0, None), (250, None), (500, None), (501, 501)]
    assert report['records'] == 501 and report['status'] == 'PASS'


def test_invalid_trailing_json_never_reports_a_known_complete_total(tmp_path):
    source = tmp_path / 'source.json'; source.write_text('[{"ID":"fixture"}] garbage', encoding='utf-8')
    updates = []
    report = check_sot_json(source, tmp_path / 'report.json', progress=lambda count, total: updates.append((count, total)))
    assert report['status'] == 'FAIL'
    assert all(total is None for count, total in updates)


@pytest.mark.parametrize("bad", ['{"x":1e}', '{"x":invalid}', '1e}'])
def test_definite_syntax_error_does_not_buffer_the_rest_of_a_large_file(stream, bad):
    text = "[" + bad + "," + json.dumps([{"x": "a" * 1000}] * 300)[1:]
    handle = io.StringIO(text)
    with pytest.raises(ValueError):
        list(stream.iter_json_records(handle))
    assert handle.tell() < len(text)


@pytest.mark.parametrize("text", [
    "", "[", "[{", '[{"x":1},]', '[{"x":1}] trailing',
    '[{"x":1} {"x":2}]', '[{"x":1e}]', '[{"x":01}]',
    '[{"x":"bad\\q"}]', '[{"x":NaN}]', '[{"x":Infinity}]',
])
def test_invalid_json_is_never_partially_accepted(stream, text):
    with pytest.raises(ValueError):
        list(stream.iter_json_records(io.StringIO(text), chunk_size=2,
                                      parse_constant=verifier._reject_nonstandard_number))


@pytest.mark.parametrize("text", ["null", "true", "42", '"text"'])
def test_scalar_root_is_not_a_record(stream, text):
    with pytest.raises(stream.InvalidRoot):
        list(stream.iter_json_records(io.StringIO(text), chunk_size=1))


def test_single_record_and_empty_array(stream):
    assert list(stream.iter_json_records(io.StringIO('{"ID":"single"}'))) == [{"ID": "single"}]
    assert list(stream.iter_json_records(io.StringIO("[]"))) == []


def sample():
    return json.loads((ROOT / "sot_checker/examples/watch_valid.json").read_text())[0]


def write_source(path, count, *, malformed=False):
    record = sample()
    record["year_manufactured"] = "invalid-year"
    with path.open("w", encoding="utf-8") as handle:
        handle.write("[")
        for i in range(count):
            if i:
                handle.write(",")
            record["ID"] = f"{i:08x}-0000-4000-8000-000000000000"
            json.dump(record, handle)
        handle.write(", {invalid]" if malformed else "]")


def test_late_parse_error_discards_partial_ignored_verdict(tmp_path):
    source = tmp_path / "source.json"
    write_source(source, 300, malformed=True)
    original_bytes = source.read_bytes()
    report = check_sot_json(source, tmp_path / "report.json", accepted_columns={"year_manufactured", "$file"})
    assert report["status"] == "FAIL"
    assert report["records"] == report["checks"] == report["ignored_count"] == 0
    assert not report["review_records"] and not report["ignored_issues"]
    assert [row["column_name"] for row in report["issues"]] == ["$file"]
    assert report["original_issues"][0]["problematic_key"] == "$file"
    assert source.read_bytes() == original_bytes


def test_large_unignored_failure_keeps_every_detail_and_summary_count(tmp_path):
    source = tmp_path / "source.json"
    write_source(source, 300)
    report = check_sot_json(source, tmp_path / "report.json")
    assert report["status"] == "FAIL" and len(report["issues"]) == 600
    assert isinstance(report["issues"], JsonRows)
    write_reports(tmp_path, report)
    import csv
    with (tmp_path / "sot_findings.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 600 and rows[-1]["record_index"] == "299"
    assert all(row["status"] == "FAIL" for row in rows)
    assert sum(group["finding_count"] for group in report["failure_summary"]) == 600
    assert all(group["affected_records"] == 300 for group in report["failure_summary"])


def test_ignored_findings_and_coverage_spill_without_linear_memory_growth(tmp_path):
    peaks = []
    for count in (500, 3500):
        folder = tmp_path / str(count)
        folder.mkdir()
        source = folder / "source.json"
        write_source(source, count)
        tracemalloc.start()
        try:
            report = check_sot_json(source, folder / "report.json", accepted_columns={"year_manufactured"})
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
        assert report["status"] == "PASS" and report["issues"] == []
        assert report["records"] == count
        # The CSV datatype rule and SQL integer compatibility rule both fail.
        assert report["ignored_count"] == 2 * count
        assert report["ignored_groups"] == 2
        assert report["ignored_columns"] == ["year_manufactured"]
        assert isinstance(report["ignored_issues"], JsonRows)
        assert isinstance(report["review_records"], JsonRows)
        assert report["ignored_issues"][-1]["record_index"] == count - 1
        raw = json.loads((folder / "report.json").read_text())
        assert raw["status"] == "FAIL" and len(raw["issues"]) == 2 * count
        assert all(row["status"] == "FAIL" for row in raw["issues"])
        assert raw["failure_summary"][0]["affected_records"] == count
        assert len(report["original_issues"][0]["affected_ids"]) == count
        write_reports(folder, report)
        assert not report["failure_summary"]
    # Generous absolute headroom avoids a timing/RSS assertion but catches
    # reintroducing the full payload, per-record index or expanded issue list.
    assert peaks[1] < peaks[0] + 8 * 1024 * 1024, peaks


def test_duplicate_ids_do_not_copy_one_records_failure_onto_another(tmp_path):
    row = sample()
    source = tmp_path / "source.json"
    source.write_text(json.dumps([row, {**row, "year_manufactured": "invalid-year"}]))
    report = check_sot_json(source, tmp_path / "report.json")
    assert len(report["issues"]) == 2
    assert [issue["record_index"] for issue in report["issues"]] == [1, 1]
    assert report["original_issues"][0]["affected_ids"] == [row["ID"]]


def test_native_group_order_and_deduplication_survive_cache_eviction(tmp_path):
    native = NativeIssues()
    try:
        for i in range(1050):
            native.add(verifier._issue(str(i), "invalid", "first"))
        native.add(verifier._issue("0", "invalid", "first"))
        native.add(verifier._issue("0", "invalid", "second"))
        rows = native.save(tmp_path / "native.json")
        assert len(rows) == 1050
        assert rows[0] == {"problematic_key": "0", "issue": "invalid", "affected_ids": ["first", "second"]}
        assert rows[-1]["problematic_key"] == "1049"
    finally:
        native.close()


def test_interrupted_report_write_keeps_previous_complete_file(tmp_path):
    class Broken(Rows):
        def __len__(self):
            return 2

        def __iter__(self):
            yield {"first": True}
            raise OSError("fixture disk failure")

    path = tmp_path / "report.json"
    path.write_text('{"previous":true}')
    with pytest.raises(OSError, match="fixture disk failure"):
        write_json(path, {"issues": Broken()})
    assert json.loads(path.read_text()) == {"previous": True}
    assert not list(tmp_path.glob("*.tmp"))
