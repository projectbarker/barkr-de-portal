# Barkr Database QA Engine

Automated QA for Barkr JSON data files, with an optional legacy PostgreSQL mode. QA is now the required quality gate before the Barkr JSON Loader is allowed to write data into PostgreSQL. The engine reads JSON files, runs configurable QA rules, writes JSON reports, emits notification-ready summaries, and only hands the exact same JSON file to the loader when QA returns `PASS`.

## Architecture

```text
             +-----------------------+
             |       JSON File       |
             +-----------+-----------+
                         |
                         v
             +-----------------------+
             | Automated Database QA |
             +-----------+-----------+
                         |
                    QA Status?
                    /       \
                 FAIL       PASS
                  |           |
                  v           v
                STOP    JSON DB Loader
                            |
                            v
                    Loader Validation
                            |
                            v
                       PostgreSQL
                            |
                            v
                       Load Report
```

Automated Database QA is the quality gate. A file that fails QA is never passed to the loader. A QA `PASS` does not bypass loader safety checks: the loader still performs JSON structure validation, schema validation, table creation/evolution, dependency-aware loading, foreign-key validation, insert/upsert behavior, transaction handling, load reporting, and processed-file archiving.

## Project Structure

```text
barkr-database-qa/
|-- config/
|   |-- .env.example
|   `-- qa_rules.json
|-- input/
|   `-- *.json
|-- src/
|   |-- main.py
|   |-- pipeline_orchestrator.py
|   |-- database.py
|   |-- schema_inspector.py
|   |-- rule_loader.py
|   |-- validators/
|   |-- qa_engine.py
|   |-- result_manager.py
|   |-- report_generator.py
|   |-- notification.py
|   `-- logger.py
|-- reports/
|-- notifications/
|-- logs/
|-- tests/
|-- requirements.txt
|-- .gitignore
`-- README.md
```

## Setup

```powershell
cd barkr-database-qa
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item ..\.env.example ..\.env
```

For the default JSON-input workflow, no `.env` is required. Put one or more JSON files in:

```text
input/
```

Supported JSON shapes:

```json
[
  { "id": "record-1", "lot_url": "https://example.com/lot/1" }
]
```

```json
{ "records": [{ "id": "record-1" }] }
```

```json
{ "bonhams_artwork": [{ "id": "record-1" }] }
```

For a single-table file, the file name is used as the table name. For example, `input/bonhams_artwork.json` is reported as table `bonhams_artwork`.

Edit the shared workspace-root `../.env` when using database modes:

```env
DB_HOST=localhost
DB_PORT=5432
DB_NAME=barkr
DB_USER=postgres
DB_PASSWORD=your_password
QA_SOURCE_MODE=READ_ONLY
```

`QA_SOURCE_MODE=READ_ONLY` means the QA engine must not update, delete, or modify Barkr source tables. The engine can still write to its separate QA history tables: `qa_runs` and `qa_results`.

The engine and all asset loaders use the shared workspace-root `../.env`. Nested environment files are not loaded. Explicit process environment variables take precedence.

## Run

Run QA from JSON files in `input/` and generate reports:

```powershell
python main.py
```

With no command-line options, the CLI asks for a QA mode. Choose Input JSON QA to keep using `input/`, Check JSON â†’ Cloud Database QA to compare expected records in `check/` with Cloud SQL, Database QA to inspect records discovered in Cloud SQL, or Exit. The check mode offers Artwork, Card, Watch, and All; the other existing modes retain their asset choices.

`Google Cloud` means the Cloud SQL PostgreSQL database configured in `.env`. It discovers
already-loaded records through the updated `AssetProcessing â†’ AssetListing â†’ SaleEvent` path for Artwork, Watch, Jewelry, and Card, and through the legacy processing/listing/event path for other supported assets,
so no matching file is required in `input/`. Cloud QA runs read-only integrity, field,
foreign-key, relationship, and duplicate queries. Because the original JSON is unavailable,
its reports set `source_json_available` to `false` and do not claim a source-value comparison.

The same selection can be supplied non-interactively:

```powershell
python main.py --qa-source google-cloud --asset-type watch
python main.py --qa-source google-cloud --asset-type jewelry
python main.py --qa-source google-cloud --asset-type jet
python main.py --qa-source google-cloud --asset-type memorabilia
python main.py --qa-source google-cloud --asset-type all
python main.py --qa-source check-json --asset-type all
python main.py --qa-source local --asset-type artwork
python main.py --qa-source local --asset-type jewelry
python main.py --qa-source local --asset-type jet
python main.py --qa-source local --asset-type memorabilia
```

### Choose a listing count

The QA mode menu includes **5. Database QA - 50 lots per asset type (balanced by
auction house)**. Select this option, then an asset type or **All**. Each asset
type gets its own 50-lot budget: Artwork with five auction houses selects ten lots
from each house when available. Quotas are shared across all records for that
asset type. Remainders go to houses in first-seen order; if a house has too few
lots, its unused allocation is distributed to other houses. If an asset type has
fewer than 50 lots total, all available lots are selected and the shortfall is
shown. Missing house names appear as a separate group. The console shows counts
per asset type and auction house before verification. Selection uses the first
matching lots in database discovery order (JSON ID order), rather than random
sampling. This option runs read-only Database QA and verifies/reports only the
selected lots. Input JSON QA and Check JSON QA keep their existing selection.

The same Database QA selection is available without prompts:

```powershell
python main.py --qa-source google-cloud --asset-type all --balanced-sample
```

`--balanced-sample` cannot be combined with `--limit` or `--limit-per-source`.

