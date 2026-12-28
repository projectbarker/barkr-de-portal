---
name: vm-release
description: Operate the production DE portal on its Compute Engine VM. Use when asked "what's running in prod", "roll back", "the portal is down", "check the logs", "the bucket isn't mounted", "rotate the DB password", "resize the VM", "rebuild the VM", "create the first admin", "upload a big file to the portal", or when working with infra/vm/, infra/gcp/bootstrap.sh or the deploy job in .github/workflows/ci-cd.yml.
---

# Running the DE portal in production

## What runs where

| Piece | Where |
|---|---|
| VM `de-portal` (e2-standard-2, Debian 12, 50 GB boot disk) | project `barkr-de-portal`, zone `us-central1-a` |
| Containers (Docker Compose, project `de-portal`): `portal`, `cloud-sql-proxy`, `caddy` | `/opt/de-portal/compose.yaml`, values in `/opt/de-portal/release.env` |
| Every app file (accounts, history, uploads, reviews, reports) | bucket `gs://barkr-de-portal-runtime` (project `barker-365316`), mounted at `/mnt/gcs/de-portal` by `de-portal-gcsfuse.service` |
| Database | Cloud SQL `barker-365316:us-central1:barker`, through `cloud-sql-proxy` as the `de-portal-vm` service account |
| DB password | Secret Manager `de-portal-db-password`, copied from the GitHub secret `DB_PASSWORD` on each deploy, read onto tmpfs (`/run/de-portal`) at start |
| Images | Artifact Registry `us-central1-docker.pkg.dev/barkr-de-portal/de-portal/portal`, tagged by commit SHA |

The VM keeps no data: it can be rebuilt at any time (see below). Exactly one VM may mount the bucket (no file locking).

## Releases go through GitHub Actions. Always.

Merging `development` into `main` (`ship-main`) runs the tests, then the `deploy` job:
1. Pushes the tested image.
2. Syncs the secret.
3. Copies `infra/vm/` plus a generated `release.env` to the VM over IAP.
4. Runs `deploy.sh install` there, which:
   - waits while `/api/health` says `runActive` (up to 70 min, otherwise it exits 3 and changes nothing);
   - installs host files (`provision.sh`) and starts the new release;
   - restores the previous one if the new one isn't healthy.

Never hand-edit `/opt/de-portal` or run `docker compose up` with a different image: the next deploy overwrites it and nothing records what ran. To redeploy the current `main`: `gh workflow run ci-cd.yml --ref main`.

## Getting on the VM

```bash
gcloud compute ssh de-portal --project=barkr-de-portal --zone=us-central1-a --tunnel-through-iap
```

This needs `roles/iap.tunnelResourceAccessor`, plus `roles/compute.osAdminLogin` for sudo (OS Login). SSH is closed to the internet; only IAP's range reaches port 22. Ask before running ssh/scp; `.claude/settings.json` asks too.

## What's running

```bash
sudo /opt/de-portal/deploy.sh status        # release SHA and image, previous release, bucket mount, containers, /api/health
cat /opt/de-portal/releases.log             # every release and rollback, newest last
curl -fsS https://<PORTAL_HOSTNAME>/api/health
```

## Roll back

```bash
sudo /opt/de-portal/deploy.sh rollback      # swaps release.env with release.env.previous; waits for an active run first
```

That gets you to the previous release only. To go further back, revert the bad commit on `development` and ship it. Production stays where it is until then.

## Logs

- Container logs go to Cloud Logging (Docker `gcplogs` driver):
  ```bash
  gcloud logging read 'logName="projects/barkr-de-portal/logs/gcplogs-docker-driver" AND jsonPayload.container.name="/de-portal-portal-1"' \
    --project=barkr-de-portal --freshness=1h --limit=100
  ```
  Use `/de-portal-caddy-1` or `/de-portal-cloud-sql-proxy-1` for the other containers. The `cloud-logging-query-generation` skill helps with harder queries.
- On the VM: `sudo docker logs --tail 200 de-portal-portal-1`.
- The mount: `journalctl -u de-portal-gcsfuse -n 100`.
- Host problems (out-of-memory kills, disk, Ops Agent): `compute-log-troubleshooting` skill.

## The bucket

