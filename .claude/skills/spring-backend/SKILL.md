---
name: spring-backend
description: How the Spring Boot backend in barkr-qa-portal/backend is built — controllers, services and the Python processes they start, security (ADMIN/QA roles, CSRF, sessions, sign-in rate limit, per-request role refresh), the cross-origin check, the atomic JSON file stores and why they matter on the Cloud Storage mount, configuration properties and environment variables, hosted (managed-config) behaviour, how the Angular build ends up in the JAR, and how the Java tests are written. Use when editing any file under barkr-qa-portal/backend, adding an endpoint, changing who may do what, touching application.properties, or when a Java test fails.
---

# The Spring Boot backend

One package, `com.barkr.portal`, Spring Boot 3.5 on **Java 17** (`pom.xml`). It serves
the Angular app and the `/api` endpoints from one port, and does the heavy work by
starting Python processes. No database of its own: all portal state is JSON files under
`portal.runtime-dir`.

## Layout

| Layer | Classes |
|---|---|
| Controllers | `PortalController` (`/api`: health, runs (including cancel, restart and resume), sources, listings preview, reports, configuration), `ReviewController` (`/api/runs/{id}`: review, corrections, rerun, corrected-file), `AuthController` (`/api/auth`: session, setup, users), `DatabaseConfigurationController`, `MappingController` (`/api/configuration/...`), `SpaController` (forwards Angular routes to `index.html`) |
| Services | `QaService` (runs, reports, the bridge process), `ReviewService` (QA review, corrections, rerun via `review_tools.py`), `DatabaseConfigurationService` (`bridge/database_settings.py`), `MappingService`, `PortalUsers` |
| Helpers | `RunStateStore`, `IssueIgnoreStore`, `ListingPreview`, `ReviewIndexReader`, `NativeQaReport`, `LegacyReviewOrigins`, `IgnoredReview` |
| Security and web | `PortalSecurity`, `PipelineAccess`, `RequestBoundary`, `UploadConfiguration` |

Python is always started with `ProcessBuilder`, never through a shell: `QaService`
(`qa_bridge.py`, NDJSON on stdout; see `pipeline-lifecycle`), `ReviewService`
(`review_tools.py`) and `DatabaseConfigurationService` (`database_settings.py`, request
JSON on stdin, so secrets never appear on a command line). Pass arguments as list
elements and keep that rule.

## The non-negotiables

**1. Every `/api` route requires sign-in except** `/api/auth/session`, `/api/auth/setup`,
`/api/auth/login` and `/api/health` (`PortalSecurity`). Account management,
`/api/configuration/database/**`, `/api/configuration/cloud-sql` and mapping `PUT`s
need `ROLE_ADMIN`. Run modes are checked by `PipelineAccess.mayRun()` through
`@PreAuthorize` on `QaService.create`/`replay`: QA may run `input` and `database`; only
ADMIN may run `check` and `load`. Hiding a button is never the control.

**2. Keep CSRF on.** Spring Security's default CSRF protection is active; the browser
reads the token from `GET /api/auth/session` and sends `X-CSRF-TOKEN` on every
non-GET (`Portal.api()` in `frontend/src/main.ts`). `RequestBoundary` also rejects a
non-GET `/api` request whose `Origin` doesn't match the request's scheme, host and port
(or the Angular dev server on `localhost:4200`), and sets `nosniff`, `X-Frame-Options:
DENY` and `Cache-Control: no-store`.

**3. Sessions and accounts.** HttpOnly cookie, 8-hour timeout, `SameSite=Lax`,
`Secure` when `PORTAL_COOKIE_SECURE=true` (set in the image). BCrypt (strength 12),
passwords of 12+ characters. Five failed sign-ins per username and client address lock
that pair for 15 minutes (`429`). Roles are re-read from `users.json` on every request,
so a demotion or disable applies immediately, and the last enabled ADMIN can't be
removed. The first admin is created with the one-time key in
`runtime/auth/setup-token.txt`.

