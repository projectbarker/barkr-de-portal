---
name: cloud-sql-safety
description: Rules for anything that touches the Barkr PostgreSQL databases — Cloud SQL in barker-365316 (instance barker), the local Cloud SQL Auth Proxy, which code writes and which is read-only, the destructive scripts, schema migrations that run during local Input JSON QA, credentials, and how the hosted portal connects. Use before running any command or script that connects to a database (main.py, pipeline.py, general_loader_script.py, scripts/delete_asset_data.py, scripts/truncate_public_data.py, src/create_database.py, load_data.py), when editing DB_* settings or .env, or when asked to "load", "delete", "truncate", "reset", "seed" or "connect to" a database.
---

# Cloud SQL safety

The data lives in **Cloud SQL for PostgreSQL in project `barker-365316`**, instance
`barker`, connection name `barker-365316:us-central1:barker`. It is shared with other
Barkr services. Most mistakes here can't be undone with git.

## The non-negotiables

**1. Name the target database before any write, and get the user's explicit OK.** Every
stage reads `DB_HOST`/`DB_PORT`/`DB_NAME`/`DB_USER`/`DB_PASSWORD`, from the
workspace-root `.env` locally (`src/database.py` `load_config`, and `load_dotenv` in each
loader). Before running anything that writes, say which database `DB_NAME` points at
and wait for a yes. Never read or print `.env` itself; ask the user, or read `DB_NAME`
from the run's `databaseName` or the script's own message.

**2. Read-only is the default for QA.** The portal bridge sets
`PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=120000` and
`QA_SOURCE_MODE=READ_ONLY`, and opens QA sessions with `set_session(readonly=True)`.
Only the loading stage turns writes on (`loader_environment()` in `qa_bridge.py`). Don't
widen that window, and don't run database QA through a writable session.

**3. Know what writes.**

| Writes | What |
|---|---|
| Portal `check` and `load` modes; `pushing_data_to_db/general_loader_script.py` | inserts listings (see `asset-loader`) |
| `python main.py ... --mode seed-and-verify` (needs `APP_ENV=local`, `ALLOW_LOCAL_SEED=true`), `pipeline.py`, `src/load_data.py` | engine loaders insert or update |
| Local Input JSON QA from the CLI (`main.py --qa-source local`, `db_pipeline.run_db_qa_pipeline`) | **runs `ensure_barkr_schema()` on the target first**: creates missing tables, adds columns, drops `NOT NULL` on lookup FKs, even in `verify-only` (only `--dry-run` stops before it). `--qa-source google-cloud` and `check-json` don't |
| `main.py --source database` without `--dry-run` | creates and fills `qa_runs` / `qa_results` |
| `src/create_database.py`, `src/load_qa_test_data.py` | create a database and schema; the `qa_sandbox` schema |
| `scripts/delete_asset_data.py --execute` | deletes every listing of the chosen asset types and its dependants |
| `scripts/truncate_public_data.py --execute` | `TRUNCATE`s every table in `public` |

Read-only: the portal's `database` and `input` modes, `main.py --qa-source google-cloud`,
`scripts/review_gpu_workbook.py`, Configuration → Test connection
(`SELECT current_database(), current_user` in a read-only session).

**4. Destructive scripts: preview first, then execute only with confirmation naming the
database.** Both require `--database <name>` equal to the configured `DB_NAME` and only
preview without `--execute`:

```bash
cd barkr-database-qa
python scripts/delete_asset_data.py --database barkr_qa --asset-type watch jewelry   # preview, read-only
python scripts/delete_asset_data.py --database barkr_qa --asset-type watch jewelry --execute
python scripts/truncate_public_data.py --database barkr_qa            # preview
```

Show the preview to the user and run `--execute` only after they confirm that database
by name. Never on a database other services use without an explicit instruction.

**5. Tests never touch a real database.** PostgreSQL tests run only when
`ARTWORK_TEST_PORT` points at a disposable local server; each test creates and drops its
own `artwork_test_<uuid>` database on `127.0.0.1` as `postgres`. Never set it to the
proxy port. See `testing`.

**6. Never print, log or commit a password.** Not in commands, commit messages, test
fixtures or chat. `QaService` redacts `password=...` in run logs; keep it that way. The
hosted password lives only in the GitHub secret `DB_PASSWORD` and Secret Manager
(`de-portal-db-password`).

## Connecting from a laptop

Use the Cloud SQL Auth Proxy (v2) on `127.0.0.1:5433`, matching `.env.example`. Your
account needs `roles/cloudsql.client` in `barker-365316`:

```bash
gcloud auth application-default login
cloud-sql-proxy --port 5433 barker-365316:us-central1:barker
```

Then `.env` (copied from `.env.example`, never committed) holds `DB_HOST=127.0.0.1`,
`DB_PORT=5433`, the database, the user and the password. The portal's Configuration page
can test it (local mode only). Prefer a dedicated QA database for experiments over the
shared one.

## How the hosted portal connects

On the `de-portal` VM (project `barkr-de-portal`) the `cloud-sql-proxy` container
(`infra/vm/compose.yaml`) connects as the VM's service account
`de-portal-vm@barkr-de-portal.iam.gserviceaccount.com`, which holds `roles/cloudsql.client`
on `barker-365316` with an IAM condition limiting it to the `barker` instance
(`infra/gcp/bootstrap.sh`). The portal uses `DB_HOST=cloud-sql-proxy`, `DB_PORT=5432`,
`DB_NAME`/`DB_USER` from the GitHub Environment, and the password from Secret Manager
mounted as a file (`DB_PASSWORD_FILE`, read by `infra/container/entrypoint.sh`).
`PORTAL_MANAGED_CONFIG=true` makes the Configuration page read-only there; change the
connection through the GitHub Environment and a redeploy (`vm-release`).

## Where to look

- `barkr-database-qa/src/database.py`, `barkr-qa-portal/bridge/qa_bridge.py` (`loader_environment`, `run`)
- `barkr-database-qa/src/schema_initializer.py`, `src/db_pipeline.py`
- `barkr-database-qa/scripts/delete_asset_data.py`, `src/asset_cleanup.py`, `scripts/truncate_public_data.py`
- The vendored `cloud-sql-basics` skill for gcloud details (its `--quiet` examples don't override rule 4)
