# Barkr QA Portal

## Current portal behavior

The shared UI theme is defined in `frontend/src/theme.css`, loaded after the layout and feature styles. It uses white surfaces, black grouped navigation, flat yellow primary actions, pale yellow workflow selections, and outlined selected tabs. Poppins is bundled under `frontend/public/fonts/` with its Open Font License, so page rendering does not require Google Fonts requests. Body text uses 13px/20px; source JSON and logs retain monospace text.

The portal requires username/password sign-in. **Admin** accounts can run all four workflows, including database loading, and manage database settings, mappings, and portal accounts. **QA** accounts can run SOT & JSON QA and read-only Database QA, view/download reports, ignore findings, and save source corrections. Both new submissions and reruns of `check`/`load` workflows require Admin access at the backend; changing the browser controls cannot bypass that restriction.

On the first visit, create the initial administrator using the one-time key in `runtime/auth/setup-token.txt` on the portal computer and a password of at least 12 characters. The key is deleted after setup. Sign in, then open **Configuration → Users & access** to add Admin or QA users, change another user's role, or disable their account. Password hashes and account metadata persist in `runtime/auth/users.json`; plaintext passwords are never stored or returned. Keep this runtime directory when upgrading or backing up the portal. The last enabled administrator cannot be removed. Role changes and account disabling apply to existing sessions on their next request.

Login uses Spring Security sessions with HttpOnly cookies, an eight-hour inactivity timeout, CSRF protection, session ID rotation, and a five-failure/15-minute sign-in limit per username/client address. Sign out ends the session. The portal continues to bind to `127.0.0.1` by default. For hosting behind HTTPS, set `PORTAL_COOKIE_SECURE=true` so session cookies require HTTPS.

New Admin submissions default to `mode=check`: **Read JSON -> SOT validation -> Load to DB -> Database QA -> Reports**. QA users default to `input`. The Admin mode selector also offers `input` (SOT and local JSON QA), `database` (read-only QA of existing database records), and `load` (explicit loading without SOT or QA). The API preserves the requested mode. SOT errors block loading and QA; loading errors block database QA. Loading uses the shared root `.env` and never rewrites the upload.

After choosing a JSON source, **Listings to push** offers all matching listings,
the first N matching listings in source order, or individual listings. Individual
selection opens a searchable preview with 25 rows per page, source row numbers,
titles, assets, and record IDs. Checked rows stay selected across pages and
searches; changing the source or asset clears the selection. **Select this page**
selects only the visible page. The load button shows the requested count.
Duplicate IDs are skipped and do not cause later records to replace them.

Previewing streams the source into a file-backed summary index rather than
parsing large uploads in browser memory. It does not open a database connection
or start a run. The backend validates exact one-based source row numbers against
the staged file and asset filter, retains the full original JSON, and dispatches
only selected records. An empty manual selection cannot load the entire source.
Selection snapshots are retained with runs and reused on reruns. Preview files
are released when the source is replaced or the user navigates away from Run Pipeline.

`/api/sources?mode=check` lists existing engine `check/` files; `input` and `load` list `input/` files. Original uploads are retained when switching modes. Individual selections are supported for all JSON modes, and Database QA offers listing limits or balanced sampling. Historical runs and CLI workflows remain available.

## Included workflows

- **Dashboard:** actual portal run counts, pass rate, seven-day activity, and recent executions. A new workspace starts with zero runs.
- **Run Pipeline:** full SOT/loading/database QA pipeline, local JSON QA, read-only Database QA, or Load only; eight asset types, listing limits and individual selections, balanced database sampling, live monitoring, and cancellation.
- **Execution History:** persisted runs, search by source filename or run ID, asset/status/date filters, pagination, run timelines, errors, file SHA-256, and linked reports.
- **QA Review:** a dedicated sidebar page with an execution selector for completed QA runs. Opening it from Run Details keeps that execution selected; direct links use `/qa-review?run=<run-id>`. Unsaved corrections block switching executions. Inspect failed checks, correct uniquely identified failed JSON fields, save revisions, download corrected JSON, and rerun the same file with the same settings and selection. Attempts are linked and the original file remains unchanged.

Aggregate values such as `asset_price` list each failed nested field as a link (for example `asset_price[0].amount`). Click a field name to highlight its exact row, then use its pencil icon to edit the value inline. The check icon applies the draft; Save corrections persists it. Numeric corrections retain their entered integer/float representation, so changing `400` to `400.0` survives saving and SOT revalidation.