**4. Writes to runtime files are atomic.** `RunStateStore`, `PortalUsers`,
`IssueIgnoreStore` and `MappingService` write a temporary file in the same folder and
`Files.move(..., ATOMIC_MOVE)` it into place (`RunStateStore` and `PortalUsers` fall back
to a plain move where atomic moves aren't supported); `RunStateStore` retries and falls
back to `run.pending.json` when `run.json` is locked. In production `runtime/` is a gcsfuse mount of a hierarchical-namespace bucket,
where renames are atomic but there is **no file locking**. Keep the temp-then-move
pattern for any new state file, and never assume two processes can share a file.

**5. Hosted mode is read-only configuration.** `portal.managed-config`
(`PORTAL_MANAGED_CONFIG=true` on the VM) makes `QaService.managedConfig()` true:
`DatabaseConfigurationService.save`/`catalog` and `MappingService.replace` answer `409`
with a "managed by the deployment" message; `bridge/database_settings.py` refuses too
and reads the connection from the environment. `GET /api/configuration` and
`/configuration/database` report `managed: true` so the UI hides Save and Replace.

**6. Behind Caddy, trust forwarded headers.** The VM sets
`SERVER_FORWARD_HEADERS_STRATEGY=native` (`infra/vm/compose.yaml`) so Tomcat uses
`X-Forwarded-*` from the proxy: the https scheme and host for `RequestBoundary`, the
real client address for the sign-in limit. Without it every request would look like it
came from Caddy.

## Configuration (`src/main/resources/application.properties`)

| Variable | Default | Purpose |
|---|---|---|
| `PORTAL_HOST` | `127.0.0.1` (image: `0.0.0.0`) | bind address |
| `PORT`, then `PORTAL_PORT` | `8080` | HTTP port |
| `BARKR_PROJECT_DIR` | `../../barkr-database-qa` | QA engine folder |
| `PORTAL_RUNTIME_DIR` | `../runtime` | all portal state |
| `PORTAL_BRIDGE` | `../bridge/qa_bridge.py` | Python adapter |
| `PORTAL_PYTHON` | `python` (prefers `barkr-qa-portal/.venv` if present) | interpreter |
| `PORTAL_TIMEOUT_SECONDS` | `3600` | run time limit |
| `PORTAL_MAX_UPLOAD_MB` | `1024` | upload limit (`UploadConfiguration`) |
| `PORTAL_MANAGED_CONFIG` | `false` | hosted read-only configuration |
| `PORTAL_COOKIE_SECURE` | `false` (image: `true`) | Secure session cookie |

Multipart uploads are staged to disk (`java.io.tmpdir`; `/app/tmp` on the VM, not the
bucket). Error responses include the message, never a stack trace.

## Build and packaging

`pom.xml` adds `../frontend/dist/portal/browser` as a resource under `static/`, so
`npm run build` must run before `./mvnw package` for the JAR to contain the site. The
`Dockerfile` does this in stages (Node 24 → Maven with `-Dmaven.test.skip=true` →
Python 3.12 + JRE 17); the tests run in CI, not in the image build. The JAR is
`target/qa-portal-1.0.0.jar`.

## Tests (`src/test/java/com/barkr/portal`)

- Controllers: `MockMvcBuilders.standaloneSetup(new XController(service))` with a
  Mockito `mock(QaService.class)`; add `.addFilters(new RequestBoundary())` to test
  headers (`MappingServiceTest`, `PortalControllerTest`).
- Services over files: `@TempDir` plus a mocked `QaService` returning the temp
  directories (`DatabaseConfigurationServiceTest`, `MappingServiceTest`).
- Security end to end: `PortalSecurityTest` is the only `@SpringBootTest`
  (`@AutoConfigureMockMvc`, `@DynamicPropertySource` pointing `portal.runtime-dir` at a
  temp folder); it signs in with a real session and CSRF token.
- Real pipeline: `QaServiceTest`, `ReviewServiceTest` and `IgnoreIntegrationTest` build a
  real `QaService` and run Python, so they need `python` on `PATH` and
  `barkr-qa-portal/.venv` (see `testing`).

Run: `cd barkr-qa-portal/backend && ./mvnw -B verify`.

## Where to look

- [barkr-qa-portal/README.md](../../../barkr-qa-portal/README.md): API table, behaviour, runtime settings
- `PortalSecurity.java`, `RequestBoundary.java`, `PipelineAccess.java`, `QaService.java`
