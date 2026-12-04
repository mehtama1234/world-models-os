import hashlib
import subprocess
from pathlib import Path

import pytest

from app.postgres_backup import (
    _connection_environment,
    create_backup,
    inspect_backup,
    restore_backup,
)


SOURCE_URL = "postgresql+psycopg://worldos:source%20secret@db.internal:5432/worldos?sslmode=require"
TARGET_URL = "postgresql://worldos:target%20secret@restore.internal:5433/worldos_restore?sslmode=verify-full"


def install_fake_pg_tools(monkeypatch):
    calls = []

    def fake_run(arguments, *, check, capture_output, text, env):
        calls.append((arguments, env))
        if arguments[0] == "pg_dump":
            destination = next(arg.removeprefix("--file=") for arg in arguments if arg.startswith("--file="))
            Path(destination).write_bytes(b"custom-format-worldos-backup")
        stdout = "0\n" if arguments[0] == "psql" else ""
        return subprocess.CompletedProcess(arguments, 0, stdout, "")

    monkeypatch.setattr("app.postgres_backup.subprocess.run", fake_run)
    return calls


def test_connection_url_credentials_are_not_command_arguments():
    database, environment = _connection_environment(SOURCE_URL)

    assert database == "worldos"
    assert environment == {
        "PGDATABASE": "worldos",
        "PGHOST": "db.internal",
        "PGPORT": "5432",
        "PGUSER": "worldos",
        "PGPASSWORD": "source secret",
        "PGSSLMODE": "require",
    }


@pytest.mark.parametrize(
    "url,message",
    [
        ("sqlite:///worldos.db", "PostgreSQL scheme"),
        ("postgresql://db.internal", "name a database"),
        ("postgresql://db.internal/worldos#fragment", "fragment"),
        ("postgresql://db.internal/worldos?sslmode=require&sslmode=disable", "repeat"),
        ("postgresql://db.internal/worldos?unknown=value", "Unsupported"),
    ],
)
def test_connection_url_rejects_invalid_or_unrecognized_configuration(url, message):
    with pytest.raises(ValueError, match=message):
        _connection_environment(url)


def test_custom_dump_is_validated_and_published_with_checksum(tmp_path, monkeypatch):
    calls = install_fake_pg_tools(monkeypatch)
    monkeypatch.setenv("WORLDOS_DATABASE_URL", SOURCE_URL)
    destination = tmp_path / "offhost-stage" / "worldos.dump"

    result = create_backup("WORLDOS_DATABASE_URL", destination)

    assert result["format"] == "pg_dump_custom"
    assert result["size_bytes"] == len(b"custom-format-worldos-backup")
    assert Path(f"{destination}.sha256").read_text(encoding="ascii").strip() == result["sha256"]
    assert inspect_backup(destination) == result
    dump_arguments, dump_environment = calls[0]
    assert dump_arguments[0] == "pg_dump"
    assert "--format=custom" in dump_arguments
    assert "--no-owner" in dump_arguments and "--no-acl" in dump_arguments
    assert SOURCE_URL not in dump_arguments
    assert "source secret" not in dump_arguments
    assert dump_environment["PGPASSWORD"] == "source secret"
    assert "WORLDOS_DATABASE_URL" not in dump_environment
    assert calls[1][0][:2] == ["pg_restore", "--list"]


def test_backup_refuses_to_replace_an_existing_bundle(tmp_path, monkeypatch):
    install_fake_pg_tools(monkeypatch)
    monkeypatch.setenv("WORLDOS_DATABASE_URL", SOURCE_URL)
    destination = tmp_path / "worldos.dump"
    destination.write_bytes(b"keep existing")

    with pytest.raises(FileExistsError):
        create_backup("WORLDOS_DATABASE_URL", destination)

    assert destination.read_bytes() == b"keep existing"


def test_inspection_rejects_changed_dump_content(tmp_path, monkeypatch):
    install_fake_pg_tools(monkeypatch)
    monkeypatch.setenv("WORLDOS_DATABASE_URL", SOURCE_URL)
    destination = tmp_path / "worldos.dump"
    create_backup("WORLDOS_DATABASE_URL", destination)
    destination.write_bytes(b"tampered")

    with pytest.raises(ValueError, match="SHA-256"):
        inspect_backup(destination)


