# Barkr Automated Database QA Portal

An Angular and Java Spring Boot website for the existing `barkr-database-qa` engine. The portal follows the black-and-gold workspace and inline execution workflow in `Barkr_DE_Portal.pptx`, scoped to automated QA.

From this folder, run:

```powershell
.\Start-Portal.ps1
```

Open **http://127.0.0.1:8080**. Keep the terminal open; Ctrl+C stops the server. The script builds Angular, runs the backend tests, packages the frontend into Spring Boot, and serves both from one address. The initial build downloads dependencies. Later, ` .\Start-Portal.ps1 -SkipBuild` starts the existing build.

All pipeline stages use the workspace-root `.env` for database configuration (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`). Use **Configuration → Database connection** to choose a Cloud SQL instance, database, and user, or enter a manual connection. Cloud SQL lists come from the installed `gcloud` CLI and its signed-in account. **Test connection** performs a read-only connection check; **Save settings** updates `.env` for new portal runs without restarting. Passwords are masked, the eye button reveals only the password you enter, and leaving it blank preserves the saved password for the same host and user. Settings cannot be saved during an active pipeline.

The Windows launcher also reads `JAVA_HOME` from `.env`. To configure a new workspace, copy [.env.example](.env.example) to `.env` and fill in the values. Nested `.env` files are not loaded. Portal runs use the current root `.env` even if the launcher inherited older database variables; standalone CLI runs retain explicit environment overrides. The real `.env` is ignored by version control. Restart the backend after changing launcher settings such as `JAVA_HOME`.

See [the portal README](barkr-qa-portal/README.md) for requirements, development commands, environment settings, and verification.

The copied QA engine remains in `barkr-database-qa/`. Its original source project outside this workspace is unchanged.

The portal defaults to **JSON -> SOT validation -> Load to DB -> Database QA -> Reports**. SOT errors block loading; loading errors block database QA. Listing limits and individual selections determine which records are loaded and verified after the complete file passes SOT. The mode selector also offers SOT with local JSON QA, read-only Database QA, and explicit Load only. Every database stage uses the shared root `.env`. See the [push stage](pushing_data_to_db/README.md) and [SOT checker](sot_checker/README.md).

## Container packaging and manual Cloud Build

The root [Dockerfile](Dockerfile) builds Angular with Node 24, packages the generated frontend inside the Spring Boot Java 17 JAR, and installs that JAR alongside Python 3.12 and the QA, SOT, and database loader packages. Their relative workspace paths are preserved. The image includes the engine entry points, SQL/schema references, asset mappings, SOT guidelines, bridge, review tools, and report generation dependencies. The web server serves the frontend and API from one port; `ng serve` is not used in the container.

The runtime uses a non-root user. `PORTAL_HOST=0.0.0.0` is set in the image. Spring Boot uses Cloud Run's `PORT` variable when present, then `PORTAL_PORT`, then port 8080. The default writable runtime directory is `/app/runtime`; it is temporary unless a compatible persistent store is configured. Secure cookies are enabled by default for HTTPS hosting.

The [.gcloudignore](.gcloudignore) and [.dockerignore](.dockerignore) allow only the required source and build files. Local `.env` files, cloud credentials, virtual environments, installed dependencies, previous build outputs, uploaded JSON, account files, execution history, and generated reports are excluded. Existing local data is not migrated by building this image. Supply database credentials as runtime configuration/secrets, rather than placing them in the image or build arguments.

From **the workspace root**, after signing in to GCP, run:

```powershell
gcloud auth login
gcloud builds submit . --project=barker-365316 --region=us-central1 --config=cloudbuild.yaml
```

The [Cloud Build configuration](cloudbuild.yaml) builds the Linux image, starts an isolated container, and runs a read-only smoke check. The smoke check uses port **18080** to verify the `PORT` setting, checks packaged engine files and all eight loader imports, confirms that Angular routes and the session/CSRF endpoint work, and checks that execution history and reports require sign-in. Fresh administrator setup is allowed only for this isolated test. It does not create accounts, submit pipeline runs, or connect to the business database.

Only after those checks pass does Cloud Build publish:

```text
us-central1-docker.pkg.dev/barker-365316/de-portal/portal:BUILD_ID
```

Replace `BUILD_ID` with the ID shown by Cloud Build. This gives each manual build its own tag. To use another existing Artifact Registry repository or region, pass `--substitutions=_REGION=us-central1,_REPOSITORY=de-portal`. The Artifact Registry repository must already exist. The selected Cloud Build service account needs permission to write images there and write build logs; the submitting user needs permission to submit builds and use that build identity. No GitHub workflow or GitHub federation is required for this manual build.

Packaging was verified on December 16, 2026: [Cloud Build 5d41b7c6-7ae7-480f-a404-22817aad9290](https://console.cloud.google.com/cloud-build/builds;region=us-central1/5d41b7c6-7ae7-480f-a404-22817aad9290?project=barker-365316) completed successfully, including the Linux container startup smoke check, and published:

```text
us-central1-docker.pkg.dev/barker-365316/de-portal/portal:5d41b7c6-7ae7-480f-a404-22817aad9290
```

The verified immutable digest is `sha256:29c3bbc6c99ead3495f955edc8fc62c471e8836c384c9fa06a696d158040b6d9`. Local verification also passed all 79 backend tests and eight smoke-check tests. This build used only the reviewed application source upload and did not deploy a Cloud Run service or access the business database.

The build does not deploy a Cloud Run service. It checks image packaging/startup, not the complete engine test suite or production database connectivity. Run the application's normal tests separately before a release. The persistent-storage design for accounts/history/reviews/reports, durable background pipeline execution, database networking/secrets, and production administrator setup remain separate Cloud Run readiness work.

For a local Docker check, if Docker is installed:

```powershell
docker build -t barkr-qa-portal:local .
docker run --rm --name barkr-qa-portal -p 127.0.0.1:8080:8080 -e PORTAL_COOKIE_SECURE=false -v portal-local-runtime:/app/runtime barkr-qa-portal:local
```

Open `http://127.0.0.1:8080`. For a fresh local container, read its initial administrator setup key in another terminal with `docker exec barkr-qa-portal cat /app/runtime/auth/setup-token.txt`. The named volume retains local runtime files between container launches; it does not migrate existing workstation history and does not configure cloud storage. Use secure cookies with HTTPS in cloud deployments.

For details, see Google's [container build guide](https://docs.cloud.google.com/build/docs/building/build-containers) and [Cloud Run runtime contract](https://docs.cloud.google.com/run/docs/container-contract).