Database QA uses the live generalized price layout: `AssetListing` has multiple
`AssetPrice` rows, each linked to `PricingType` and `Currency`. It checks pricing
type, currency, effective date, amount, and USD amount per price row. Legacy flat
GPU price fields are replaced by these normalized database checks; the verifier
does not invent equivalences between a rack price, unit price, and listing price.
Multiple price rows are allowed, while repeated listing/pricing-type/currency
business keys, invalid references, non-finite numbers, and required NULL values
remain findings. Price reads are cached per listing, and the report includes
`price_row_results` with the IDs and values used for each check.

The connected schema permits NULL `effective_date`, `amount`, and `amount_usd`.
Database-only checks allow those NULLs unless a rule explicitly requires a value.
Source-backed price arrays are compared by pricing type and currency, so a stored
NULL still fails when the source expects a number. Database discovery cannot
verify original-source accuracy. A listing without any `AssetPrice` rows remains
unverified for its price/currency fields and is shown as a failure for review;
missing prices are not replaced with inferred values. Missing normalized schema
columns are reported explicitly before running the price query.

Price findings include `price_lookup`, identifying the resolved parent listing,
the child table/link, the query result source, and the number of retrieved rows.
`NO_PRICE_ROWS` with `row_count: 0` means the query succeeded and found no child
rows; it does not establish a stored NULL foreign key. `QUERY_ERROR` and
`PARENT_LISTING_UNRESOLVED` keep the count unknown. Price foreign-key paths start
with `step_0_listing_to_price` and mark subsequent steps
`NOT_ATTEMPTED_NO_PRICE_ROWS` when no price row exists. A cached lookup is labeled
`CACHED_QUERY_RESULT`, explaining `query_executed: false` on reused results.
These details are retained in the QA JSON/CSV, query evidence, and verified JSON;
the Word report's remarks explain missing price rows. Database-only missing
prices remain unverified review findings, subject to the existing binary
PASS/FAIL report policy; they are not automatically passed or inferred.

GPU QA mappings use the supplied `GPU (1).xlsx`, sheet `GPU`, with workbook row
numbers and a SHA-256 recorded in `config/sot_feature_rules/gpu.json`. Active
destinations are checked against the connected schema. The conditional
`AssetListing.asset_price_id` pointer and `GPUFeatures.rack_price`,
`server_price`, `gpu_price`, and `total_price` are excluded from GPU QA by
explicit user instruction. Their absence is not a schema mismatch; all
normalized child prices are still verified through `AssetPrice.asset_listing_id`.
Schema reviews list these five rows under `ignored_workbook_columns` separately
from `blocking_missing_workbook_columns`. For the updated workbook's `GPU`
sheet, pass `--sheet GPU` to the workbook review and mapping sync scripts.

GPU Database QA verifies configured tables/columns, parent and feature rows,
stored values, foreign-key targets, and duplicate relationships. A stored
`GPUSystem.system_type` of `N/A` or a referenced currency label of `N/A` does not
fail solely for violating a workbook business-value rule. The row and FK must
still resolve at their prescribed locations. Missing prices remain unverified.
Database QA does not establish equality with an unavailable original JSON.

Source-backed GPU verification additionally checks workbook system types,
whole-number counts, and rack formulas when all required inputs exist. Its
currency format check requires three uppercase letters, without certifying
membership in an ISO currency registry. Workbook findings identify their row
and any evaluation derived from database readback. Source count text accepts
whole integers, integral numeric counts are accepted, and source `marketplace`
normalizes to `Marketplace` for comparison. The original input and stored
values are preserved. The separate workbook audit script still reports
business-rule differences; it does not change Database QA's storage scope.

The workbook refers to a source-name allow-list without supplying its full
contents and does not require a minimum price-array length. These policies
remain unresolved. Missing prices, placeholder lookup labels, and unavailable
rack formula inputs must not be treated as evidence that fabricated values
should be loaded.

To repeat the read-only workbook/data audit and representative pipeline check:

```powershell
python scripts/review_gpu_workbook.py C:\Users\Globalco\Downloads\GPU.xlsx <existing-run-folder>
python scripts/validate_gpu_workbook_pipeline.py <existing-run-folder>
```

These commands write separate review artifacts in the run folder and leave
existing QA report bundles unchanged. `scripts/sync_gpu_process.py` refreshes
local QA mappings from the workbook and the audit's live-schema snapshot; it
does not migrate or update the database.

Database QA reports are assembled by asset type within the run folder:
`artwork-report/`, `watch-report/`, etc. Each folder includes all selected auction
houses for that asset and contains the verified JSON/Word report, QA JSON/CSV,
query evidence, and its own summary. `run_summary.json` lists the asset folders
and counts. Original combined evidence is retained under `_combined/`.

To assemble an existing completed Database QA run without querying Cloud SQL again:

```powershell
python scripts/group_database_reports.py "reports/2026-11-17/All/2026-11-17_17-44-18_IST"
```

Running `python main.py` asks for the QA mode and asset type. Input JSON QA then
shows a numbered list of JSON files in `input/`; choose one file or **All input
files**. Input JSON QA then shows how many distinct `source_name` values each
file contains and the available listing count for each source after asset
filtering. Enter a count for each source, such as `79` or `50`, `0` to skip it,
or `all` (Enter also selects all). A source's quota is shared across all selected
files. The first matching listings are selected in file/record order, and loading
finishes one source's selected records before moving to the next source. Reports
check only the selected records. If fewer listings are available than requested,
the selection summary shows the available count. Legacy files can use
`auction_house`; records missing both fields are shown as a separate missing-source
group and remain subject to normal loading/QA validation if selected.

Check JSON QA and Database QA retain the total-run listing count prompt. The
`--limit` option also retains its total-run behavior for command-line input runs.
Invalid records within a selection are reported as failures; the pipeline does
not silently replace them with other listings or exceed a source's selected quota.
Existing listing IDs are reused by the loader rather than forcing new inserts.

To load and verify up to **79 listings per auction house/source** without prompts:

```powershell
python main.py --qa-source local --asset-type artwork --mode seed-and-verify --limit-per-source 79
```

