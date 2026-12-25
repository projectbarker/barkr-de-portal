import csv
import json
from pathlib import Path

from pipeline_reports import consolidate_reports, migrate_run, write_rows


def save(directory, name, rows):
    path = directory / name
    fields = list(dict.fromkeys(k for row in rows for k in row))
    write_rows(path, rows, fields)
    return path


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def test_combines_errors_warnings_and_db_results_with_clear_status_and_no_data_loss(tmp_path):
    raw = [save(tmp_path, 'sot_findings.csv', [{'record_id': 'bad', 'column_name': 'sale_date', 'status': 'FAIL', 'severity': 'ERROR', 'actual_value': 'invalid', 'message': 'Invalid date'}]),
           save(tmp_path, 'sot_warnings.csv', [{'record_id': 'old', 'column_name': 'source_name', 'actual_value': 'Hindman', 'message': "Accepted as Freeman's"}]),
           save(tmp_path, 'database_qa.csv', [{'json_id': 'good', 'field': 'edition', 'status': 'PASS', 'severity': 'INFO', 'actual_value': 'null', 'query': 'SELECT edition FROM ArtworkFeatures', 'reason': 'Values match'}])]
    snapshots = {p: p.read_bytes() for p in raw}
    result = consolidate_reports(tmp_path, {'run_id': 'RUN-TEST', 'status': 'FAILED', 'records': 3, 'passed': 1, 'failed': 1, 'warnings': 1})
    details = read(tmp_path / 'detailed_report.csv')
    assert [(r['record_id'], r['stage'], r['status'], r['severity']) for r in details] == [('bad', 'SOT', 'FAIL', 'ERROR'), ('old', 'SOT', 'WARNING', 'WARNING'), ('good', 'DATABASE_QA', 'PASS', 'INFO')]
    assert details[2]['query'] == 'SELECT edition FROM ArtworkFeatures'
    assert details[2]['message'] == 'Values match'
    summary = read(tmp_path / 'run_summary.csv')
    assert summary[0]['row_type'] == 'RUN' and summary[0]['status'] == 'FAILED'
    assert summary[0]['detail_errors'] == summary[0]['detail_warnings'] == summary[0]['detail_passed'] == '1'
    assert len(summary) == 4
    assert result['groups'] == 3
    assert all(p.read_bytes() == before for p, before in snapshots.items())


def test_large_detail_uses_existing_sot_groups_and_exposes_warnings_in_first_preview_rows(tmp_path):
    errors = [{'record_id': str(i), 'column_name': 'length', 'status': 'FAIL', 'severity': 'ERROR', 'message': 'Expected float'} for i in range(250)]
    save(tmp_path, 'sot_findings.csv', errors)
    save(tmp_path, 'sot_failure_summary.csv', [{'failure_type': 'Bad datatype', 'column_name': 'length', 'finding_count': 250, 'affected_records': 250, 'example_record_ids': '0\n1\n2\n3\n4'}])
    save(tmp_path, 'sot_warnings.csv', [{'record_id': 'old', 'column_name': 'source_name', 'message': 'Accepted Hindman'}])
    consolidate_reports(tmp_path, {'status': 'FAILED'})
    details = read(tmp_path / 'detailed_report.csv')
    assert len(details) == 251 and details[1]['severity'] == 'WARNING'
    groups = read(tmp_path / 'run_summary.csv')[1:]
    assert len(groups) == 2
    assert groups[0]['affected_records'] == '250' and groups[0]['example_record_ids'].splitlines() == ['0', '1', '2', '3', '4']


def test_migration_keeps_original_summary_input_evidence_and_status(tmp_path):
    run = tmp_path / 'RUN-OLD'; run.mkdir()
    output = run / 'artifacts'; output.mkdir()
    state = run / 'run.json'; state.write_text(json.dumps({'id': 'RUN-OLD', 'status': 'FAILED', 'counts': {'failed': 1}}))
    source = run / 'input.json'; source.write_text('[{"edition":null}]')
    evidence = output / 'evidence.json'; evidence.write_text('{"original":true}')
    summary = save(output, 'run_summary.csv', [{'run_id': 'RUN-OLD', 'status': 'FAILED', 'failed': 1}])
    save(output, 'sot_findings.csv', [{'record_id': 'one', 'column_name': 'edition', 'status': 'FAIL', 'message': 'Historical rule required string'}])
    before = {p: p.read_bytes() for p in (source, state, evidence, summary)}
    migrate_run(run)
    assert (run / 'report_backups/run_summary.original.csv').read_bytes() == before[summary]
    assert all(p.read_bytes() == before[p] for p in (source, state, evidence))
    assert read(summary)[0]['status'] == 'FAILED'
    first = (summary.read_bytes(), (output / 'detailed_report.csv').read_bytes())
    assert migrate_run(run)['status'] == 'already_combined'
    assert first == (summary.read_bytes(), (output / 'detailed_report.csv').read_bytes())


