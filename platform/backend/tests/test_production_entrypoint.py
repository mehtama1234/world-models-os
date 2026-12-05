import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "production_entrypoint.py"
spec = importlib.util.spec_from_file_location("production_entrypoint", SCRIPT)
entrypoint = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(entrypoint)


def write_secret(path: Path, value: str):
    path.write_text(value + "\n", encoding="ascii")
    path.chmod(0o600)
    return str(path)


def base_environment(tmp_path):
    return {
        "WORLDOS_API_TOKEN_FILE": write_secret(tmp_path / "api-token", "a" * 40),
        "WORLDOS_METRICS_TOKEN_FILE": write_secret(tmp_path / "metrics-token", "m" * 40),
        "WORLDOS_DATABASE_PASSWORD_FILE": write_secret(tmp_path / "database-password", "p@ss:/word-" * 4),
        "WORLDOS_DATABASE_HOST": "postgres",
        "WORLDOS_DATABASE_PORT": "5432",
        "WORLDOS_DATABASE_NAME": "worldos db",
        "WORLDOS_DATABASE_USER": "robot+ops",
        "WORLDOS_REVIEWER_OIDC_ISSUER": "https://identity.example.org",
        "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL": "https://identity.example.org/introspect",
        "WORLDOS_REVIEWER_OIDC_CLIENT_ID": "worldos-review",
        "WORLDOS_REVIEWER_OIDC_AUDIENCE": "worldos-review",
        "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE": write_secret(
            tmp_path / "reviewer-oidc-secret", "reviewer-oidc-secret-value"),
    }


def test_entrypoint_loads_distinct_secret_files_and_encodes_database_url(tmp_path):
    env = base_environment(tmp_path)
    entrypoint.configure_environment(env)

    assert env["WORLDOS_ENVIRONMENT"] == "production"
    assert env["WORLDOS_REQUIRE_API_AUTH"] == "true"
    assert env["WORLDOS_API_TOKEN"] == "a" * 40
    assert env["WORLDOS_METRICS_TOKEN"] == "m" * 40
    assert env["WORLDOS_REVIEWER_OIDC_CLIENT_SECRET"] == "reviewer-oidc-secret-value"
    assert env["DATABASE_URL"] == (
        "postgresql+psycopg://robot%2Bops:p%40ss%3A%2Fword-p%40ss%3A%2Fword-p%40ss%3A%2Fword-p%40ss%3A%2Fword-@postgres:5432/worldos+db"
    )


def test_entrypoint_rejects_shared_api_and_metrics_token(tmp_path):
    env = base_environment(tmp_path)
    write_secret(tmp_path / "metrics-token", "a" * 40)
    with pytest.raises(RuntimeError, match="must be distinct"):
        entrypoint.configure_environment(env)


def test_entrypoint_rejects_short_and_multiline_secret_values(tmp_path):
    env = base_environment(tmp_path)
    write_secret(tmp_path / "api-token", "short")
    with pytest.raises(RuntimeError, match="at least 32"):
        entrypoint.configure_environment(env)
    write_secret(tmp_path / "api-token", "a" * 20 + "\n" + "b" * 20)
    with pytest.raises(RuntimeError, match="single non-empty line"):
        entrypoint.configure_environment(env)


def test_entrypoint_requires_database_settings_and_secret_paths(tmp_path):
    env = base_environment(tmp_path)
    del env["WORLDOS_METRICS_TOKEN_FILE"]
    with pytest.raises(RuntimeError, match="WORLDOS_METRICS_TOKEN_FILE is required"):
        entrypoint.configure_environment(env)
