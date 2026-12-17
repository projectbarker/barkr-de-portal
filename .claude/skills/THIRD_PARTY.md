# Vendored third-party skills

These skills are copied unchanged from their official upstream repositories at a pinned commit. Every file was read before it was added, because skill files become instructions to Claude. Skills not listed here are written for this repository.

| Skill | Source (repo / path) | Pinned commit | License | Vendored | Why it is here |
|---|---|---|---|---|---|
| `angular-developer` | [angular/skills](https://github.com/angular/skills) / `angular-developer` | `09ec072c0b0f235fb36ba16a195657fb6868bbe0` | MIT (declared in `SKILL.md`; © Google LLC; the repo ships no LICENSE file) | 2026-12-18 | The portal frontend is Angular 21 (standalone components, signals) |
| `compute-vm-creation` | [google/skills](https://github.com/google/skills) / `skills/cloud/compute-vm-creation` | `722828d251c816537bfad597f417720afba6160d` | Apache-2.0 (`LICENSE`) | 2026-12-18 | Creating or rebuilding the `de-portal` Compute Engine VM |
| `compute-log-troubleshooting` | google/skills / `skills/cloud/compute-log-troubleshooting` | `722828d251c816537bfad597f417720afba6160d` | Apache-2.0 (`LICENSE`) | 2026-12-18 | Out-of-memory kills, full disks, startup-script and Ops Agent problems on the VM |
| `cloud-sql-basics` | google/skills / `skills/cloud/cloud-sql-basics` | `722828d251c816537bfad597f417720afba6160d` | Apache-2.0 (`LICENSE`) | 2026-12-18 | Cloud SQL instance `barker-365316:us-central1:barker`, Auth Proxy, IAM |
| `google-cloud-storage-fuse` | google/skills / `skills/cloud/google-cloud-storage-fuse` | `722828d251c816537bfad597f417720afba6160d` | Apache-2.0 (`LICENSE`) | 2026-12-18 | The runtime bucket is mounted on the VM with gcsfuse |
| `google-cloud-storage-basics` | google/skills / `skills/cloud/google-cloud-storage-basics` | `722828d251c816537bfad597f417720afba6160d` | Apache-2.0 (`LICENSE`) | 2026-12-18 | Bucket configuration (HNS, soft delete, IAM, lifecycle) and `gcloud storage` |
| `cloud-logging-query-generation` | google/skills / `skills/cloud/cloud-logging-query-generation` | `722828d251c816537bfad597f417720afba6160d` | Apache-2.0 (`LICENSE`) | 2026-12-18 | Writing Cloud Logging queries for the VM, Cloud SQL and the bucket |
| `supabase-postgres-best-practices` | [supabase/agent-skills](https://github.com/supabase/agent-skills) / `skills/supabase-postgres-best-practices` | `c9be0e931b7930f7d02126d04774d904c381e7d7` | MIT (`LICENSE`) | 2026-12-18 | SQL written by the loaders, the verifier and the schema initializer |
| `webapp-testing` | [anthropics/skills](https://github.com/anthropics/skills) / `skills/webapp-testing` | `c82f95bc9d46711013adb11f692bcd915f559ce0` | Apache-2.0 (`LICENSE.txt`) | 2026-12-18 | Driving the running portal in a browser with Playwright |

**Vendored copies are not edited.** To change how a skill behaves in this repository, add notes in `CLAUDE.md` or in a custom skill. To update them, run `scripts/update-vendored-skills.sh`, review the diff, and only then commit.

## How these skills apply to this repository

Where a vendored skill and this repository's `CLAUDE.md` files or custom skills disagree, the repository wins.

- **`supabase-postgres-best-practices`:** this is plain Cloud SQL for PostgreSQL, not Supabase. Ignore the Supabase-specific parts: RLS policies with `auth.uid()`, Supabase auth roles, the Supabase CLI, and pooler ports 5432/6543. Two rules do not fit as written:
  - `schema-lowercase-identifiers` conflicts with the existing schema. Keep its quoted mixed-case identifiers (`"AssetListing"`, `"AssetPrice"`, …) exactly as in `barkr-database-qa/sql/schema.sql`.
  - `ALTER SYSTEM` examples do not work on Cloud SQL. Server settings there are database flags.
- **`cloud-sql-basics`:** its examples pass `--quiet` to commands that change things. Here, any change to the database or the instance follows the `cloud-sql-safety` skill: confirm the target first.
- **`angular-developer`:** the portal is on Angular 21. Some references describe Angular 22+ APIs (`@Service`, stable Signal Forms, `@boundary`). The skill says to check the project's version first, so do that. The existing screens use `FormsModule` (template-driven forms); keep that style when editing them, and don't migrate them to Signal Forms as a side effect of another change.
- **`google-cloud-storage-fuse`:** infinite metadata or list caches (`ttl-secs: -1`, `kernel-list-cache-ttl-secs: -1`) are safe only when nothing else writes to the bucket. People add files to `sources/input/` and `sources/check/` with `gcloud storage cp`, so keep TTLs finite on mounts that see those prefixes.
- **Usage attribution (all Google skills):** they ask Claude to add `CLOUDSDK_METRICS_REQUEST_ATTRIBUTION=…` (or `CLOUDSDK_METRICS_ENVIRONMENT=…`) to the `gcloud` commands it runs, and an `agent-skills/…` / `gcs-skills/…` suffix to `User-Agent` headers. The tag names only the skill and its version, and the skills say the user can opt out.
  - Never put these prefixes in committed scripts, workflows or docs. `google-cloud-storage-fuse` and `google-cloud-storage-basics` say to tag commands "you run or provide to the user", which would put them there.
  - To turn the tagging off for this team, say so in the root `CLAUDE.md`.
- **`google-cloud-storage-basics`:** it prefers the Cloud Storage MCP server when one is connected. When none is, it may add a one-line tip suggesting Google's plugin or MCP server. When a related Google skill is missing, it suggests `npx skills add GoogleCloudPlatform/google-cloud-storage-plugin …`. Those are suggestions for the user only: vendor new skills through `scripts/update-vendored-skills.sh` and a review, not `npx skills add`.
- **`webapp-testing`:** `scripts/with_server.py` starts the server commands it is given (`shell=True`) and stops them afterwards. The `examples/` write screenshots and logs to `/tmp` and `/mnt/user-data/outputs`; point those paths at the scratchpad or a temporary folder when adapting them.
