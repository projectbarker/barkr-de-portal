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
- **Run ownership is enforced on the backend.** `RunVisibility` compares the full authenticated username with saved `startedBy`. ADMIN sees everything; QA sees only their own runs, reports, and staged listing previews. Unowned historical runs, archived engine reports, and the shared engine source catalog are admin-only. Recheck report ownership even for cached report IDs; all reviews, corrections and downloads must pass through the same run access checks. Background workers have no request authentication and continue processing already-authorized jobs. Never use the shortened display name for authorization.
- **Activity Log is admin-only.** `/api/activity` is protected by URL and method authorization. `ActivityAuditFilter` records supported mutations once, capturing the authenticated actor/role before execution; `ActivityLog` stores one immutable atomic JSON file per event under `runtime/activity/<UTC date>/`. Service hooks add only allowlisted metadata (run, field/column, correction counts, role/access changes). Never log request bodies, passwords, tokens, full uploaded records, or correction values. Audit write failures are reported to server logs and the admin page without turning a completed mutation into a misleading failed request. Activity query pages are bounded; historical actions are not invented or backfilled.
- **API errors are formatted centrally.** `Portal.api` supplies a plain-language next step and a reference ID; do not surface raw fetch errors or tell hosted users to start Spring Boot. Keep useful validation guidance. Interrupted writes must describe an unconfirmed outcome and require a status check before retrying, with no automatic mutation retries. `RequestBoundary` generates trusted `REQ-` references before security; browser `WEB-` references are separately validated. Log only safe metadata, never request bodies, passwords, tokens or query strings.
- **Secrets never reach the browser.** Database passwords are write-only fields; responses carry `passwordSet` only. Don't log request bodies.
- **Hosted mode (`PORTAL_MANAGED_CONFIG=true`).** `GET /api/configuration` and `/api/configuration/database` return `managed: true`. Save, Cloud SQL discovery and mapping Replace answer 409, and the UI shows the connection read-only. Test connection still works, using the deployed credentials. Keep the backend refusal and the Python refusal (`database_settings.py`) both in place.
- **`/api/health` stays public and minimal.** The deploy reads `runActive`, and the image smoke test requires it. Never add run details, paths or settings to it.
- **File state is written atomically** (temp file + `ATOMIC_MOVE`). In production `runtime/` is Cloud Storage FUSE: renames are atomic (hierarchical-namespace bucket), but there is no file locking and only one instance may write. Don't introduce in-place appends to shared files or a second writer.
- **Behind Caddy in production.** `SERVER_FORWARD_HEADERS_STRATEGY=native` gives Spring the real scheme, host and client IP. The cross-origin check (`RequestBoundary`), Secure cookies and the per-IP sign-in limit depend on it.
- **Frontend style.** Use the existing tokens and classes in `theme.css` / `workspace.css` (white surfaces, black navigation, flat yellow primary actions); 13px/20px body text; no new font or CDN requests. Keep forms template-driven (`FormsModule`) and new state in signals. The vendored `angular-developer` skill covers Angular 22+ too: check before using an API.
- **Existing files come from the source bucket; the portal adds files to it and removes only a Pending file it moved.** `SourceBucket` lists `<Asset>/Final_Dataset/*.json` or `<Asset>/Pending/*.json` in `PORTAL_SOURCE_BUCKET` (default `barkr-proprietary-data`, project `barker-365316`) with Application Default Credentials, one prefix request per asset folder. Only admins may list or use them (`RunVisibility.canViewUnowned`); Pending ids start with `pending-`. The chosen file is downloaded by its listed generation to `java.io.tmpdir`, outside the `QaService` lock, then copied into the run like an upload; the run records `sourceUri`. Pending holds files still to load; Final_Dataset holds files already in the database. `QaService.sendOffer` names the one folder a finished run may add its own input to: **Send to Final_Dataset** (`sendToFinalDataset`) when the run loaded every record (`check`, or `check`/`load` on a Pending file; no limit or selection, `push` PASSED) of a file that passed SOT (its own `sot` stage, or for `load` the Pending entry's result with a matching `fileSha256`); **Send to Pending** (`sendToPending`) when an `input` or `check` run's `sot` is PASSED or WARNING but it did not load every record. Files from Final_Dataset, and partial runs on Pending files, are not offered. The bridge's `assets` event (or the Pending entry) must show exactly one supported asset type. Uploads use `ifGenerationMatch=0` so nothing is ever replaced. From a Pending file, Final_Dataset is a move (`fromPending`): `copyToBucket`, then `removePendingCopy` → `SourceBucket.removePending`, which refuses any name outside a Pending folder and deletes only while the object holds the run's retained bytes (size, CRC32C, MD5) at the generation it checked; the outcome is `run.pendingCopy` (REMOVED, ABSENT or KEPT). The copy step never trusts the portal's records: a copy this run made earlier (`run.finalDataset`, kept when the removal failed) is reused only if `SourceBucket.holds` finds it in the bucket with the same bytes; otherwise the file is added again. A Final_Dataset name already taken by exactly the same bytes (`SourceBucket.same`) is used as it is and recorded with `alreadyThere`, so a file is never in Final_Dataset twice under two names; a name taken by other bytes gets the run-suffixed copy. The offer stays until the run has both `finalDataset` and `pendingCopy`. Nothing in Final_Dataset is ever removed. `SentFiles` (`runtime/pending/files.json`, atomic) records every file sent: Pending entries are READY (the admins' bell, with per-admin `readAt`) until a Full pipeline or Load only run with no limit or selection passes its `push` stage on the same bytes and marks them LOADED, or the bucket no longer holds them at their generation and `QaService.checkReady` marks them GONE (`goneReason` removed or replaced; looked up from `pendingNotices` at most once a minute each, and from the Pending listing when it does not show them; a failed lookup keeps the entry); Final_Dataset entries are LOADED from the start. A run that passed SOT through Ignore decisions (inherited, or carried by the Pending entry) sends them along (`runtime/pending/accepted/<run-id>.json`); a run started from that bucket file applies them only when its `fileSha256` matches the entry's, so they never attach to other bytes. Bucket problems answer 409 with a plain sentence so the page shows it. Production needs Storage Object Viewer, plus Storage Object User conditioned to the eight `<Asset>/Pending/` prefixes and Storage Object Creator conditioned to the eight `<Asset>/Final_Dataset/` prefixes (one condition per subfolder: IAM allows at most 12 logical operators in one), for `de-portal-vm` (`infra/gcp/bootstrap.sh`). Local checks can use a Cloud Storage emulator through `STORAGE_EMULATOR_HOST` instead of the real bucket.
- **Uploads go up to 1 GB** (`PORTAL_MAX_UPLOAD_MB`). They are staged to disk (`java.io.tmpdir`, the VM disk in production), never held in memory.

