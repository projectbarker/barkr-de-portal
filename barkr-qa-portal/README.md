# Barkr QA Portal

## Current portal behavior

The shared UI theme is defined in `frontend/src/theme.css`, loaded after the layout and feature styles. It uses white surfaces, black grouped navigation, flat yellow primary actions, pale yellow workflow selections, and outlined selected tabs. Poppins is bundled under `frontend/public/fonts/` with its Open Font License, so page rendering does not require Google Fonts requests. Body text uses 13px/20px; source JSON and logs retain monospace text.

The portal requires username/password sign-in. **Admin** accounts can run all four workflows, including database loading, and manage database settings, mappings, and portal accounts. **QA** accounts can run SOT only and read-only Database QA, view/download reports, ignore findings, and save source corrections. Both new submissions and reruns of `check`/`load` workflows require Admin access at the backend; changing the browser controls cannot bypass that restriction.

On the first visit, create the initial administrator using the one-time key in `runtime/auth/setup-token.txt` on the portal computer and a password of at least 12 characters. The key is deleted after setup. Sign in, then open **Configuration → Users & access** to add Admin or QA users, change another user's role, or disable their account. Password hashes and account metadata persist in `runtime/auth/users.json`; plaintext passwords are never stored or returned. Keep this runtime directory when upgrading or backing up the portal. The last enabled administrator cannot be removed. Role changes and account disabling apply to existing sessions on their next request.

Login uses Spring Security sessions with HttpOnly cookies, an eight-hour inactivity timeout, CSRF protection, session ID rotation, and a five-failure/15-minute sign-in limit per username/client address. Sign out ends the session. The portal continues to bind to `127.0.0.1` by default. For hosting behind HTTPS, set `PORTAL_COOKIE_SECURE=true` so session cookies require HTTPS.

New Admin submissions default to `mode=check`: **Read JSON -> SOT validation -> Load to DB -> Database QA -> Reports**. QA users default to `input`. The Admin mode selector also offers `input` (SOT only, with no database access), `database` (read-only QA of existing database records), and `load` (explicit loading without SOT or QA). SOT-only runs validate the entire uploaded file and have three stages: Read JSON -> SOT validation -> Reports. They do not run local JSON validators, connect to PostgreSQL, or load records; Database QA is a separate read-only workflow for stored records. Listing limits/selections apply only to the database/loading workflows. Stopped SOT-only runs rerun from the start. Historical JSON QA reports remain available. The API preserves the requested mode. SOT errors block loading and QA; loading errors block database QA. Loading uses the shared root `.env` and never rewrites the upload.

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

**Existing files** (admins only) are JSON files in Cloud Storage, `gs://barkr-proprietary-data` (`PORTAL_SOURCE_BUCKET`), for Artwork, Watch, Jewelry, Card, Car, Jet, Memorabilia and GPU. Two radio buttons choose the folder: **Final_Dataset** (every `<Asset>/Final_Dataset/*.json`) or **Pending** (every `<Asset>/Pending/*.json`: files whose SOT validation passed, waiting to be loaded). The list shows each file with its asset type and size, and the chosen file's `gs://` path; subfolders and other files are left out. A Pending file the portal sent is listed by the name it was sent under, then the run that verified it and **Ready** or **Loaded**; the note below the list says who sent it. Starting a run or a listing preview downloads the listed version of the file to the server's temporary folder, like an upload, and then copies it into the run; Run Details shows the Cloud Storage source under File details. The portal uses Application Default Credentials: `gcloud auth application-default login` on a local computer, the VM service account in production. If the bucket cannot be read or written, the page says why.

**Send to Pending, Send to Final_Dataset and Move to Final_Dataset.** Pending holds files that passed SOT and still need to be loaded; Final_Dataset holds files already in the database. When a run finishes, Run Details offers the one that fits, and the portal sends the run's own copy of the file, unchanged, to that folder of the file's asset type:

- **Send to Final_Dataset** (admins): the run loaded every record (no listing limit or selection, and the push passed) of a file that passed SOT. That is a Full pipeline run, or a Full pipeline or Load only run on a Pending file (Load only checks no SOT, so it relies on the result recorded when the file was sent to Pending, and only if the file's bytes are unchanged). For a Pending file the button is **Move to Final_Dataset**: the run's copy of the file is added to Final_Dataset, then the Pending file is removed, but only while it still holds exactly the bytes the run loaded (same size, CRC32C and MD5; the delete names the generation it checked). A move always ends with the file in Final_Dataset: a copy this run made earlier counts only if the bucket still holds it unchanged, otherwise it is added again. If the removal fails (for example, no permission), the button stays so the move can be finished. A Pending file replaced after it was loaded stays where it is.
- **Send to Pending** (the run's starter and admins): a SOT only or Full pipeline run whose SOT validation passed (warnings allowed, the same gate as loading) but that did not load every record, for example SOT only, a listing limit, or a load that stopped.

A file from a Final_Dataset folder is not offered again. A file with more than one asset type, or records without a supported `asset_type`, is refused with the reason, because each folder holds one asset type. Cloud Storage is asked never to replace a file (`ifGenerationMatch=0`): when the name is taken, the copy gets the run ID added (`name_RUN-XXXXXXXX.json`). The portal still shows every Pending file it sent by the name it was sent under, with the run that verified it beside it, so a renamed copy reads like any other file; its full `gs://` path appears on hover. Every admin then sees it under the **bell** in the top bar: a count of files new to that admin, and a list of the files ready to push to the database (name, asset type, records, size, SOT passed or passed with warnings in which run, who sent it and when). **Push to database** opens Run Pipeline on that Pending file, in Full pipeline. A Full pipeline or Load only run that loads the whole file (no listing limit or selection, same bytes as sent) marks it **Loaded**, which takes it off the bell's list, and then offers Move to Final_Dataset. The list counts only files the bucket still holds as they were sent: when the bell refreshes, each ready file is looked up in the bucket (at most once a minute), and so is any ready file the Pending list no longer shows. One removed from Pending outside the portal, or replaced by another file under its name, is marked gone and leaves the list; the run that sent it says so. If the bucket cannot be reached, the list stays as it was. When SOT passed only because QA ignored findings in an earlier attempt, those decisions go with the file (`runtime/pending/accepted/<run-id>.json`), to Pending and on to Final_Dataset: a run started from that file applies them, but only if its SHA-256 still matches the one sent. The only file the portal ever removes from the bucket is a loaded Pending file it has just moved to Final_Dataset; it never removes anything from Final_Dataset. The list lives in `runtime/pending/files.json`. Original uploads are retained when switching modes. Individual selections are supported for all JSON modes, and Database QA offers listing limits or balanced sampling. Historical runs and CLI workflows remain available.

## Included workflows

- **Dashboard:** actual portal run counts, pass rate, seven-day activity, and recent executions. A new workspace starts with zero runs.
- **Run Pipeline:** full SOT/loading/database QA pipeline, SOT-only validation, read-only Database QA, or Load only; eight asset types, listing limits and individual selections, balanced database sampling, live monitoring, and cancellation.
- **Execution History:** persisted runs, a User column showing the signed-in account that started each execution, search by source filename, run ID or username, asset/status/date filters, pagination, run timelines, errors, file SHA-256, and linked reports. New runs and reruns save `startedBy` from the server's authenticated session; resuming preserves the original starter. Older executions without a recorded username show "Not recorded". The Dashboard's recent executions use the same User column. User columns display the part before `@` (for example, `kunduri`); the full username remains saved and searchable.
- **Admin Activity Log:** the Activity Log sidebar tab (`/activity`) and read-only `/api/activity` API are available only to administrators. They show who started, reran, resumed or cancelled a pipeline, sent a file to Pending or Final_Dataset, ignored/restored a finding column, saved corrections, or created/changed an account. Entries include the acting full username and role at request time, timestamp, run/file or target account, compact change metadata, HTTP status, and Succeeded/Failed/Denied outcome. Succeeded means the action was accepted, not that the pipeline passed. Filters cover user, action, run ID, and local date range, with server pagination (25 rows by default, up to 100). The page has Refresh and Reset filters. Events start with this release; previous actions are not backfilled. Saved entries live under `runtime/activity/<UTC date>/` (the bucket mount in production), are atomically published without appending a shared file, and survive normal VM restarts. Passwords, tokens, original records, and correction values are excluded. Storage/read errors are reported to administrators; the page has no edit/delete controls.
- **Sign-in landing page:** every successful sign-in opens Dashboard, including account switches after signing out from Configuration, QA Review, or another page. The previous route and query/fragment are replaced before the new session is displayed.
- **Run visibility:** administrators see all executions and reports. QA accounts see only executions whose saved `startedBy` exactly matches their full signed-in username, and the reports belonging to those runs. The backend also enforces this for direct run/review URLs, corrections, rerun/resume/cancel actions, CSV/JSON downloads, affected IDs, Ignore/Restore, and staged listing previews. Historical runs, archived engine reports, and shared engine source files without an owner are administrator-only; QA accounts upload their own JSON. Resuming preserves ownership, while a new rerun belongs to whoever starts it. Global one-pipeline-at-a-time enforcement and the public `runActive` deployment flag remain in place; public health responses do not expose another user's active run ID.
- **QA Review:** a dedicated sidebar page with an execution selector for completed QA runs. Opening it from Run Details keeps that execution selected; direct links use `/qa-review?run=<run-id>`. Unsaved corrections block switching executions. Inspect failed checks, correct uniquely identified failed JSON fields, save revisions, download corrected JSON, and rerun the same file with the same settings and selection. Attempts are linked and the original file remains unchanged.

Aggregate values such as `asset_price` list each failed nested field as a link (for example `asset_price[0].amount`). Click a field name to highlight its exact row, then use its pencil icon to edit the value inline. The check icon applies the draft; Save corrections persists it. Numeric corrections retain their entered integer/float representation, so changing `400` to `400.0` survives saving and SOT revalidation.

QA review builds a reusable compressed page index beside each run's review cache. Page requests seek directly to ten source records instead of scanning the entire cache and its findings again. Global counts and Ignore/Restore summaries use compact metadata; searches use a separate compressed text index that reflects active checks. Cache-file changes invalidate the derived index. The two most recently indexed reviews warm in the background at portal startup; a large run still needs a one-time preparation before its first indexed view. Older full-row caches receive a small provenance sidecar for Ignore support rather than a full source-row rebuild. Original review data, source files, and QA evidence remain unchanged.
- **Ignore columns:** the QA report preview has an Ignore action beside each finding. Clicking it accepts all SOT findings for that report column in the current file. It removes those findings from active previews and CSV/JSON downloads and marks matching checks in QA rows as Ignored. Other columns remain active. Show ignored opens the saved decisions; Restore restores every finding for that column. Decisions and their audit history are saved per run in `review/ignored-issues.json`; the original reports, input JSON, execution status, and validation rules are retained.

  **Rerun QA** snapshots currently ignored columns into the new attempt's `review/inherited-ignores.json`. SOT results for those columns, including value, key-order and missing-key findings, are excluded from blocking for that file's reruns. This is column-wide: different SOT messages or affected records for the ignored column are also accepted. When every SOT finding belongs to an ignored column, the effective SOT stage shows Passed / QA accepted and continues to database loading and database QA in Full pipeline mode (or report generation in SOT-only mode). Findings in unignored columns still block. Unreadable/empty JSON cannot be accepted; loading and downstream QA can fail independently. Ignored findings are retained as IGNORED with INFO severity and do not add warnings. On a fully reviewed rerun, policy-approved historical source-name notices are informational too. If downstream checks pass and no independent warnings remain, the run finishes as Passed. Unreviewed source notices and unrelated SOT or QA warnings still produce Warning. Applied decisions remain under Show ignored and can be restored before the next rerun. Restoring a parent after a child was queued does not change that child's snapshot. Fresh uploads do not inherit decisions. The original failed report remains unchanged for audit; `artifacts/applied_ignores.json` and `sot_ignored.csv` record accepted results, and combined reports include rows marked `IGNORED`.
- **QA Report Library:** shows only reports classified as Database QA results, with the run starter in the User column, username/source/run search, result/asset/date filters, pagination, previews, and CSV/JSON downloads where available. The sidebar count includes only these Database QA result reports. All report types, including SOT findings, run summaries, JSON QA, loading results, and execution failures, remain available from Execution History and each run's details. Report visibility still follows ADMIN/all versus QA/own-run access rules.
- **Configuration:** edit the root `.env` database connection, discover live Cloud SQL PostgreSQL instances/databases/users, test the connection read-only, and save settings for new runs. The password field supports show/hide for entered values; stored passwords are never returned to the browser. Download and replace the engine's SOT mapping JSON files. Existing validation-rule switches remain read-only.

The PowerPoint's inline correction pattern is implemented for automated QA failures. JSON-based runs first validate the entire input using the original `loader.verify_sot_json` and the supplied CSV/SQL files in [sot_checker/SOT_Guidelines](../sot_checker/README.md). The original guide's exact keys, order, datatypes, option lists, and database restrictions apply. SOT failures produce reports and skip loading and automated QA. Passing files continue to **Pushing data to DB**, which calls `pushing_data_to_db.general_loader_script.run_loader` and the asset-specific loaders in [pushing_data_to_db/](../pushing_data_to_db/README.md). Database QA follows only after every selected loader succeeds.

## QA modes

| Mode | Existing engine integration | Database use |
| --- | --- | --- |
| Upload JSON pipeline | `sot_checker.checker.check_sot_json`, selected records dispatched through `pushing_data_to_db.general_loader_script.run_loader`, then existing check-record normalization and `db_verifier.verify_batches` | Checks the connection read-only (`SELECT 1`) before SOT; after SOT passes, loads selected JSON records into PostgreSQL, then verifies them read-only |
| SOT only | `check_sot_json` followed by local file validators on selected records | No database connection or writes |
| Database QA | `db_verifier.discover_cloud_records`, optional existing balanced asset selection, `db_verifier.verify_batches` | Checks the connection read-only (`SELECT 1`) first; verifies discovered records, relationships, and values; original source accuracy is unavailable |
| Load only | Original selected records dispatched directly to asset loaders | Checks the connection read-only (`SELECT 1`) before reading the file; writes selected records; skips SOT and QA |

Every mode that uses the database (Full pipeline, Database QA and Load only, from the portal or the CLI) first opens it read-only and runs `SELECT 1` (10-second connection timeout). A stopped database or Cloud SQL proxy therefore fails the run in seconds, before SOT validation, record discovery or reading the file: the stage that needs the database shows Failed with the connection error, stages that did not start show Skipped, and nothing is validated, loaded or checked. Resume checks the same way before continuing and keeps the saved SOT result, so Resume stays available once the database is back. SOT only never connects.

The Run page checks the same thing before anything is uploaded. While Full pipeline, Database QA or Load only is selected, a pill beside **API connected** in the top bar shows the database name, or **Database not reachable**. Clicking it opens a popover with the details, when the check passed, and a **Check again** button; the popover opens by itself when a check finds the database unreachable (`GET /api/database/status`, which runs the bridge's read-only check with the run environment). The Execution plan's **Database** row shows the same name. Starting a database run re-checks unless a successful check is under 30 seconds old; if the database is unreachable, nothing is uploaded or started. The status never includes the host, port, user or password.

Load only reads the upload one record at a time and writes each asset's records straight to `push_input/<asset>.json`, and the loaders read those files the same way, so memory stays flat whatever the file size (a 208 MB Watch file peaked at 29 MiB instead of about 1 GB). Every record is still checked before anything is loaded.

Both portal and CLI `check` workflows run SOT before loading and PostgreSQL QA. A SOT failure produces reports and skips loading and automated QA. A SOT pass continues automatically using the retained upload, chosen asset, and listing limit or exact source row selection. SOT validates the complete file before record selection is applied. The same selected records and source indices are used for loading and subsequent database verification. Local JSON QA is available in the portal's SOT only mode.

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
# Rebuild and restart an idle running portal:
.\Start-Portal.ps1 -Restart
```

The launcher detects an existing server before building. Without `-Restart` it
prints the running address and exits. Restart checks both process ownership by
this workspace and the public `runActive` flag, so it never stops an active
pipeline or another application. It runs a private copy from
`.cache/portal-launch/<launch-id>/qa-portal.jar`; Maven can replace its packaged
build output while that portal stays running. Build logs can include expected
404 warnings from ownership/security tests; the test summary determines whether
those tests failed.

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
| `PORTAL_SOURCE_BUCKET` | `barkr-proprietary-data` | Bucket for Existing files on Run Pipeline (`<Asset>/Final_Dataset/*.json` and `<Asset>/Pending/*.json`) and for Send to Pending and Send or Move to Final_Dataset, with Application Default Credentials. Production: Storage Object Viewer, Storage Object User limited to the Pending folders and Storage Object Creator limited to the Final_Dataset folders |
| `STORAGE_EMULATOR_HOST` | unset | Local checks only: a Cloud Storage emulator URL (for example `http://127.0.0.1:4443`) used instead of Cloud Storage, without credentials |
| `PORTAL_MANAGED_CONFIG` | `false` | Hosted mode: the database connection comes from `DB_*` environment variables and is shown read-only; saving, Cloud SQL discovery and mapping replacement are refused (409) |
| `DB_PASSWORD_FILE` | unset | Container only: the entrypoint reads the password from this file and exports `DB_PASSWORD` |

Uploads and existing source files support up to 1 GB (1,024 MB), including the current 574 MB Artwork batch. Multipart uploads are staged to disk. Changing QA modes preserves the uploaded file; Database QA hides it and does not send it, and switching back restores it. Existing `input/` and `check/` selections are remembered separately. Restart Spring Boot after changing the upload limit; Angular reads the limit from the health API.

The launcher sets absolute project, bridge, and runtime paths, so it works from this workspace. It uses `barkr-qa-portal/.venv/` when available and creates it with the engine dependencies if required Python imports are missing. This is a local operator application without user accounts. Keep the default loopback bind. Shared deployment requires authentication and access control before exposing the service.

Runs execute one at a time. A second run receives HTTP 409. Original JSON copies remain intact. Source or connection failures stop the run and skip pending downstream stages. A completed QA run with findings still generates evidence and CSVs, retaining a Failed result. Run lists, Run Details, QA Review and the dashboard split that stored status by its derived `outcome`: **Completed with findings** (the checks ran and found problems: SOT, QA or record load failures) or **Stopped** (an execution error, timeout or interruption), next to **Passed**, **Warning** and **Cancelled**. The History filter offers both. Cancellation terminates the process. An interrupted run is marked Failed after a restart; history survives server restarts.

A failed or cancelled run offers **Rerun from start** in Run Details. **Resume** appears, in Run Details and QA Review, only when the run has a checkpoint to continue from (`resume.available`); otherwise Rerun from start is the primary action. **Rerun from start** creates a new run of the same retained source and scope, beginning with JSON file validation. **Resume** continues the same run from its reusable stage checkpoint. Failed database QA resumes at QA when loading already passed, so it does not push data again. It reuses that run's SOT validation and runs every later stage again; a full pipeline whose loading had finished resumes at database QA without loading again. The bridge reuses the saved SOT result (`artifacts/sot_gate.json`) only after re-hashing the source file, every SOT guideline file, the schema, the SOT checker code and the accepted findings; if any changed, the attempt fails and only Rerun from start remains. Resume is not offered (and `POST /resume` answers 409) for direct loading or database-only QA (they have no completed SOT checkpoint), for runs whose SOT validation did not finish, for runs with saved corrections, or for runs started before resuming was available. Saved or unsaved corrections in QA Review require Rerun QA so the changed source is validated again. Loaders skip JSON IDs that are already loaded, so records committed before the stop are not written twice. Resuming requires the same role as the run's mode.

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
| GET | `/api/database/status` | Signed-in users (ADMIN and QA): whether the database runs use is reachable. `{reachable, database}` or `{reachable: false, reason, message}` plus `checkedAt`; one check at a time, a success reused for 15 s and a failure for 5 s; never host, port, user or password |
| GET | `/api/sources?mode=input` or `check` `&folder=final` or `pending` | Admins: the JSON files in each asset's Final_Dataset (default) or Pending folder (`id`, `name`, `asset`, `uri`, `bytes`, `updated`; a file the portal sent adds `sent` with `status` READY or LOADED, `runId`, `sentBy`, `sentAt`, `sotStatus` and, when another run checked SOT, `sotRunId`); an empty list for QA users |
| GET | `/api/pending` | Admins: files ready to push to the database and still in the bucket as sent, newest first, and `unread`, the number sent since this admin last opened the list |
| POST | `/api/pending/read` | Admins: marks the list as seen by this admin; files stay listed until loaded |
| POST | `/api/runs` | Multipart fields: `mode`, `asset`, `file` or `sourceId` or staged `previewId`; optional `limit` or `selectedRows` (JSON array of source row numbers); `balanced` for database QA |
| POST | `/api/listings/preview` | Stage `file` or `sourceId` with `mode` for listing selection; no database writes |
| GET | `/api/listings/preview/{id}` | Filter listing summaries by `asset`, `search`, and one-based `page` |
| DELETE | `/api/listings/preview/{id}` | Release a staged preview |
| GET | `/api/runs` and `/api/runs/{id}` | History and live run details |
| POST | `/api/runs/{id}/cancel` | Cancel an active execution |
| POST | `/api/runs/{id}/restart` | Rerun a finished run from the first stage as a new run with the same source and scope |
| POST | `/api/runs/{id}/resume` | Continue a stopped run in place from the stage that stopped; `GET /api/runs/{id}` reports `resume.available`, `stage` and `label`, or a `reason` |
| POST | `/api/runs/{id}/pending` | Send the file of a finished SOT only or Full pipeline run whose SOT validation passed, and that did not load every record, to its asset type's Pending folder and notify the admins; `GET /api/runs/{id}` reports `sendOffer` (`target` Pending or Final_Dataset; `available` with `folder` and `fromPending`, or a `reason`) and, once sent, `pending` or `finalDataset`. 409 with the reason when it cannot go |
| POST | `/api/runs/{id}/final-dataset` | Admins: send the file of a run that loaded every record of a file that passed SOT to its asset type's Final_Dataset folder (LOADED, no notice). 409 with the reason when it cannot go |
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

## Reusing SOT validation across runs

New signed-in runs automatically consider up to 20 matching completed validations from the **same full username**. Reuse requires identical file bytes and filename, SOT guidelines/source policy, SQL schema, checker/bridge code, QA mode, and Ignore snapshot. Listing limits and individual selections are applied after SOT and may differ. Changed inputs or decisions trigger fresh validation. Accounts never reuse another user's report artifacts, including when the current account is an admin.

Both completed passes and failures can be reused. A reused failure still blocks loading and QA; a reused pass never skips loading or current database/JSON QA. The SOT stage and execution logs explicitly identify reuse. Each run gets its own reports and summary, while raw SOT evidence retains the original validation timestamp and contents. Resume remains scoped to the same run and receives its own valid checkpoint after reuse.

`artifacts/sot_reuse.json` stores a small manifest referencing the existing final evidence and CSVs with checksums. There is no second persistent cache copy of the large findings. Reuse verifies and streams artifacts into the new run without deserializing large failure arrays; missing, changed, incomplete or corrupt artifacts fall back to fresh validation. Interrupted/cancelled runs are not candidates. Only validations produced with this manifest participate: older runs without it validate normally once. Fingerprint checks and report copying still require I/O, so reuse is not instantaneous and no fixed speed-up is promised.

SOT-only cached passes restore review coverage and accepted findings from the
verified complete report, because the compact checkpoint omits those arrays.
Large arrays stream through temporary working files, which are removed after the
new evidence and reports finish. Missing or inconsistent review coverage causes
fresh validation rather than a partial pass or a report-generation crash.

## Upload and execution progress

Upload percentage, bytes sent, current stage, record counts, status messages and known-total progress bars remain visible. On Run Details the stage list is the progress view: the running stage has a spinner and, when its step reports them, a record count and a progress bar for a known total. A notice above the stage list appears only while the worker is starting, finishing, quiet for more than 30 seconds, or not confirmed (status delayed or the connection interrupted). Elapsed timers, last-progress-update ages and per-stage timers are not displayed during active upload or execution. Completed executions keep their duration in the heading.

File transfers still use native XMLHttpRequest with session credentials, the CSRF header and shared error formatting. The browser supplies the multipart boundary. Repeat clicks remain blocked while the request is pending. Interrupted uploads are never automatically retried and retain the selected file; check Execution History before manually retrying an unconfirmed outcome. Existing server files and staged previews are reused without uploading the JSON again.

The backend retains stage-scoped progress and fresh worker observations internally. SOT counters cover the entire file, separately from listing limits; unknown totals are never guessed. Progress events are throttled and do not add log lines or periodic heartbeat files. Worker details remain absent from public health responses.

## API error messages

API errors use a plain-language explanation, a next step, and a reference ID. The sign-in page omits reference IDs and session-expired notices; rejected credentials show only “Username or password is incorrect.” References remain available in diagnostics. Connection failures replace browser messages such as “Failed to fetch”; interrupted writes ask the user to check the latest status before retrying, since the action may already have completed. Expired sessions return to the sign-in form. Validation errors retain useful input guidance, while server errors hide internal diagnostics.

`REQ-…` references are generated by the server, returned in `X-Request-ID`, and included in request logs and supported Activity Log event metadata. `WEB-…` references identify browser requests when no server reference reaches the browser. They are sent as `X-Client-Request-ID` and logged for server failures and completed mutations when received; a request that never reaches the server has no matching server log. Diagnostics exclude request bodies, passwords, tokens, and query strings. The connection banner shows the specific failure and warns when cached results may be out of date.

## QA correction workflow

Each run keeps a **Run summary** CSV and a detailed report. While a run is queued or running, Run Details lists its **Run reports** with the Preview, CSV and JSON buttons disabled and "The reports open when the run finishes": nothing can be previewed or downloaded until the run has passed, failed or been cancelled, because reports are written as stages finish and a resumed run still holds its earlier attempt's. For SOT-backed runs, **SOT findings** (`*_sot_report.csv`) contains the grouped `problematic_key,issue,affected_ids` review, with every affected ID on its own CSV continuation row. When a later stage runs, separate **Database QA results**, **JSON QA results**, or **Execution failure** reports are also exposed. They remain available even when all SOT findings are ignored. Their previews put failed or unverified checks first and their CSV downloads retain every result. The exception is **JSON QA results**, which lists only the checks that did not pass: its preview says how many checks ran on how many records, so a clean file reads "All N checks passed" instead of an empty report. The SOT preview links to these later-stage reports so an empty active SOT view cannot hide the reason the run failed.

**JSON** on the SOT report downloads active findings from `artifacts/sot_report_original_issues.json`, retaining the grouped affected IDs and original key names. Ignored findings can be restored through the SOT preview; original evidence is never rewritten. Database and JSON QA reports offer the retained `evidence.json` including their check results. Summary and execution-failure reports do not offer JSON. Existing completed runs gain the later-stage report entries from their retained artifacts without rerunning checks or loading data again.

The portal preview remains grouped by original JSON object, with expandable ID lists. Its streaming file-backed index provides the first 100 IDs immediately, paging and case-insensitive search without loading entire arrays. The editable-review reader likewise streams the existing cache and keeps only the current page and requested corrections in memory. These presentation changes do not alter pipeline execution, validation, original JSON or stored database values.

Existing completed runs can be combined without rerunning checks using `python bridge/pipeline_reports.py runtime` from the portal directory. The converter streams large CSVs, preserves historical results, and skips active runs.

Open a completed execution to see **QA Review**. The table lists complete records with row numbers and Pass/Fail status. Open **View row** to inspect all JSON columns. Failed fields and their reasons are red, recorded passing fields are green, and fields without a recorded check remain neutral. Use the status filter to find failed or passing rows, or the column toggle to show only failures within an expanded row. JSON-to-database runs also show the stored database value.

Click the pencil beside a failed value to edit that column, then **Done** to retain the local edit or **Cancel** to restore it. Passing columns remain visible for context and cannot be edited. Choose the JSON type explicitly when changing a datatype; text, numbers, booleans, null, and structured JSON remain distinct. **Save corrections** persists the edits before rerunning. Saved edits keep their previous QA status until a fresh run verifies them.

Existing review caches are upgraded automatically without changing saved correction IDs or revision history. New SOT-only runs retain SOT coverage and findings with their evidence. Older runs conservatively show only passes supported by the persisted evidence; unrecorded checks are not inferred as successful.

**Save corrections** writes a new file under `runtime/<run-id>/review/revision-<n>/` using the same filename. It records before/after values and a timestamp. Only field IDs derived from failed checks are accepted. Duplicate record identities, derived fields without a unique source location, and database-only findings cannot be edited as JSON. Source hash checks and revision numbers prevent stale edits from overwriting a different source or another review session.

Large reviews prepare in a background worker. The page displays a preparation message and polls automatically until row data is ready. Repeated requests for the same run share one job; only one review builder runs at a time, with up to four queued. Preparation uses `PORTAL_REVIEW_TIMEOUT_SECONDS` (default 900 seconds), replacing the previous fixed two-minute helper cutoff. The helper streams expanded records into an atomically replaced index instead of retaining every expanded record and one giant serialized copy in memory. Input files and original evidence remain unchanged. Failed preparation can be retried, and its diagnostic output is in `runtime/<run-id>/review/operation.log`.

Recovery actions remain visible while review preparation is pending or has failed. Before review rows are available, **Rerun from start** uses the execution's retained input and Ignore decisions (or its selected database records); it does not wait for the review index. **Resume** follows the backend's checkpoint availability and shows its reason when unavailable. Once rows are ready, **Rerun QA** continues to use the saved correction revision. Permissions, unsaved edits and the one-active-run restriction still apply.

**Rerun QA** copies the saved revision into a new linked attempt and keeps the previous execution's status and reports. It reuses the QA mode, asset type, and listing limit. A field is considered verified only when the actual QA engine passes it on the new attempt. Unsaved changes must be saved first. If remaining failures occur, review the new attempt and repeat.

Database-only runs have no source JSON to edit; the review is informational. They can be rerun against a retained record selection and use read-only sessions. Uploaded JSON runs write through the push stage. Execution errors without record-level evidence, such as malformed JSON or a failed connection, do not expose arbitrary fields for correction.

For an end-to-end HTTP check against a running portal, use `python barkr-qa-portal/bridge/smoke_api.py` from the workspace root. This creates clearly named `SMOKE_` executions using the two sample files in `examples/` and one malformed JSON fixture. Use an isolated `PORTAL_RUNTIME_DIR` to keep test executions out of operator history.
