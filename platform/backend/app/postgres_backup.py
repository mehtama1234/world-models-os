"""Create, inspect, and restore PostgreSQL custom-format backups safely.

Credentials are read from an environment variable and passed to libpq through
environment variables, never placed in pg_dump/pg_restore arguments.
"""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit


_LIBPQ_QUERY_OPTIONS = {
    "application_name": "PGAPPNAME",
    "channel_binding": "PGCHANNELBINDING",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "gssencmode": "PGGSSENCMODE",
    "options": "PGOPTIONS",
    "sslcert": "PGSSLCERT",
    "sslcrl": "PGSSLCRL",
    "sslcrldir": "PGSSLCRLDIR",
    "sslkey": "PGSSLKEY",
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "target_session_attrs": "PGTARGETSESSIONATTRS",
}
_INHERITED_CHILD_ENVIRONMENT = {
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "PGHOST",
    "PGHOSTADDR",
    "PGPORT",
    "PGDATABASE",
    "PGUSER",
    "PGPASSWORD",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGPASSFILE",
    "PGSSLMODE",
    "PGSSLCERT",
    "PGSSLKEY",
    "PGSSLROOTCERT",
    "PGSSLCRL",
    "PGSSLCRLDIR",
    "PGAPPNAME",
    "PGCONNECT_TIMEOUT",
    "PGOPTIONS",
    "PGTARGETSESSIONATTRS",
    "PGGSSENCMODE",
    "PGCHANNELBINDING",
}


def _connection_environment(database_url: str) -> tuple[str, dict[str, str]]:
    parsed = urlsplit(database_url)
    if parsed.scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
        raise ValueError("Database URL must use a PostgreSQL scheme.")
    if not parsed.path or parsed.path == "/":
        raise ValueError("Database URL must name a database.")
    if parsed.fragment:
        raise ValueError("Database URL must not contain a fragment.")

    environment: dict[str, str] = {"PGDATABASE": unquote(parsed.path[1:])}
    if parsed.hostname:
        environment["PGHOST"] = parsed.hostname
    if parsed.port is not None:
        environment["PGPORT"] = str(parsed.port)
    if parsed.username is not None:
        environment["PGUSER"] = unquote(parsed.username)
    if parsed.password is not None:
        environment["PGPASSWORD"] = unquote(parsed.password)

    query = parse_qsl(parsed.query, keep_blank_values=True)
    query_names = [name for name, _ in query]
    if len(set(query_names)) != len(query_names):
        raise ValueError("Database URL must not repeat connection options.")
    unknown = sorted(set(query_names) - _LIBPQ_QUERY_OPTIONS.keys())
    if unknown:
        raise ValueError(f"Unsupported PostgreSQL URL options: {', '.join(unknown)}")
    for name, value in query:
        environment[_LIBPQ_QUERY_OPTIONS[name]] = value
    return environment["PGDATABASE"], environment


def _connection(database_url_env: str) -> tuple[str, dict[str, str]]:
    database_url = os.environ.get(database_url_env)
    if not database_url:
        raise ValueError(f"Required database URL environment variable is unset: {database_url_env}")
    return _connection_environment(database_url)


def _run_pg_tool(arguments: list[str], environment: dict[str, str]) -> str:
    # Do not inherit application secrets such as DATABASE_URL into the client
    # process. Preserve only ordinary process settings and explicit libpq vars.
    child_environment = {
        key: value
        for key, value in os.environ.items()
        if key in _INHERITED_CHILD_ENVIRONMENT
    }
    child_environment.update(environment)
    try:
        result = subprocess.run(
            arguments,
            check=False,
            capture_output=True,
            text=True,
            env=child_environment,
        )
    except FileNotFoundError as error:
        raise RuntimeError(f"Required PostgreSQL client tool is unavailable: {arguments[0]}") from error
    if result.returncode:
        # Avoid echoing the command, URL, or libpq environment in diagnostics.
        raise RuntimeError(f"{arguments[0]} failed with exit code {result.returncode}.")
    return result.stdout


