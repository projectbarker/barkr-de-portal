---
name: ship-development
description: Commit the current work and push it to the `development` branch of barkr-de-portal. Pushing runs the full CI test suite only and never deploys. Use when the user says "commit this", "push to development", "save my work", "ship to dev", or finishes a change that should land on a branch.
argument-hint: [optional commit message]
---

# Ship to `development`

`development` is the integration branch. A push runs every CI job (Python suites with PostgreSQL, Angular tests and build, Spring Boot tests, image build + smoke test, workflow/shell/Compose lint) and **never deploys**, so it is safe to push often. Production only changes when `development` is promoted to `main` (`ship-main`).

## Steps

1. **Review what will be committed.**
   - `git status --short` and `git diff --stat` (read `git diff` for anything non-trivial).
   - Stop if there is nothing to commit and `development` is in sync with `origin/development`.
   - Never stage `.env` files, credentials, keys, `runtime/`, `input/`, `check/`, `reports/`, `dist/`, `target/` or `.venv/`. They're ignored, but check `git status` anyway: the repo is public.
2. **Run the gate for what changed** (from the repo root; see the `testing` skill for setup). Stop and report if anything fails; don't push red code.
   - Python (`barkr-database-qa/`, `sot_checker/`, `pushing_data_to_db/`, `barkr-qa-portal/bridge/`, `infra/container/`):
     `(cd barkr-database-qa && python -m pytest tests -q) && python -m pytest sot_checker/tests pushing_data_to_db/tests barkr-qa-portal/bridge infra/container/tests -q`
   - Frontend: `(cd barkr-qa-portal/frontend && npm test && npm run build)`
   - Backend (also after a frontend or bridge change): `(cd barkr-qa-portal/backend && ./mvnw -q verify)`
   - `infra/`, `scripts/` or the workflow: `shellcheck infra/vm/*.sh infra/container/*.sh infra/gcp/*.sh scripts/*.sh` and `actionlint`
   - Known failures don't count as new ones only if the user has already said to ship with them. Say which tests failed.
3. **Commit** on the current branch:
   - Stage the paths that belong to this change (`git add <paths>`; `git add -A` only after checking `git status`).
   - Message: the argument if given; otherwise a short imperative summary of what changed and why. End with the co-author line the session's attribution instructions give.
4. **Get it onto `development`.**
   - On `development`: `git pull --rebase origin development`.
   - On another branch: `git checkout development && git pull --rebase origin development && git merge --ff-only <branch>`. If it can't fast-forward, merge normally and say so.
5. **Push**: `git push origin development`. Pushing is outward-facing: do it only when the user asked to push or ship.
6. **Report** the commit hash and the CI run: `gh run list --branch development --limit 1`; offer `gh run watch <id>`.

## Notes

- Promotion path: `development` (tests) → `main` (tests, then production deploy). There is no staging environment.
- No deploy confirmation is needed here; `ship-main` asks.
