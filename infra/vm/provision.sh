#!/usr/bin/env bash
# Host setup for the DE portal VM (Debian 12). Idempotent; run as root.
#
#   provision.sh packages             install Docker + Compose, gcsfuse, gcloud,
#                                     the Ops Agent and unattended security upgrades
#   provision.sh files <bundle-dir>   install this release's host files into
#                                     /opt/de-portal and mount the bucket; exits 10
#                                     when an existing mount must be remounted
#   provision.sh remount              remount the bucket (the portal must be stopped)
#
# deploy.sh runs these on every release, so this file (not the VM's history) is
# how the host is configured: a rebuilt VM is back after one deploy. Nothing the
# app keeps lives on this disk; it is all in the bucket mounted at $MOUNT.
set -eEuo pipefail
# Name the failing command instead of exiting silently under set -e. Exit code 10
# ("remount needed", see below) is a normal result, not an error.
# shellcheck disable=SC2154 # cmd and line are assigned at the start of the trap itself
trap 'rc=$? cmd=$BASH_COMMAND line=$LINENO; if ((rc != 10)); then printf "[provision] ERROR: line %s: %s\n" "$line" "$cmd" >&2; fi' ERR

APP=/opt/de-portal
MOUNT=/mnt/gcs/de-portal
PORTAL_UID=10001
REMOUNT_NEEDED=10

die() { printf '[provision] ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '[provision] %s\n' "$*"; }
[[ $EUID -eq 0 ]] || die "run as root"

packages() {
  export DEBIAN_FRONTEND=noninteractive
  local codename pkgs=()
  # shellcheck disable=SC1091 # /etc/os-release exists on the VM, not in CI
  codename="$(. /etc/os-release && echo "$VERSION_CODENAME")"
  install -d -m 0755 /etc/apt/keyrings
  if ! docker compose version >/dev/null 2>&1; then
    curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
    echo "deb [signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $codename stable" \
      >/etc/apt/sources.list.d/docker.list
    pkgs+=(docker-ce docker-ce-cli containerd.io docker-compose-plugin)
  fi
  if ! command -v gcsfuse >/dev/null; then
    curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg -o /etc/apt/keyrings/cloud.google.asc
    echo "deb [signed-by=/etc/apt/keyrings/cloud.google.asc] https://packages.cloud.google.com/apt gcsfuse-$codename main" \
      >/etc/apt/sources.list.d/gcsfuse.list
    pkgs+=(gcsfuse fuse3)
  fi
  if ! command -v gcloud >/dev/null; then
    # Google's Debian images ship gcloud; this covers a custom image.
    curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg -o /etc/apt/keyrings/cloud.google.asc
    echo "deb [signed-by=/etc/apt/keyrings/cloud.google.asc] https://packages.cloud.google.com/apt cloud-sdk main" \
      >/etc/apt/sources.list.d/google-cloud-sdk.list
    pkgs+=(google-cloud-cli)
  fi
  dpkg -s unattended-upgrades >/dev/null 2>&1 || pkgs+=(unattended-upgrades)
  if ((${#pkgs[@]})); then
    log "installing ${pkgs[*]}"
    apt-get update -q
    apt-get install -yq --no-install-recommends "${pkgs[@]}"
  fi
  # Debian security updates install themselves; Docker and gcsfuse change only
  # when this script installs them.
  printf '%s\n' 'APT::Periodic::Update-Package-Lists "1";' 'APT::Periodic::Unattended-Upgrade "1";' \
    >/etc/apt/apt.conf.d/20auto-upgrades
  if ! dpkg -s google-cloud-ops-agent >/dev/null 2>&1; then
    # Memory and disk metrics (sizing, the disk alert) and system logs.
    log "installing the Ops Agent"
    curl -fsSL https://dl.google.com/cloudagents/add-google-cloud-ops-agent-repo.sh -o /tmp/add-google-cloud-ops-agent-repo.sh
    bash /tmp/add-google-cloud-ops-agent-repo.sh --also-install
  fi
  systemctl enable --now docker >/dev/null
}

# The files don't exist on a fresh VM, so read only those that do (with pipefail, a
# failing cat would end the script).
mount_fingerprint() {
  local file
  for file in "$APP/gcsfuse.yaml" "$APP/bucket.env" /etc/systemd/system/de-portal-gcsfuse.service; do
    if [[ -f "$file" ]]; then cat "$file"; fi
  done | sha256sum
}

wait_for_mount() {
  local _
  for _ in $(seq 60); do mountpoint -q "$MOUNT" && return 0; sleep 1; done
  die "the bucket did not mount at $MOUNT (journalctl -u de-portal-gcsfuse)"
}

ensure_folders() {
  mkdir -p "$MOUNT/runtime" "$MOUNT/sources/input" "$MOUNT/sources/check"
}

files() {
  local src="${1:?usage: provision.sh files <bundle-dir>}" bucket before after
  [[ -f "$src/release.env" ]] || die "$src has no release.env"
  bucket="$(sed -n 's/^RUNTIME_BUCKET=//p' "$src/release.env" | tail -n1)"
  [[ "$bucket" =~ ^[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]$ ]] || die "invalid RUNTIME_BUCKET"

  install -d -m 0755 "$APP"
  # Upload staging and Python temp files (VM disk, never kept).
  install -d -m 0700 -o "$PORTAL_UID" -g "$PORTAL_UID" /var/lib/de-portal/tmp
  install -d -m 0700 /var/lib/de-portal/gcsfuse-tmp /var/cache/gcsfuse
  if ! mountpoint -q "$MOUNT"; then
    # Immutable while nothing is mounted on it, so the portal can never write
    # to the VM disk by accident.
    [[ -d "$MOUNT" ]] || mkdir -p "$MOUNT"
    chattr +i "$MOUNT"
  fi

  before="$(mount_fingerprint)"
  install -m 0644 "$src/compose.yaml" "$src/Caddyfile" "$src/gcsfuse.yaml" "$APP/"
  install -m 0755 "$src/deploy.sh" "$src/provision.sh" "$APP/"
  install -m 0644 "$src"/systemd/*.service /etc/systemd/system/
  printf 'RUNTIME_BUCKET=%s\n' "$bucket" >"$APP/bucket.env"
  systemctl daemon-reload
  systemctl enable de-portal-gcsfuse.service de-portal.service >/dev/null 2>&1
  after="$(mount_fingerprint)"

  if ! systemctl is-active --quiet de-portal-gcsfuse.service; then
    log "mounting gs://$bucket at $MOUNT"
    systemctl start de-portal-gcsfuse.service
    wait_for_mount
  elif [[ "$before" != "$after" ]]; then
    return "$REMOUNT_NEEDED"
  fi
  ensure_folders
}

remount() {
  systemctl restart de-portal-gcsfuse.service
  wait_for_mount
  ensure_folders
}

case "${1:-}" in
  packages) packages ;;
  files) shift; files "$@" ;;
  remount) remount ;;
  *) echo "usage: provision.sh packages | files <bundle-dir> | remount" >&2; exit 2 ;;
esac