- **Cross-run SOT reuse is owner-scoped and exact-match.** `QaService` passes only completed, indexed runs with the same full `startedBy`, input hash/name and mode through an atomically written candidate file. `sot_checker.reuse` additionally checks source/rule/schema/checker/bridge/Ignore fingerprints and artifact checksums. Both passed and failed SOT verdicts may be reused; failures still block later stages. Never reuse loading or QA results. Cache manifests reference existing artifacts, and restores stream-copy large reports. Bad or missing cache data triggers fresh validation. Resume retains its separate same-run validation.

## Commands

```bash
cd frontend && npm ci && npm test && npm run build           # build output: frontend/dist/portal/browser → packed into the JAR
cd frontend && npm start                                     # :4200, proxies /api to :8080
cd backend && ./mvnw verify                                  # needs the frontend build, `python` on PATH, ../.venv (barkr-qa-portal/.venv)
cd backend && ./mvnw spring-boot:run                         # :8080, uses barkr-qa-portal/.venv/bin/python when present
python -m pytest bridge -q                                   # from barkr-qa-portal/ or the repo root
```

`barkr-qa-portal/.venv` (git-ignored) is the Python the backend and two Java integration tests use: `uv venv --python 3.12 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -r ../barkr-database-qa/requirements.txt`. Windows: `..\Start-Portal.ps1` builds and runs everything.