Use `--limit-per-source 50` for 50 per source or `--limit-per-source all` for all
sources' listings in source order. This option cannot be combined with `--limit`.
Per-source input runs keep the original input files for future runs. No existing
database records are deleted by these selection limits.

To upload and verify at most 50 matching Artwork listings without prompts:

```powershell
python main.py --qa-source local --asset-type artwork --mode seed-and-verify --limit 50
```

To select a specific file without prompts, supply its path (relative to the
current directory or absolute):

```powershell
python main.py --qa-source local --asset-type jewelry --input-file input/sot_adjusted_jewelry_remapped_daily_scraping.json --limit 50
```

Repeat `--input-file` to select multiple files. Without this option, command-line
runs scan all JSON files in `--input-dir` (default: `input/`). Asset filtering
still applies to the selected files.

For all matching Artwork listings, use `--limit all` or omit `--limit`. Limited
input runs keep their original input files in place, including after successful
QA; they do not archive a full source file after processing only a sample.

### CarV2 input loading

Car input loading and post-push QA follow `carprocess.xlsx`, sheet `CarV2`,
rows 2â€“101: 100 database mappings and 54 source features. Regenerate only these
rules with `python scripts/align_car_process_rules.py PATH_TO_carprocess.xlsx`.
Car uses `Source` / `SaleEvent` / `AssetListing`, the price array in `AssetPrice`,
and `AssetProcessing.json_id` to associate records with `CarFeatures`.

```powershell
python main.py --qa-source local --asset-type car --mode seed-and-verify --input-file input/car.json --limit-per-source 79
```

Use the path of your Car SOT input file. No Car source dataset is bundled by this
update. The existing per-source prompts, selection limits and report formats apply.
The loader reuses listing and Car IDs on repeat loads, resolves composite lookups
by their full tuple, and keeps `AssetListing.asset_price_id` null because the
workbook provides no selected-price rule. Sale events use the explicit shared
deduplication key `(source_name_id, asset_type_id, sale_id)`.

Missing required attributes or unresolved required lookup groups fail the record;
no `Unknown`/`N/A` sentinels or all-null lookup rows are fabricated. Partial tuples
retain their nullable components. `matching_numbers` and `spare_wheel` require
JSON booleans; year text is parsed as a bigint integer. Unit-bearing strings,
identifiers, URLs and semantically inconsistent source text are preserved.
The process workbook references SOT source/pricing option lists without enumerating
them; these lists must be supplied before strict enum validation can be added.

The checked-in schemas include the Car listing link. On an existing database,
schema initialization adds that link without dropping existing rows, lookup
requirements or legacy auction foreign keys; reload source JSON IDs to populate
it. Migration and loading are tested against disposable localhost PostgreSQL;
this update does not connect to or change cloud data.

### Updated Artwork schema

Artwork QA follows the generalized listing model:

```text
Source / AssetType / Location -> SaleEvent -> AssetListing
                                      |-> AssetPrice -> PricingType / Currency
                                      |-> AssetProcessing -> DataSource
                                      \-> ArtworkFeatures -> Artist / Authorship / ArtworkMaterial / ArtworkUnit
                                                                  \-> ArtworkMedium
```

The JSON record `ID` is read from `AssetProcessing.json_id`. Artwork feature rows reference `AssetListing.asset_listing_id`; `ArtworkMedium` is reached through `ArtworkMaterial.medium_id`. The Artwork Cloud QA discovery and focused readback use this path. Other asset types retain their existing legacy paths.

Artwork input loading now follows `Artwork Process (1).xlsx`, sheet `ArtworkV2`,
rows 2â€“72. The verified SQL and `sql/schema.sql` contain all 16 mapped tables and
71 mapped columns. The menu and seed/verify mode selection are unchanged. Keep
`REQUIRE_FULL_SCHEMA=true` (the default) to use the verified schema with this loader.
With `APP_ENV=local` and `ALLOW_LOCAL_SEED=true`, explicitly request insertion
followed by QA with the command below. `--mode verify-only` compares records
without loading them. The explicit mode also avoids relying on whether the shell
loaded `.env` before the menu selected its default mode.

```powershell
python main.py --qa-source local --asset-type artwork --mode seed-and-verify
```

The initializer creates absent tables without replaying existing table definitions.
For a legacy `ArtworkFeatures` table it adds a nullable `asset_listing_id` FK and
relaxes the old `auction_lot_id` requiredness, retaining the original rows and links.
Reloading an input JSON ID found in legacy `LotProcessing` reuses that Artwork row
and fills its new listing link. Records not reloaded retain only their legacy links;
this is not a bulk conversion of historical cloud data. Fresh databases require
`ArtworkFeatures.asset_listing_id` as specified by the workbook. No cloud tables
need to be dropped.

Artwork loading uses these explicit resolution policies:

- JSON `ID` identifies a listing through `AssetProcessing.json_id`; repeat loads
  update that listing and its feature row.
- Sale events are reused by `(source_name_id, asset_type_id, sale_id)`. Lookup
  values are trimmed and matched exactly, preserving case; artists use the full
  name/birth/death tuple and materials use `(material, medium_id)`. Ambiguous
  existing lookup matches fail the record. Numeric lookup IDs use database identities.
- Every `asset_price[]` item stores its pricing type, currency, date, amount, and
  USD amount. A listing may have one price per pricing-type/currency pair, matching
  the existing QA verifier's key. Repeated loads preserve matching price IDs, update
  values, and remove obsolete prices for that listing. The optional selected-price
  pointer stays NULL because the workbook supplies no selection policy.
- `length` maps to `depth`; the two creation-year fields stay independent. Native
  booleans and yes/no strings are supported. Invalid units, fractional integer
  fields, non-finite numbers, and invalid dates fail the record and roll back all
  writes for it. `ceation_year_end` must be corrected upstream rather than guessed.

