#!/usr/bin/env bash
set -euo pipefail

# This script targets only the disposable PostgreSQL service configured by CI.
export PGHOST="${PGHOST:-127.0.0.1}"
export PGPORT="${PGPORT:-5432}"
export PGUSER="${PGUSER:-worldos}"
export PGPASSWORD="${PGPASSWORD:-worldos-ci-only-password}"
export PGSSLMODE="${PGSSLMODE:-disable}"
export PGDATABASE="worldos_source"
export WORLDOS_SOURCE_URL="postgresql://worldos:worldos-ci-only-password@127.0.0.1:5432/worldos_source?sslmode=disable"
export WORLDOS_TARGET_URL="postgresql://worldos:worldos-ci-only-password@127.0.0.1:5432/worldos_restore?sslmode=disable"
backend_directory="$(pwd)"

psql --no-psqlrc --set ON_ERROR_STOP=1 \
  --command 'CREATE TABLE evidence (id text PRIMARY KEY, payload text NOT NULL)' \
  --command "INSERT INTO evidence VALUES ('e1', 'validated')"
PGDATABASE=postgres psql --no-psqlrc --set ON_ERROR_STOP=1 \
  --command 'CREATE DATABASE worldos_restore'

backup_directory="$(mktemp -d)"
trap 'rm -rf "$backup_directory"' EXIT

(
  cd "$backup_directory"
  export PYTHONPATH="$backend_directory${PYTHONPATH:+:$PYTHONPATH}"
  # A leading-dash name must remain a filename, not become --clean on pg_restore.
  python -m app.postgres_backup backup \
    --database-url-env WORLDOS_SOURCE_URL \
    --destination=--clean
  python -m app.postgres_backup inspect --backup=--clean
  python -m app.postgres_backup restore \
    --backup=--clean \
    --target-url-env WORLDOS_TARGET_URL
)

# A second restore must fail before pg_restore can modify this now-populated target.
if (
  cd "$backup_directory"
  export PYTHONPATH="$backend_directory${PYTHONPATH:+:$PYTHONPATH}"
  python -m app.postgres_backup restore \
    --backup=--clean \
    --target-url-env WORLDOS_TARGET_URL
) >"$backup_directory/nonempty-restore.stdout" 2>"$backup_directory/nonempty-restore.stderr"; then
  echo "PostgreSQL restore unexpectedly accepted a non-empty target." >&2
  exit 1
fi
grep --fixed-strings --quiet \
  "PostgreSQL restore target is not empty or could not be verified." \
  "$backup_directory/nonempty-restore.stderr"

restored_row="$(PGDATABASE=worldos_restore psql --no-psqlrc --tuples-only --no-align \
  --set ON_ERROR_STOP=1 --command "SELECT id || ':' || payload FROM evidence")"
test "$restored_row" = "e1:validated"
printf 'PostgreSQL backup/restore integration passed: %s\n' "$restored_row"
