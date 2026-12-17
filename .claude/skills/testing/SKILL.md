---
name: testing
description: Every test suite in this repo and how to run it on a Mac and in CI — the QA engine, SOT checker, loaders, Python bridge, container smoke tests, Angular node --test suites and Spring Boot tests; what needs PostgreSQL (ARTWORK_TEST_PORT) and how to start a disposable one; the Python and Java environment quirks; where new tests go; and the tests currently failing. Use when adding or changing a test, before committing or pushing, when CI is red, when "pytest can't import src", when a Java test can't run python, or when asked "how do I run the tests".
---

# Tests

CI (`.github/workflows/ci-cd.yml`) runs every suite on every push and PR to
`development` and `main`, and `main` deploys only if all of them pass. Run the suites
you touched before pushing; run all of them before promoting to `main`.

## The non-negotiables

**1. Tests never touch a real database.** PostgreSQL tests are skipped unless
`ARTWORK_TEST_PORT` is set, and then they create and drop their own
`artwork_test_<uuid>` databases on `127.0.0.1` as user `postgres`. Point it only at a
throwaway server, never at the Cloud SQL proxy (5433). See `cloud-sql-safety`.

**2. New behaviour gets a test next to it, with concrete expected values.** When code
changes on purpose (a renamed workbook, a new count, a new keyword argument), update the
expectation to the new concrete value. Never loosen an assertion, `skip` or `xfail` to
make CI green. If a failure looks like a real bug, report it instead of "fixing" the
test.

**3. Run Python suites from the folder CI uses.** `barkr-database-qa/tests` import
`src.*` and each other (`from test_artwork_loader_postgres import conn`), so run them
from `barkr-database-qa/`. Everything else runs from the repo root. There is no
`conftest.py` or `pytest.ini`.

## The suites

| Suite | Command | Notes |
|---|---|---|
| QA engine | `cd barkr-database-qa && python -m pytest tests -q` | about 44 tests skip locally, mostly PostgreSQL ones without `ARTWORK_TEST_PORT` |
| SOT checker + loaders | `python -m pytest sot_checker/tests pushing_data_to_db/tests -q` | offline |
| Portal Python bridge | `python -m pytest barkr-qa-portal/bridge -q` | runs the real engine against fixtures |
| Container smoke script | `python -m pytest infra/container/tests -q` | fake HTTP server, no Docker |
| Angular | `cd barkr-qa-portal/frontend && npm ci && npm test && npm run build` | `node --test tests/*.test.mjs` |
| Spring Boot | `cd barkr-qa-portal/backend && ./mvnw -B verify` | needs the frontend build and Python (below) |
| Container image | `docker build -t de-portal:ci . && bash infra/container/smoke.sh de-portal:ci` | Docker; CI's `image` job |
| Workflow and shell | `uvx --from actionlint-py actionlint`; `uvx --from shellcheck-py shellcheck infra/vm/*.sh infra/container/*.sh infra/gcp/*.sh scripts/*.sh` | CI's `lint-infra` job |

## Environment on a Mac