To refresh mappings from the workbook without changing the workbook:

```powershell
python scripts/sync_artwork_process.py "C:\path\Artwork Process (1).xlsx"
```

For integration tests, set `ARTWORK_TEST_PORT` to a temporary local PostgreSQL
server and run `python -m pytest tests/test_artwork_loader_postgres.py
tests/test_schema_initializer.py -q`. These tests create disposable databases
on `127.0.0.1` and do not read the project's cloud credentials.

## Updated Watch schema

Watch QA uses the generalized relationship path:

```text
Source / AssetType / Location -> SaleEvent -> AssetListing
                                      |-> AssetPrice -> PricingType / Currency
                                      |-> AssetProcessing -> DataSource
                                      \-> WatchFeatures -> WatchBrandModel / WatchCaseMaterial / WatchBandMaterial / WatchDialColor / WatchGoldType
```

The JSON record `ID` is read from `AssetProcessing.json_id`; `WatchFeatures` links through `asset_listing_id`. Brand and model lookups use the complete pair, including supplied NULLs. Supplied `box`, `papers`, `gold_present`, and `diamonds` values convert source 1/0 to booleans; missing flags remain NULL. Each JSON `asset_price[]` element represents an `AssetPrice` record; `AssetListing.asset_price_id` remains NULL unless a deterministic selected-price policy is defined. `AssetProcessing.push_date` is ingestion-generated, never sourced from JSON.

Watch input loading and QA mappings follow `Watch (1).xlsx`,
`WatchV2!A1:D68`: 16 tables and 67 column mappings. The loader generates a
separate Watch UUID, maps `ref_no` to `reference_number`, preserves formatted
`case_size` text, and validates nullable numeric fields. It preserves the literal
`box` and `papers` keys despite the reversed descriptions in the older SOT.
The user-approved NULL policy overrides WatchV2 attribute requiredness. The four
boolean source fields accept integer 0/1 or NULL; NULL never defaults to false.
Missing brand/model attributes are preserved in a partial lookup tuple. When
both are missing, `brand_model_id` is NULL and no lookup row is created. Missing
case material, band material, dial color, and gold type likewise use NULL FKs.
No `Unknown` or all-null sentinel lookup row is created. Missing optional
attribute strings blank/`nan`/`none`/`null` normalize to NULL, consistent with QA
null semantics. Original input files are not rewritten. Non-null values still
undergo type, length, enum, relationship, and readback checks. NULL represents
missing information, not confirmed absence of an attribute.

`condition`, when supplied, must be one of `excellent`, `very good`, `good`,
`poor`, or `very poor`. `data_source=auction` becomes `Auction` without rewriting
the input file. Exhaustive source-name, pricing-type and data-source option lists
are not supplied by WatchV2, so those lists are not invented; nonempty source
values and per-price three-letter currency codes are validated and preserved.

Existing Watch schemas gain an optional listing link while old auction links,
feature IDs and lookup rows are retained. Initialization relaxes NOT NULL on
the five WatchFeatures lookup FKs, four boolean flags, and WatchBrandModel's
brand/model attributes, preserving data and FK constraints. New schemas retain
a required listing link. Reloading
the original JSON ID reuses its legacy Watch feature row. Fresh schemas require
the listing link. Input reloads reuse listing and price IDs and replace only
that listing's price snapshot. Tests use disposable local databases.

```powershell
python main.py --qa-source local --asset-type watch --input-file input/sot_adjusted_watch_remapped_daily_scraping.json --limit 50
python scripts/sync_watch_process.py "C:\path\Watch (1).xlsx"
```

The first command loads into the database configured in `.env`; it is not a
preflight-only check. Select the QA target in `.env` before running it: schema
initialization applies the NULL-policy migration to that selected database.
Identity, source/sale metadata and supplied-value validation requirements remain.

## Updated Jewelry schema

Jewelry QA uses the generalized path:

```text
Source / AssetType / Location -> SaleEvent -> AssetListing
                                      |-> AssetPrice -> PricingType / Currency
                                      |-> AssetProcessing -> DataSource
                                      \-> JewelryFeatures -> JewelryBrand / JewelryModel / JewelryCollection / JewelryPrimary / JewelryGemstone / JewelryDiamond / JewelryPearl / JewelryEnamel / JewelryCountry
```

`JewelryFeatures.jewelry_id` is generated by the database, and features link to `AssetListing.asset_listing_id`. Compound lookups use every mapped attribute, including the full primary, gemstone, diamond, pearl, and enamel tuples. `diamond_mounted` remains an integer; count fields are parsed as integers; `report_number` stays text; and the approved JSON spelling `diamond_floresence` maps to the DB fluorescence field. Each `asset_price[]` item corresponds to an `AssetPrice` row, and `push_date` is generated at ingestion.

Jewelry input loading and QA mappings follow `Jewelry (2).xlsx`,
`JewelryV2!A1:D117`: 20 tables and 116 column mappings. The verified SQL and
`sql/schema.sql` include `diamond_certificate` and `diamond_potential` as separate
nullable integers, and `pearl_diameter` as nullable numeric. Certificate flags
are never substituted for certification text. Diamond lookup keys include both
integer flags; pearl lookup keys include diameter. `gemstone_measurements` is
stored on `JewelryFeatures`, as its explicit workbook column mapping specifies;
it is not a column on `JewelryGemstone`.

Input normalization accepts the supplied `diamond_flouresence` spelling and the
SQL-style `diamond_fluorescence` spelling as aliases for workbook key
`diamond_floresence`; conflicting non-null aliases fail validation. Jewelry
`data_source=auction` becomes canonical `Auction`. The original input file is
never rewritten. `pearl_specs_count` has no workbook destination and is not
silently substituted for `pearl_count`.

