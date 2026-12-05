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
export WORLDOS_ENCRYPTED_TARGET_URL="postgresql://worldos:worldos-ci-only-password@127.0.0.1:5432/worldos_protected_restore?sslmode=disable"
backend_directory="$(pwd)"
repository_root="$(git -C "$backend_directory" rev-parse --show-toplevel)"

psql --no-psqlrc --set ON_ERROR_STOP=1 \
  --command 'CREATE TABLE evidence (id text PRIMARY KEY, payload text NOT NULL)' \
  --command "INSERT INTO evidence VALUES ('e1', 'validated')"
PGDATABASE=postgres psql --no-psqlrc --set ON_ERROR_STOP=1 \
  --command 'CREATE DATABASE worldos_restore'
PGDATABASE=postgres psql --no-psqlrc --set ON_ERROR_STOP=1 \
  --command 'CREATE DATABASE worldos_protected_restore'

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

  # Exercise the complete protected bundle path with a real, ephemeral age key.
  # The fixture and database are disposable CI data; identity material is deleted
  # by the trap and is never uploaded as an artifact.
  umask 077
  age-keygen -o "$backup_directory/age-identity.txt" 2>"$backup_directory/age-keygen.log"
  export WORLDOS_AGE_RECIPIENT="$(age-keygen -y "$backup_directory/age-identity.txt")"
  ssh-keygen -q -t ed25519 -N '' -f "$backup_directory/backup-signing-key"
  awk '{print "worldos-ci " $1 " " $2}' \
    "$backup_directory/backup-signing-key.pub" >"$backup_directory/allowed_signers"
  python "$repository_root/deploy/database/protected_backup.py" encrypt \
    --backup=--clean \
    --destination="$backup_directory/worldos.dump.tar.age" \
    --recipient "$WORLDOS_AGE_RECIPIENT"
  python "$repository_root/deploy/database/protected_backup.py" sign \
    --encrypted "$backup_directory/worldos.dump.tar.age" \
    --manifest "$backup_directory/worldos.dump.tar.age.manifest.json" \
    --signature "$backup_directory/worldos.dump.tar.age.manifest.json.sig" \
    --signing-key "$backup_directory/backup-signing-key" \
    --principal worldos-ci
  python "$repository_root/deploy/database/protected_backup.py" verify-signature \
    --encrypted "$backup_directory/worldos.dump.tar.age" \
    --manifest "$backup_directory/worldos.dump.tar.age.manifest.json" \
    --signature "$backup_directory/worldos.dump.tar.age.manifest.json.sig" \
    --allowed-signers "$backup_directory/allowed_signers" \
    --principal worldos-ci
  python "$repository_root/deploy/database/protected_backup.py" verify \
    --encrypted "$backup_directory/worldos.dump.tar.age" \
    --identity-file "$backup_directory/age-identity.txt"
  python "$repository_root/deploy/database/protected_backup.py" restore \
    --encrypted "$backup_directory/worldos.dump.tar.age" \
    --identity-file "$backup_directory/age-identity.txt" \
    --manifest "$backup_directory/worldos.dump.tar.age.manifest.json" \
    --signature "$backup_directory/worldos.dump.tar.age.manifest.json.sig" \
    --allowed-signers "$backup_directory/allowed_signers" \
    --principal worldos-ci \
    --target-url-env WORLDOS_ENCRYPTED_TARGET_URL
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
protected_restored_row="$(PGDATABASE=worldos_protected_restore psql --no-psqlrc --tuples-only --no-align \
  --set ON_ERROR_STOP=1 --command "SELECT id || ':' || payload FROM evidence")"
test "$protected_restored_row" = "e1:validated"
printf 'PostgreSQL plaintext and age-protected backup/restore integration passed: %s\n' "$restored_row"