**Python 3.12** (CI's version) with uv; the repo-root `.venv/` is git-ignored:

```bash
uv venv --python 3.12 .venv
VIRTUAL_ENV=$PWD/.venv uv pip install -r requirements-dev.txt
source .venv/bin/activate
```

**PostgreSQL 16 for the integration tests**, on a port that isn't the proxy's:

```bash
# Docker
docker run --rm -d --name barkr-test-pg -e POSTGRES_PASSWORD=test-only -p 55432:5432 postgres:16
cd barkr-database-qa && ARTWORK_TEST_PORT=55432 PGPASSWORD=test-only python -m pytest tests -q
docker stop barkr-test-pg

# Homebrew, no Docker (trust auth, throwaway data directory)
brew install postgresql@16
PG=/opt/homebrew/opt/postgresql@16/bin; DATA="$(mktemp -d)"
$PG/initdb -D "$DATA" -U postgres --auth=trust && $PG/pg_ctl -D "$DATA" -o "-p 55432" -l "$DATA/log" start
cd barkr-database-qa && ARTWORK_TEST_PORT=55432 python -m pytest tests -q
$PG/pg_ctl -D "$DATA" stop
```

**Spring Boot tests** start the real Python pipeline:

- Some call `python` (there is usually only `python3` on a Mac): put a venv's `bin`
  first on `PATH`.
- `ReviewServiceTest` and `IgnoreIntegrationTest` use `barkr-qa-portal/.venv/bin/python`.
  That must be a real directory (a symlink isn't covered by the `**/.venv/` ignore rule):
  `uv venv --python 3.12 barkr-qa-portal/.venv && VIRTUAL_ENV=$PWD/barkr-qa-portal/.venv uv pip install -r barkr-database-qa/requirements.txt`.
- Build the frontend first (`npm run build`); `pom.xml` packs
  `frontend/dist/portal/browser` into the JAR.
- The code targets Java 17 (`pom.xml`, the image, CI). A newer local JDK works.

## How each suite is built

- **QA engine** (`barkr-database-qa/tests`): plain pytest; Postgres fixtures `conn`,
  `initialize` and `rows` live in `test_artwork_loader_postgres.py` and are imported by the
  other `*_postgres.py` files. Rules tests pin workbook names and counts (`sot-rules`).
- **Bridge** (`barkr-qa-portal/bridge/test_*.py`): load modules with
  `importlib.util.spec_from_file_location`, use `monkeypatch` for environment variables
  (`PGOPTIONS`, `PORTAL_MANAGED_CONFIG`, `DB_*`) and fake `psycopg2.connect`.
  `smoke_api.py` and `smoke_review_api.py` aren't pytest suites: they drive a running
  portal (see `verify`).
- **Angular** (`frontend/tests/*.test.mjs`): no browser. Each test takes a component class
  out of `src/main.ts` with the TypeScript compiler, strips the decorator, transpiles it
  and runs it in a `vm` context with a fake `Portal` service; see
  `tests/configuration.test.mjs`. Test component methods and signals, not the template.
- **Spring Boot** (`backend/src/test/java/com/barkr/portal`): see `spring-backend`.
  `PortalSecurityTest` is the only `@SpringBootTest`; most others use Mockito's
  `mock(QaService.class)` or MockMvc standalone setups; `QaServiceTest`,
  `ReviewServiceTest` and `IgnoreIntegrationTest` build a real `QaService` over a temp
  runtime.

## Currently failing (2026-12-18)

Five QA-engine tests fail on purpose: they look like real code or data bugs, awaiting a
decision. Don't silence them.

- `test_qa_engine.py::test_source_url_verifies_bonhams_artwork_semantic_fields`:
  Bonhams sale dates aren't recognised (`_extract_sale_date`, `_sale_date_context_match`
  in `src/validators/source_url.py`).
- `test_qa_engine.py::test_source_url_flags_genuine_spelling_difference`: a real
  misspelling is dropped by `_is_substantial_partial_match`.
- `test_qa_engine.py::test_century21_report_uses_status_chip_and_marks_missing_lot_size_unlisted`:
  the generic zero check runs before the lot-size branch in `_field_check_details`.
- `test_db_pipeline_foundations.py::test_jet_rules_match_workbooks_and_verified_schema`
  and `::test_memorabilia_rules_match_workbooks_and_verified_schema`: the mapping JSON
  inconsistencies listed in `sot-rules`.

## Where new tests go

| Change in | Test in |
|---|---|
| `barkr-database-qa/src/**` | `barkr-database-qa/tests/test_<area>.py` (`*_postgres.py` if it needs a database) |
| `sot_checker/**`, `pushing_data_to_db/**` | their `tests/` folders |
| `barkr-qa-portal/bridge/*.py` | `barkr-qa-portal/bridge/test_<module>.py` |
| Angular `main.ts` / templates | `barkr-qa-portal/frontend/tests/<page>.test.mjs` |
| Java | `backend/src/test/java/com/barkr/portal/<Class>Test.java` |
| `infra/container/container_smoke.py` | `infra/container/tests/` |
