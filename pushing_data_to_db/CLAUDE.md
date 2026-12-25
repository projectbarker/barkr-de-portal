# Claude guide: pushing_data_to_db (loading stage)

Writes listings that passed SOT into PostgreSQL. It is the only stage that changes the business database. Root rules in [../CLAUDE.md](../CLAUDE.md) apply. Long form: [README.md](README.md). Procedures: `asset-loader` and `cloud-sql-safety` skills.

## Layout

```
general_loader_script.py   run_loader(asset_class, input_json, result_callback=None): picks the asset loader (LOADER_MODULES)
confirm_sot_json.py        CLI: SOT → load → DB QA. Same file as ../sot_checker/confirm_sot_json.py
loader/
  barkr_<asset>_db_loader.py   One loader per asset: artwork, card, car, gpu, jet, jewelry, memorabilia, watch
  loader_support.py            Shared by the eight loaders: lookups, duplicate check, the per-record session
                               (fewer round trips, one transaction per record) and streaming input
  sot_schema_verifier.py, db_schema_verifier.py, source_policy.py, json_stream.py, __init__.py
                               Copies of ../sot_checker/loader/ (they differ only in how they find SOT_Guidelines/)
tests/                         pytest (shared .env resolution)
reports/                       CLI output (git-ignored)
```

## How loading behaves (keep it this way)

- **The portal calls `run_loader` with the original selected records** that passed SOT, grouped by asset, written under `runtime/<run-id>/push_input/`. It never rewrites the upload.
- **One commit per record.** `LoaderSession` in `loader_support.py` sends fewer round trips but never groups records into one transaction: keep it that way. A lookup ID is remembered for the run only after its record commits. A failing record rolls back alone; earlier records stay committed. A loader failure stops the run before database QA, and the report says some records may already be committed. Cancelling can also leave committed records.
- **Duplicate JSON IDs are skipped**, not overwritten. `AssetProcessing.json_id` is the idempotency key, checked under an advisory lock (`acquire_json_lock_and_check_duplicate`). An already-pushed ID is reported as `skipped`, and its rows are left untouched; reloading never updates a listing. The QA engine's own CLI loaders (`../barkr-database-qa/src/*_loader.py`) behave differently: they update on reload.
- **Lookups resolve by their full tuple** (for example artist name + birth + death, brand + model). An ambiguous existing match fails the record. Lookup IDs come from database identities.
- **Missing-value policy (as documented at the top of each loader).**
  - Nullable columns keep JSON `null` as SQL NULL.
  - **Required** text values and lookup components get the literal `"N/A"` when the source is null or blank.
  - Required typed values (UUID, boolean, integer) are never filled in: the record is rolled back and reported.
  - Each JSON asset is one transaction.
  - This differs from the QA engine's CLI loaders, which keep NULL and create no `N/A` rows. Changing either policy is the user's decision; don't add new placeholder values anywhere.
- **Invalid supplied values fail the record**: bad units, fractional integers, non-finite numbers, invalid dates, wrong JSON types for flags.
- **Settings come from the environment.** `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`. A workspace-root `.env` is read when it exists (`load_dotenv(..., override=False)`), so values already in the process win. The portal sets them for the load step only (`qa_bridge.loader_environment`) and turns read-only off just for loading.

## Rules for this folder

- **This code writes to real databases.** Know which database `DB_NAME` points at before any manual run (`python pushing_data_to_db/general_loader_script.py` loads immediately). Prefer `confirm_sot_json.py`, which runs SOT first. Get the user's OK for loads outside the portal.
- **Keep the verifier copies in `loader/` identical in logic** to `../sot_checker/loader/`. Change both in one commit.
- **Keep quoted mixed-case identifiers** (`"AssetListing"`) as in `../barkr-database-qa/sql/schema.sql`. The QA engine's verifier must be able to read back exactly what a loader wrote. A loader change usually needs a matching mapping or verifier change: see `asset-loader`.
- **Tests use disposable PostgreSQL only.** The loader integration tests live in `tests/test_loader_postgres.py` (portal loaders) and `../barkr-database-qa/tests/test_*_loader_postgres.py` (engine loaders), and need `ARTWORK_TEST_PORT`.

```bash
python -m pytest pushing_data_to_db/tests -q
```
