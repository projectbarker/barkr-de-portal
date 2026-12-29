# Card and Memorabilia v2 (2026-12-28)

For `barkr_qa`, the database the hosted portal uses (`DB_NAME` in the GitHub
Environment `production`, login `DE_portal`), the exact alignment migration is
`20261229_card_memorabilia_exact_v2.sql`. It renames the Card lookup and its
sequence/key, moves every existing scalar player/team reference into ordered
link tables, checks preservation, and then removes the superseded scalar
columns. It permits a missing Memorabilia year without changing existing values.
New link tables have the supplied v2 defaults, keys, cascading feature FKs and
indexes. The portal role `DE_portal` receives on those two new tables exactly the
table privileges it already holds on `CardFeatures` (on `barkr_qa`: SELECT, INSERT,
DELETE, TRUNCATE; it has no UPDATE), because `barkr_qa` has no default privileges.

This migration requires table ownership, a backup, and one transaction. It
rejects `BUAD_staging` unconditionally and requires the connected database to
match `barkr.expected_database`. The staging database remains verification-only.
Order on `barkr_qa`, because the code on `main` before this change knows only the
scalar `LeagueTeam` layout and would fail every Card load and Card database QA on v2:

1. Deploy this change first (`ship-main`). Its Card loader and database QA work on
   both layouts, so production keeps working before and after the migration.
2. Wait until no portal run is active (`/api/health` → `runActive: false`) and take
   a backup (an on-demand Cloud SQL backup of instance `barker`).
3. Apply the migration with a login that owns the tables (`db`) or is a member of
   that role. `DE_portal` is not, and gets `must be owner of table`.
4. Put `DE_portal` back in the local `.env`, then check read-only that
   `CardLeagueTeam`, both link tables and the nullable year are in place.

From `barkr-database-qa/`, connected with the owner login:

```sh
psql --dbname barkr_qa --set ON_ERROR_STOP=1 --single-transaction \
  --command "SET LOCAL barkr.expected_database = 'barkr_qa'" \
  --file sql/migrations/20261229_card_memorabilia_exact_v2.sql
```

The migration does not upload or replay source files. It can be repeated on the
complete v2 schema, retaining existing Card links and records. Unsupported
partial layouts or dependent objects fail transactionally rather than using
`CASCADE` to discard them. Local reference files and mappings already use the
supplied v2 schema; neither the portal nor initialization runs this migration.

`20261228_card_memorabilia_v2.sql` upgrades legacy databases for the supplied
Card and Memorabilia loaders. It is a compatibility migration, not a schema
export. The authoritative v2 schema was subsequently supplied as
`Database_Updated_barkr-unified-db-v2.sql`; its columns match the configured
staging database as checked read-only on 2026-12-29. Databases already using that
complete v2 layout require no migration.

The target supports:

- `CardLeagueTeam`, renamed from `LeagueTeam` with existing IDs and references preserved.
- `CardFeaturesPlayer(card_id, player_id, player_order)` and
  `CardFeaturesLeagueTeam(card_id, league_team_id, team_order)`, with unique,
  positive positions starting at 1 in loader writes. Existing scalar references
  are backfilled as position 1; re-running the migration keeps existing links.
- Nullable `MemorabiliaFeatures.year_of_issuance`.
- Generalized listing links for the CLI's older verified schema. Existing
  auction links remain. Old rows without a listing or category link need source
  JSON reconciliation; the migration does not invent these values.

This legacy upgrade retains `CardFeatures.player_id` and `league_team_id` as
nullable columns for data preservation. The supplied v2 schema and fresh project
schemas omit those columns entirely. The migration checks their presence before
backfilling, so it can also be re-run when v2 has already removed them. New loaders
write only junction tables. Database QA reads every link in order and checks the
count and resolved values. The supplied v2 junction FKs cascade when a Card row
is deleted; the compatibility migration keeps its non-destructive legacy layout.

The portal/dispatcher Card loader and database QA also support the existing
`LeagueTeam` layout directly. Single-value records do not require this migration.
The loader detects a complete layout from the live catalog and never renames a
table automatically. Multiple distinct players or teams still require v2, and
partial migrations fail with an explicit message. The QA engine's separate local
seeding CLI continues to require the v2 schema before schema initialization.

The two supplied process workbooks (`Card.xlsx:CardV2` and
`Memorobila.xlsx:MemorabiliaV2`) describe the earlier schema. Generated mappings
retain their original instructions and hashes, with explicit overrides attributed
to the supplied v2 loaders. The SOT feature CSVs did not change.

Apply the migration explicitly to the intended database during a maintenance
window, with old writers stopped and a database backup available. Use a PostgreSQL
client configured for that database, with errors stopping execution, for example:

```sh
psql --dbname '<intended-database>' --set ON_ERROR_STOP=1 --file sql/migrations/20261228_card_memorabilia_v2.sql
```

Run from `barkr-database-qa/`. Confirm the connection destination before running.
The script runs in one transaction and rejects a schema containing both old and
new league-team tables instead of guessing how to merge their identities. Neither
the portal nor schema initialization automatically applies this migration.

Fresh local schemas use `verified-barkr-database.sql` and `sql/schema.sql`, with
Card/Memorabilia definitions imported from the supplied v2 schema. The SOT gate
uses that complete supplied schema at
`sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql`. Keeping the filename avoids
breaking configured paths. The SOT reference also includes the supplied nullable
Watch flags. No deployment or database migration is performed by updating files.

Regenerate just these mappings and reference sections from the supplied workbooks:

```sh
python scripts/sync_collectible_schema.py /path/to/Database_Updated_barkr-unified-db-v2.sql
python scripts/sync_collectible_process.py /path/to/Card.xlsx --asset Card
python scripts/sync_collectible_process.py /path/to/Memorobila.xlsx --asset Memorabilia
python scripts/write_sot_feature_rules_reference.py --asset Card --asset Memorabilia
```

All inputs are read-only. The generators write project configuration files only.
The supplied JSON archives are sample/review evidence and are not checked into
this public repository.
