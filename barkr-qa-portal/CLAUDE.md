# Claude guide: barkr-qa-portal (the website)

Angular frontend, Spring Boot API and the Python bridge that drives the pipeline. They ship as one JAR inside one image. Root rules in [../CLAUDE.md](../CLAUDE.md) apply. Behavior, API table and runtime settings: [README.md](README.md).

## Layout

```
frontend/                      Angular 21, standalone components + signals, template-driven forms (FormsModule)
  src/main.ts                  All 16 components, the Portal service, routes (one file today; see recommendations)
  src/*.html                   Templates for the larger pages (configuration, qa-review, login, account-management)
  src/styles.css, workspace.css, theme.css   theme.css loads last and holds the black/gold look
  public/fonts/                Poppins, bundled (no Google Fonts or CDN requests)
  tests/*.test.mjs             node --test: lifts a component class out of main.ts with the TypeScript compiler
backend/                       Spring Boot 3.5, Java 17, Maven wrapper (mvnw)
  src/main/java/com/barkr/portal/
    PortalController, ReviewController, MappingController, DatabaseConfigurationController, AuthController, SpaController
    QaService                  Runs and history: starts bridge/qa_bridge.py, reads its NDJSON events, one run at a time
    PortalSecurity, PortalUsers, PipelineAccess, RequestBoundary   Sign-in, roles, CSRF, cross-origin guard
    RunStateStore, IssueIgnoreStore, ListingPreview, ReviewService, NativeQaReport   File-backed state under runtime/
  src/main/resources/application.properties   Every setting has an env override (PORTAL_*, PORT)
bridge/                        Python adapters the backend runs as child processes
  qa_bridge.py                 NDJSON stage events for a run: SOT → load → DB QA → reports
  load_pipeline.py, pipeline_reports.py, review_tools.py, database_settings.py
  smoke_api.py, smoke_review_api.py   End-to-end checks against a running portal (create SMOKE_ runs)
  test_*.py                    pytest
runtime/                       Local state (git-ignored). In production: the bucket mount (/app/runtime)
```

How the pieces work together: `pipeline-lifecycle` skill (runs, events, files) and `spring-backend` skill (security, process bridge, stores).

## Rules for this folder

- **Roles are enforced on the backend.** ADMIN can run every mode, including loading, and manages users, database settings and mappings. QA can run SOT/JSON QA and read-only database QA, review and ignore findings. Hiding a button is never the protection; `PipelineAccess` and `PortalSecurity` are.
- **Secrets never reach the browser.** Database passwords are write-only fields; responses carry `passwordSet` only. Don't log request bodies.
- **Hosted mode (`PORTAL_MANAGED_CONFIG=true`).** `GET /api/configuration` and `/api/configuration/database` return `managed: true`. Save, Cloud SQL discovery and mapping Replace answer 409, and the UI shows the connection read-only. Test connection still works, using the deployed credentials. Keep the backend refusal and the Python refusal (`database_settings.py`) both in place.
- **`/api/health` stays public and minimal.** The deploy reads `runActive`, and the image smoke test requires it. Never add run details, paths or settings to it.
- **File state is written atomically** (temp file + `ATOMIC_MOVE`). In production `runtime/` is Cloud Storage FUSE: renames are atomic (hierarchical-namespace bucket), but there is no file locking and only one instance may write. Don't introduce in-place appends to shared files or a second writer.
- **Behind Caddy in production.** `SERVER_FORWARD_HEADERS_STRATEGY=native` gives Spring the real scheme, host and client IP. The cross-origin check (`RequestBoundary`), Secure cookies and the per-IP sign-in limit depend on it.
- **Frontend style.** Use the existing tokens and classes in `theme.css` / `workspace.css` (white surfaces, black navigation, flat yellow primary actions); 13px/20px body text; no new font or CDN requests. Keep forms template-driven (`FormsModule`) and new state in signals. The vendored `angular-developer` skill covers Angular 22+ too: check before using an API.
- **Uploads go up to 1 GB** (`PORTAL_MAX_UPLOAD_MB`). They are staged to disk (`java.io.tmpdir`, the VM disk in production), never held in memory.

## Commands

```bash
cd frontend && npm ci && npm test && npm run build           # build output: frontend/dist/portal/browser → packed into the JAR
cd frontend && npm start                                     # :4200, proxies /api to :8080
cd backend && ./mvnw verify                                  # needs the frontend build, `python` on PATH, ../.venv (barkr-qa-portal/.venv)
cd backend && ./mvnw spring-boot:run                         # :8080, uses barkr-qa-portal/.venv/bin/python when present
python -m pytest bridge -q                                   # from barkr-qa-portal/ or the repo root
```

`barkr-qa-portal/.venv` (git-ignored) is the Python the backend and two Java integration tests use: `uv venv --python 3.12 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -r ../barkr-database-qa/requirements.txt`. Windows: `..\Start-Portal.ps1` builds and runs everything.