def test_success_without_findings_keeps_two_header_valid_reports(tmp_path):
    save(tmp_path, 'qa_findings.csv', [{'record_id': 'one', 'status': 'PASS', 'message': 'Checked'}])
    consolidate_reports(tmp_path, {'status': 'PASSED', 'records': 1, 'passed': 10, 'failed': 0, 'warnings': 0})
    assert read(tmp_path / 'run_summary.csv')[0]['status'] == 'PASSED'
    assert read(tmp_path / 'detailed_report.csv')[0]['status'] == 'PASS'


def test_reviewed_findings_and_source_notices_do_not_count_as_warnings_or_errors(tmp_path):
    save(tmp_path, 'sot_findings.csv', [])
    # Older ignored CSVs may still carry WARNING severity. Status takes priority.
    save(tmp_path, 'sot_ignored.csv', [{'record_id': 'reviewed', 'status': 'IGNORED', 'severity': 'WARNING'}])
    save(tmp_path, 'sot_warnings.csv', [{'record_id': 'approved-source', 'status': 'INFO', 'severity': 'INFO'}])
    save(tmp_path, 'database_qa.csv', [{'record_id': 'verified', 'status': 'PASS', 'severity': 'INFO'}])
    consolidate_reports(tmp_path, {'status': 'PASSED', 'warnings': 0, 'ignored': 1})
    summary = read(tmp_path / 'run_summary.csv')[0]
    assert summary['status'] == summary['sot_status'] == summary['qa_status'] == 'PASSED'
    assert summary['detail_errors'] == summary['detail_warnings'] == '0'
    assert summary['detail_passed'] == summary['detail_ignored'] == summary['detail_info'] == '1'
    assert {row['status'] for row in read(tmp_path / 'detailed_report.csv')} == {'PASS', 'INFO', 'IGNORED'}


def test_execution_failure_without_prior_summary_is_in_both_reports(tmp_path):
    run = tmp_path / 'RUN-ERROR'; run.mkdir()
    (run / 'run.json').write_text(json.dumps({'id': 'RUN-ERROR', 'status': 'FAILED', 'error': 'Database unavailable', 'counts': {'records': 5}}))
    migrate_run(run)
    assert read(run / 'artifacts/run_summary.csv')[0]['status'] == 'FAILED'
    row, = read(run / 'artifacts/detailed_report.csv')
    assert row['message'] == 'Database unavailable' and row['stage'] == 'EXECUTION' and row['severity'] == 'ERROR'


def test_active_runs_are_not_migrated(tmp_path):
    (tmp_path / 'run.json').write_text('{"id":"RUN-ACTIVE","status":"RUNNING"}')
    assert migrate_run(tmp_path)['status'] == 'active_run_skipped'
    assert not (tmp_path / 'artifacts').exists()


def test_csv_formula_safety_is_preserved_in_combined_reports(tmp_path):
    save(tmp_path, 'sot_findings.csv', [{'record_id': '=1+1', 'column_name': 'edition', 'status': 'FAIL', 'message': 'Bad datatype'}])
    consolidate_reports(tmp_path, {'status': 'FAILED'})
    assert read(tmp_path / 'detailed_report.csv')[0]['record_id'] == "'=1+1"


def test_empty_cancelled_run_gets_two_reports_without_claiming_checks_passed(tmp_path):
    (tmp_path / 'run.json').write_text('{"id":"RUN-CANCELLED","status":"CANCELLED","counts":{"checks":0}}')
    migrate_run(tmp_path)
    assert read(tmp_path / 'artifacts/run_summary.csv')[0]['status'] == 'CANCELLED'
    assert read(tmp_path / 'artifacts/detailed_report.csv') == []
