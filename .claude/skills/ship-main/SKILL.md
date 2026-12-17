---
name: ship-main
description: Promote `development` to `main` in barkr-de-portal, which runs the tests again and then deploys to PRODUCTION (the de-portal VM). Use only when the user wants to release to production ("ship to prod", "release", "deploy", "merge to main"). Always asks for explicit confirmation first.
argument-hint: [optional PR title]
---

# Ship to `main` (→ PRODUCTION)

A push to `main` runs every CI job again; only if all pass does the `deploy` job (GitHub Environment `production`):
1. push the tested image;
2. copy the DB password into Secret Manager;
3. release it on the VM;
4. smoke-test `https://<PORTAL_HOSTNAME>`.

The deploy **waits for any running pipeline to finish** (up to 70 min) and **rolls back automatically** if the new release isn't healthy. Details: `vm-release`.

Production loads into and checks the real Barkr database, so treat a release as a data-bearing change.

## Steps

1. **Confirm intent up front.** Say plainly that this deploys to production. Don't continue until the user confirms.
2. **Everything must already be on `development` with green CI.**
   - `git fetch origin && git log --oneline origin/main..origin/development` lists what will ship. If it's empty, say there's nothing to release.
   - `gh run list --branch development --limit 3`: the run for `origin/development`'s HEAD must be green. If it isn't, stop and show the failure. Never ship red.
   - Uncommitted or unpushed work goes through `ship-development` first.
3. **Check production is idle** (informational; the deploy waits anyway):
   `curl -fsS https://<PORTAL_HOSTNAME>/api/health`. If `runActive` is true, tell the user the release will wait for that run.
4. **Summarize what ships**: the commit list, notable changes (migrations, loader or rule changes, infra changes), and anything in `infra/vm/` that changes the host (a gcsfuse config change briefly stops the portal to remount). Ask for explicit confirmation of the release.
5. **Promote.**
   - Preferred: a PR from `development` to `main`, created with `gh pr create --base main --head development --title "<title>" --body "<commit summary>"`. Then ask the user to merge it, or merge only if they explicitly say to (`gh pr merge --merge`).
   - If `main` isn't protected and the user prefers it: `git checkout main && git pull --ff-only origin main && git merge --ff-only origin/development && git push origin main`.
6. **Watch the release.** Find the run: `gh run list --branch main --limit 1`. Follow it with `gh run watch <id>`. The deploy job's summary has the image digest and the rollback command.
7. **Verify** once the deploy job is green: `curl -fsS https://<PORTAL_HOSTNAME>/api/health` shows `"status":"UP"`, and the site loads. Report the commit and image.

## If it goes wrong

- **Deploy job failed before "Release on the VM"** (settings, auth, push): production didn't change. Fix and rerun the job.
- **"a pipeline run is still active"** (exit 3): nothing changed. Rerun the job when the run finishes.
- **The release failed its health check**: the VM already rolled back. Read the job log (`compose logs portal` is printed), fix on `development`, ship again.
- **Need to undo a release that's live**: `vm-release` → rollback.
