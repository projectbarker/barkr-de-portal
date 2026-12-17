# Claude guide: barkr-database-qa (QA engine)

The QA engine checks listing data against the SOT feature rules and, for loaded data, against the PostgreSQL database. The portal calls it through `barkr-qa-portal/bridge/`; it also has its own CLI. Root rules in [../CLAUDE.md](../CLAUDE.md) apply. Long-form documentation, including the per-asset schema paths and every CLI example: [README.md](README.md).

## Layout

```
main.py, src/main.py     CLI: --qa-source local|google-cloud|check-json, --asset-type, --mode seed-and-verify|verify-only,
                         --limit / --limit-per-source / --balanced-sample, --input-file, --dry-run, --table, --rule
pipeline.py              Older QA-gated hand-off to the JSON loader (pipeline_state/ prevents reprocessing)
src/
  database.py            DbConfig from the environment; reads ../.env only when it exists (the hosted portal has none)
  db_verifier.py         Database QA: record discovery, focused per-field SQL, FK paths, price rows (AssetPrice)
  db_pipeline.py         CLI orchestration of the input/check-json/google-cloud modes
  file_qa_engine.py, qa_engine.py, validators/   JSON and table checks (one module per rule family)
  validators/source_url.py   Compares fields with the live auction page (binary PASS/FAIL policy)
  schema_manifest.py, schema_initializer.py      Required tables per asset; additive migrations (never drops data)
  *_loader.py            The CLI's own input loaders (seed-and-verify); the portal loads through ../pushing_data_to_db instead
  report_*.py, verified_report*.py, asset_report_groups.py   JSON/CSV/DOCX reports
config/
  qa_rules.json          Global switches and per-rule settings (the portal shows them read-only)
  sot_feature_rules/     <asset>.json mappings + index.json: generated from the Excel workbooks (sot-rules skill)
sql/schema.sql           Verified schema (identical to verified-barkr-database.sql); quoted mixed-case identifiers
scripts/                 Maintenance tools (see "Scripts" below)
tests/                   pytest; PostgreSQL tests need ARTWORK_TEST_PORT
input/ check/ reports/ logs/ notifications/   Local working folders, git-ignored. On the VM, input/ and check/ are bucket prefixes
```

## Rules for this folder

- **Database QA is read-only.** Verification sessions are set read-only, with a 120 s statement timeout; `QA_SOURCE_MODE=READ_ONLY` protects source tables. Keep any new query inside that session; never add writes to `db_verifier.py`.
- **Local CLI runs change the database's structure.** `main.py --qa-source local` first runs schema initialization (`ensure_barkr_schema`) on the `.env` database, even with `--mode verify-only`. It creates missing tables, adds columns and drops NOT NULL on lookup keys; it never drops data. Only `--dry-run` returns before that. `--mode seed-and-verify` then loads into it. `google-cloud` and `check-json` don't initialize, and the portal never does. Pick the target first; see the `cloud-sql-safety` skill.
- **Findings are never softened.** Missing evidence is a FAIL (`SRC-VERIFY-NOT-FOUND`), not a pass and not a mismatch. Missing prices stay unverified. NULL means missing information; don't invent sentinel lookup rows or option lists.
- **Mappings are generated, not hand-edited.** Change `config/sot_feature_rules/*.json` with the `sync_*_process.py` / `generate_sot_feature_rules_from_excel.py` scripts, then `write_sot_feature_rules_reference.py`. `mapping_count` must equal the number of mappings. `tests/test_db_pipeline_foundations.py` pins workbook names, sheets and counts, so update it in the same change. See `sot-rules`.
- **Identifiers stay quoted mixed case** (`"AssetListing"`, `"AssetPrice"`), exactly as in `sql/schema.sql`.
- **Configuration is read from the environment.** `src/database.py` loads the workspace-root `.env` only when present. The portal sets `BARKR_ENV_OVERRIDE=1` so a saved `.env` wins locally. In production there is no `.env`: `DB_*` come from the container.

## Scripts

Read-only or file-only (they write JSON/reports, never the database):
- `check_asset_schema_alignment.py`, `review_gpu_workbook.py`, `validate_gpu_workbook_pipeline.py`, `validate_schema_aligned_prices.py`, `recheck_currency_query_errors.py`, `recheck_remaining_failures.py`: read-only SQL.
- `group_database_reports.py`, `update_reports_from_live_audits.py`: regroup saved reports.
- `sync_*_process.py`, `align_car_process_rules.py`, `generate_sot_feature_rules_from_excel.py`, `write_sot_feature_rules_reference.py`: regenerate mappings from workbooks.
- `normalize_artwork_units.py`: rewrites the given JSON files **only with `--write`**, after backing each one up.

Change the database. Preview first, then run only with the user's explicit OK naming the database. Both scripts require `--database` to match the configured `DB_NAME`, and only preview without `--execute`:
- `delete_asset_data.py --database <name> --asset-type ... [--execute]`: deletes the selected asset types' listings and their dependent rows.
- `truncate_public_data.py --database <name> [--execute]`: empties every table. Never against a shared database.

Also write: `main.py --source database` without `--dry-run` (creates and fills `qa_runs` / `qa_results`); `src/create_database.py` and `src/load_qa_test_data.py` (create a database, the schema, the `qa_sandbox` schema); `src/load_data.py` (loads a seed file).

## Tests

```bash
cd barkr-database-qa && python -m pytest tests -q            # offline tests; PostgreSQL ones skip
ARTWORK_TEST_PORT=5432 python -m pytest tests -q             # with a disposable local PostgreSQL (creates/drops its own DBs)
```

The PostgreSQL tests create throwaway databases on `127.0.0.1` and never read the project's cloud credentials. Details: `testing` skill.
