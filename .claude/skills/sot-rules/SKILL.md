---
name: sot-rules
description: Where the source-of-truth (SOT) rules live and how they change — the SOT gate's CSV/SQL guidelines and source-name policy in sot_checker/SOT_Guidelines versus the database-QA mapping JSONs in barkr-database-qa/config/sot_feature_rules, how both are regenerated from the Excel workbooks, which tests pin workbook names and counts, and where the verified schema dump lags behind. Use when asked to "update the SOT", "add a source name", "the workbook changed", "sync the mappings", when editing any file under SOT_Guidelines or sot_feature_rules, or when a rules test (test_db_pipeline_foundations.py, test_*_loader.py) fails on a count or workbook name.
---

# SOT rules: two representations of the same workbooks

The business rules come from Excel workbooks owned by the data team (Artwork, Watch,
Jewelry, Card, Car, Jet, Memorabilia, GPU). They reach the code in **two separate
places**, read by different stages. Changing one does not change the other.

| Folder | Read by | Used for |
|---|---|---|
| `sot_checker/SOT_Guidelines/`: 8 `DM-QA SOT Features of All Assets  - <Asset>.csv` (two spaces before the dash), `barkr-unified-db-dev.sql`, `source_name_policy.json` | the SOT gate: `sot_checker/checker.py` → `loader/sot_schema_verifier.py` (`GUIDELINES_DIR`, `DATABASE_SCHEMA_PATH`) and `loader/source_policy.py` (`POLICY_PATH`) | exact keys, key order, JSON datatypes, option lists, nested prices, SQL compatibility, approved source names |
| `barkr-database-qa/config/sot_feature_rules/<asset>.json` + `index.json` | the QA engine: `src/rule_loader.py`, `src/db_verifier.py`, `src/file_qa_engine.py`, the engine loaders | field → `db_table`/`db_column` mappings, rules, severities, workbook provenance |

`sot_checker/reference/` is the archived earlier implementation. Never edit it and
never import it.

## The non-negotiables

**1. Never invent rules, option lists or source names.** When a workbook refers to a
list it doesn't enumerate (source names, pricing types, data sources), the code leaves
it unvalidated and the READMEs say so. Ask for the list. A guessed allow-list rejects
real data or passes bad data, and both look like a working rule.

**2. Regenerate the mapping JSONs with the scripts; don't hand-edit them.** The scripts
record provenance (`source_workbook`, `source_sheet`, `process_workbook`,
`process_sheet`, row numbers, sometimes a SHA-256) and always write
`mapping_count = len(mappings)` and `feature_count = len(features)`. A hand edit breaks
both and the tests that pin them.

**3. Source names live in `source_name_policy.json`, not in the CSVs.** It overrides only
the `source_name` options for Artwork, Jewelry, Card, Car, Memorabilia, Watch and Jet;
GPU keeps its CSV options. Accepted historical aliases (for example `Hindman` for
`Freeman's`) produce warnings, not errors. See
[sot_checker/README.md](../../../sot_checker/README.md).

**4. On the hosted portal, mappings change only through a pull request.** With
`PORTAL_MANAGED_CONFIG=true` the Configuration page's Replace action is refused (`409`)
and hidden; Download still works. A replacement on the VM would be lost at the next
deploy, so git is the only source of truth there.

**5. The SOT gate validates the whole file before any selection.** A change that makes
the gate stricter can block uploads that used to load. Run the sample fixtures (below)
and say so in the PR.

## Regenerating from a workbook

All scripts run from `barkr-database-qa/`, read the workbook without modifying it, and
write into `config/sot_feature_rules/`. They need `openpyxl` (in `requirements-dev.txt`).

| Change | Command |
|---|---|
| Artwork process workbook (`ArtworkV2`) | `python scripts/sync_artwork_process.py "<path>/Artwork Process (1).xlsx"` |
| Watch (`WatchV2`) | `python scripts/sync_watch_process.py "<path>/Watch (1).xlsx"` |
| Jewelry (`JewelryV2`) | `python scripts/sync_jewelry_process.py "<path>/Jewelry (2).xlsx"` |
| Car (`CarV2`) | `python scripts/align_car_process_rules.py <path>/carprocess.xlsx` |
| GPU (needs the schema report written by `review_gpu_workbook.py`) | `python scripts/sync_gpu_process.py <workbook> <schema_report> --sheet GPU` |
| Card, Jet, Memorabilia and the source workbooks | `python scripts/generate_sot_feature_rules_from_excel.py --workbook <sot.xlsx> --process-workbook <process.xlsx>` (repeatable; defaults read `~/Downloads`) |
| Human-readable summary | `python scripts/write_sot_feature_rules_reference.py` → `config/SOT_FEATURE_RULES_REFERENCE.md` |

