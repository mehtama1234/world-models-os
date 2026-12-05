#!/usr/bin/env python3
"""Preflight production secret files, OIDC URLs, immutable images, and egress networks.

The report contains no secret values, paths, hashes, or network names. It does not
establish registry trust, destination allowlists, or identity-provider behavior.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from verify_image_pins import SERVICES, inspect_images

SECRET_FILES = {
    "api_token": "WORLDOS_API_TOKEN_FILE",
    "metrics_token": "WORLDOS_METRICS_TOKEN_FILE",
    "postgres_password": "WORLDOS_POSTGRES_PASSWORD_FILE",
    "reviewer_oidc_client_secret": "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE",
    "alertmanager_config": "WORLDOS_ALERTMANAGER_CONFIG_FILE",
    "alertmanager_webhook_url": "WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE",
    "alertmanager_webhook_token": "WORLDOS_ALERTMANAGER_WEBHOOK_TOKEN_FILE",
}
BEARER_SECRETS = ("api_token", "metrics_token", "alertmanager_webhook_token")
NETWORK_VARS = ("WORLDOS_EGRESS_NETWORK", "WORLDOS_ALERT_EGRESS_NETWORK")
NETWORK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")


def _one_line(path: Path, label: str) -> str:
    data = path.read_bytes()
    try:
        value = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} must contain ASCII text") from exc
    if value.endswith("\n"):
        value = value[:-1]
    if "\r" in value or "\n" in value:
        raise ValueError(f"{label} must contain exactly one line")
    return value.strip()


def _inspect_secret(env: dict[str, str], label: str, variable: str) -> tuple[Path, dict[str, str]]:
    raw_path = env.get(variable, "").strip()
    if not raw_path:
        raise ValueError(f"{variable} is required")
    path = Path(raw_path)
    if not path.is_absolute():
        raise ValueError(f"{variable} must be an absolute path")
    try:
        file_stat = path.lstat()
        parent_stat = path.parent.lstat()
    except OSError as exc:
        raise ValueError(f"{variable} must point to an existing protected file") from exc
    if not stat.S_ISREG(file_stat.st_mode) or stat.S_ISLNK(file_stat.st_mode):
        raise ValueError(f"{variable} must point to a regular non-symlink file")
    if not stat.S_ISDIR(parent_stat.st_mode) or stat.S_ISLNK(parent_stat.st_mode):
        raise ValueError(f"{variable} parent must be a real directory")
    if stat.S_IMODE(parent_stat.st_mode) & 0o077:
        raise ValueError(f"{variable} parent directory must have mode 0700 or stricter")
    mode = stat.S_IMODE(file_stat.st_mode)
    if mode & 0o022 or not mode & 0o004:
        raise ValueError(f"{variable} must be container-readable and not group/world-writable")
    return path, {"permission_check": "PASS", "file_mode": f"{mode:04o}"}


def _https_url(value: str, label: str) -> None:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError(f"{label} must be an HTTPS URL without user-info or a fragment")


def _inspect_network(name: str) -> dict[str, Any]:
    result = subprocess.run(
        ["docker", "network", "inspect", "--format", "{{json .}}", name],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode != 0:
        raise ValueError("configured egress Docker network is missing or not inspectable")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("Docker returned an invalid network inspection response") from exc
    if not isinstance(data, dict) or data.get("Name") != name or data.get("Internal") is not False:
        raise ValueError("configured egress Docker network must exist and have Internal=false")
    return {"exists": True, "internal": False}


def validate_config(
    env: dict[str, str], network_inspector: Callable[[str], dict[str, Any]] = _inspect_network,
) -> dict[str, Any]:
    images = inspect_images(env)
    secrets: dict[str, dict[str, str]] = {}
    secret_values: dict[str, str] = {}
    for label, variable in SECRET_FILES.items():
        path, item = _inspect_secret(env, label, variable)
        secrets[label] = item
        if label in BEARER_SECRETS:
            value = _one_line(path, variable)
            if len(value.encode("ascii")) < 32:
                raise ValueError(f"{variable} must contain at least 32 ASCII characters")
            secret_values[label] = value
        elif label in {"postgres_password", "reviewer_oidc_client_secret"}:
            if not _one_line(path, variable):
                raise ValueError(f"{variable} must not be empty")
        elif label == "alertmanager_webhook_url":
            _https_url(_one_line(path, variable), variable)
        elif label == "alertmanager_config":
            if not path.read_bytes().strip():
                raise ValueError(f"{variable} must not be empty")
    if len(set(secret_values.values())) != len(secret_values):
        raise ValueError("API, metrics, and Alertmanager bearer credentials must all differ")

    for variable in (
        "WORLDOS_REVIEWER_OIDC_ISSUER",
        "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL",
    ):
        value = env.get(variable, "").strip()
        if not value:
            raise ValueError(f"{variable} is required")
        _https_url(value, variable)
    for variable in ("WORLDOS_REVIEWER_OIDC_CLIENT_ID", "WORLDOS_REVIEWER_OIDC_AUDIENCE"):
        if not env.get(variable, "").strip():
            raise ValueError(f"{variable} is required")

    names = [env.get(variable, "worldos-worker-egress" if variable == NETWORK_VARS[0] else "worldos-alert-egress").strip()
             for variable in NETWORK_VARS]
    if names[0] == names[1] or any(not NETWORK_NAME.fullmatch(name) for name in names):
        raise ValueError("worker and alert egress networks must have distinct valid Docker network names")
    networks = [network_inspector(name) for name in names]
    return {
        "schema_version": 1,
        "decision": "PASS",
        "checked_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "scope": "local configuration and Docker network existence; does not verify image signatures, OIDC provider behavior, or destination allowlists",
        "images": {name: {"reference": images[name], "digest_pinned": True} for name in SERVICES},
        "secret_files": secrets,
        "reviewer_oidc": {"issuer_https": True, "introspection_https": True},
        "egress_networks": networks,
        "destination_allowlists": "UNKNOWN",
    }


def main(
    argv: list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    network_inspector: Callable[[str], dict[str, Any]] = _inspect_network,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path, help="new private JSON report path")
    args = parser.parse_args(argv)
    try:
        report = validate_config(dict(os.environ) if env is None else env, network_inspector)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(report, output, indent=2, sort_keys=True)
            output.write("\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(f"PASS: production config checks recorded in {args.report}; destination allowlists remain UNKNOWN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
