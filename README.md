# Barkr Automated Database QA Portal

An Angular and Java Spring Boot website for the existing `barkr-database-qa` engine. The portal follows the black-and-gold workspace and inline execution workflow in `Barkr_DE_Portal.pptx`, scoped to automated QA.

From this folder, on Windows run:

```powershell
.\Start-Portal.ps1
```

On macOS or Linux (Python 3.12, Node 24, JDK 17+):

```bash
cd barkr-qa-portal && uv venv --python 3.12 .venv && VIRTUAL_ENV=$PWD/.venv uv pip install -r ../barkr-database-qa/requirements.txt
cd frontend && npm ci && npm run build && cd ../backend && ./mvnw spring-boot:run
```

Open **http://127.0.0.1:8080**. Keep the terminal open; Ctrl+C stops the server. The script builds Angular, runs the backend tests, packages the frontend into Spring Boot, and serves both from one address. The initial build downloads dependencies. Later, ` .\Start-Portal.ps1 -SkipBuild` starts the existing build.

If the portal is already running, the launcher reports its address and exits
without starting another build or server. Use `.\Start-Portal.ps1 -Restart` to
rebuild and restart this workspace's idle portal, or add `-SkipBuild` to reuse a
successful build. Restart refuses an active pipeline or an unrelated process.
Each launch runs a private JAR copy under `.cache/portal-launch/`, keeping Maven's
`target/` artifacts free for builds on Windows.

All pipeline stages use the workspace-root `.env` for database configuration (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`). Use **Configuration → Database connection** to choose a Cloud SQL instance, database, and user, or enter a manual connection. Cloud SQL lists come from the installed `gcloud` CLI and its signed-in account. **Test connection** performs a read-only connection check; **Save settings** updates `.env` for new portal runs without restarting. Passwords are masked, the eye button reveals only the password you enter, and leaving it blank preserves the saved password for the same host and user. Settings cannot be saved during an active pipeline. On the hosted portal (`PORTAL_MANAGED_CONFIG=true`) the connection and the mapping files are managed by the deployment and shown read-only; change them through the GitHub Environment or a pull request.

The Windows launcher also reads `JAVA_HOME` from `.env`. To configure a new workspace, copy [.env.example](.env.example) to `.env` and fill in the values. Nested `.env` files are not loaded. Portal runs use the current root `.env` even if the launcher inherited older database variables; standalone CLI runs retain explicit environment overrides. The real `.env` is ignored by version control. Restart the backend after changing launcher settings such as `JAVA_HOME`.

See [the portal README](barkr-qa-portal/README.md) for requirements, development commands, environment settings, and verification.

The copied QA engine remains in `barkr-database-qa/`. Its original source project outside this workspace is unchanged.

The portal defaults to **JSON -> SOT validation -> Load to DB -> Database QA -> Reports**. SOT errors block loading; loading errors block database QA. Listing limits and individual selections determine which records are loaded and verified after the complete file passes SOT. The mode selector also offers SOT with local JSON QA, read-only Database QA, and explicit Load only. Every database stage uses the shared root `.env`. See the [push stage](pushing_data_to_db/README.md) and [SOT checker](sot_checker/README.md).

## Deployment

Production runs on one Compute Engine VM in the `barkr-de-portal` GCP project. The data stays in `barker-365316`: the Cloud SQL instance `barker`, and the bucket `barkr-de-portal-runtime`, which holds every file the portal keeps (accounts, run history, uploads, reviews, reports).

| Branch | What happens on push |
|---|---|
| `development` | All tests (Python with PostgreSQL, Angular, Spring Boot), the container image build and smoke test, and workflow/shell/Compose lint. Nothing deploys. |
| `main` | The same checks; then, only if all passed, the tested image is released to production through the GitHub Environment `production`. |

How a release works ([.github/workflows/ci-cd.yml](.github/workflows/ci-cd.yml), [infra/vm/](infra/vm/)):

1. GitHub Actions signs in to GCP with Workload Identity Federation (no keys).
2. It pushes the image to Artifact Registry, tagged by commit, and copies the GitHub secret `DB_PASSWORD` into Secret Manager.
3. It runs [infra/vm/deploy.sh](infra/vm/deploy.sh) on the VM over IAP. The VM runs three containers:
   - Caddy, for HTTPS;
   - the portal;
   - the Cloud SQL Auth Proxy.

   The bucket is mounted with Cloud Storage FUSE.
4. A release waits for any running pipeline to finish, and rolls back automatically if the new version isn't healthy.

One-time setup: read, then run [infra/gcp/bootstrap.sh](infra/gcp/bootstrap.sh). It prints the DNS record and the GitHub Environment variables to set. Operations (logs, rollback, the first admin account, rotating the password, resizing): `.claude/skills/vm-release/SKILL.md`.

The [Dockerfile](Dockerfile) builds Angular with Node 24, packs it into the Spring Boot (Java 17) JAR, and installs that JAR with Python 3.12 and the QA, SOT and loader packages, keeping their relative paths. The image runs as a non-root user (uid 10001). [infra/container/smoke.sh](infra/container/smoke.sh) checks a built image: packaged files, startup on a non-default port, Angular routes, CSRF, and that history and reports require sign-in. It never connects to a database.

For a local Docker check:

```bash
docker build -t barkr-qa-portal:local .
bash infra/container/smoke.sh barkr-qa-portal:local
docker run --rm --name barkr-qa-portal -p 127.0.0.1:8080:8080 -e PORTAL_COOKIE_SECURE=false -v portal-local-runtime:/app/runtime barkr-qa-portal:local
```

Open `http://127.0.0.1:8080`. To create the first administrator, read the one-time key with `docker exec barkr-qa-portal cat /app/runtime/auth/setup-token.txt`.

## Working with Claude Code

[CLAUDE.md](CLAUDE.md) (plus one per component) and the skills in [.claude/skills/](.claude/skills/) describe how to work on this repo: running and testing it, changing SOT rules and loaders, database safety, and shipping. Third-party skills are vendored unedited; see [.claude/skills/THIRD_PARTY.md](.claude/skills/THIRD_PARTY.md).