`review_gpu_workbook.py` and `validate_gpu_workbook_pipeline.py` query the configured
database read-only; check which database `.env` points at first (`cloud-sql-safety`).

The SOT CSVs in `sot_checker/SOT_Guidelines/` have no generator in this repo: they are
replaced by hand from the workbooks. Keep the file names (the verifier picks the CSV by
the ` - <Asset>.csv` suffix) and the column layout `sot_schema_verifier.py` reads.

After any regeneration:

1. `git diff --stat`: expect only the asset(s) you meant to change.
2. Update the tests that pin the new values (below), with the new concrete numbers.
3. Run `python -m pytest tests -q` in `barkr-database-qa/`, and
   `python -m pytest sot_checker/tests pushing_data_to_db/tests -q` from the root.
4. Check the gate on a sample:
   `python sot_checker/confirm_sot_json.py --input sot_checker/examples/watch_valid.json --check-only`.

## Tests that pin workbook names and counts

| Test | Pins |
|---|---|
| `tests/test_db_pipeline_foundations.py` (`test_jet_rules_match_workbooks_and_verified_schema`, `test_jewelry_rules_match_current_workbooks_and_verified_schema`, `test_memorabilia_rules_match_workbooks_and_verified_schema`) | workbook and sheet names, feature and mapping counts, mapped columns present in `verified-barkr-database.sql` |
| `tests/test_schema_initializer.py` | Artwork: `Artwork Process (1).xlsx`, 71 mappings |
| `tests/test_watch_loader.py` | Watch: `Watch (1).xlsx` |
| `tests/test_jewelry_loader.py` | Jewelry: 116 mappings resolve to the local SQL |
| `tests/test_car_loader.py` | Car: `carprocess.xlsx` / `CarV2`, 100 mappings |
| `tests/test_gpu_workbook_contract.py`, `tests/test_sot_rule_generator.py` | GPU provenance; generator merge behaviour |
| `sot_checker/tests/test_source_policy.py`, `test_checker.py`, `test_artwork_nullable.py` | the SOT gate and the source policy |

## The verified dump lags behind for four feature tables

`barkr-database-qa/verified-barkr-database.sql` (and its copy `sql/schema.sql`) still
link `JetFeatures`, `MemorabiliaFeatures`, `CardFeatures` and `GPUFeatures` to the legacy
`AuctionLot` (`auction_lot_id`). The unified development schema
(`sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql`) uses `asset_listing_id`, plus
`memorabilia_type_id` on `MemorabiliaFeatures`. The push loaders write those columns, and
the mapping JSONs map them. `src/schema_initializer.py` adds the listing link only for
Artwork, Watch, Jewelry and Car. As a result, a local database built from the verified
dump can't take Jet, Memorabilia, Card or GPU loads from the portal.

`tests/test_db_pipeline_foundations.py` checks the Jet and Memorabilia mappings against
the verified dump, except for the columns listed in `COLUMNS_NEWER_THAN_VERIFIED_DDL`.
Those are checked against the unified schema instead, and the test fails once the verified
dump gains them, so the entry gets removed.

Bringing the verified dump and the initializer up to date for these four tables is open.
It needs the live DDL, so ask before editing either.

`mapping_count` must equal `len(mappings)` for every asset; a parametrized test checks it.
The stale counts in `jet.json`, `memorabilia.json` and `card.json` were corrected on
2026-12-18. Only that field changed; no mapping did.

## Where to look

- [barkr-database-qa/README.md](../../../barkr-database-qa/README.md): per-asset policies (NULL handling, aliases, excluded columns)
- [barkr-database-qa/config/SOT_FEATURE_RULES_REFERENCE.md](../../../barkr-database-qa/config/SOT_FEATURE_RULES_REFERENCE.md)
- `sot_checker/checker.py`, `sot_checker/loader/sot_schema_verifier.py`, `sot_checker/loader/source_policy.py`
- The `asset-loader` skill for what loads the records these rules describe