def test_restore_uses_one_transaction_and_never_drops_existing_objects(tmp_path, monkeypatch):
    calls = install_fake_pg_tools(monkeypatch)
    monkeypatch.setenv("WORLDOS_DATABASE_URL", SOURCE_URL)
    monkeypatch.setenv("WORLDOS_RESTORE_URL", TARGET_URL)
    backup = tmp_path / "worldos.dump"
    create_backup("WORLDOS_DATABASE_URL", backup)

    result = restore_backup(backup, "WORLDOS_RESTORE_URL")

    restore_arguments, restore_environment = calls[-1]
    preflight_arguments, preflight_environment = calls[-2]
    assert preflight_arguments[0] == "psql"
    assert "--dbname=worldos_restore" in preflight_arguments
    assert "target secret" not in preflight_arguments
    assert preflight_environment["PGPASSWORD"] == "target secret"
    assert restore_arguments[0] == "pg_restore"
    assert "--single-transaction" in restore_arguments
    assert "--exit-on-error" in restore_arguments
    assert "--clean" not in restore_arguments
    assert "--create" not in restore_arguments
    assert TARGET_URL not in restore_arguments
    assert "target secret" not in restore_arguments
    assert restore_environment["PGPASSWORD"] == "target secret"
    assert result["restored_to_database"] == "worldos_restore"
    assert result["sha256"] == inspect_backup(backup)["sha256"]


def test_restore_refuses_nonempty_target_before_running_pg_restore(tmp_path, monkeypatch):
    calls = install_fake_pg_tools(monkeypatch)
    monkeypatch.setenv("WORLDOS_DATABASE_URL", SOURCE_URL)
    monkeypatch.setenv("WORLDOS_RESTORE_URL", TARGET_URL)
    backup = tmp_path / "worldos.dump"
    create_backup("WORLDOS_DATABASE_URL", backup)

    def report_nonempty_target(arguments, **kwargs):
        if arguments[0] == "psql":
            return subprocess.CompletedProcess(arguments, 0, "1\n", "")
        return subprocess.CompletedProcess(arguments, 0, "", "")

    monkeypatch.setattr("app.postgres_backup.subprocess.run", report_nonempty_target)
    with pytest.raises(ValueError, match="target is not empty"):
        restore_backup(backup, "WORLDOS_RESTORE_URL")

    assert not any(
        arguments[0] == "pg_restore" and "--list" not in arguments
        for arguments, _ in calls
    )


def test_restore_refuses_unverifiable_target_output(tmp_path, monkeypatch):
    install_fake_pg_tools(monkeypatch)
    monkeypatch.setenv("WORLDOS_DATABASE_URL", SOURCE_URL)
    monkeypatch.setenv("WORLDOS_RESTORE_URL", TARGET_URL)
    backup = tmp_path / "worldos.dump"
    create_backup("WORLDOS_DATABASE_URL", backup)

    def malformed_preflight(arguments, **kwargs):
        if arguments[0] == "psql":
            return subprocess.CompletedProcess(arguments, 0, "unexpected", "")
        return subprocess.CompletedProcess(arguments, 0, "", "")

    monkeypatch.setattr("app.postgres_backup.subprocess.run", malformed_preflight)
    with pytest.raises(ValueError, match="could not be verified"):
        restore_backup(backup, "WORLDOS_RESTORE_URL")


def test_backup_paths_are_separated_from_pg_restore_options(tmp_path, monkeypatch):
    calls = install_fake_pg_tools(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WORLDOS_RESTORE_URL", TARGET_URL)
    backup = Path("--clean")
    backup.write_bytes(b"custom-format-worldos-backup")
    Path(f"{backup}.sha256").write_text(hashlib.sha256(backup.read_bytes()).hexdigest(), encoding="ascii")

    inspect_backup(backup)
    restore_backup(backup, "WORLDOS_RESTORE_URL")

    assert calls[0][0] == ["pg_restore", "--list", "--", "--clean"]
    assert calls[-1][0][-2:] == ["--", "--clean"]


def test_pg_restore_failure_does_not_return_a_success_report(tmp_path, monkeypatch):
    calls = install_fake_pg_tools(monkeypatch)
    monkeypatch.setenv("WORLDOS_DATABASE_URL", SOURCE_URL)
    monkeypatch.setenv("WORLDOS_RESTORE_URL", TARGET_URL)
    backup = tmp_path / "worldos.dump"
    create_backup("WORLDOS_DATABASE_URL", backup)

    def fail_restore(arguments, **kwargs):
        if arguments[0] == "pg_restore" and "--list" not in arguments:
            return subprocess.CompletedProcess(arguments, 1, "", "password must not appear")
        if arguments[0] == "psql":
            return subprocess.CompletedProcess(arguments, 0, "0\n", "")
        return subprocess.CompletedProcess(arguments, 0, "", "")

    monkeypatch.setattr("app.postgres_backup.subprocess.run", fail_restore)
    with pytest.raises(RuntimeError, match="exit code 1") as error:
        restore_backup(backup, "WORLDOS_RESTORE_URL")
    assert "password must not appear" not in str(error.value)
