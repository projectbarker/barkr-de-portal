#!/usr/bin/env bash
# Releases the DE portal on its VM. Run as root.
#
# GitHub Actions copies the release bundle (infra/vm plus a generated
# release.env) to the VM over IAP and runs:
#
#   sudo bash <bundle>/deploy.sh install <bundle>
#
# On the VM (after `gcloud compute ssh de-portal --tunnel-through-iap`):
#
#   sudo /opt/de-portal/deploy.sh status     what is running
#   sudo /opt/de-portal/deploy.sh rollback   go back to the previous release
#   sudo /opt/de-portal/deploy.sh start|stop used by de-portal.service at boot
#
# A release never interrupts a pipeline run: install waits until /api/health
# reports runActive=false (WAIT_FOR_IDLE_MINUTES, default 70) and changes
# nothing if the run is still going. If the new release doesn't become
# healthy, the previous release is started again.
set -eEuo pipefail
# Name the failing command instead of exiting silently under set -e.
# shellcheck disable=SC2154 # cmd and line are assigned at the start of the trap itself
trap 'rc=$? cmd=$BASH_COMMAND line=$LINENO; if ((rc != 0)); then printf "[deploy] ERROR: line %s: %s\n" "$line" "$cmd" >&2; fi' ERR

APP=/opt/de-portal
RELEASE="$APP/release.env"
PREVIOUS="$APP/release.env.previous"
SECRET_DIR=/run/de-portal
MOUNT=/mnt/gcs/de-portal
HEALTH_URL=http://127.0.0.1:8080/api/health
PORTAL_UID=10001
KEYS=(PORTAL_IMAGE GIT_SHA PORTAL_HOSTNAME DB_NAME DB_USER CLOUD_SQL_CONNECTION_NAME
      GCP_PROJECT_ID DB_PASSWORD_SECRET DB_PASSWORD_SECRET_VERSION RUNTIME_BUCKET)

log() { printf '[deploy] %s\n' "$*"; }
die() { printf '[deploy] ERROR: %s\n' "$*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || die "run as root (sudo)"

value() { sed -n "s/^$1=//p" "${2:-$RELEASE}" | tail -n1; }

# release.env holds identifiers only (never a secret): known keys, plain
# values, and an image pinned by digest.
validate() {
  local file="$1" line key
  [[ -f "$file" ]] || die "missing $file"
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "$line" || "$line" == \#* ]] && continue
    key="${line%%=*}"
    [[ " ${KEYS[*]} " == *" $key "* ]] || die "unexpected key in release.env: $key"
    [[ "${line#*=}" =~ ^[A-Za-z0-9@:/._-]+$ ]] || die "invalid value for $key in release.env"
  done <"$file"
  for key in "${KEYS[@]}"; do grep -q "^$key=" "$file" || die "release.env is missing $key"; done
  [[ "$(value PORTAL_IMAGE "$file")" == *@sha256:* ]] || die "PORTAL_IMAGE must be pinned by digest"
}

compose() {
  docker compose --project-directory "$APP" -f "$APP/compose.yaml" --env-file "$RELEASE" "$@"
}

# Prints true, false, or unknown when the portal isn't answering.
run_active() {
  curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null \
    | python3 -c 'import json, sys; print(str(json.load(sys.stdin).get("runActive", False)).lower())' 2>/dev/null \
    || echo unknown
}

wait_for_idle() {
  local limit=$(( ${WAIT_FOR_IDLE_MINUTES:-70} * 60 )) waited=0
  while [[ "$(run_active)" == true ]]; do
    if (( waited >= limit )); then
      log "a pipeline run is still active after $(( limit / 60 )) min; nothing was changed. Rerun the deploy when it finishes."
      exit 3
    fi
    (( waited % 300 == 0 )) && log "waiting for the active pipeline run to finish"
    sleep 30
    waited=$(( waited + 30 ))
  done
}

healthy() {
  local _
  for _ in $(seq 60); do
    if curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null \
        | python3 -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("status") == "UP" else 1)' 2>/dev/null; then
      return 0
    fi
    sleep 5
  done
  return 1
}

# The functions below return a status instead of exiting, so install can
# still roll back when one fails. Each step ends in `|| return 1` because
# errexit is off inside `if start_release ...`.