- Health: `systemctl status de-portal-gcsfuse` and `mountpoint /mnt/gcs/de-portal`. `de-portal.service` requires the mount; if the mount stops, the portal stops rather than write to the VM disk. The mount point is `chattr +i` while unmounted for the same reason.
- Browse: `gcloud storage ls gs://barkr-de-portal-runtime/runtime/`.
- Recover a deleted or overwritten file (30-day soft delete):
  1. `gcloud storage ls --soft-deleted gs://barkr-de-portal-runtime/runtime/<path>` lists the old generations.
  2. `gcloud storage restore gs://barkr-de-portal-runtime/runtime/<path>#<generation>` brings one back.
- **Big source files** skip the browser upload: put them in the asset's final-dataset folder, `gcloud storage cp big.json gs://barkr-proprietary-data/<Asset>/Final_Dataset/`. Run Pipeline lists them under Existing files right away (admins). The VM reads that bucket with Storage Object Viewer, adds files to and removes moved files from its `<Asset>/Pending/` folders with Storage Object User, and adds files to its `<Asset>/Final_Dataset/` folders with Storage Object Creator, each conditioned to those folders; all three are granted by `infra/gcp/bootstrap.sh`. "may not add files" or "may not remove files" on Run Details means one of the folder grants is missing.
- Mount settings live in `infra/vm/gcsfuse.yaml`. A change there makes the next deploy stop the portal, remount, and start it. Keep the TTLs finite: other people write to `sources/`. See `google-cloud-storage-fuse`.

## First admin account

A fresh bucket has no users. The portal writes a one-time setup key:

```bash
gcloud storage cat gs://barkr-de-portal-runtime/runtime/auth/setup-token.txt
```

Open `https://<PORTAL_HOSTNAME>`, create the administrator with that key and a 12+ character password, then add people under Configuration → Users & access. The key file is deleted after use.

## Rotate the database password

1. Change the password of the Cloud SQL user (`DB_USER`) in `barker-365316`. Follow `cloud-sql-safety`; it's a production change.
2. `gh secret set --env production --repo projectbarker/barkr-de-portal DB_PASSWORD` (it prompts; never pass the value as an argument).
3. `gh workflow run ci-cd.yml --ref main`. The deploy adds a new secret version, pins it, and restarts the portal.

Other settings (`DB_NAME`, `DB_USER`, `PORTAL_HOSTNAME`, …) are GitHub Environment variables: change them, then rerun the workflow on `main`.

## Resize the VM

Downtime is about 2 minutes. Check `runActive` is false first.

```bash
gcloud compute instances stop de-portal --project=barkr-de-portal --zone=us-central1-a
gcloud compute instances set-machine-type de-portal --project=barkr-de-portal --zone=us-central1-a --machine-type=e2-standard-4
gcloud compute instances start de-portal --project=barkr-de-portal --zone=us-central1-a
```

systemd brings the mount and the stack back on boot (`de-portal-gcsfuse.service`, then `de-portal.service`, which runs `deploy.sh start`).

## Rebuild the VM

When the VM is broken beyond repair, or for a new OS image:
1. Turn off deletion protection (`gcloud compute instances update de-portal --no-deletion-protection …`) and delete the VM.
2. Run `infra/gcp/bootstrap.sh`. It recreates only what's missing, with the same static IP.
3. Rerun the workflow on `main`.

The first deploy installs Docker, gcsfuse and the Ops Agent (`provision.sh packages`). Caddy gets a new certificate by itself. No data is lost, because it's all in the bucket.

## Disk space on the VM

The boot disk holds only the OS, images, the gcsfuse read cache (capped at 10 GB in `gcsfuse.yaml`) and temp files. If it fills:
- `sudo docker image prune -af` (deploys keep 7 days of images);
- check `/var/lib/de-portal/tmp` for stuck uploads.

`ALERT_EMAIL` in `bootstrap.sh` sets up an 80% alert.

## Security notes

- GitHub Actions reaches GCP only through the WIF provider in `barkr-de-portal`. Its attribute condition pins `projectbarker/barkr-de-portal` and `refs/heads/main`; don't relax it. There are no service-account keys.
- `release.env` holds identifiers only. The password exists in Secret Manager and on tmpfs (`/run/de-portal/db_password`, mode 0400, uid 10001), never on disk or in `docker inspect`.
- Only 80/443 are public (Caddy). The portal's own port is bound to `127.0.0.1` for health checks.
