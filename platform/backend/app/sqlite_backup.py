"""Create and restore verified, non-overwriting SQLite snapshots."""

import argparse
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import quote


def _readonly_connection(path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def inspect_snapshot(path: str | Path) -> dict:
    """Check SQLite integrity and return per-table row counts."""
    snapshot = Path(path)
    if not snapshot.is_file():
        raise FileNotFoundError(snapshot)
    with closing(_readonly_connection(snapshot)) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"SQLite integrity check failed: {integrity}")
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        if not tables:
            raise ValueError("SQLite snapshot contains no application tables")
        counts = {}
        for table in tables:
            escaped = table.replace('"', '""')
            counts[table] = connection.execute(
                f'SELECT COUNT(*) FROM "{escaped}"'
            ).fetchone()[0]
    return {"integrity": integrity, "table_counts": counts}


def _snapshot(source: Path, destination: Path) -> dict:
    if source.resolve() == destination.resolve():
        raise ValueError("Source and destination must be different files")
    if not source.is_file():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_name = temp_file.name
        with closing(_readonly_connection(source)) as source_connection:
            with closing(sqlite3.connect(temp_name)) as target_connection:
                source_connection.backup(target_connection)
                target_connection.commit()
        report = inspect_snapshot(temp_name)
        # Hard-link publication is atomic and refuses to replace an existing backup.
        os.link(temp_name, destination)
        return report
    finally:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)


def create_backup(source: str | Path, destination: str | Path) -> dict:
    """Take a consistent SQLite snapshot without overwriting a prior backup."""
    return _snapshot(Path(source), Path(destination))


def restore_backup(backup: str | Path, destination: str | Path) -> dict:
    """Restore a verified snapshot to a new SQLite file; never overwrite a DB."""
    backup_path = Path(backup)
    inspect_snapshot(backup_path)
    return _snapshot(backup_path, Path(destination))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)
    backup = subparsers.add_parser("backup", help="create a verified snapshot")
    backup.add_argument("--source", required=True, type=Path)
    backup.add_argument("--destination", required=True, type=Path)
    restore = subparsers.add_parser("restore", help="restore to a new SQLite file")
    restore.add_argument("--backup", required=True, type=Path)
    restore.add_argument("--destination", required=True, type=Path)
    inspect = subparsers.add_parser("inspect", help="verify a snapshot")
    inspect.add_argument("--snapshot", required=True, type=Path)
    args = parser.parse_args()

    if args.operation == "backup":
        result = create_backup(args.source, args.destination)
    elif args.operation == "restore":
        result = restore_backup(args.backup, args.destination)
    else:
        result = inspect_snapshot(args.snapshot)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
