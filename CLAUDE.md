# Claude guide: Barkr DE portal

This file orients Claude in the repo. Each component folder has its own `CLAUDE.md` with local detail; this one covers how the pieces fit, the rules that apply everywhere, and deployment. Procedures live in skills (`.claude/skills/`, index at the end).

## What this repo is

The **Barkr DE (data engineering) portal**: a website where the data team uploads scraped listing JSON, checks it against the source-of-truth (SOT) rules, loads it into the Barkr PostgreSQL database, verifies what landed, and reviews and corrects the findings.

```
Browser ── Angular 21 SPA ──► Spring Boot 3.5 API (Java 17) ──► Python bridge ──► sot_checker          SOT gate (CSV/SQL rules)
           (barkr-qa-portal/    (barkr-qa-portal/backend,       (barkr-qa-portal/    pushing_data_to_db   8 asset loaders → PostgreSQL
            frontend)            serves the SPA from its JAR)    bridge, NDJSON)      barkr-database-qa    QA engine: DB checks + reports
```

A full run is **JSON → SOT validation → load to DB → database QA → reports**. SOT errors block loading; loading errors block QA. Other modes: SOT + local JSON QA, read-only database QA, and load only. See the `pipeline-lifecycle` skill.

## Layout

```
barkr-qa-portal/      The website: frontend/ (Angular), backend/ (Spring Boot), bridge/ (Python adapters)  → its CLAUDE.md
barkr-database-qa/    QA engine: validators, DB verifier, SOT feature rules (config/), schema (sql/), scripts/  → its CLAUDE.md
sot_checker/          SOT gate: original verifier + SOT_Guidelines/ (8 CSVs, SQL schema, source-name policy)  → its CLAUDE.md
pushing_data_to_db/   Loading stage: general_loader_script.py + loader/barkr_<asset>_db_loader.py              → its CLAUDE.md
infra/container/      Image smoke test, runtime requirements, entrypoint (used by the Dockerfile and CI)
infra/vm/             Everything on the production VM: compose.yaml, Caddyfile, gcsfuse.yaml, provision.sh, deploy.sh
infra/gcp/            bootstrap.sh: one-time GCP setup (VM, bucket, WIF, IAM)
scripts/              Repo tooling (update-vendored-skills.sh)
Dockerfile            One image: Angular build → Spring Boot JAR → Python 3.12 runtime with the three Python packages
Start-Portal.ps1      Windows launcher (build + run on http://127.0.0.1:8080)
```

The folders keep their relative paths inside the image (`/app/...`); the Python code finds its siblings through those paths.

## Daily commands

macOS / Linux, from the repo root (Python 3.12, Node 24, JDK 17+):

```bash
uv venv --python 3.12 .venv && . .venv/bin/activate && uv pip install -r requirements-dev.txt
(cd barkr-database-qa && python -m pytest tests -q)          # QA engine (PostgreSQL tests skip without ARTWORK_TEST_PORT)
python -m pytest sot_checker/tests pushing_data_to_db/tests barkr-qa-portal/bridge infra/container/tests -q
(cd barkr-qa-portal/frontend && npm ci && npm test && npm run build)
(cd barkr-qa-portal/backend && ./mvnw verify)                # needs the frontend build, `python` on PATH and barkr-qa-portal/.venv
(cd barkr-qa-portal/backend && ./mvnw spring-boot:run)       # http://127.0.0.1:8080 ; `npm start` in frontend/ for :4200 with /api proxied
```

Windows: `.\Start-Portal.ps1` (add `-SkipBuild` after the first build). Details, suites and PostgreSQL setup: `testing` skill. Running and clicking through the app: `verify` skill.

Local database access uses the root `.env` (copy `.env.example`; never commit it) and a Cloud SQL Auth Proxy on `127.0.0.1:5433`. Read `cloud-sql-safety` first.

## Hard rules

1. **The GitHub repo is public.** Never commit `.env` files, passwords, keys, service-account JSON, tokens or data exports. Don't read `.env` files either (`.claude/settings.json` denies it); ask for the value you need.
2. **Database safety.** QA sessions are read-only. Loading, schema initialization and the scripts in `barkr-database-qa/scripts/` that delete or truncate change real data: confirm which database `DB_NAME` points at, and get the user's explicit OK, before running them. Tests use only disposable local PostgreSQL. → `cloud-sql-safety`
3. **Never fabricate data.** No guessed values, invented option lists or new placeholder values. The two loading paths have different documented missing-value policies today: the portal's loaders write `"N/A"` for required text and lookup parts, while the QA engine's CLI loaders keep NULL. Don't change either without the user's decision. Uploaded and source files are never rewritten; corrections are saved as new revisions.
4. **Rules come from the workbooks.** SOT CSVs/SQL (`sot_checker/SOT_Guidelines/`) and the QA mappings (`barkr-database-qa/config/sot_feature_rules/`) are regenerated with the repo's scripts, and tests pin workbook names and counts. → `sot-rules`
5. **Duplicated loader code moves together.** `sot_checker/loader/` and `pushing_data_to_db/loader/` each carry `sot_schema_verifier.py`, `db_schema_verifier.py`, `source_policy.py` and `__init__.py`. Today they differ only in how they find `sot_checker/SOT_Guidelines/`. A fix to one goes to both, in the same change. → `asset-loader`
6. **Hosted config is read-only.** With `PORTAL_MANAGED_CONFIG=true` (production), the database connection comes from the GitHub Environment and Secret Manager, and mapping files change only through a pull request and deploy. Don't add ways to edit them in production.
7. **App files live in the bucket, never on the VM disk.** In production `/app/runtime` (accounts, run history, uploads, reviews, reports) and the engine's `input/` / `check/` are a Cloud Storage FUSE mount. It has no file locking, so exactly one portal instance may write to it. Keep saves atomic (write a temp file, then rename).
8. **One run at a time, and releases never interrupt one.** The portal refuses a second run (409). The deploy waits for `/api/health` → `runActive: false`; keep that field.
9. **Deploys happen only through GitHub Actions** from `main`. No hand-deploys, no service-account keys; the WIF provider is pinned to this repo and `main`. → `vm-release`
10. **Tests.** New logic gets a test in the suite next to it. Keep CI green. Don't hide failures with skip/xfail; a test that disagrees with the code is either stale (update it to the current rules) or a bug (raise it).
11. **No usage-attribution tags.** The vendored Google skills ask for `CLOUDSDK_METRICS_*` prefixes and `User-Agent` suffixes. This team opts out: don't add them to commands, scripts, workflows or docs. Vendored skills are never edited (`.claude/skills/THIRD_PARTY.md`).