def _sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as snapshot:
        for block in iter(lambda: snapshot.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _validate_archive(path: Path) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError("PostgreSQL backup is missing or empty.")
    _run_pg_tool(["pg_restore", "--list", "--", str(path)], {})


def _assert_target_database_empty(database: str, connection_environment: dict[str, str]) -> None:
    """Refuse restore unless psql confirms the target has no user database objects."""
    query = """
    SELECT count(*) FROM (
      SELECT c.oid
      FROM pg_class AS c
      JOIN pg_namespace AS n ON n.oid = c.relnamespace
      WHERE n.nspname NOT LIKE 'pg_%'
        AND n.nspname <> 'information_schema'
        AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
      UNION ALL
      SELECT p.oid
      FROM pg_proc AS p
      JOIN pg_namespace AS n ON n.oid = p.pronamespace
      WHERE n.nspname NOT LIKE 'pg_%'
        AND n.nspname <> 'information_schema'
      UNION ALL
      SELECT t.oid
      FROM pg_type AS t
      JOIN pg_namespace AS n ON n.oid = t.typnamespace
      WHERE n.nspname NOT LIKE 'pg_%'
        AND n.nspname <> 'information_schema'
        AND t.typtype IN ('c', 'd', 'e', 'r', 'm')
      UNION ALL
      SELECT n.oid
      FROM pg_namespace AS n
      WHERE n.nspname NOT LIKE 'pg_%'
        AND n.nspname NOT IN ('information_schema', 'public')
    ) AS user_objects;
    """
    output = _run_pg_tool(
        [
            "psql",
            "--no-psqlrc",
            "--quiet",
            "--tuples-only",
            "--no-align",
            "--set=ON_ERROR_STOP=1",
            f"--dbname={database}",
            f"--command={query}",
        ],
        connection_environment,
    )
    if output.strip() != "0":
        raise ValueError("PostgreSQL restore target is not empty or could not be verified.")


def inspect_backup(path: str | Path) -> dict:
    """Verify a custom-format dump can be listed and matches its SHA-256 sidecar."""
    backup = Path(path)
    _validate_archive(backup)
    sidecar = Path(f"{backup}.sha256")
    if not sidecar.is_file():
        raise FileNotFoundError(f"Backup checksum is missing: {sidecar}")
    expected = sidecar.read_text(encoding="ascii").strip()
    actual = _sha256(backup)
    if len(expected) != 64 or expected != actual:
        raise ValueError("PostgreSQL backup SHA-256 does not match its sidecar.")
    return {"format": "pg_dump_custom", "sha256": actual, "size_bytes": backup.stat().st_size}


def create_backup(database_url_env: str, destination: str | Path) -> dict:
    """Create a verified custom-format dump without replacing an existing bundle."""
    database, connection_env = _connection(database_url_env)
    backup = Path(destination)
    sidecar = Path(f"{backup}.sha256")
    backup.parent.mkdir(parents=True, exist_ok=True)

    temp_name = None
    checksum_temp_name = None
    published_backup = False
    try:
        with tempfile.NamedTemporaryFile(
            dir=backup.parent, prefix=f".{backup.name}.", suffix=".tmp", delete=False
        ) as temp_file:
            temp_name = temp_file.name
        _run_pg_tool(
            [
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-acl",
                f"--file={temp_name}",
                f"--dbname={database}",
            ],
            connection_env,
        )
        temporary_backup = Path(temp_name)
        _validate_archive(temporary_backup)
        with temporary_backup.open("rb") as created:
            os.fsync(created.fileno())
        digest = _sha256(temporary_backup)

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="ascii",
            dir=backup.parent,
            prefix=f".{backup.name}.sha256.",
            suffix=".tmp",
            delete=False,
        ) as checksum_temp:
            checksum_temp_name = checksum_temp.name
            checksum_temp.write(f"{digest}\n")
            checksum_temp.flush()
            os.fsync(checksum_temp.fileno())

        os.link(temp_name, backup)
        published_backup = True
        os.link(checksum_temp_name, sidecar)
        return {"format": "pg_dump_custom", "sha256": digest, "size_bytes": backup.stat().st_size}
    except Exception:
        if published_backup:
            backup.unlink(missing_ok=True)
        raise
    finally:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)
        if checksum_temp_name is not None:
            Path(checksum_temp_name).unlink(missing_ok=True)


def restore_backup(backup: str | Path, target_database_url_env: str) -> dict:
    """Restore atomically to a verified empty database; never drop target objects."""
    report = inspect_backup(backup)
    database, connection_env = _connection(target_database_url_env)
    _assert_target_database_empty(database, connection_env)
    _run_pg_tool(
        [
            "pg_restore",
            "--exit-on-error",
            "--single-transaction",
            "--no-owner",
            "--no-acl",
            f"--dbname={database}",
            "--",
            str(Path(backup)),
        ],
        connection_env,
    )
    return {**report, "restored_to_database": database}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)

    backup = subparsers.add_parser("backup", help="create a verified custom-format dump")
    backup.add_argument("--database-url-env", default="DATABASE_URL")
    backup.add_argument("--destination", required=True, type=Path)

    restore = subparsers.add_parser("restore", help="restore to an existing empty database")
    restore.add_argument("--backup", required=True, type=Path)
    restore.add_argument("--target-url-env", default="DATABASE_URL")

    inspect = subparsers.add_parser("inspect", help="verify a custom-format dump")
    inspect.add_argument("--backup", required=True, type=Path)

    args = parser.parse_args()
    if args.operation == "backup":
        result = create_backup(args.database_url_env, args.destination)
    elif args.operation == "restore":
        result = restore_backup(args.backup, args.target_url_env)
    else:
        result = inspect_backup(args.backup)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