The user-approved missing-value policy overrides the workbook's requiredness
for the nine Jewelry lookup references. When every mapped attribute of a group
is absent/NULL, its `JewelryFeatures` FK is NULL and no lookup row is created.
For a partially populated group, the loader resolves/inserts the complete tuple
with its supplied values and NULLs. No `Unknown` or all-null sentinel is invented.
NULL means information is missing; it does not confirm absence of pearls,
diamonds, enamel, or another attribute. Non-null values still undergo normal
type validation, FK integrity checks, and readback comparisons. QA fails when
populated source attributes have a NULL reference or a supplied value differs.

New schemas have nullable lookup FKs. Initialization of an existing QA schema
drops NOT NULL only on those nine lookup columns, preserving FK constraints,
IDs, stored values, and the required listing link. This migration is applied
to the database selected in `.env` when running Input JSON QA; select the QA
target before running it, rather than the read-only reference database.

Existing legacy Jewelry tables gain nullable workbook columns and an optional
listing link during initialization. Old auction links and rows are retained;
reloading a JSON ID with an old `LotProcessing` entry reuses its Jewelry feature
row. New schemas require the listing link. Lookup and feature IDs use database
identities; lagging identity sequences from explicit-ID legacy loads are advanced
without changing stored IDs. Partial reloads reuse listing/feature/price IDs and
replace only that listing's price snapshot.

```powershell
python main.py --qa-source local --asset-type jewelry --mode seed-and-verify --limit 50
```

Use the verified schema (`REQUIRE_FULL_SCHEMA=true`, the default). The command
above is a real database load. Missing lookup groups follow the NULL policy;
invalid supplied values still fail. Integration tests use disposable local
databases and do not upload to cloud databases.

Refresh Jewelry mappings from a newer workbook with:

```powershell
python scripts/sync_jewelry_process.py "C:\path\Jewelry (2).xlsx"
```

## Updated Card schema

Card QA and CLI loading use `AssetProcessing -> AssetListing -> SaleEvent`.
`CardFeatures` links to every player through `CardFeaturesPlayer` and every
league/team tuple through `CardFeaturesLeagueTeam -> CardLeagueTeam`.

Player and team inputs may be strings or lists of strings. Loaders trim and
deduplicate them, preserving source order with positions starting at 1. QA
resolves every link and compares the ordered values and count, so missing, extra,
reordered or changed values fail. Every individual value retains its varchar
length and type checks. Other lookups resolve their full tuples. Numeric grading
scores serialize deterministically to text. Required boolean values are never
invented, and each price object is loaded and verified independently.

For existing databases that still use `LeagueTeam` and scalar Card feature FKs,
the portal/dispatcher loader and database QA detect and use that layout. Strings
and one-distinct-value lists fit without a migration; multiple distinct values
fail rather than being truncated. Database QA resolves the actual legacy table
and direct FKs. Database QA recognizes the portal loaders' documented
null/blank-to-`N/A` conversion for their explicit text destinations. Such a
readback passes storage-fidelity checks, with the original missing source value
and conversion retained in the report. It does not establish the missing
business information as known.

## Updated Memorabilia schema

The user-approved missing-string policy (2026-12-29) applies to Card and
Memorabilia in both SOT and local JSON QA: declared text fields accept JSON
`null` or the literal `"N/A"`, including text options and scalar player/team
values. Supplied values still undergo their normal validation, and JSON keys
must remain present. This policy does not extend to UUID identifiers, asset
routing, dates, numeric fields, booleans or non-string list members. Regenerated
mappings retain the workbook datatypes and record this explicit policy in
`missing_value`. Original uploads and database values are not rewritten.
For Card/Memorabilia `AssetListing.description_block`, database QA recognizes
the loaders' documented trimming of leading/trailing whitespace. It compares the
stored value with the trimmed source, retains both original values, and records
`comparison_method=DOCUMENTED_TEXT_TRIM` plus the normalized expected value in
storage-conversion evidence. Internal whitespace, punctuation, case, changed
content, missing/duplicate rows and query errors retain their existing checks.
Card/Memorabilia JSON option checks use their own asset rules, so a shared field
name such as `condition` does not inherit Watch's controlled vocabulary. Explicit
table-level rules still apply.

Memorabilia uses `AssetProcessing -> AssetListing -> SaleEvent`, with
`MemorabiliaFeatures` linked to `MemorabiliaType` and the sports, automotive and
pop culture feature branches. `year_of_issuance` accepts SQL NULL. All three
branch references and their typed flags retain the supplied loader's requirements;
inactive-category `N/A` text does not become an invented boolean.

Both collectible CLI loaders now use generalized listings and update records by
JSON ID while retaining feature IDs. Portal loaders keep their separate duplicate
skip policy and documented required-text fallback. The CLI preserves its NULL
policy and does not create all-null lookup rows.

Readback for every asset type applies the text fallback (`src/missing_text_policy.py`)
only after resolving a valid foreign key or an existing direct row. It accepts the
exact stored `N/A` only where that asset's portal loader writes it for missing
required text (a test loads a record with every such field null and pins the list);
nullable text, integers, dates, booleans and other assets' columns do not inherit
it. Watch, Jewelry and Artwork-unit lookups accept that `N/A` row as well as the
CLI's NULL reference; any other placeholder row still fails. A GPU `system_type`
stored as `N/A` for a missing source value gets the GPUV2 rule for a missing value
(not verifiable), exactly as NULL does. Price rows keep their own checks, so a
missing currency or pricing type inside `asset_price` is still reported.
Missing rows, orphan references, duplicates and wrong source values still fail.
CSV/evidence rows keep the raw expected and actual values, with
`comparison_method=DOCUMENTED_REQUIRED_TEXT_FALLBACK` and
`source_evidence.source_value_missing=true`. Native JSON checks also include
`storage_conversion`. Source-free database discovery continues to verify
relationship integrity without claiming that source values were available.