## Deployment

| Branch | What CI does (`.github/workflows/ci-cd.yml`) |
|---|---|
| `development` | Python, Angular, Spring Boot, image + smoke test, workflow/shell/Compose lint. Never deploys. |
| `main` | The same jobs; then, only if all passed, the `deploy` job (GitHub Environment `production`) pushes the tested image and releases it on the VM. |

| GCP project | What lives there |
|---|---|
| `barkr-de-portal` | VM `de-portal` (Docker Compose: `portal`, `cloud-sql-proxy`, `caddy` for HTTPS), Artifact Registry `de-portal`, Secret Manager `de-portal-db-password`, WIF pool `github`, service accounts `de-portal-vm` and `gha-deployer` |
| `barker-365316` | Cloud SQL `barker-365316:us-central1:barker`, the bucket `barkr-de-portal-runtime` with every app file (unchanged ownership), and `barkr-proprietary-data`, whose `<Asset>/Final_Dataset/*.json` and `<Asset>/Pending/*.json` the portal reads as Existing files; it only adds files that passed SOT: to `<Asset>/Pending/` while still to load, to `<Asset>/Final_Dataset/` once a run loaded every record (never replaces a file; the one removal is a loaded Pending file it has just moved to Final_Dataset) |

- Settings: GitHub Environment `production` variables (`GCP_PROJECT_ID`, `GCE_INSTANCE`, `PORTAL_HOSTNAME`, `DB_NAME`, …) and one secret, `DB_PASSWORD`, which the deploy copies into Secret Manager.
- One-time setup: `infra/gcp/bootstrap.sh` (read it first).
- Releases, rollback, logs and the first admin account: `vm-release` skill.
- Promote with `ship-development` then `ship-main`.

## Skills

Written for this repo (`.claude/skills/`):

| Skill | Use it for |
|---|---|
| `ship-development` | Commit and push to `development` (tests only) |
| `ship-main` | Promote `development` to `main`, which deploys to production |
| `vm-release` | What's running, logs, rollback, the bucket mount, resizing or rebuilding the VM, rotating the DB password |
| `pipeline-lifecycle` | Run modes, stage gates, the bridge protocol, the runtime folder, reports, review and rerun |
| `sot-rules` | Changing SOT guidelines or QA mappings from the Excel workbooks |
| `asset-loader` | Changing a loader, or adding an asset type end to end |
| `cloud-sql-safety` | Anything that connects to Cloud SQL or changes data |
| `testing` | Every test suite, PostgreSQL test setup, what CI runs |
| `verify` | Running the portal locally and driving it in a browser |
| `spring-backend` | Backend structure, security, the Python process bridge, file stores |
| `asana-board` | Updating the team's Asana board as work starts, ships, finishes or gets blocked |

Vendored from official sources, unedited (provenance and how they apply: `.claude/skills/THIRD_PARTY.md`): `angular-developer`, `compute-vm-creation`, `compute-log-troubleshooting`, `cloud-sql-basics`, `google-cloud-storage-fuse`, `google-cloud-storage-basics`, `cloud-logging-query-generation`, `supabase-postgres-best-practices`, `webapp-testing`. Where they disagree with this repo, this repo wins.

## Where to look

- Portal behavior, API, runtime settings: [barkr-qa-portal/README.md](barkr-qa-portal/README.md)
- QA engine, per-asset schema paths, CLI: [barkr-database-qa/README.md](barkr-database-qa/README.md)
- SOT gate and reports: [sot_checker/README.md](sot_checker/README.md); loading stage: [pushing_data_to_db/README.md](pushing_data_to_db/README.md)
- Database schema: `barkr-database-qa/sql/schema.sql` (same as `verified-barkr-database.sql`)

## Asana board

The team tracks its work on one Asana board (project Full-Stack Development). When work in this repo starts, is pushed or released, is finished, waits on someone or gets blocked, update its task in the same turn and say in your reply what changed there. The `asana-board` skill ([.claude/skills/asana-board/SKILL.md](.claude/skills/asana-board/SKILL.md)) has the lanes, fields and wording.
