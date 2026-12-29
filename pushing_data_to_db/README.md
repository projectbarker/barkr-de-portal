# Pushing data to DB

This folder owns the database loading stage. The portal defaults to **JSON -> SOT validation -> Load DB -> Database QA -> Reports**. Explicit Load only mode skips SOT and DB QA. The complete SOT/QA sequence is also available through the CLI.

The Card loader detects the connected database's layout. Existing databases with
`LeagueTeam` and scalar `CardFeatures.player_id` / `league_team_id` load single
players and teams without a migration. Complete v2 databases support multiple
players and teams through ordered `CardFeaturesPlayer` and
`CardFeaturesLeagueTeam` rows, with team tuples resolved through `CardLeagueTeam`.
Trimmed duplicates are removed in source order. Multiple distinct values on a
scalar schema fail clearly; source values are never discarded to fit it.

Memorabilia preserves a null `year_of_issuance` when the database allows it; SOT
first flags that null for QA review, so it loads only after QA Ignores it. The
explicit [schema migration](../barkr-database-qa/sql/migrations/README.md) is needed
to enable v2 Card lists or nullable Memorabilia years on older databases. It is
never applied by a portal run. Database QA, for every asset type, recognizes the
loader's required-text `N/A` conversion and records the missing source value and
conversion explicitly in report evidence. Optional text still preserves SQL NULL;
numeric/boolean values, broken references and wrong supplied values retain their
ordinary checks. SOT validation and its Ignore decisions are unchanged.

```text
pushing_data_to_db/
  confirm_sot_json.py        SOT -> load -> QA command-line entry point
  general_loader_script.py   selects the asset-specific loader
  loader/                    eight PostgreSQL asset loaders + offline SOT verification
  requirements.txt           loading dependencies
```

Run SOT confirmation from this folder's entry point:

```powershell
python pushing_data_to_db/confirm_sot_json.py --input "path/to/standardized.json" --check-only
```

Omit `--check-only` to continue through loading and database QA after SOT passes.
The CLI uses the existing `sot_checker` reporting workflow. The loader folder also
exports `verify_sot_json` for offline verification and contains
`sot_schema_verifier.py`, `db_schema_verifier.py`, and `source_policy.py`.
Both entry points use the shared CSV, SQL, and source policy files in
`sot_checker/SOT_Guidelines/`. Default CLI reports go to `pushing_data_to_db/reports/`.

The portal calls `pushing_data_to_db.general_loader_script.run_loader` for selected original records. Full pipeline mode first validates the complete file against SOT, loads selected records, then verifies the same selection against PostgreSQL. Load only mode uses record callbacks for committed insertions, skipped duplicates, and rolled-back failures. Shared SOT guidelines and reporting remain in `../sot_checker/`; database QA remains in `../barkr-database-qa/`.

Install the loading dependencies from the workspace root:

```powershell
python -m pip install -r pushing_data_to_db/requirements.txt
```

For a manual load, set `asset_class` and `input_json` in `general_loader_script.py`, configure the shared workspace-root `.env` with `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, and `DB_PASSWORD`, then run:

```powershell
python pushing_data_to_db/general_loader_script.py
```

Both standalone loaders and database QA read the same workspace-root `.env`, independently of the working directory. Existing process environment variables take precedence. The portal passes the resolved DB settings to the loading stage. Each loader commits per record and skips duplicate JSON IDs. A failed load blocks DB QA; earlier committed records remain.

The eight loaders share `loader/loader_support.py`. It keeps one transaction per record but cuts the network round trips per record about eightfold (for example 46 to 6 for Watch), which is what loading time depends on over a Cloud SQL proxy: lookup IDs resolved by committed records are remembered for the rest of the run (a lookup from a rolled-back record is forgotten), each advisory lock travels with its SELECT, and INSERTs that return nothing are sent together with the record's next statement. Input files are read one record at a time (`loader/json_stream.py`), after the whole file has been checked and before any connection is opened, so memory does not grow with file size. Integration tests: `tests/test_loader_postgres.py` (needs `ARTWORK_TEST_PORT`). Manual dispatcher execution loads directly; use `pushing_data_to_db/confirm_sot_json.py` for the complete SOT-gated pipeline.