The supplied process workbooks describe the previous schema. Their original
instructions and hashes are retained in the regenerated mappings, with explicit
v2 overrides from `Database_Updated_barkr-unified-db-v2.sql`. Its columns were
checked against the configured staging database in a read-only audit on
2026-12-29. The SOT SQL reference uses that supplied schema; the verified CLI
schema imports its Card/Memorabilia definitions while keeping other legacy assets.
Fresh Card schemas omit the old scalar player/team columns and use ordered links
with cascading deletion from the Card feature row. Memorabilia requires its
listing and category references and permits an unknown year.

Only legacy databases need the explicit
[Card/Memorabilia migration](sql/migrations/README.md). A database already using
the complete v2 layout needs no migration. Updating application/reference files
never changes the configured database. Schema/mapping synchronization is file-only:

```sh
python scripts/sync_collectible_schema.py /path/to/Database_Updated_barkr-unified-db-v2.sql
python scripts/sync_collectible_process.py /path/to/Card.xlsx --asset Card
python scripts/sync_collectible_process.py /path/to/Memorobila.xlsx --asset Memorabilia
python scripts/write_sot_feature_rules_reference.py --asset Card --asset Memorabilia
```

## Updated Jet schema

Jet QA follows the generalized path:

```
Source / AssetType / Location -> SaleEvent -> AssetListing
                                      |-> AssetPrice -> PricingType / Currency
                                      |-> AssetProcessing -> DataSource
                                      \-> JetFeatures -> JetMakeModel / JetType / JetEngine / JetCountry / VREFRating / JetUsage
```

Jet make/model and engine references resolve by their full tuples: `(make, model, sub_model)` and `(engine_model_and_manufacturer, engine_maintenance_and_programs)`. Each `asset_price[]` entry maps to an `AssetPrice` record. The notes do not define the individual price object fields, so per-item amount mapping remains pending. `AssetListing.asset_price_id` stays NULL until a deterministic selected-price rule exists; `AssetProcessing.push_date` is generated at ingestion. The optional local loader remains on the legacy Jet path.

QA checks `airframe_time` and `apu_time` as finite numeric values and the mapping specifies canonical decimal text for their VARCHAR representation; the optional legacy loader has not been migrated to this schema. It preserves the supplied age and flags a mismatch against manufacture year and sale year; it does not reconcile `production_range`. `exterior_condition` maps to `JetFeatures.exterior_configuration`. The supplied Jet SOT does not allow source name `VREF`, so that source is flagged until the SOT allow-list is updated or the value is corrected.

## Legacy Jewelry local loader path

The optional `src/local_loader.py` helper still uses the legacy two-branch model. The QA and cloud verification paths above use the updated generalized schema. The helper currently loads Jewelry using two sibling branches from the same auction lot:

```text
AuctionSale -> AuctionLot -> JewelryFeatures -> JewelryBrand
                                      |       -> JewelryModel
                                      |       -> JewelryPrimary
                                      |       -> JewelryGemstone
                                      |       -> JewelryDiamond
                                      |       -> JewelryPearl
                                      |       -> JewelryEnamel
                                      |       -> JewelryCountry
                                      |       -> JewelryCollection
                                      |
AuctionLot ---------------------------+------> LotProcessing (separate branch)
```

The loader creates or resolves `AuctionSale` and `AuctionLot`, resolves or
reuses the nine Jewelry reference/detail rows, writes `JewelryFeatures`, and
then independently writes `LotProcessing` with the same `auction_lot_id`.
`LotProcessing` is not a parent of `JewelryFeatures`.

The physical foreign-key columns from `verified-barkr-database.sql` are
`brand_identifier_id`, `model_identifier_id`, `primary_id`, `gemstone_id`,
`diamond_id`, `pearl_id`, `enamel_id`, `country_id`, and
`collection_identifier_id`. The shorter names `brand_id`, `model_id`, and
`collection_id` are conceptual labels only and are not database columns.

### Jet relational loading flow

Jet ingestion follows two sibling branches from the same auction lot:

```text
AuctionSale -> AuctionLot -> JetFeatures -> JetMakeModel
                                  |       -> JetType
                                  |       -> JetEngine
                                  |       -> JetCountry
                                  |       -> VREFRating
                                  |       -> JetUsage
                                  |
AuctionLot -----------------------+------> LotProcessing (separate branch)
```

The loader creates or resolves the sale and lot, resolves/reuses the six Jet
reference records, upserts `JetFeatures`, and then independently upserts
`LotProcessing` for that same `auction_lot_id`. The physical foreign-key names
from `verified-barkr-database.sql` are `make_model_id`, `type_id`, `engine_id`,
`country_of_registration_id`, `vref_demand_rating_id`, and `usage_id`.

### Memorabilia relational loading flow

Memorabilia uses one root feature row with three normalized subtype branches:

```text
SaleEvent -> AssetListing -> MemorabiliaFeatures
                                |-> general reference tables
                                |-> MemorabiliaSportFeatures -> sport references
                                |-> MemorabiliaAutomotiveFeature -> automotive references
                                `-> MemorabiliaPopCultureFeatures -> pop-culture references