QA review builds a reusable compressed page index beside each run's review cache. Page requests seek directly to ten source records instead of scanning the entire cache and its findings again. Global counts and Ignore/Restore summaries use compact metadata; searches use a separate compressed text index that reflects active checks. Cache-file changes invalidate the derived index. The two most recently indexed reviews warm in the background at portal startup; a large run still needs a one-time preparation before its first indexed view. Older full-row caches receive a small provenance sidecar for Ignore support rather than a full source-row rebuild. Original review data, source files, and QA evidence remain unchanged.
- **Ignore columns:** the QA report preview has an Ignore action beside each finding. Clicking it accepts all SOT findings for that report column in the current file. It removes those findings from active previews and CSV/JSON downloads and marks matching checks in QA rows as Ignored. Other columns remain active. Show ignored opens the saved decisions; Restore restores every finding for that column. Decisions and their audit history are saved per run in `review/ignored-issues.json`; the original reports, input JSON, execution status, and validation rules are retained.

  **Rerun QA** snapshots currently ignored columns into the new attempt's `review/inherited-ignores.json`. SOT results for those columns, including value, key-order and missing-key findings, are excluded from blocking for that file's reruns. This is column-wide: different SOT messages or affected records for the ignored column are also accepted. When every SOT finding belongs to an ignored column, the effective SOT stage shows Warning / QA accepted and continues to database loading and database QA in Full pipeline mode (or JSON QA in SOT & JSON QA mode). Findings in unignored columns still block. Unreadable/empty JSON cannot be accepted; loading and downstream QA can fail independently. A rerun with accepted findings is at least Warning, never a clean Pass. Applied decisions remain under Show ignored and can be restored before the next rerun. Restoring a parent after a child was queued does not change that child's snapshot. Fresh uploads do not inherit decisions. The original failed report remains unchanged for audit; `artifacts/applied_ignores.json` and `sot_ignored.csv` record accepted results, and combined reports include rows marked `IGNORED`.
- **QA Report Library:** portal CSVs and existing CSVs under the engine's `reports/`, with search, type/origin/result/asset/date filters, pagination, proper quoted/multiline CSV previews, and downloads. SOT previews group repeated failures into readable cards showing affected counts, actual examples, expected values, resolution guidance, rule sources, and up to five example IDs. Downloading the detailed findings retains every failed check. Existing reports are labeled Archived; the portal does not invent their result, asset, or execution history.
- **Configuration:** edit the root `.env` database connection, discover live Cloud SQL PostgreSQL instances/databases/users, test the connection read-only, and save settings for new runs. The password field supports show/hide for entered values; stored passwords are never returned to the browser. Download and replace the engine's SOT mapping JSON files. Existing validation-rule switches remain read-only.

The PowerPoint's inline correction pattern is implemented for automated QA failures. JSON-based runs first validate the entire input using the original `loader.verify_sot_json` and the supplied CSV/SQL files in [sot_checker/SOT_Guidelines](../sot_checker/README.md). The original guide's exact keys, order, datatypes, option lists, and database restrictions apply. SOT failures produce reports and skip loading and automated QA. Passing files continue to **Pushing data to DB**, which calls `pushing_data_to_db.general_loader_script.run_loader` and the asset-specific loaders in [pushing_data_to_db/](../pushing_data_to_db/README.md). Database QA follows only after every selected loader succeeds.

## QA modes

| Mode | Existing engine integration | Database use |
| --- | --- | --- |
| Upload JSON pipeline | `sot_checker.checker.check_sot_json`, selected records dispatched through `pushing_data_to_db.general_loader_script.run_loader`, then existing check-record normalization and `db_verifier.verify_batches` | After SOT passes, loads selected JSON records into PostgreSQL, then verifies them read-only |
| SOT & JSON QA | `check_sot_json` followed by local file validators on selected records | No database connection or writes |
| Database QA | `db_verifier.discover_cloud_records`, optional existing balanced asset selection, `db_verifier.verify_batches` | Verifies discovered records, relationships, and values; original source accuracy is unavailable |
| Load only | Original selected records dispatched directly to asset loaders | Writes selected records; skips SOT and QA |

Both portal and CLI `check` workflows run SOT before loading and PostgreSQL QA. A SOT failure produces reports and skips loading and automated QA. A SOT pass continues automatically using the retained upload, chosen asset, and listing limit or exact source row selection. SOT validates the complete file before record selection is applied. The same selected records and source indices are used for loading and subsequent database verification. Local JSON QA is available in the portal's SOT & JSON QA mode.

