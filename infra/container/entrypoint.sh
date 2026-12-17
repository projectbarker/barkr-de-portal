#!/bin/sh
# Container entrypoint for the portal image.
#
# On the VM the database password arrives as a file (Docker Compose secret,
# DB_PASSWORD_FILE), so it never sits in an env file, `docker inspect` output
# or a command line. It is exported as DB_PASSWORD for Spring Boot, which hands
# its environment to the Python pipeline. Without DB_PASSWORD_FILE (local
# `docker run`, CI smoke test) nothing changes.
set -eu
if [ -n "${DB_PASSWORD_FILE:-}" ]; then
  if [ ! -r "$DB_PASSWORD_FILE" ]; then
    echo "DB_PASSWORD_FILE is set but $DB_PASSWORD_FILE cannot be read" >&2
    exit 1
  fi
  DB_PASSWORD="$(cat "$DB_PASSWORD_FILE")"
  export DB_PASSWORD
  unset DB_PASSWORD_FILE
fi
exec java -jar /app/portal.jar "$@"