# Secret Manager -> tmpfs, readable only by the portal's user. The compose
# file mounts it at /run/secrets/db_password (see infra/container/entrypoint.sh).
fetch_secret() {
  local tmp
  install -d -m 0700 "$SECRET_DIR" || return 1
  tmp="$(mktemp "$SECRET_DIR/.db_password.XXXXXX")" || return 1
  if ! gcloud secrets versions access "$(value DB_PASSWORD_SECRET_VERSION)" --secret="$(value DB_PASSWORD_SECRET)" \
      --project="$(value GCP_PROJECT_ID)" --out-file="$tmp" --quiet; then
    rm -f "$tmp"
    log "could not read the database password from Secret Manager"
    return 1
  fi
  chown "$PORTAL_UID:$PORTAL_UID" "$tmp" && chmod 0400 "$tmp" && mv -f "$tmp" "$SECRET_DIR/db_password"
}

registry_login() {
  local image
  image="$(value PORTAL_IMAGE "${1:-$RELEASE}")"
  if ! gcloud auth configure-docker "${image%%/*}" --quiet >/dev/null 2>&1; then
    log "could not configure Docker for ${image%%/*}"
    return 1
  fi
}

wait_for_mount() {
  local _
  for _ in $(seq 60); do mountpoint -q "$MOUNT" && return 0; sleep 1; done
  log "the bucket isn't mounted at $MOUNT (systemctl status de-portal-gcsfuse)"
  return 1
}

start_release() {
  [[ -f "$RELEASE" ]] || { log "no release installed yet; nothing to start"; return 0; }
  validate "$RELEASE"
  wait_for_mount || return 1
  fetch_secret || return 1
  registry_login || return 1
  compose up -d --remove-orphans --wait --wait-timeout 300
}

record() {
  printf '%s %s %s\n' "$(date -u +%FT%TZ)" "$(value GIT_SHA)" "$(value PORTAL_IMAGE)" >>"$APP/releases.log"
}

install_release() {
  local bundle="${1:?usage: deploy.sh install <bundle-dir>}" rc=0
  bundle="$(cd "$bundle" && pwd)"
  validate "$bundle/release.env"
  log "installing release $(value GIT_SHA "$bundle/release.env")"

  bash "$bundle/provision.sh" packages
  # Pull first, while the current release keeps serving.
  registry_login "$bundle/release.env" || exit 1
  docker pull --quiet "$(value PORTAL_IMAGE "$bundle/release.env")" >/dev/null

  wait_for_idle
  bash "$bundle/provision.sh" files "$bundle" || rc=$?
  if (( rc == 10 )); then
    log "the bucket mount settings changed; remounting"
    if [[ -f "$RELEASE" ]]; then compose stop portal || true; fi
    bash "$APP/provision.sh" remount
  elif (( rc != 0 )); then
    die "host provisioning failed"
  fi

  if [[ -f "$RELEASE" ]]; then cp -f "$RELEASE" "$PREVIOUS"; fi
  install -m 0644 "$bundle/release.env" "$RELEASE"
  if start_release && healthy; then
    record
    log "release $(value GIT_SHA) is live"
    docker image prune -af --filter "until=168h" >/dev/null 2>&1 || true
    if [[ "$(basename "$bundle")" == de-portal-release-* ]]; then rm -rf "$bundle"; fi
    return 0
  fi

  log "the new release did not become healthy; last portal logs:"
  compose logs --tail 80 portal || true
  if [[ -f "$PREVIOUS" ]]; then
    log "rolling back to $(value GIT_SHA "$PREVIOUS")"
    cp -f "$PREVIOUS" "$RELEASE"
    if start_release && healthy; then log "rolled back"; else log "rollback did not become healthy either"; fi
  fi
  exit 1
}

rollback() {
  [[ -f "$PREVIOUS" ]] || die "there is no previous release to go back to"
  wait_for_idle
  cp -f "$RELEASE" "$RELEASE.swap"
  cp -f "$PREVIOUS" "$RELEASE"
  mv -f "$RELEASE.swap" "$PREVIOUS"
  if start_release && healthy; then
    record
    log "rolled back to $(value GIT_SHA)"
  else
    die "the previous release did not become healthy"
  fi
}

status() {
  [[ -f "$RELEASE" ]] || { log "no release installed"; return 0; }
  log "release $(value GIT_SHA) ($(value PORTAL_IMAGE))"
  if [[ -f "$PREVIOUS" ]]; then log "previous $(value GIT_SHA "$PREVIOUS")"; fi
  if mountpoint -q "$MOUNT"; then log "bucket mounted at $MOUNT"; else log "bucket NOT mounted at $MOUNT"; fi
  compose ps
  curl -fsS --max-time 5 "$HEALTH_URL" && echo
}

case "${1:-}" in
  install) shift; install_release "$@" ;;
  start) start_release ;;
  stop) if [[ -f "$RELEASE" ]]; then compose down; fi ;;
  rollback) rollback ;;
  status) status ;;
  *) echo "usage: deploy.sh install <bundle-dir> | start | stop | rollback | status" >&2; exit 2 ;;
esac
