---
name: asset-loader
description: How records are written to PostgreSQL and how to change that safely — the portal's push loaders in pushing_data_to_db (general_loader_script.run_loader → barkr_<asset>_db_loader.py), the QA engine's own CLI loaders in barkr-database-qa/src, their different NULL and repeat-load policies, the duplicated SOT verifier files, and a checklist for adding a new asset type. Use when editing any *_db_loader.py, general_loader_script.py, barkr-database-qa/src/*_loader.py or schema_initializer.py, when asked to "add an asset type", "load this JSON", "why was this record skipped", or when a loader test fails.
---

# Asset loaders

There are **two loading paths**, written at different times, with different policies.
Know which one you are changing.

| Path | Code | Used by |
|---|---|---|
| Portal push stage | `pushing_data_to_db/general_loader_script.py` `run_loader(asset, json_path, result_callback=None)` → `pushing_data_to_db/loader/barkr_<asset>_db_loader.py` `main()` | the portal's `check` and `load` modes (`bridge/qa_bridge.py` `push_to_database`, `bridge/load_pipeline.py`), and manual runs of `general_loader_script.py` |
| QA engine CLI | `barkr-database-qa/src/local_loader.py` `load_batches()` → `artwork_loader.py`, `watch_loader.py`, `jewelry_loader.py`, `car_loader.py` (via `listing_loader.load_listing`); other assets use `local_loader`'s legacy path | `python main.py ... --mode seed-and-verify` (needs `APP_ENV=local` and `ALLOW_LOCAL_SEED=true`), `src/load_data.py` |

## The two policies (they disagree today)

| | Portal push loaders (`pushing_data_to_db/loader`) | Engine CLI loaders (`barkr-database-qa/src`) |
|---|---|---|
| Missing nullable values | JSON null stays SQL NULL | stay NULL |
| Missing **required** text / lookup components | the literal `"N/A"` (`NA_TEXT`); the lookup row is resolved or created | no sentinel: lookup FK stays NULL, no `Unknown`/`N/A` row; partial tuples keep their NULLs (user-approved policy in [barkr-database-qa/README.md](../../../barkr-database-qa/README.md)) |
| Missing required typed values (UUID, boolean, integer) | never invented; the record is rolled back and reported | fail the record |
| JSON ID already loaded | **skipped, rows untouched**: `AssetProcessing.json_id` is checked under `pg_advisory_xact_lock` in `acquire_json_lock_and_check_duplicate()`; status `skipped` | **updated**: the listing and its features are reused and updated; prices are replaced as a snapshot (rows for other pricing-type/currency pairs are deleted) |
| Transaction | one per JSON record (`LoaderSession.commit()` per record, `loader/loader_support.py`) | one per record |

Which policy is right is a **user decision**. Don't align one path to the other, and
don't add a new placeholder value anywhere, without being asked.

## The non-negotiables

**1. One record, one transaction.** A failed record rolls back completely, so no partial
`SaleEvent`/`AssetListing`/`AssetPrice`/feature rows. Earlier committed records stay; a
loader failure stops the portal before DB QA (see `pipeline-lifecycle`). Exit code:
`main()` returns `1` if any record failed, else `0`.

**2. Never rewrite the input file.** The portal hands the loader a copy in
`runtime/<run-id>/push_input/<asset>.json`; the operator's original upload is immutable.
Normalisation (for example `data_source=auction` → `Auction`) happens in memory.

**3. Never fabricate data.** No guessed values for missing prices, units, years or
option lists. If the workbook doesn't define a rule, the record keeps what it has and
QA reports it. (The portal loaders' `"N/A"` for required text is existing behaviour,
not a pattern to extend.)

**4. Lookups match on the full tuple.** `get_or_create_identity()` (portal loaders) and
`_lookup` (engine) resolve a lookup by every mapped attribute together, under an
advisory lock, so two values that share a brand but differ in model never merge.

**5. Schema initialization never drops data.** `src/schema_initializer.py`
(`ensure_barkr_schema`, called from `db_pipeline.run_db_qa_pipeline` for local runs)
only creates missing tables, adds nullable columns such as `asset_listing_id`, and
relaxes `NOT NULL`. It changes the database `.env` points at, so pick the target first
(`cloud-sql-safety`).

**6. Quoted mixed-case identifiers are part of the schema.** Tables are `"AssetListing"`,
`"WatchFeatures"` and so on, matching `verified-barkr-database.sql`. The vendored
`supabase-postgres-best-practices` skill recommends lowercase identifiers: that rule
does not apply here. Its indexing and query advice does.

## Duplicated verifier files: keep them in step

`sot_checker/loader/` and `pushing_data_to_db/loader/` both contain
`sot_schema_verifier.py`, `db_schema_verifier.py`, `source_policy.py` and `__init__.py`;
`sot_checker/confirm_sot_json.py` and `pushing_data_to_db/confirm_sot_json.py` are
byte-identical. Today the verifier files differ **only** in how they locate
`sot_checker/SOT_Guidelines` (`GUIDELINES_DIR` in `sot_schema_verifier.py`,
`POLICY_PATH` in `source_policy.py`) and in the `__init__.py` docstring; the logic is
the same. Any logic change goes into both copies in the same commit. Check with:

```bash
for f in sot_schema_verifier.py db_schema_verifier.py source_policy.py; do
  diff sot_checker/loader/$f pushing_data_to_db/loader/$f; done
```

## Adding a new asset type: checklist

Every hard-coded asset list must change together, or the new asset silently disappears
from one stage:

1. SOT: `sot_checker/SOT_Guidelines/DM-QA SOT Features of All Assets  - <Asset>.csv`, and
   `source_name_policy.json` if source names are approved separately (`sot-rules`).
2. Portal loader: `pushing_data_to_db/loader/barkr_<asset>_db_loader.py` (copy the
   structure of an existing one, including its `loader_support` imports and `main()`),
   registered in `LOADER_MODULES` and `ASSET_CLASS_ALIASES` in `general_loader_script.py`.
3. QA mappings: `barkr-database-qa/config/sot_feature_rules/<asset>.json`, plus its entry
   in `index.json` (`asset_rule_files`, `asset_count`).
4. Engine: `src/schema_manifest.py` (`SUPPORTED_ASSET_TYPES`, `ASSET_TABLES`),
   `src/db_verifier.py` (`FEATURE_TABLES`, `FEATURE_PRIMARY_KEYS`,
   `ASSET_LOOKUP_RELATIONSHIPS`, the discovery paths in `discover_cloud_records`),
   `src/input_validator.py` normalisation if needed.
5. Bridge: the `selected` tuple in `run()` and the `--asset` choices in `qa_bridge.py`.
6. Backend: `QaService.ASSETS`, and `SourceBucket.ASSET_FOLDERS` (its folder in `barkr-proprietary-data`) with the matching Pending prefix in `infra/gcp/bootstrap.sh`.
7. Frontend: `ASSETS` in `barkr-qa-portal/frontend/src/main.ts`.
8. Container smoke: `ASSETS` in `infra/container/container_smoke.py` (it imports every loader).
9. Schema: the tables must exist in `verified-barkr-database.sql` / `sql/schema.sql`.
10. Tests: a loader test against a disposable database (`ARTWORK_TEST_PORT`, see `testing`)
    and a rules test pinning the workbook provenance.

## Where to look

- [pushing_data_to_db/README.md](../../../pushing_data_to_db/README.md), the header docstring of each `barkr_<asset>_db_loader.py`
- [barkr-database-qa/README.md](../../../barkr-database-qa/README.md): per-asset schema paths and policies
- Tests: `pushing_data_to_db/tests/test_shared_env.py`, `barkr-database-qa/tests/test_*_loader*.py`,
  `barkr-qa-portal/bridge/test_direct_loading.py`