AssetListing ----------------------> AssetProcessing (separate branch)
```

`memorabilia_type` selects `Sports`, `Automotive`, or `Pop Culture`; it is not
stored as `MemorabiliaAutomobiliaType.auto_memorabilia_type`. Foreign-key QA
starts from `MemorabiliaFeatures`, follows the applicable intermediate feature
ID, and then resolves the referenced business value and its ID.

Run the gated QA-to-loader pipeline for one JSON file:

```powershell
python pipeline.py C:\path\to\bonhams_artwork.json
```

Or let the gate discover the next unprocessed `*.json` file in `input/`:

```powershell
python pipeline.py
```

The same JSON file path that passed QA is handed to `../barkr-json-loader/main.py --file`. No manual copy is required and no second data copy is created by the gate. If the loader succeeds, the loader archives the processed JSON using its existing `processed/` behavior.

Use upsert mode when the loader should update existing primary keys:

```powershell
python pipeline.py C:\path\to\bonhams_artwork.json --mode UPSERT
```

If the same file content has already passed QA and loaded successfully, the pipeline prevents duplicate processing by default:

```json
{
  "file": "bonhams_artwork.json",
  "qa_status": "PASS",
  "loader_status": "NOT_STARTED",
  "database_load": "ALREADY_COMPLETED",
  "duplicate_processing_prevented": true
}
```

To intentionally reload the same file hash, pass `--force`.

Spec-compatible command:

```powershell
python src/main.py
```

Run from a different input folder:

```powershell
python main.py --input-dir C:\path\to\json-files
```

Run the legacy PostgreSQL mode:

```powershell
python main.py --source database
```

Dry-run without writing `qa_runs` or `qa_results` in database mode:

```powershell
python main.py --source database --dry-run
```

Run one table:

```powershell
python main.py --table auction_lot
```

Run multiple tables:

```powershell
python main.py --table artist,auction_lot
```

Or repeat the flag:

```powershell
python main.py --table artist --table auction_lot
```

Run one validator:

```powershell
python main.py --rule duplicate_detection
```

Combine both:

```powershell
python main.py --table artwork_features,auction_lot --rule range_validation
```

## QA Rules

Rules live in:

```text
config/qa_rules.json
```

Current validators:

- `required_fields`: NOT NULL and configured required fields.
- `datatype_validation`: counts database-enforced type checks.
- `null_validation`: empty and whitespace-only strings; literal text such as `"Unknown"` remains a string and is not converted to `NULL` or rejected solely as a placeholder.
- `format_validation`: currency-code format checks.
- `range_validation`: non-negative numeric checks and realistic year checks.
- `consistency_validation`: configured cross-column checks, such as low estimate <= high estimate.
- `foreign_key_validation`: orphan FK detection from PostgreSQL metadata.
- `primary_key_validation`: missing or duplicate primary-key checks.
- `duplicate_detection`: configured duplicate business identifiers.
- `url_validation`: URL structure and HTTP/HTTPS protocol.

## Result Tables

The QA engine creates:

```text
qa_runs
qa_results
```

These are separate from the Barkr source tables.

`qa_runs` stores run-level totals: status, table count, record count, check count, pass/fail/warning/error/critical counts.

`qa_results` stores individual issues: table, column, record id, rule id, category, severity, actual value, expected value, and message.

## Reports

Each QA run creates a timestamped report folder:

```text
reports/YYYY-MM-DD/
`-- YYYY-MM-DD_HH-MM-SS/
    |-- detailed_report.json
    |-- summary_report.json
    |-- schema.json
    `-- severity_reference.json
```

Gated pipeline runs also write:

```text
reports/YYYY-MM-DD/
`-- YYYY-MM-DD_HH-MM-SS/
    `-- pipeline_report.json
```

Successful lifecycle example:

```json
{
  "file": "bonhams_artwork.json",
  "qa_status": "PASS",
  "loader_status": "SUCCESS",
  "database_load": "COMPLETED",
  "pipeline_status": "LOADER_SUCCESS"
}
```

Failed QA example:

```json
{
  "file": "bonhams_artwork.json",
  "qa_status": "FAIL",
  "loader_status": "NOT_STARTED",
  "database_load": "BLOCKED",
  "pipeline_status": "LOAD_BLOCKED_BY_QA",
  "reason": "QA validation failed"
}
```

Loader failure after QA pass example:

```json
{
  "file": "bonhams_artwork.json",
  "qa_status": "PASS",
  "loader_status": "FAILED",
  "database_load": "FAILED",
  "pipeline_status": "LOADER_FAILED",
  "reason": "Loader/database error"
}
```

Pipeline duplicate-processing state is tracked in:

```text
pipeline_state/processed_files.json
```

`detailed_report.json` contains execution details and individual issues.

`schema.json` contains discovered PostgreSQL tables, columns, data types, primary keys, foreign keys, unique constraints, and row counts.

`severity_reference.json` is created when the run has failed issues. It explains:

```text
CRITICAL = database integrity problem
ERROR    = definite data-quality failure
WARNING  = possible quality issue / review needed
```

`summary_report.json` is for fast lookup and includes failed table names:

```json
{
  "status": "PASS",
  "tables_scanned": 1,
  "table_names": ["auction_lot"],
  "records_scanned": 10,
  "checks_executed": 240,
  "failed": 0,
  "failed_table_count": 0,
  "failed_tables": []
}
```

Notification summaries are written to:

```text
notifications/YYYY-MM-DD/notification_YYYY-MM-DD_HH-MM-SS.json
```

Example console notification:

```text
BARKR DATABASE QA
Status: FAIL
Tables scanned: 48
Records scanned: 480
Checks executed: 4200
Passed: 4180
Failed: 20
Warnings: 5
Errors: 15
Critical: 0
Report: reports\2026-09-09_12-00-00\detailed_report.json
```

## Tests

```powershell
python -m pytest
```

## GCP Later

No QA logic depends on pgAdmin. To connect to a future GCP PostgreSQL instance, update only `.env` with the GCP host, port, database, user, and password.

## Known Limitations

- URL accessibility checks are configured but not implemented in the first version; URL structure is validated locally.
- Database type validation relies mostly on PostgreSQL type enforcement.
- Business-specific Barkr QA rules still require manual QA documentation before adding stricter assumptions.
- Validators cap many issue queries at 500 returned rows per check to avoid oversized reports.


## Local PostgreSQL development database

The local development workflow uses PostgreSQL as the database and pgAdmin as its client. The schema file is copied from the repository's verified PostgreSQL schema dump; its quoted mixed-case table names are retained so they match the supplied schema. The local schema is based on that checked-in dump and should still be compared with the live GCP DDL before being described as production-identical.

### Setup

1. Install PostgreSQL and pgAdmin (the PostgreSQL installer can include pgAdmin). Start the local PostgreSQL service.
2. From this project directory, create a local environment file and set its password:

```powershell
Copy-Item ..\.env.example ..\.env
# Edit ..\.env and set DB_PASSWORD to your local PostgreSQL password.
```

3. Install the existing project requirements and create the database plus schema:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python src/create_database.py
```