Database QA and all eight asset loaders read `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, and `DB_PASSWORD` from the shared workspace-root `.env`. New portal runs load the latest file, including when the launcher inherited older values; standalone CLI runs retain explicit environment overrides. Loading and verification use one database configuration. A running Cloud SQL proxy and valid credentials may be required. Loading uses writable sessions; QA uses read-only sessions. Both have a 120-second SQL statement timeout. Database QA is never run automatically on page load.

The configuration editor uses `gcloud sql instances list`, `gcloud sql databases list`, and `gcloud sql users list` with the CLI's signed-in account. It only reads cloud metadata and does not create databases, change users, reset Cloud SQL passwords, or configure networking. The host/port fields support a direct address or an existing Cloud SQL proxy. If the CLI login has expired, list discovery can reuse valid Application Default Credentials (ADC), including the sign-in used by Cloud SQL Proxy. The short-lived token stays in the helper process and the child environment; it is never returned to the browser or stored in the portal. If both sign-ins have expired, run `gcloud auth login` or `gcloud auth application-default login` on the portal computer and refresh the lists. The proxy can remain on `127.0.0.1:5433` while discovery reads Cloud SQL metadata. Optional `CLOUD_SQL_PROJECT`, `CLOUD_SQL_INSTANCE`, and `PORTAL_DB_PROVIDER` entries retain the editor's selection.

`GET /api/configuration/database` returns connection metadata, a password-presence flag, and an environment-file revision. `PUT` on the same route atomically saves validated settings and preserves unrelated `.env` entries; stale revisions and active runs block saving. A blank password retains the existing one only for the same host/user. `POST /api/configuration/database/test` runs only `SELECT current_database(), current_user` in a read-only connection. `GET /api/configuration/cloud-sql` supplies dropdown data. Passwords are sent only in request bodies to the local backend and are not returned by these endpoints.

Each file under **Source of truth mappings** has **Download** and **Replace** actions. Download the current JSON, edit it, then choose its replacement on the same card. Replacements must be valid JSON objects of at most 5 MB and retain the selected asset's identity and supported mapping structure. `index.json` must reference existing asset files with a matching count. Duplicate JSON keys, stale file revisions, and replacements during an active run are rejected. The previous bytes are backed up under `runtime/configuration-backups/mappings/` before the replacement is installed atomically. New QA runs load the updated files from `barkr-database-qa/config/sot_feature_rules/`; the original CSV/SQL guides are maintained separately in `sot_checker/SOT_Guidelines/`.

`GET /api/configuration/mappings/{name}/download` returns the exact JSON with an attachment filename. `PUT /api/configuration/mappings/{name}` accepts multipart fields `file` and `version`; the version is the file's SHA-256 from `/api/configuration`. Only existing mapping filenames can be replaced.

The dispatcher receives the selected original records, grouped by asset, under `runtime/<run-id>/push_input/`; QA normalization does not rewrite loader input or the original upload. Existing loaders commit each record separately and skip duplicate JSON IDs. A loader failure stops downstream QA and generates a failure report; earlier successful records remain committed. Cancellation can also leave already committed records in place. Reruns repeat SOT and loading, retaining the loaders' duplicate-ID behavior, then verify the selected records against PostgreSQL.

When the configured database or Cloud SQL proxy is unavailable, a SOT-passing upload stops at **Pushing data to DB** and reports the connection error. It does not report database checks as passed.

## Requirements and starting

- JDK 17–25. The launcher can use this machine's Android Studio bundled JDK if Java is not on PATH.
- Node.js 22.12+ or 24+ for Angular 21, npm, and Python 3.10+ with the engine requirements installed.
- Maven 3.6.3+; the launcher downloads portable Maven 3.9.11 into workspace `.tools/` when absent.

The versions follow the [Angular compatibility table](https://angular.dev/reference/versions) and [Spring Boot 3.5 requirements](https://docs.spring.io/spring-boot/3.5/system-requirements.html).

From the workspace root:

```powershell
python -m pip install -r .\barkr-database-qa\requirements.txt
.\Start-Portal.ps1
# After a successful build:
.\Start-Portal.ps1 -SkipBuild
```

Visit http://127.0.0.1:8080. Deep links such as `/history`, `/reports`, and `/runs/RUN-...` are served by Spring Boot's SPA fallback.

For the usual separate Spring Boot and Angular development workflow, start the backend from its directory:

```powershell
cd barkr-qa-portal\backend
.\mvnw.cmd spring-boot:run
```

The checked-in [Apache Maven Wrapper](https://maven.apache.org/tools/wrapper/) downloads the specified Maven version when needed, so a global `mvn` installation is unnecessary. On Windows, the project wrapper reads `JAVA_HOME` from the workspace-root `.env` when the terminal has no valid Java setting. This machine's file points to the existing Android Studio JDK. On another machine, copy the workspace-root `.env.example` to `.env` and set the JDK directory. A valid terminal `JAVA_HOME` takes precedence. This small project-specific addition reads only `JAVA_HOME`; it does not load database credentials. The Windows wrapper change must be retained if wrapper scripts are regenerated.

The same workspace-root `.env` supplies database credentials to both loading and QA and `JAVA_HOME` to the Windows launchers. Nested environment files are not loaded. If Maven is already installed and Java configured, `mvn spring-boot:run` also works. The backend automatically uses the portal's `.venv` Python when available.

Then start Angular in a separate terminal from the workspace root:

```powershell
cd barkr-qa-portal\frontend
npm.cmd start
```

Angular serves http://127.0.0.1:4200 and proxies `/api` to Spring Boot on port 8080.

When Angular CLI is available on PATH, `ng serve` works directly from `frontend/`. Its defaults include the backend proxy, port 4200, and opening the portal in the browser. `npm.cmd start` uses the project's local CLI with the same settings.

## Runtime configuration

| Variable | Default from backend directory | Purpose |
| --- | --- | --- |
| `BARKR_PROJECT_DIR` | `../../barkr-database-qa` | Existing engine directory |
| `PORTAL_BRIDGE` | `../bridge/qa_bridge.py` | Python adapter |
| `PORTAL_PYTHON` | `python` | Python executable, including an absolute virtualenv path |
| `PORTAL_RUNTIME_DIR` | `../runtime` | Saved portal run state, original uploads, rule snapshots, logs, and artifacts |
| `PORTAL_HOST` | `127.0.0.1` | Bind address |
| `PORTAL_PORT` | `8080` | HTTP port |
| `PORTAL_TIMEOUT_SECONDS` | `3600` | Maximum duration for a run |
| `PORTAL_MAX_UPLOAD_MB` | `1024` | JSON file and multipart request limit in MB; also advertised to Angular |
| `PORTAL_REVIEW_TIMEOUT_SECONDS` | `900` | Python review preparation/correction time limit; independent of the pipeline execution timeout |
| `PORTAL_MANAGED_CONFIG` | `false` | Hosted mode: the database connection comes from `DB_*` environment variables and is shown read-only; saving, Cloud SQL discovery and mapping replacement are refused (409) |
| `DB_PASSWORD_FILE` | unset | Container only: the entrypoint reads the password from this file and exports `DB_PASSWORD` |

Uploads and existing source files support up to 1 GB (1,024 MB), including the current 574 MB Artwork batch. Multipart uploads are staged to disk. Changing QA modes preserves the uploaded file; Database QA hides it and does not send it, and switching back restores it. Existing `input/` and `check/` selections are remembered separately. Restart Spring Boot after changing the upload limit; Angular reads the limit from the health API.

The launcher sets absolute project, bridge, and runtime paths, so it works from this workspace. It uses `barkr-qa-portal/.venv/` when available and creates it with the engine dependencies if required Python imports are missing. This is a local operator application without user accounts. Keep the default loopback bind. Shared deployment requires authentication and access control before exposing the service.

Runs execute one at a time. A second run receives HTTP 409. Original JSON copies remain intact. Source or connection failures stop the run and skip pending downstream stages. A completed QA run with findings still generates evidence and CSVs, retaining a Failed result. Cancellation terminates the process. An interrupted run is marked Failed after a restart; history survives server restarts.

A failed or cancelled run shows **Resume** and **Rerun from start** in Run Details, with **Resume** also available in QA Review. This includes runs whose checks completed with QA findings and no execution error. **Rerun from start** creates a new run of the same retained source and scope, beginning with JSON file validation. **Resume** continues the same run from its reusable stage checkpoint. Failed database QA resumes at QA when loading already passed, so it does not push data again. It reuses that run's SOT validation and runs every later stage again; a full pipeline whose loading had finished resumes at database QA without loading again. The bridge reuses the saved SOT result (`artifacts/sot_gate.json`) only after re-hashing the source file, every SOT guideline file, the schema, the SOT checker code and the accepted findings; if any changed, the attempt fails and only Rerun from start remains. Resume is disabled with a reason for direct loading or database-only QA (they have no completed SOT checkpoint), for runs whose SOT validation did not finish, for runs with saved corrections, or for runs started before resuming was available. Saved or unsaved corrections in QA Review require Rerun QA so the changed source is validated again. Loaders skip JSON IDs that are already loaded, so records committed before the stop are not written twice. Resuming requires the same role as the run's mode.

Run status saves retry temporary filesystem sharing failures. If `run.json` stays
locked, a complete `run.pending.json` snapshot preserves the latest state while
loading and report events continue. A status-save warning is shown separately
from execution failures. On restart, the newest readable snapshot is restored.
Direct loading runs interrupted by status saving can also recover their final
outcome and counters from matching completed evidence and CSV reports. Recovery
does not repeat database loading, and cancelled runs remain cancelled.

Artifacts are in `runtime/<run-id>/artifacts/`. Uploads, environment files, runtime state, build outputs, and dependency caches are excluded from version control. Rule snapshots preserve `qa_rules.json`; SOT files remain engine-owned and should be versioned when changed. Portal metadata is stored atomically in local JSON rather than adding tables to the user's database.

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | API and engine file availability; does not open a DB connection |
| GET | `/api/sources?mode=input` or `check` | Allowed existing JSON source files |
| POST | `/api/runs` | Multipart fields: `mode`, `asset`, `file` or `sourceId` or staged `previewId`; optional `limit` or `selectedRows` (JSON array of source row numbers); `balanced` for database QA |
| POST | `/api/listings/preview` | Stage `file` or `sourceId` with `mode` for listing selection; no database writes |
| GET | `/api/listings/preview/{id}` | Filter listing summaries by `asset`, `search`, and one-based `page` |
| DELETE | `/api/listings/preview/{id}` | Release a staged preview |
| GET | `/api/runs` and `/api/runs/{id}` | History and live run details |
| POST | `/api/runs/{id}/cancel` | Cancel an active execution |
| POST | `/api/runs/{id}/restart` | Rerun a finished run from the first stage as a new run with the same source and scope |
| POST | `/api/runs/{id}/resume` | Continue a stopped run in place from the stage that stopped; `GET /api/runs/{id}` reports `resume.available`, `stage` and `label`, or a `reason` |
| GET | `/api/runs/{id}/review?query=&page=1` | Paginated review; returns HTTP 202 with `preparing: true` and `Retry-After: 2` while its background index is built |
| PUT | `/api/runs/{id}/corrections` | Save typed JSON changes with `{version, changes: [{id, value}]}` |
| GET | `/api/runs/{id}/corrected-file` | Download the latest saved corrected JSON |
| POST | `/api/runs/{id}/rerun` | Rerun the saved revision using `{version}` and the parent's settings |
| GET | `/api/reports` | Actual portal and existing engine CSV reports |
| GET | `/api/reports/{id}/preview` | First 100 CSV rows, at most 100 columns |
| GET | `/api/reports/{id}/download` | Download the full CSV |
| GET | `/api/configuration` | QA rules and mapping inventory, without DB credentials |

The Angular monitor polls active runs every 2.5 seconds. Idle workspace data refreshes every 15 seconds. Values are supplied by the process adapter; there are no simulated runs, fixed progress percentages, or seed KPIs.

Database QA run labels use `<asset>_<database>_<actual-count>_listings_dbconnect`. Downloaded CSVs append the Run ID and report type, for example `artwork_barkr_qa_50_listings_dbconnect_RUN-67E93482_run_summary.csv`. The database name is captured from the established connection, and the count is the number actually selected for verification. Historical runs without a captured database name omit that part. Counts stay pending while records are being discovered, or unknown if discovery fails; requested limits are never substituted for actual counts. Existing engine reports and JSON-backed run filenames retain their original naming.

## Verification

From the workspace root:

```powershell
python -m pytest .\barkr-qa-portal\bridge -q
cd barkr-qa-portal\frontend
npm.cmd test
npm.cmd run build
cd ..\backend
.\mvnw.cmd test
```

The Java tests cover upload-size boundaries, input rejection, safe filenames, multiline CSV parsing, interrupted run recovery, and cross-origin request restrictions. Frontend component tests cover retaining uploaded files across modes, large-file selection, per-mode source choices, stale source responses, and submission of the correct file. They run the real component methods without launching a browser. Adapter tests run the real engine against isolated JSON fixtures to verify invalid UUID detection, invalid JSON failure gating, empty selection failure, retained rule snapshots, and safe CSV export. Live DB QA requires the configured PostgreSQL connection and is deliberately not part of offline tests.

The current engine has `duplicate_detection` enabled but its `duplicate_rules` mapping is empty. The portal preserves this configuration; it does not add business rules. Enabled global flags do not mean that every check applies to every field or file.

## QA correction workflow

Each run keeps a **Run summary** CSV and a detailed report. For SOT-backed runs, **SOT findings** (`*_sot_report.csv`) contains the grouped `problematic_key,issue,affected_ids` review, with every affected ID on its own CSV continuation row. When a later stage runs, separate **Database QA results**, **JSON QA results**, or **Execution failure** reports are also exposed. They remain available even when all SOT findings are ignored. Their previews put failed or unverified checks first and their CSV downloads retain every result. The SOT preview links to these later-stage reports so an empty active SOT view cannot hide the reason the run failed.

**JSON** on the SOT report downloads active findings from `artifacts/sot_report_original_issues.json`, retaining the grouped affected IDs and original key names. Ignored findings can be restored through the SOT preview; original evidence is never rewritten. Database and JSON QA reports offer the retained `evidence.json` including their check results. Summary and execution-failure reports do not offer JSON. Existing completed runs gain the later-stage report entries from their retained artifacts without rerunning checks or loading data again.

The portal preview remains grouped by original JSON object, with expandable ID lists. Its streaming file-backed index provides the first 100 IDs immediately, paging and case-insensitive search without loading entire arrays. The editable-review reader likewise streams the existing cache and keeps only the current page and requested corrections in memory. These presentation changes do not alter pipeline execution, validation, original JSON or stored database values.

Existing completed runs can be combined without rerunning checks using `python bridge/pipeline_reports.py runtime` from the portal directory. The converter streams large CSVs, preserves historical results, and skips active runs.

Open a completed execution to see **QA Review**. The table lists complete records with row numbers and Pass/Fail status. Open **View row** to inspect all JSON columns. Failed fields and their reasons are red, recorded passing fields are green, and fields without a recorded check remain neutral. Use the status filter to find failed or passing rows, or the column toggle to show only failures within an expanded row. JSON-to-database runs also show the stored database value.

Click the pencil beside a failed value to edit that column, then **Done** to retain the local edit or **Cancel** to restore it. Passing columns remain visible for context and cannot be edited. Choose the JSON type explicitly when changing a datatype; text, numbers, booleans, null, and structured JSON remain distinct. **Save corrections** persists the edits before rerunning. Saved edits keep their previous QA status until a fresh run verifies them.

Existing review caches are upgraded automatically without changing saved correction IDs or revision history. New Input JSON QA runs retain field-check coverage with their evidence. Older runs conservatively show only passes supported by the persisted evidence; unrecorded checks are not inferred as successful.

**Save corrections** writes a new file under `runtime/<run-id>/review/revision-<n>/` using the same filename. It records before/after values and a timestamp. Only field IDs derived from failed checks are accepted. Duplicate record identities, derived fields without a unique source location, and database-only findings cannot be edited as JSON. Source hash checks and revision numbers prevent stale edits from overwriting a different source or another review session.

Large reviews prepare in a background worker. The page displays a preparation message and polls automatically until row data is ready. Repeated requests for the same run share one job; only one review builder runs at a time, with up to four queued. Preparation uses `PORTAL_REVIEW_TIMEOUT_SECONDS` (default 900 seconds), replacing the previous fixed two-minute helper cutoff. The helper streams expanded records into an atomically replaced index instead of retaining every expanded record and one giant serialized copy in memory. Input files and original evidence remain unchanged. Failed preparation can be retried, and its diagnostic output is in `runtime/<run-id>/review/operation.log`.

**Rerun QA** copies the saved revision into a new linked attempt and keeps the previous execution's status and reports. It reuses the QA mode, asset type, and listing limit. A field is considered verified only when the actual QA engine passes it on the new attempt. Unsaved changes must be saved first. If remaining failures occur, review the new attempt and repeat.

Database-only runs have no source JSON to edit; the review is informational. They can be rerun against a retained record selection and use read-only sessions. Uploaded JSON runs write through the push stage. Execution errors without record-level evidence, such as malformed JSON or a failed connection, do not expose arbitrary fields for correction.

For an end-to-end HTTP check against a running portal, use `python barkr-qa-portal/bridge/smoke_api.py` from the workspace root. This creates clearly named `SMOKE_` executions using the two sample files in `examples/` and one malformed JSON fixture. Use an isolated `PORTAL_RUNTIME_DIR` to keep test executions out of operator history.
