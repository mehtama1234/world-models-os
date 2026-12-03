"""Create and restore verified, non-overwriting SQLite snapshots."""

import argparse
import hashlib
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


def _inspect_database(path: str | Path) -> dict:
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


def _sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as snapshot:
        for block in iter(lambda: snapshot.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inspect_snapshot(path: str | Path) -> dict:
    """Check SQLite integrity, per-table counts, and its SHA-256 sidecar."""
    snapshot = Path(path)
    report = _inspect_database(snapshot)
    sidecar = Path(f"{snapshot}.sha256")
    if not sidecar.is_file():
        raise FileNotFoundError(f"Snapshot checksum is missing: {sidecar}")
    expected = sidecar.read_text().strip()
    actual = _sha256(snapshot)
    if len(expected) != 64 or expected != actual:
        raise ValueError("Snapshot SHA-256 does not match its sidecar")
    return {**report, "sha256": actual}


def _snapshot(source: Path, destination: Path) -> dict:
    if source.resolve() == destination.resolve():
        raise ValueError("Source and destination must be different files")
    if not source.is_file():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    checksum_temp_name = None
    published_snapshot = False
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
        report = _inspect_database(temp_name)
        digest = _sha256(temp_name)
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=destination.parent,
            prefix=f".{destination.name}.sha256.",
            suffix=".tmp",
            delete=False,
        ) as checksum_temp:
            checksum_temp_name = checksum_temp.name
            checksum_temp.write(f"{digest}\n")
            checksum_temp.flush()
            os.fsync(checksum_temp.fileno())
        # Hard-link publication refuses to replace either bundle file.
        os.link(temp_name, destination)
        published_snapshot = True
        os.link(checksum_temp_name, f"{destination}.sha256")
        return {**report, "sha256": digest}
    except Exception:
        # If the checksum name is already occupied, do not leave a partial bundle.
        if published_snapshot:
            Path(destination).unlink(missing_ok=True)
        raise
    finally:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)
        if checksum_temp_name is not None:
            Path(checksum_temp_name).unlink(missing_ok=True)


def create_backup(source: str | Path, destination: str | Path) -> dict:
    """Take a consistent SQLite snapshot without overwriting a prior backup."""
    return _snapshot(Path(source), Path(destination))


def restore_backup(backup: str | Path, destination: str | Path) -> dict:
    """Restore a verified snapshot to a new SQLite file; never overwrite a DB."""
    backup_path = Path(backup)
    source_report = inspect_snapshot(backup_path)
    restored = _snapshot(backup_path, Path(destination))
    return {**restored, "restored_from_sha256": source_report["sha256"]}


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
