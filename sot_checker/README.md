# SOT checker

The portal's default Full pipeline mode runs SOT, database loading, and database QA. SOT only mode validates the entire JSON against SOT rules, produces reports, and never connects to the database or runs local JSON QA. Database QA is a separate workflow for existing stored records. Only explicit Load only mode bypasses these checks. This document also describes the corresponding CLI workflow.

The active SOT gate now calls the supplied original `loader.verify_sot_json` implementation. It reads the eight original asset CSVs and SQL schema in `SOT_Guidelines/`, then passes successful files to the existing automated QA engine.

The SQL reference keeps the configured filename `barkr-unified-db-dev.sql` and
contains the supplied `Database_Updated_barkr-unified-db-v2.sql` schema. Its columns
were verified against the staging catalog using a read-only connection on
2026-12-29. It includes Card's ordered player/team links, nullable Memorabilia
year, and the supplied nullable Watch flags. Changing this reference never
executes DDL against the configured database.

For every asset type, the user-approved missing-string policy (Card and
Memorabilia 2026-12-29, extended to Artwork, Watch, Jewelry, Car, Jet and GPU the
same day) allows JSON `null` or the literal `"N/A"` for declared text fields stored
in text columns, including text option fields, `source_name`, `data_source` and
scalar player/team values. It applies in both verifier copies and the downstream
JSON QA engine. Text that is stored as a typed value stays strict: Artwork's
yes/no `signed`/`dated`/`titled` flags (booleans) and Car's `year_of_manufacture`
(an integer).

One null is flagged for review instead (user decision, 2026-12-29): a Memorabilia
record whose `year_of_issuance` is null gets the SOT finding "Missing value needs QA
review" (`REVIEW_WHEN_NULL` in both verifier copies). Like any SOT error it blocks
loading until QA either enters the verified year in QA Review or Ignores the
finding; an ignored record loads with an empty year, which the database accepts
only after the Card/Memorabilia v2 migration. Card's null year stays optional. Keys and their order remain required;
supplied non-missing values retain their validation. UUIDs, asset routing, dates,
numeric values, booleans and non-string list members retain their existing rules.
The source files are never rewritten, and loaders retain their documented storage
policies.

```text
sot_checker/
  confirm_sot_json.py          configurable SOT -> QA entry point
  checker.py                   adapts original findings for the portal
  retrieve_cloud_json.py       original Cloud Storage downloader
  loader/                     SOT verifier, database-compatibility verifier, source policy
  SOT_Guidelines/              eight supplied CSVs + barkr-unified-db-dev.sql
  examples/watch_valid.json    synthetic sample based on the Watch guide
  reference/                  original confirmation script + previous adapter implementation
  reports/                    generated run artifacts
```

The dispatcher and eight asset database loaders live in [../pushing_data_to_db/](../pushing_data_to_db/README.md). This folder retains offline SOT validation and its supporting guidelines.

The supplied files were copied from Downloads. Integration changes correct `sot_schema_verifier.DATABASE_SCHEMA_PATH` and apply the user-approved source lists in `SOT_Guidelines/source_name_policy.json`. This JSON overrides only the `source_name` options for Artwork, Jewelry, Card, Car, Memorabilia, Watch, and Jet. GPU retains its CSV source options. The Artwork CSV also accepts strings or null for edition and provenance, as requested. The SQL reference now includes the supplied Card/Memorabilia v2 loader changes: ordered Card player/team links, `CardLeagueTeam`, and nullable Memorabilia `year_of_issuance`. Card lists retain per-element type and varchar checks. The supplied Card and Memorabilia CSVs already matched the repository and remain unchanged. Existing databases require the explicit [migration](../barkr-database-qa/sql/migrations/README.md). Python uses the `.py` sources. The prior engine-JSON-based checker is archived in `reference/` and is no longer active.

From the workspace root:

```powershell
python -m pip install -r sot_checker/requirements.txt
# Required for the existing automated QA engine:
python -m pip install -r barkr-database-qa/requirements.txt
python sot_checker/confirm_sot_json.py --input "path/to/standardized.json"
```

