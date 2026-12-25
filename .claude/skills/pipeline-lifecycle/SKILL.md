---
name: pipeline-lifecycle
description: What happens to a portal run from upload to reports — the four modes (check, input, database, load) and their stage gates, how QaService starts the Python bridge and reads its NDJSON events, run statuses, the runtime/<run-id>/ layout, the two portal CSVs, QA review → corrections → rerun, ignored findings, the one-run-at-a-time rule and restart recovery. Use when changing QaService.java, ReviewService.java, barkr-qa-portal/bridge/qa_bridge.py, load_pipeline.py, pipeline_reports.py or review_tools.py, when a run "ended without a result", or when asked "why did this run fail / get skipped / show WARNING".
---

# A portal run, from upload to reports

`QaService.create()` validates the request and writes `run.json`; `QaService.execute()`
starts `barkr-qa-portal/bridge/qa_bridge.py` and turns its stdout into run state.
Everything the run produces lands in `runtime/<run-id>/`. The user-facing description
is in [barkr-qa-portal/README.md](../../../barkr-qa-portal/README.md); this file is the
rules you can break by accident.

## The non-negotiables

**1. Gates fail closed.** SOT errors block loading and QA; a loader failure blocks
database QA. `sot_gate()` returns `False` on a FAIL and marks `push`/`connection` and
`qa` as `SKIPPED`; `push_to_database()` marks `qa` `SKIPPED` and re-raises. Never let a
later stage run "anyway" — a QA PASS on records that failed to load is a false PASS.
Every mode that uses the database (`check`, `database`, `load`) calls `require_database()`
first: a read-only `SELECT 1` before SOT, record discovery, the file read, or a resumed
push/QA, so a stopped database fails in seconds. `DATABASE_CHECKS` in `qa_bridge.py` lists
the stages it marks per mode. It is the one database contact allowed before SOT passes and
never loads or verifies anything; `input` never connects.

**2. SOT validates the whole file, selection applies afterwards.** Listing limits and
individual row selections (`--limit`, `--listing-rows-file`) choose which records are
loaded and verified, but the complete upload must pass SOT first.
SOT decodes records incrementally and applies saved accepted-column decisions as
each finding is produced. Large detail arrays are disk-backed sequences: iterate
them or serialize with `sot_checker.streaming.write_json`, never `json.dumps` or
`list(...)`. Native grouping uses local temporary SQLite, not the GCS FUSE mount.
After final evidence and combined CSVs have been published, `finalize_reports()`
removes marked `.sot-rows-*` working files. Keep this cleanup at finalization:
passed SOT results may still contain disk-backed warnings needed downstream.
Intermediate report writers and previews must not clean active working files.
Original uploads, final JSON/CSVs, Ignore snapshots and resume checkpoints remain.
Unfinished/unmarked directories stay recoverable; cleanup errors are log-only.

**3. The original upload is never rewritten.** It is copied once to
`runtime/<id>/input/<name>`. Loader input goes to `push_input/<asset>.json`; corrections
go to `review/revision-<n>/`. Reruns read those, not a modified original.

**4. One run at a time, in-process.** `activeId` guards it; a second `POST /api/runs`
gets `409` ("Another QA run is active"). The executor is single-threaded. This is also
why production has exactly one portal container and one writer to the bucket.

**5. Read-only unless loading.** The bridge sets
`PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=120000` and
`QA_SOURCE_MODE=READ_ONLY`, and the QA connection uses `set_session(readonly=True)`.
Only `loader_environment()` flips `default_transaction_read_only=off`, and only around
the loader calls. Keep it that way.