The database name defaults to `barkr_qa`. The setup script connects to PostgreSQL's maintenance database to create it when missing, then applies `sql/schema.sql`. Existing databases are not dropped.

### Load valid seed JSON

The requested `barkr_qa_dummy_data.json` was not present in the supplied workspace when this workflow was added. Save the provided JSON as `data/barkr_qa_dummy_data.json`, or pass its path explicitly. Supported production seed shapes follow the current QA loader format: a top-level array of records, or an object with a `data` array. The existing input validation checks required IDs, supported asset types, and duplicate IDs. Asset-specific mapping and database constraints are enforced by the current loader and PostgreSQL. The entire file is committed as one transaction; any record failure rolls back that file. Re-running is safe through the existing upsert behavior.

```powershell
python src/load_data.py
# Or specify a JSON path:
python src/load_data.py C:\path\to\seed.json
python src/verify_database.py
```

### Keep QA test cases separate

`qa_test_cases` are not sent to Barkr asset tables. The optional command stores case definitions in the isolated `qa_sandbox.test_cases` table, keyed by case ID, so the future QA engine can consume them without polluting normal data. It expects a top-level object containing a `qa_test_cases` array. This is a case catalog; translating individual examples into intentionally invalid asset rows requires the actual sample cases and a defined target-table mapping.

```powershell
python src/load_qa_test_data.py
# Or specify a JSON path:
python src/load_qa_test_data.py C:\path\to\seed.json
```

### Verify and inspect in pgAdmin

`src/verify_database.py` checks expected tables, reports row counts, checks for unvalidated foreign keys, and checks duplicate `LotProcessing.json_id` values. In pgAdmin, register a server with host `localhost`, port `5432`, username `postgres`, and the password from `.env`; then expand Databases â†’ `barkr_qa` â†’ Schemas â†’ public â†’ Tables.

**Schema assumptions and limits:** `sql/schema.sql` preserves the exact identifiers and constraints in `verified-barkr-database.sql`, including quoted mixed-case names, because case folding them would break compatibility with that authoritative dump. The requested ERD image and dummy-data JSON were not available as files in this workspace, so no separate ERD-derived reinterpretation or fabricated seed rows are included.


## Check JSON â†’ Cloud Database QA

Use `check/` for manually maintained expected/source JSON files whose records should already be present in Cloud SQL. This is a read-only verification workflow; it never passes these files to the database loader. Supported assets in this mode are Artwork, Card, and Watch. See [check/README.md](check/README.md) for the JSON shape and commands.

The verifier reuses the configured SOT field mappings and current database schema metadata. It issues focused queries against each prescribed table/column, follows configured foreign-key relationships to the corresponding lookup values, checks record and parent/child resolution, and runs configured duplicate lookup checks. Result rows include expected and queried mappings, mapping/value status, SQL template and parameters, and actual values. A value is checked at its prescribed location; values found elsewhere are not treated as a match. The Cloud SQL transaction is set read-only before verification queries run.

Each input JSON gets its own timestamped report folder. Alongside the JSON, CSV, summary, and query details, the pipeline generates a `<file_stem>_verified_report.json`. The team-style verified report is generated in both JSON and DOCX formats for each source file. The Word report groups checks by record and table and includes the JSON source value, database key and value, status, remarks, and source JSON locator.

SQL text is stored once per distinct parameterized query in the `query_templates`
catalog of `<file_stem>_verification_queries.json` (query report format version 2).
The QA JSON/CSV rows retain `sql_template_id` and each listing's `query_parameters`
instead of repeating SQL for every listing or sale ID. Query report record checks
reference the same catalog through `query.query_id`. The summary points to this
file through `verification_queries_file`; it no longer embeds another SQL catalog.
All listings, comparisons, statuses, and database query execution remain unchanged.
Different SQL statements remain separate even when their original template names
match. Existing report bundles are not rewritten.

Foreign-key checks include `corresponding_id_number`, the ID of the referenced
database row (for example, `2` for a material lookup). It preserves the database
ID type, including UUIDs. It is null when no referenced row was resolved and
blank for non-foreign-key CSV rows. This field is also included in the verified
JSON and Word reports.

## Remove listings for selected asset types

`delete_asset_data.py` selects current `SaleEvent/AssetListing` records and legacy
`AuctionSale/AuctionLot` records by their `AssetType`. It follows their dependent
foreign-key rows, including features, processing and prices. Shared/reference
lookup rows, the AssetType registry, table definitions, identity sequences,
input files and report files are retained. Other asset types are outside the
selection. The existing `truncate_public_data.py` is a separate all-table reset.

Preview removal of Watch, Jewelry, Card, Jet and Memorabilia while retaining
Artwork (the default is a read-only transaction):

```powershell
python scripts/delete_asset_data.py --database barkr_qa --asset-type watch jewelry card jet memorabilia
```

Run the same selection with `--execute` to delete the listed rows:

```powershell
python scripts/delete_asset_data.py --database barkr_qa --asset-type watch jewelry card jet memorabilia --execute
```

For just Watch, use `--asset-type watch`. The database name must match `.env`.
Deletion runs in one transaction, clears selected listings' optional price
pointers first, and deletes dependents before their parents. An unexpected
constraint failure or row-count change rolls the transaction back.
