#!/usr/bin/env bash
set -euo pipefail

image="${1:?Supply the built container image}"
container=portal-packaging-smoke
cleanup() {
  result=$?
  trap - EXIT
  if [ "$result" -ne 0 ]; then
    docker logs "$container" >&2 || true
  fi
  docker rm --force "$container" >/dev/null 2>&1 || true
  exit "$result"
}
trap cleanup EXIT

# Deliberately use a nondefault port to test Cloud Run's PORT contract.
# No production credentials, database, input files, or persistent volume is used.
docker run --detach --name "$container" --env PORT=18080 "$image" >/dev/null
docker exec "$container" python /app/container_smoke.py --url http://127.0.0.1:18080 --allow-setup
