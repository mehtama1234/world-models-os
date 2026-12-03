import sqlite3
from pathlib import Path

import pytest

from app.sqlite_backup import create_backup, inspect_snapshot, restore_backup


def make_database(path):
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE artifacts (id TEXT PRIMARY KEY, payload TEXT)")
        connection.execute("CREATE TABLE fleet_state (site TEXT PRIMARY KEY, revision TEXT)")
        connection.execute("INSERT INTO artifacts VALUES ('a1', 'evidence')")
        connection.execute("INSERT INTO fleet_state VALUES ('site-a', 'rev-1')")


def test_verified_backup_restores_all_tables_to_a_new_database(tmp_path):
    source = tmp_path / "worldos.db"
    snapshot = tmp_path / "backup.db"
    restored = tmp_path / "restored.db"
    make_database(source)

    result = create_backup(source, snapshot)
    assert result == {
        "integrity": "ok",
        "table_counts": {"artifacts": 1, "fleet_state": 1},
        "sha256": Path(f"{snapshot}.sha256").read_text().strip(),
    }
    assert inspect_snapshot(snapshot) == result

    with sqlite3.connect(source) as connection:
        connection.execute("INSERT INTO artifacts VALUES ('a2', 'later evidence')")
    restored_result = restore_backup(snapshot, restored)

    assert restored_result["integrity"] == result["integrity"]
    assert restored_result["table_counts"] == result["table_counts"]
    assert restored_result["restored_from_sha256"] == result["sha256"]
    with sqlite3.connect(restored) as connection:
        assert connection.execute("SELECT id FROM artifacts ORDER BY id").fetchall() == [("a1",)]
        assert connection.execute("SELECT * FROM fleet_state").fetchall() == [("site-a", "rev-1")]
    assert inspect_snapshot(restored) == {
        "integrity": "ok",
        "table_counts": result["table_counts"],
        "sha256": restored_result["sha256"],
    }


def test_backup_refuses_to_overwrite_an_existing_file(tmp_path):
    source = tmp_path / "worldos.db"
    destination = tmp_path / "backup.db"
    make_database(source)
    destination.write_text("keep this file")

    with pytest.raises(FileExistsError):
        create_backup(source, destination)

    assert destination.read_text() == "keep this file"


def test_backup_rejects_a_checksum_name_collision_without_partial_output(tmp_path):
    source = tmp_path / "worldos.db"
    destination = tmp_path / "backup.db"
    make_database(source)
    Path(f"{destination}.sha256").write_text("existing checksum")

    with pytest.raises(FileExistsError):
        create_backup(source, destination)

    assert not destination.exists()
    assert Path(f"{destination}.sha256").read_text() == "existing checksum"


def test_restore_rejects_a_non_sqlite_backup(tmp_path):
    bad_backup = tmp_path / "bad.db"
    bad_backup.write_bytes(b"not a sqlite database")

    with pytest.raises(sqlite3.DatabaseError):
        restore_backup(bad_backup, tmp_path / "restored.db")
    assert not (tmp_path / "restored.db").exists()


def test_restore_rejects_an_empty_sqlite_database(tmp_path):
    empty_backup = tmp_path / "empty.db"
    sqlite3.connect(empty_backup).close()

    with pytest.raises(ValueError, match="no application tables"):
        restore_backup(empty_backup, tmp_path / "restored.db")
    assert not (tmp_path / "restored.db").exists()


def test_inspection_rejects_content_changed_after_snapshot(tmp_path):
    source = tmp_path / "worldos.db"
    snapshot = tmp_path / "backup.db"
    make_database(source)
    create_backup(source, snapshot)

    with sqlite3.connect(snapshot) as connection:
        connection.execute("UPDATE artifacts SET payload = 'altered'")

    with pytest.raises(ValueError, match="SHA-256"):
        inspect_snapshot(snapshot)
