---
name: verify
description: Run the DE portal locally (Angular + Spring Boot + Python bridge) and check a change end to end in the browser or over HTTP. Use after changing a screen, an API, the bridge, the pipeline, security or hosted mode, or when asked to "run the portal", "try it", "check it works", "take a screenshot", "test the upload", or "see the Configuration page in hosted mode".
---

# Verify a change in the running portal

Unit tests (`testing` skill) come first. This is for seeing the real app work. Use a **throwaway runtime folder** so test runs never mix with anyone's history, and a **local or disposable database** for anything that loads.

## 1. One-time setup (macOS)

```bash
cd barkr-qa-portal
uv venv --python 3.12 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -r ../barkr-database-qa/requirements.txt
cd frontend && npm ci
```

The backend uses `barkr-qa-portal/.venv/bin/python` automatically when it exists.

## 2. Build and start

```bash
cd barkr-qa-portal/frontend && npm run build                     # the backend serves this build
export PORTAL_RUNTIME_DIR="$(mktemp -d)"                          # isolated accounts/history/reports
cd ../backend && ./mvnw spring-boot:run                           # http://127.0.0.1:8080
```

- **Frontend-only work:** also run `npm start` in `frontend/` and use http://127.0.0.1:4200. It proxies `/api` to :8080 and reloads on save.
- **First visit:** read the setup key from `$PORTAL_RUNTIME_DIR/auth/setup-token.txt`, create an admin (12+ character password), and sign in.
- **Windows:** `.\Start-Portal.ps1` from the repo root.

Run the server as a background task so you can keep working, and stop only the processes you started.

## 3. What each mode needs

| Mode | Needs |
|---|---|
| SOT & JSON QA (`input`) | Nothing else. Use `sot_checker/examples/watch_valid.json` or `barkr-qa-portal/examples/*.json` |
| Database QA (`database`, read-only) | A database in the workspace-root `.env` |
| Full pipeline (`check`) and Load only (`load`) | A database you may **write** to: a local PostgreSQL, never production |

For a local database: start PostgreSQL 16 (Homebrew or Docker; `testing` skill), then run `python barkr-database-qa/src/create_database.py` (creates `barkr_qa` and applies `sql/schema.sql`). The user points the root `.env` at it. Don't read `.env` yourself: ask the user which database it targets, and follow `cloud-sql-safety` before any load.

## 4. Drive it

- **Browser:** the `webapp-testing` skill (Playwright). Its `scripts/with_server.py` can start and stop the servers for a scripted check. Write screenshots to the scratchpad, not `/tmp` or the repo. Check the flows you touched, plus sign-in, Run Pipeline, Execution History, QA Review and Configuration as relevant.
- **HTTP smoke** (no sign-in, read-only):
  ```bash
  python infra/container/container_smoke.py --skip-layout --allow-setup --url http://127.0.0.1:8080
  ```
  It checks health (including `runActive`), every Angular route, the session/CSRF endpoint, and that history and reports require sign-in.
- `barkr-qa-portal/bridge/smoke_api.py` predates sign-in and CSRF and now gets 401. Use the browser for run flows until it's updated.

## 5. Hosted (production) mode

To check what production shows (read-only Configuration, mapping Replace hidden, 409 on save), start the backend with the managed settings. Use a local database:

```bash
PORTAL_MANAGED_CONFIG=true DB_HOST=127.0.0.1 DB_PORT=5432 DB_NAME=barkr_qa DB_USER=postgres \
CLOUD_SQL_CONNECTION_NAME=example:us-central1:pg ./mvnw spring-boot:run
```

`DB_PASSWORD` comes from the user's shell; don't put it in a command line you write.

## 6. The container

If Docker is available, build and smoke-test the exact image CI builds:

```bash
docker build -t de-portal:local . && bash infra/container/smoke.sh de-portal:local
```

CI runs the same smoke test on every push. Production behavior on the VM (Caddy, gcsfuse, Cloud SQL proxy) is only exercised by a real deploy: see `vm-release`.

Report what you ran and what you saw. Include screenshots for UI changes, and say plainly what you couldn't check (for example, no database available).