The default flow is **JSON -> CSV/SQL SOT validation with approved source policy -> Pushing data to DB -> DB QA -> Report**. SOT errors create reports and block loading and QA. Accepted historical source names produce yellow warnings and allow the pipeline to continue. The bridge repeats the SOT gate, then calls `pushing_data_to_db.general_loader_script.run_loader` for each selected asset using the original selected records. Loading and QA use the same database configuration from the QA engine. Loading writes records; the subsequent QA session is read-only. The standalone cloud downloader is separate from this flow.

The original loaders commit per record and skip duplicate JSON IDs. If any loader fails, QA is skipped and a failure report is generated; already committed records remain. In the portal, asset filters and listing limits select the same records for loading and QA after the complete upload passes SOT. Original uploads are retained unchanged, with loader inputs saved separately under each run's `push_input/` directory.

SOT reads the input incrementally, validating one record at a time against the same strict CSV and SQL rules. It does not load a second full-file copy to prepare portal findings. On reruns, saved column-wide Ignore decisions are read before validation and each finding is classified immediately. Unaccepted findings, unreadable or incomplete JSON, and empty inputs still block the pipeline. Closing delimiters and trailing data are checked before a verdict is published.

Growing detail and coverage arrays spill to private `.sot-rows-*` files beside the report after 128 rows. Native issue grouping/deduplication uses a temporary SQLite database on local temporary disk, not the runtime bucket. Completed JSON reports are written incrementally and published by atomic rename; raw native evidence, exact ignored counts and full CSV detail are retained. Large `check_sot_json` result arrays are repeatable disk-backed sequences rather than Python lists: iterate them, or use `sot_checker.streaming.write_json` instead of `json.dumps` to serialize the result. This change addresses SOT memory usage; downstream load/QA readers are separate.

The portal automatically removes owned working files after final evidence and combined reports have been written successfully, including runs that finish with QA findings or a downstream execution failure. The standalone SOT commands remove them after their CSV reports finish. Uploads, raw/native JSON reports, CSV downloads, Ignore snapshots and resume checkpoints are retained. Report-generation failures keep working files for recovery; cleanup failures are logged without changing the QA result. Only marked, unchanged working directories created by this version are eligible: older unmarked directories and unexpected contents are preserved. Cloud Storage's configured soft-delete retention still applies to deleted objects.

Direct Python callers should finish consuming disk-backed arrays and writing their reports, then call `cleanup_completed_spills(output_directory, required_reports=(...))` from `sot_checker.streaming` with the final report filenames. Calling it earlier leaves working data in place. The pipeline calls it from its finalization step, not from report previews or intermediate SOT CSV generation.

