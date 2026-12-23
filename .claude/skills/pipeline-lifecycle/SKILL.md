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

**2. SOT validates the whole file, selection applies afterwards.** Listing limits and
individual row selections (`--limit`, `--listing-rows-file`) choose which records are
loaded and verified, but the complete upload must pass SOT first.
SOT decodes records incrementally and applies saved accepted-column decisions as
each finding is produced. Large detail arrays are disk-backed sequences: iterate
them or serialize with `sot_checker.streaming.write_json`, never `json.dumps` or
`list(...)`. Native grouping uses local temporary SQLite, not the GCS FUSE mount.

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
A user may **resume** a stopped run (`POST /api/runs/{id}/resume`, `QaService.resume()`):
the same run continues with `--resume-from push|qa`, reusing only a passed SOT
validation. `sot_gate()` saves that pass to `artifacts/sot_gate.json` with a fingerprint
(source, every SOT guideline file, schema, checker code, accepted findings);
`resume_sot_result()` re-hashes and fails closed, deleting the file, on any change.
Only `check` (at `push`, or `qa` once push PASSED) and `input` (at `qa`) resume; validation
and every stage from the resume point run again. Resume deletes the stopped attempt's
`execution_failure.csv` and `review/index.json`, and appends to `resumes[]` in `run.json`.

## Modes and stages

| Mode (`--mode`) | Who may run it | Stages (ids) | Database |
|---|---|---|---|
| `check` (portal default for Admin) | Admin | validation → sot → push → qa → reports | loads, then read-only QA |
| `input` | Admin, QA | validation → sot → connection (SKIPPED) → qa → reports | none |
| `database` | Admin, QA | validation → connection → qa → reports | read-only |
| `load` | Admin | validation → push → reports | writes, no SOT or QA |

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
beats inherited variables). stdout is NDJSON, one `{"type": ...}` object per line,
written by `emit()`; Python `print` output is wrapped as `log` events by `LogStream`.

| Event | QaService does |
|---|---|
| `stage` `{name, status, message}` | updates that stage, logs it |
| `log` `{message}` | appends to run logs (passwords redacted, 1,200 lines kept) |
| `database` `{name}` | records `databaseName` for labels |
| `counts` | updates record/loaded/skipped/failed counters |
| `result` `{status, counts, error?}` | final status; must be PASSED, FAILED or WARNING |
| `error` `{message}` | fails the run |

Exit codes: `main()` returns `0` after a normal run (including a FAILED result) and `1`
after an exception, having emitted `error` and written `execution_failure.csv`. If the
process ends without a `result`, the run fails with "ended without a result (exit N)".
`PORTAL_TIMEOUT_SECONDS` (default 3600) kills the process tree.

Statuses: `QUEUED`, `RUNNING`, then terminal `PASSED`, `WARNING` (SOT warnings only, no
errors), `FAILED`, `CANCELLED` (`POST /api/runs/{id}/cancel` kills the process tree).
Pending stages become `SKIPPED` (or the first one `FAILED`) via `finishStages()`.

## runtime/ layout

```
runtime/
  auth/users.json, auth/setup-token.txt      accounts (PortalUsers)
  .listing-previews/<id>/                    staged preview + listings.jsonl (ListingPreview)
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
  counted as IGNORED, and unreadable/empty input or unaccepted columns still block.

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