**6. An interrupted run is FAILED, not resumed.** On startup `QaService`'s constructor
marks any non-terminal run `FAILED` ("The portal stopped before this execution
completed"), unless `recoverCompletedLoad()` can prove a load finished from its
`evidence.json` and `run_summary.csv`. Loading is never repeated automatically.
On shutdown, `close()` stops the bridge and waits for the run's worker, which records
nothing about the interrupted run: that recovery alone decides how it ended, and nothing
writes to `runtime/` after the service is gone (`ShutdownTest`).
A user may **resume** a stopped run (`POST /api/runs/{id}/resume`, `QaService.resume()`):
the same run continues with `--resume-from push|qa`, reusing only a passed SOT
validation. `sot_gate()` saves that pass to `artifacts/sot_gate.json` with a fingerprint
(source, every SOT guideline file, schema, checker code, accepted findings);
`resume_sot_result()` re-hashes and fails closed, deleting the file, on any change.
Only `check` (at `push`, or `qa` once push PASSED) and `input` (at `qa`) resume; validation
and every stage from the resume point run again. Resume deletes the stopped attempt's
`execution_failure.csv` and `review/index.json`, and appends to `resumes[]` in `run.json`.

## Reusing SOT across new runs

For owned `check`/`input` runs, the backend atomically writes
`sot_reuse_candidates.json` with the exact owner and at most 20 matching completed
run IDs. Only runs that published `artifacts/sot_reuse.json` are indexed. Do not
offer another owner's results, even to admins, or cancelled/incomplete executions.
The bridge verifies current source, rules, schema, checker/bridge code and Ignore
fingerprints, filename/mode, and every retained artifact checksum before reuse.
SOT is whole-file, so listing limits/selections may differ and are applied afresh.

The cache is a small manifest over existing final reports; never retain a second
large findings cache. Restore reports by bounded stream-copy, not `json.loads` on
millions of rows. Raw evidence keeps its original timestamp; the new run gets a
new summary/checkpoint and an explicit reuse message. Passed and failed SOT
results are eligible, but a reused failure must still block loading/QA. Loading
and downstream QA always execute normally. Changed Ignore decisions require fresh
validation. Bad/missing cache data falls back to real SOT checking. Old runs without
the reuse manifest must validate once before participating.

## Modes and stages

| Mode (`--mode`) | Who may run it | Stages (ids) | Database |
|---|---|---|---|
| `check` (portal default for Admin) | Admin | validation → sot → push → qa → reports | read-only `SELECT 1` before SOT, loads, then read-only QA |
| `input` | Admin, QA | validation → sot → connection (SKIPPED) → qa → reports | none |
| `database` | Admin, QA | validation → connection → qa → reports | read-only `SELECT 1` first, then read-only QA |
| `load` | Admin | validation → push → reports | read-only `SELECT 1` before reading the file, then writes; no SOT or QA |

Roles come from `PipelineAccess.mayRun()` (`input`/`database` for any signed-in role,
everything else ADMIN), enforced with `@PreAuthorize` on `QaService.create`/`replay`.
Stage lists are built in `QaService.create()`; `load` mode is handled by
`bridge/load_pipeline.py` (`run_load`).

## The bridge protocol

`QaService.execute()` runs, with the engine folder as working directory:

```
<python> -u bridge/qa_bridge.py --project <engine> --output runtime/<id>/artifacts
         --run-id <id> --mode <mode> --asset <asset> [--file ...] [--limit N]
         [--listing-rows-file ...] [--balanced] [--selection-file ...]
```

with `PYTHONIOENCODING=utf-8` and `BARKR_ENV_OVERRIDE=1` (a workspace `.env`, if present,
beats inherited variables). `QaService.bridgeProcess()` builds this process for runs and for
`GET /api/database/status`, which runs `qa_bridge.py --project <engine> --check-database`:
one JSON line, exit 0, `{reachable, database}` or `{reachable: false, reason, message}` with
fixed messages, never connection details. stdout is NDJSON, one `{"type": ...}` object per line,
written by `emit()`; Python `print` output is wrapped as `log` events by `LogStream`.

| Event | QaService does |
|---|---|
| `stage` `{name, status, message}` | updates that stage, logs it |
| `log` `{message}` | appends to run logs (passwords redacted, 1,200 lines kept) |
| `database` `{name}` | records `databaseName` for labels |
| `assets` `{counts}` | SOT & JSON QA, and Full pipeline once SOT passed (streamed, as SOT reads the file): records per asset type in the whole file (`unknown` for anything unsupported), saved as `fileAssets`; Send to Pending or Final_Dataset needs exactly one type |
| `counts` | updates record/loaded/skipped/failed counters |
| `progress` `{stage, processed, total?}` | updates stage-scoped actual record progress; total is omitted when unknown |
| `result` `{status, counts, error?}` | final status; must be PASSED, FAILED or WARNING |
| `error` `{message}` | fails the run |

Exit codes: `main()` returns `0` after a normal run (including a FAILED result) and `1`
after an exception, having emitted `error` and written `execution_failure.csv`. If the
process ends without a `result`, the run fails with "ended without a result (exit N)".
`PORTAL_TIMEOUT_SECONDS` (default 3600) kills the process tree.

Statuses: `QUEUED`, `RUNNING`, then terminal `PASSED`, `WARNING` (SOT warnings only, no
errors), `FAILED`, `CANCELLED` (`POST /api/runs/{id}/cancel` kills the process tree).
The stored status never changes meaning. `QaService.outcome()` adds a derived `outcome` in
`runDetails` (also used by `listRuns`): `passed`, `warning`, `cancelled`, `running`, and for
`FAILED` either `stopped` (non-blank `error`: execution error, timeout, restart) or
`findings` (no `error`: SOT, QA or record load failures). The UI labels them Stopped and
Completed with findings. Resume is shown only when `resume.available`; `/resume` without a
checkpoint still answers 409.
Pending stages become `SKIPPED` (or the first one `FAILED`) via `finishStages()`.

Live progress is separate from output activity. Stage events retain server timestamps;
validated progress events update `progress` and `lastProgressAt` without adding log
lines. Logs update `lastEventAt` but do not pretend that records advanced. SOT and
loader callbacks throttle progress events; never load/count the whole file solely to
obtain a progress percentage. Reset counters/timestamps on resume and stage change.
Authenticated run details observe `process.isAlive()` without writing heartbeat files;
keep worker state out of public health. The UI treats a quiet but verified live worker
as Still running, stale status checks as delayed, and failed API refreshes as interrupted.
Silence alone must never fail a run or be labelled a confirmed unresponsive worker.
Run Details shows those states as a notice above the stage list, and nothing while the
worker is simply processing; record progress sits under the running stage row.

## runtime/ layout

```
runtime/
  auth/users.json, auth/setup-token.txt      accounts (PortalUsers)
  .listing-previews/<id>/                    staged preview + listings.jsonl (ListingPreview)
  pending/files.json                         files sent to <Asset>/Pending/ (READY or LOADED) or <Asset>/Final_Dataset/ (LOADED), and each admin's readAt (SentFiles)
  pending/accepted/<run-id>.json             Ignore decisions a sent file's SOT pass relied on; applied by runs from that bucket file
  configuration-backups/mappings/            mapping replacements, local mode only
  RUN-XXXXXXXX/
    run.json (run.pending.json, run.json.tmp) state (RunStateStore)
    input/<original name>                     immutable copy of the source
    listing_rows.json, selection.json         row selection / database replay selection
    push_input/<asset>.json                   records handed to the loaders
    artifacts/                                bridge --output
      sot_report.json, sot_report_original_issues.json, evidence.json, rules_snapshot.json
      sot_gate.json                         a passed SOT verdict + fingerprint, for resume
      sot_findings.csv, sot_warnings.csv, qa_findings.csv | database_qa.csv | load_results.csv
      run_summary.csv, detailed_report.csv    the two CSVs the portal exposes
    portal_reports/                           cached CSV presentation of the native report
    review/  index.json, draft.json, revision-<n>/<name>, ignored-issues.json
```

`pipeline_reports.consolidate_reports()` builds `run_summary.csv` and
`detailed_report.csv` from the stage CSVs; the JSON download serves
`sot_report_original_issues.json` byte for byte. Rebuild old runs without re-running
checks: `python barkr-qa-portal/bridge/pipeline_reports.py barkr-qa-portal/runtime`.

## Review, corrections, rerun

- `GET /api/runs/{id}/review` pages failed fields (`ReviewService`, with
  `review_tools.py` building `review/index.json`).
- `PUT /corrections` saves `{version, changes}`; only field IDs from failed checks are
  editable, and a stale `version` is a `409`. The corrected file goes to
  `review/revision-<n>/` via `review_tools.py apply`.
- `POST /rerun` → `QaService.replay()`: a new run with `parentRunId`, `rootRunId`,
  `attempt + 1` and `correctionRevision`, same mode/asset/limit/selection. Database-mode
  reruns reuse `selection.json`. The parent keeps its status and reports.
- `POST /restart` → `QaService.replay(id, null, 0)`: the same new-run rerun of the
  retained source, without corrections; Run Details offers it for stopped runs.
- Ignore decisions live in `review/ignored-issues.json` (`IssueIgnoreStore`). A
  linked rerun snapshots them in `review/inherited-ignores.json` and applies those
  columns during SOT validation. Raw evidence is retained, accepted findings are
  counted as IGNORED with INFO severity, and unreadable/empty input or unaccepted columns still block. A fully reviewed rerun passes SOT when no active findings remain; approved historical source notices are informational for that rerun. Ignored counts never inflate warnings. Independent warnings and downstream failures still affect the final result, and raw evidence remains unchanged.

## Production specifics

`runtime/` is the `runtime/` prefix of the Cloud Storage bucket, mounted with gcsfuse
(`infra/vm/gcsfuse.yaml`). File and folder renames are atomic (hierarchical namespace
bucket) but there is **no file locking** and one writer only — never point a second
portal at the bucket. Deploys wait while `/api/health` reports `runActive: true`
(`infra/vm/deploy.sh`), so a release never kills a load. See the `vm-release` skill.

## Where to look

- `barkr-qa-portal/backend/src/main/java/com/barkr/portal/QaService.java` — create,
  execute, accept, cancel, replay, recovery
- `barkr-qa-portal/bridge/qa_bridge.py`, `load_pipeline.py`, `pipeline_reports.py`,
  `review_tools.py`
- Tests: `barkr-qa-portal/bridge/test_qa_bridge.py`, `test_pipeline_reports.py`,
  `backend/src/test/java/com/barkr/portal/QaServiceTest.java`, `RunStateStoreTest.java`
