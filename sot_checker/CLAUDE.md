# Claude guide: sot_checker (SOT gate)

The first stage of every JSON run. It checks the **whole** uploaded file against the source-of-truth (SOT) guidelines before anything is loaded. Root rules in [../CLAUDE.md](../CLAUDE.md) apply. Long form: [README.md](README.md).

## Layout

```
confirm_sot_json.py     CLI: SOT, then (optionally) loading and QA. Same file as ../pushing_data_to_db/confirm_sot_json.py
checker.py              check_sot_json / verify_sot_json: adapts the original verifier's findings for the portal
reporting.py            sot_report.json, sot_report_original_issues.json, sot_failure_summary.csv, detailed CSV rows
refresh_reports.py      Rebuilds explanations for a finished run without re-validating
retrieve_cloud_json.py  Separate downloader for a gs:// JSON file (uses the gcloud CLI); not part of the portal flow
loader/                 The supplied verifier: sot_schema_verifier.py, db_schema_verifier.py, source_policy.py
SOT_Guidelines/         The rules: 8 "DM-QA SOT Features of All Assets - <Asset>.csv", barkr-unified-db-dev.sql,
                        source_name_policy.json (approved source names and historical aliases)
examples/               Synthetic sample input (watch_valid.json)
reference/              Archived earlier implementation. Read it for history; never edit or import it
tests/                  pytest
reports/                CLI output (git-ignored)
```

## Rules for this folder

- **The verifier is strict on purpose.** It checks exact key spelling and case, missing and unexpected keys, CSV key order, strict JSON types (a CSV `float` needs a JSON float; 0/1 flags need integers), dates, option lists, nested price objects and compatibility with the SQL schema. Don't loosen a check to make a file pass. Value errors are fixed in QA Review and rerun; structural errors (spelling, missing or extra keys, order) are fixed at the source and uploaded again.
- **The whole file passes or nothing loads.** SOT runs on the complete upload, before any listing limit or selection. Any SOT error blocks loading and QA. An empty array is rejected (the pipeline's own addition).
- **Warnings are different from errors.** Accepted historical source names (for example `Hindman` → `Freeman's`) produce yellow warnings and let the run continue; the run then finishes as WARNING unless a portal rerun has reviewed and ignored all blocking SOT findings. In that reviewed rerun, approved source notices become informational; ignored findings themselves never add warnings. Independent warnings and errors retain their normal effects. Unapproved sources and wrong types stay errors.
- **The guidelines are data.** Change `SOT_Guidelines/*.csv`, the SQL or `source_name_policy.json` only from the business's workbooks or an explicit user decision, never to make an upload pass. The policy overrides only `source_name` options (GPU keeps its CSV list). Follow the `sot-rules` skill, and keep the QA engine's mappings (`../barkr-database-qa/config/sot_feature_rules/`) consistent in the same change.
- **Keep the verifier copies in step.** `loader/` is duplicated in `../pushing_data_to_db/loader/`; the copies differ only in how they locate `SOT_Guidelines/`. Change both.
- **Reports keep the original evidence.** `sot_report_original_issues.json` is the original verifier's format, unchanged (`problematic_key`, `issue`, `affected_ids`); the portal's CSVs are derived from it. Raw values are preserved; source policy matching ignores case, whitespace, apostrophe and underscore differences only.

## Exit codes (CLI)

`0` checks finished with no errors (warnings allowed) · `1` SOT or QA failures · `2` execution or report errors, including loader failures.

## Commands

```bash
python sot_checker/confirm_sot_json.py --input sot_checker/examples/watch_valid.json --check-only   # SOT only, no database
python sot_checker/confirm_sot_json.py --input <file> --qa-mode input                               # SOT + local JSON QA
python -m pytest sot_checker/tests -q
```

SOT validation uses only the standard library; the later stages need `psycopg2-binary`, `python-dotenv` and (for QA) `python-docx`.
