import tomllib
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from verify_prod_lock import parse_lock, verify_lock


def test_production_lock_covers_pyproject_dependencies():
    root = Path(__file__).resolve().parents[3]
    assert verify_lock(
        root / "platform/backend/pyproject.toml",
        root / "platform/backend/requirements-prod.lock",
    ) == []


def test_fastapi_native_telemetry_stays_on_supported_opentelemetry_api():
    root = Path(__file__).resolve().parents[3]
    project = tomllib.loads((root / "platform/backend/pyproject.toml").read_text(encoding="utf-8"))
    requirements = project["project"]["dependencies"]
    assert "opentelemetry-api>=1.44,<1.46" in requirements


def test_lock_rejects_stale_direct_dependency_version(tmp_path):
    project = tmp_path / "pyproject.toml"
    lock = tmp_path / "requirements.lock"
    project.write_text(
        '[project]\ndependencies = ["fastapi>=0.200,<1"]\n'
        '[project.optional-dependencies]\nservices = ["psycopg[binary]>=3"]\n',
        encoding="utf-8",
    )
    lock.write_text(
        "fastapi==0.165.1 \\\n"
        "    --hash=sha256:" + "a" * 64 + "\n"
        "psycopg==3.3.9 \\\n"
        "    --hash=sha256:" + "b" * 64 + "\n",
        encoding="utf-8",
    )

    assert any("does not satisfy" in error for error in verify_lock(project, lock))


def test_lock_rejects_entries_without_hashes():
    locked, errors = parse_lock("fastapi==0.165.1 \\\n")

    assert locked["fastapi"][0] == "0.165.1"
    assert any("no SHA-256" in error for error in errors)


def test_lock_parser_checks_conditional_distributions():
    locked, errors = parse_lock(
        "psycopg-binary==3.3.9 ; implementation_name != 'pypy' \\\n"
        "    --hash=sha256:" + "c" * 64 + "\n"
    )

    assert locked["psycopg-binary"] == ("3.3.9", True)
    assert errors == []
