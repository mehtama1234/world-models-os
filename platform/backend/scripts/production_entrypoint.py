#!/usr/bin/env python3
"""Load production secrets from mounted files and build the PostgreSQL URL."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote_plus


def _secret(path_value: str, name: str) -> str:
    raw = Path(path_value).read_bytes()
    try:
        value = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise RuntimeError(f"{name} secret must contain ASCII") from exc
    if value.endswith("\n"):
        value = value[:-1]
        if value.endswith("\r"):
            value = value[:-1]
    if not value or any(ch in value for ch in "\r\n\x00"):
        raise RuntimeError(f"{name} secret must be a single non-empty line")
    return value


def configure_environment(environ: dict[str, str] | None = None) -> None:
    env = os.environ if environ is None else environ
    required = {
        "WORLDOS_API_TOKEN_FILE": "WORLDOS_API_TOKEN",
        "WORLDOS_METRICS_TOKEN_FILE": "WORLDOS_METRICS_TOKEN",
        "WORLDOS_DATABASE_PASSWORD_FILE": "WORLDOS_DATABASE_PASSWORD",
    }
    for file_key, env_key in required.items():
        if file_key not in env:
            raise RuntimeError(f"{file_key} is required in production")
        secret = _secret(env[file_key], env_key)
        if len(secret) < 32:
            raise RuntimeError(f"{env_key} must contain at least 32 ASCII characters")
        env[env_key] = secret

    reviewer_secret_file = env.get("WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE")
    if reviewer_secret_file:
        if env.get("WORLDOS_REVIEWER_OIDC_CLIENT_SECRET"):
            raise RuntimeError("Set only WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE")
        env["WORLDOS_REVIEWER_OIDC_CLIENT_SECRET"] = _secret(
            reviewer_secret_file, "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET")
    required_reviewer = ("WORLDOS_REVIEWER_OIDC_ISSUER", "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL",
                         "WORLDOS_REVIEWER_OIDC_CLIENT_ID", "WORLDOS_REVIEWER_OIDC_AUDIENCE",
                         "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET")
    if any(not env.get(key) for key in required_reviewer):
        raise RuntimeError("Production reviewer OIDC settings and client secret file are required")
    if not env["WORLDOS_REVIEWER_OIDC_ISSUER"].startswith("https://") or not env[
            "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL"].startswith("https://"):
        raise RuntimeError("Reviewer OIDC issuer and introspection URL must use HTTPS")

    if env["WORLDOS_API_TOKEN"] == env["WORLDOS_METRICS_TOKEN"]:
        raise RuntimeError("API write and metrics scrape tokens must be distinct")

    host = env.get("WORLDOS_DATABASE_HOST", "worldos-postgres")
    port = env.get("WORLDOS_DATABASE_PORT", "5432")
    name = env.get("WORLDOS_DATABASE_NAME", "worldos")
    user = env.get("WORLDOS_DATABASE_USER", "worldos")
    if not host or not name or not user or not port.isdigit():
        raise RuntimeError("PostgreSQL connection settings are invalid")
    env["DATABASE_URL"] = (
        f"postgresql+psycopg://{quote_plus(user)}:{quote_plus(env['WORLDOS_DATABASE_PASSWORD'])}"
        f"@{host}:{port}/{quote_plus(name)}"
    )
    env["WORLDOS_ENVIRONMENT"] = "production"
    env["WORLDOS_REQUIRE_API_AUTH"] = "true"


def main() -> None:
    configure_environment()
    import sys

    command = sys.argv[1:] or ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