`Hindman` and `Hindman/Freeman's` are accepted as historical aliases of `Freeman's` wherever Freeman's is approved (Artwork, Jewelry, Card, Memorabilia, Watch). Current names such as `Freeman's`, `Freemans`, and `Freeman’s` pass without a warning. Case, whitespace, apostrophe, and underscore variations are accepted. The raw uploaded values are preserved; database comparisons still verify the actual stored values. Other unapproved sources and invalid datatypes remain errors. Jets accept VREF, Aircraft Bluebook, and Aircraft Post.

Warnings are retained in internal SOT evidence with record IDs, original source values, current names, explanations, and suggested actions. The portal combines warnings and errors into the two run reports, displaying warnings in yellow. A successful DB run with SOT warnings finishes as WARNING; any SOT or DB error takes priority and finishes as FAILED. When a portal rerun has applied Ignore decisions to all blocking SOT findings, ignored findings and policy-approved historical source-name notices remain recorded as informational evidence and do not add warnings. SOT and the run can then finish as Passed if later checks pass. Independent warnings and failures still affect the result. Existing completed runs retain their historical results; rerun the upload to apply this policy.

For a local check without connecting to PostgreSQL:

```powershell
python sot_checker/confirm_sot_json.py --input sot_checker/examples/watch_valid.json --check-only
# Or use the SOT-only portal workflow (no database access):
python sot_checker/confirm_sot_json.py --input sot_checker/examples/watch_valid.json --qa-mode input
```

SOT validation uses only Python's standard library. The supplied asset loaders require `psycopg2-binary` and `python-dotenv`. The automatic QA stage retains the engine's full dependencies, including `python-docx`. The separate downloader requires an installed and authenticated `gcloud` CLI.

The original verifier accepts a single record object or an array of records. It checks exact key spelling/case, missing and unexpected keys, CSV key order, strict JSON datatypes, dates, configured option lists, nested price objects, and compatibility with the supplied PostgreSQL SQL schema. For example, a CSV `float` requires a JSON float, and Watch 0/1 flags require integers. Wrapper objects such as `{"records": [...]}` are not part of this original format. Original source policies/descriptions are interpreted only as implemented by the supplied verifier; the gate does not execute prose or repair values. The pipeline adds a non-empty-input requirement because the original verifier permits an empty array.

User-approved Artwork null policy: `edition` and `provenance` accept a JSON string or `null`. Both keys must still be present in SOT order. Other datatypes remain errors. The Artwork CSV and downstream QA datatype descriptions reflect this rule; both mapped PostgreSQL columns are already nullable.

Each run retains:

- `sot_report.json`: portal-compatible PASS/WARNING/FAIL summary, input/CSV/SQL/source-policy fingerprints, inspected-field counts, errors, and separate warnings.
- `sot_report_original_issues.json`: the original verifier's unchanged consolidated issue-list format (`problematic_key`, `issue`, `affected_ids`).
- `qa/`: QA artifacts after a pass. Internal CSV evidence is also retained for reporting and review.

Portal runs also write `sot_failure_summary.csv`: one row per field/failure group, affected-record and finding counts, up to five example record IDs, actual examples, expected values, resolution guidance, and the CSV/SQL rule source. A record can belong to multiple groups, so affected-record counts must not be summed across groups. Detailed findings distinguish `[KEY NOT PRESENT]`, JSON `null`, an empty string (`""`), numeric text (`"30.4"`), and numeric values (`30.4`). Reports explain that a present source name can fail an allowed-value check. These explanations do not change the original validation rules.

The portal exposes exactly two CSVs per run: `run_summary.csv` (overall result, totals, and grouped SOT/QA findings with example IDs) and `detailed_report.csv` (all SOT errors, SOT warnings, and QA check rows). Details include stage, status, severity, record ID, field, actual/expected values, and the reason. Summary previews use readable cards; warnings are yellow and errors are red. Detailed previews are bounded; CSV downloads contain every row. Original stage CSVs and JSON evidence remain internal.

To combine existing completed portal runs without repeating validation or database QA:

```powershell
python barkr-qa-portal/bridge/pipeline_reports.py barkr-qa-portal/runtime
```

This streams the retained CSVs, backs up each original run summary, and preserves input JSON, raw evidence, and historical validation status. Active runs are skipped. Repeating it skips unchanged reports and rebuilds them if a source CSV was updated.

To refresh explanations for a completed historical run without rerunning SOT or database QA:

```powershell
python sot_checker/refresh_reports.py barkr-qa-portal/runtime/RUN-943088A3
```

This checks the retained input and guideline fingerprints, preserves the original CSV in the run's `report_backups/`, and rebuilds the detailed CSV and grouped summary. Input JSON, historical validation results, and original JSON evidence remain unchanged.

Use `--output`, `--qa-output`, `--database-schema`, and `--project` to override report locations, SQL schema, or the downstream QA project. SOT CSVs always come from this package's `SOT_Guidelines/`; `--project` does not replace them with engine JSON rules. Default reports go into a unique folder under `sot_checker/reports/`.

Exit codes: 0 = requested checks completed with no errors (warnings allowed); 1 = SOT/QA failures; 2 = execution/report errors, including loader failures. The CLI full pipeline runs SOT, pushes selected records on PASS or WARNING, then starts PostgreSQL QA after loading succeeds. The portal defaults to this full pipeline; explicit Load only mode remains available. The complete supplied JSON must have no SOT errors before asset/listing limits are applied. Value failures can be corrected in QA Review and rerun; spelling, missing/extra keys, and ordering failures require editing the source structure and uploading it again. Database discovery runs have no input JSON and keep their existing behavior.

Tests:

```powershell
python -m pytest sot_checker/tests barkr-qa-portal/bridge/test_qa_bridge.py barkr-qa-portal/bridge/test_review_tools.py -q
```
