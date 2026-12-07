#!/usr/bin/env python3
"""Preflight production secrets, OIDC URLs, immutable images, and external networks.

The report contains no secret values, paths, secret-content hashes, or network
names. It does not establish registry trust, destination allowlists, or
identity-provider behavior; source hashes bind only repository-owned code and
reference configuration.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import ipaddress
import json
import os
import re
import stat
import ssl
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
NETWORK_VARS = ("WORLDOS_EGRESS_NETWORK", "WORLDOS_ALERT_EGRESS_NETWORK", "WORLDOS_FRONTEND_NETWORK")
NETWORK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
RETENTION_TOKEN = re.compile(r"([1-9][0-9]*)(ms|s|m|h|d|w|y)")
MIN_METRICS_RETENTION_SECONDS = 15 * 24 * 60 * 60
WORKER_MTLS_OVERLAY_ENV = "WORLDOS_WORKER_MTLS_OVERLAY_FILE"
WORKER_MTLS_SECRETS = {
    "worldos_worker_tls_ca": ("WORLDOS_WORKER_TLS_CA_SOURCE", "WORLDOS_WORKER_TLS_CA_FILE", "/run/secrets/worldos_worker_tls_ca"),
    "worldos_worker_tls_client_cert": ("WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE", "WORLDOS_WORKER_TLS_CLIENT_CERT_FILE", "/run/secrets/worldos_worker_tls_client_cert"),
    "worldos_worker_tls_client_key": ("WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE", "WORLDOS_WORKER_TLS_CLIENT_KEY_FILE", "/run/secrets/worldos_worker_tls_client_key"),
}
WORKER_ALLOWED_HOSTS_ENV = "WORLDOS_WORKER_ALLOWED_HOSTS"
WORKER_TLS_MIN_VALIDITY_ENV = "WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS"
DEFAULT_WORKER_TLS_MIN_VALIDITY_SECONDS = 604800
MAX_WORKER_TLS_MIN_VALIDITY_SECONDS = 31536000
WORKER_TLS_CONTAINER_VARS = {
    "WORLDOS_REQUIRE_WORKER_TLS": "true",
    WORKER_TLS_MIN_VALIDITY_ENV: str(DEFAULT_WORKER_TLS_MIN_VALIDITY_SECONDS),
    **{container_var: target for _, container_var, target in WORKER_MTLS_SECRETS.values()},
}
WORKER_TLS_ENV_VARS = tuple(
    variable for _, variable, _ in WORKER_MTLS_SECRETS.values()
) + tuple(source for source, _, _ in WORKER_MTLS_SECRETS.values()) + ("WORLDOS_WORKER_ALLOWED_HOSTS", WORKER_TLS_MIN_VALIDITY_ENV)
MAX_WORKER_TLS_CERT_BUNDLE_BYTES = 5 * 1024 * 1024
MAX_WORKER_TLS_CERTIFICATES = 128
WORKER_TLS_MONITORING_SOURCES = {
    "monitor_source_sha256": "platform/backend/app/worker_tls_metrics.py",
    "alert_rules_sha256": "deploy/observability/worldos-alerts.yml",
    "alert_rule_tests_sha256": "deploy/observability/worldos-alerts.test.yml",
}
WORKER_TLS_MONITORED_BUNDLES = ["worker_ca", "gateway_client"]
WORKER_TLS_ALERT_NAMES = [
    "WorldOSWorkerTLSCertificateMonitorUnavailable",
    "WorldOSWorkerTLSCertificateRenewalRequired",
    "WorldOSWorkerTLSMaterialChanged",
]
ALERTMANAGER_POLICY_SOURCES = {
    "reference_config_sha256": "deploy/production/alertmanager.yml.example",
    "acceptance_source_sha256": "deploy/production/test_stack.sh",
}
ALERTMANAGER_REFERENCE_RECEIVER = "worldos-webhook"
ALERTMANAGER_ALLOWED_HOSTS_ENV = "WORLDOS_ALERTMANAGER_ALLOWED_HOSTS"
PEM_CERTIFICATE_PATTERN = re.compile(
    r"-----BEGIN CERTIFICATE-----\s+.*?-----END CERTIFICATE-----",
    re.DOTALL,
)


def _validate_metrics_retention(env: dict[str, str]) -> str:
    value = env.get("WORLDOS_METRICS_RETENTION", "").strip()
    if not value:
        raise ValueError("WORLDOS_METRICS_RETENTION must be explicitly set (minimum 15d)")
    units = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400,
             "w": 7 * 86400, "y": 365 * 86400}
    position = 0
    seconds = 0.0
    for match in RETENTION_TOKEN.finditer(value):
        if match.start() != position:
            raise ValueError("WORLDOS_METRICS_RETENTION must use Prometheus duration units")
        seconds += int(match.group(1)) * units[match.group(2)]
        position = match.end()
    if position != len(value) or seconds < MIN_METRICS_RETENTION_SECONDS:
        raise ValueError("WORLDOS_METRICS_RETENTION must be a valid Prometheus duration of at least 15d")
    return value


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


def _validate_worker_mtls(env: dict[str, str]) -> Path | None:
    """Validate the optional mTLS overlay and its three protected input files."""
    raw_overlay = env.get(WORKER_MTLS_OVERLAY_ENV, "").strip()
    configured = [env.get(variable, "").strip() for variable in WORKER_TLS_ENV_VARS]
    if not raw_overlay:
        if any(configured):
            raise ValueError(f"{WORKER_MTLS_OVERLAY_ENV} is required when worker TLS file settings are configured")
        return None

    overlay = Path(raw_overlay)
    if not overlay.is_absolute():
        raise ValueError(f"{WORKER_MTLS_OVERLAY_ENV} must be an absolute path")
    try:
        overlay_stat = overlay.lstat()
    except OSError as exc:
        raise ValueError(f"{WORKER_MTLS_OVERLAY_ENV} must point to an existing regular file") from exc
    if not stat.S_ISREG(overlay_stat.st_mode) or stat.S_ISLNK(overlay_stat.st_mode):
        raise ValueError(f"{WORKER_MTLS_OVERLAY_ENV} must point to a regular non-symlink file")
    _validate_worker_allowed_hosts(env.get(WORKER_ALLOWED_HOSTS_ENV, ""))
    sources: dict[str, Path] = {}
    for secret_name, (source_var, _, _) in WORKER_MTLS_SECRETS.items():
        source, file_report = _inspect_secret(env, secret_name, source_var)
        if source.stat().st_size == 0:
            raise ValueError(f"{source_var} must not refer to an empty file")
        sources[secret_name] = source
    min_validity_seconds = _worker_tls_min_validity_seconds(env)
    _validate_worker_tls_material(
        sources["worldos_worker_tls_ca"],
        sources["worldos_worker_tls_client_cert"],
        sources["worldos_worker_tls_client_key"],
        min_validity_seconds,
    )
    return overlay


def _worker_tls_min_validity_seconds(env: dict[str, str]) -> int:
    raw = env.get(WORKER_TLS_MIN_VALIDITY_ENV, str(DEFAULT_WORKER_TLS_MIN_VALIDITY_SECONDS)).strip()
    if not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"{WORKER_TLS_MIN_VALIDITY_ENV} must be an integer from 60 to {MAX_WORKER_TLS_MIN_VALIDITY_SECONDS}")
    seconds = int(raw)
    if not 60 <= seconds <= MAX_WORKER_TLS_MIN_VALIDITY_SECONDS:
        raise ValueError(f"{WORKER_TLS_MIN_VALIDITY_ENV} must be an integer from 60 to {MAX_WORKER_TLS_MIN_VALIDITY_SECONDS}")
    return seconds


def _parse_exact_host_allowlist(raw: str, label: str) -> list[str]:
    hosts = [item.strip() for item in raw.split(",")]
    if not raw.strip() or any(not item for item in hosts):
        raise ValueError(f"{label} must list one or more exact hostnames")
    normalized: set[str] = set()
    for host in hosts:
        candidate = host.rstrip(".").lower()
        if not candidate or any(char.isspace() for char in candidate) or "*" in candidate:
            raise ValueError(f"{label} must contain exact hostnames without wildcards")
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            labels = candidate.split(".")
            if (len(candidate) > 253 or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in labels
            )):
                raise ValueError(f"{label} contains an invalid hostname")
        if candidate in normalized:
            raise ValueError(f"{label} must not contain duplicate hostnames")
        normalized.add(candidate)
    return sorted(normalized)


def _validate_worker_allowed_hosts(raw: str) -> None:
    _parse_exact_host_allowlist(raw, WORKER_ALLOWED_HOSTS_ENV)


def _validate_worker_tls_material(
    ca_file: Path,
    cert_file: Path,
    key_file: Path,
    min_validity_seconds: int = DEFAULT_WORKER_TLS_MIN_VALIDITY_SECONDS,
) -> None:
    try:
        context = ssl.create_default_context(cafile=str(ca_file))
        context.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    except (OSError, ssl.SSLError) as exc:
        raise ValueError("worker mutual TLS CA, certificate, or key is invalid") from exc
    ca_certificates = _read_pem_certificates(ca_file)
    client_certificates = _read_pem_certificates(cert_file)
    for certificate in (*ca_certificates, *client_certificates):
        _openssl_x509_checkend(certificate, min_validity_seconds)
    try:
        purpose = subprocess.run(
            ["openssl", "x509", "-noout", "-purpose"],
            input=client_certificates[0],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("OpenSSL could not validate the worker gateway certificate profile") from exc
    if purpose.returncode != 0 or "SSL client : Yes" not in purpose.stdout.splitlines():
        raise ValueError("worker gateway certificate is not valid for TLS client authentication")


def _read_pem_certificates(path: Path) -> list[str]:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_WORKER_TLS_CERT_BUNDLE_BYTES + 1)
    except (OSError, UnicodeError) as exc:
        raise ValueError("worker mutual TLS certificate bundle is not readable PEM") from exc
    if len(data) > MAX_WORKER_TLS_CERT_BUNDLE_BYTES:
        raise ValueError("worker mutual TLS certificate bundle exceeds the size limit")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("worker mutual TLS certificate bundle is not readable PEM") from exc
    matches = list(PEM_CERTIFICATE_PATTERN.finditer(text))
    if len(matches) > MAX_WORKER_TLS_CERTIFICATES:
        raise ValueError("worker mutual TLS certificate bundle contains too many certificates")
    if not matches or text[:matches[0].start()].strip() or text[matches[-1].end():].strip():
        raise ValueError("worker mutual TLS certificate bundle must contain PEM certificates only")
    if any(text[left.end():right.start()].strip() for left, right in zip(matches, matches[1:])):
        raise ValueError("worker mutual TLS certificate bundle contains unsupported data")
    return [match.group(0) + "\n" for match in matches]


def _openssl_x509_checkend(certificate: str, min_validity_seconds: int) -> None:
    try:
        result = subprocess.run(
            ["openssl", "x509", "-noout", "-checkend", str(min_validity_seconds)],
            input=certificate,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
    except FileNotFoundError as exc:
        raise ValueError("OpenSSL is required to validate worker certificate validity") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("OpenSSL timed out while validating worker certificate validity") from exc
    if result.returncode != 0:
        raise ValueError("worker mutual TLS CA or gateway certificate expires before the configured validity window")


def _https_url(value: str, label: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError(f"{label} must be an HTTPS URL without user-info or a fragment")
    return parsed.hostname.rstrip(".").lower()


def _validate_browser_origins(env: dict[str, str]) -> int:
    raw = env.get("WORLDOS_ORIGINS", "").strip()
    if not raw:
        raise ValueError("WORLDOS_ORIGINS must be explicitly set to HTTPS browser origins for production")
    origins = [item.strip() for item in raw.split(",")]
    if any(not item for item in origins):
        raise ValueError("WORLDOS_ORIGINS must not contain empty entries")
    normalized: set[tuple[str, int]] = set()
    for origin in origins:
        parsed = urlsplit(origin)
        try:
            hostname = parsed.hostname
            parsed_port = parsed.port
            port = 443 if parsed_port is None else parsed_port
        except ValueError as exc:
            raise ValueError("WORLDOS_ORIGINS contains an invalid HTTPS origin") from exc
        if (parsed.scheme != "https" or not hostname or "*" in hostname or any(char.isspace() for char in origin)
                or parsed.netloc.endswith(":") or not 1 <= port <= 65535
                or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("WORLDOS_ORIGINS entries must be HTTPS origins without paths, query, fragment, or user-info")
        identity = (hostname.casefold(), port)
        if identity in normalized:
            raise ValueError("WORLDOS_ORIGINS must not contain duplicate origins")
        normalized.add(identity)
    return len(origins)


def _inspect_network(name: str) -> dict[str, Any]:
    result = subprocess.run(
        ["docker", "network", "inspect", "--format", "{{json .}}", name],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode != 0:
        raise ValueError("configured external Docker network is missing or not inspectable")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("Docker returned an invalid network inspection response") from exc
    if not isinstance(data, dict) or data.get("Name") != name or data.get("Internal") is not False:
        raise ValueError("configured Docker network must exist and have Internal=false (external bridge)")
    return {"exists": True, "internal": False}


def _compose_model(compose_files: list[Path], env: dict[str, str], repo_root: Path) -> tuple[dict[str, Any], str]:
    command = ["docker", "compose"]
    for compose_file in compose_files:
        command.extend(("--file", str(compose_file)))
    command.extend(("config", "--format", "json"))
    result = subprocess.run(
        command, capture_output=True, text=True, check=False, cwd=repo_root, env=env, timeout=15,
    )
    if result.returncode != 0:
        raise ValueError("docker compose config could not resolve the production stack")
    try:
        model = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("docker compose returned an invalid resolved model") from exc
    if not isinstance(model, dict):
        raise ValueError("resolved Compose model must be an object")
    return model, result.stdout


def _assert_worker_mtls_overlay_only_changes_tls(
    base: dict[str, Any], combined: dict[str, Any], env: dict[str, str],
) -> None:
    """Reject an overlay delta beyond TLS secrets/settings and its host allowlist."""
    normalized = copy.deepcopy(combined)
    try:
        api = normalized["services"]["api"]
        api_environment = api.get("environment", {})
        minimum_validity = str(_worker_tls_min_validity_seconds(env))
        if api_environment.get(WORKER_TLS_MIN_VALIDITY_ENV) != minimum_validity:
            raise ValueError("worker mTLS overlay renewal window does not match the validated setting")
        for variable in WORKER_TLS_CONTAINER_VARS:
            api.get("environment", {}).pop(variable, None)
        allowed_hosts = env.get(WORKER_ALLOWED_HOSTS_ENV, "")
        api_environment = api.get("environment", {})
        configured_hosts = api_environment.pop(WORKER_ALLOWED_HOSTS_ENV, None)
        if configured_hosts != allowed_hosts:
            raise ValueError("worker mTLS overlay host allowlist does not match the validated setting")
        expected_no_proxy = f"api,postgres,prometheus,alertmanager,localhost,127.0.0.1,{allowed_hosts}"
        base_api_environment = base["services"]["api"].get("environment", {})
        for variable in ("NO_PROXY", "no_proxy"):
            if api_environment.pop(variable, None) != expected_no_proxy:
                raise ValueError(f"worker mTLS overlay {variable} does not match the exact worker bypass list")
            if variable in base_api_environment:
                api_environment[variable] = base_api_environment[variable]
        api["secrets"] = [
            item for item in api.get("secrets", [])
            if item.get("source") not in WORKER_MTLS_SECRETS
        ]
        for secret_name in WORKER_MTLS_SECRETS:
            normalized["secrets"].pop(secret_name, None)
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("worker mTLS overlay produced an invalid Compose model") from exc
    if normalized != base:
        raise ValueError("worker mTLS overlay may only add worker TLS settings, its validated host allowlist, and three TLS secrets")


def _inspect_compose(env: dict[str, str], images: dict[str, str]) -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[2]
    compose_dir = repo_root / "deploy" / "production"
    compose_file = compose_dir / "compose.yaml"
    overlay_raw = env.get(WORKER_MTLS_OVERLAY_ENV, "").strip()
    if overlay_raw:
        overlay = Path(overlay_raw)
        base_model, _ = _compose_model([compose_file], env, repo_root)
        model, rendered = _compose_model([compose_file, overlay], env, repo_root)
        _assert_worker_mtls_overlay_only_changes_tls(base_model, model, env)
    else:
        model, rendered = _compose_model([compose_file], env, repo_root)
    retention = _validate_metrics_retention(env)

    services = model.get("services")
    networks = model.get("networks")
    secrets = model.get("secrets")
    if not isinstance(services, dict) or not isinstance(networks, dict) or not isinstance(secrets, dict):
        raise ValueError("resolved Compose model is missing services, networks, or secrets")
    if set(services) != set(images):
        raise ValueError("resolved Compose service set does not match the reviewed production topology")
    if set(networks) != {"backend", "monitoring", "worker_egress", "alert_egress", "frontend_ingress"}:
        raise ValueError("resolved Compose network set does not match the reviewed production topology")
    expected_network_names = {
        "worker_egress": env.get("WORLDOS_EGRESS_NETWORK") or "worldos-worker-egress",
        "alert_egress": env.get("WORLDOS_ALERT_EGRESS_NETWORK") or "worldos-alert-egress",
        "frontend_ingress": env.get("WORLDOS_FRONTEND_NETWORK") or "worldos-frontend-ingress",
    }
    expected_service_networks = {
        "api": {"backend", "monitoring", "worker_egress"},
        "frontend": {"backend", "frontend_ingress"},
        "postgres": {"backend"},
        "prometheus": {"monitoring"},
        "alertmanager": {"monitoring", "alert_egress"},
    }
    expected_service_secrets = {
        "api": {"worldos_api_token", "worldos_metrics_token", "worldos_postgres_password", "worldos_reviewer_oidc_client_secret"},
        "frontend": set(),
        "postgres": {"worldos_postgres_password"},
        "prometheus": {"worldos_metrics_token"},
        "alertmanager": {"worldos_alertmanager_config", "worldos_alertmanager_webhook_url", "worldos_alertmanager_webhook_token"},
    }
    expected_secret_files = {
        "worldos_api_token": "WORLDOS_API_TOKEN_FILE",
        "worldos_metrics_token": "WORLDOS_METRICS_TOKEN_FILE",
        "worldos_postgres_password": "WORLDOS_POSTGRES_PASSWORD_FILE",
        "worldos_reviewer_oidc_client_secret": "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE",
        "worldos_alertmanager_config": "WORLDOS_ALERTMANAGER_CONFIG_FILE",
        "worldos_alertmanager_webhook_url": "WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE",
        "worldos_alertmanager_webhook_token": "WORLDOS_ALERTMANAGER_WEBHOOK_TOKEN_FILE",
    }
    if overlay_raw:
        expected_service_secrets["api"].update(WORKER_MTLS_SECRETS)
        expected_secret_files.update({
            secret_name: source_var
            for secret_name, (source_var, _, _) in WORKER_MTLS_SECRETS.items()
        })
    if set(secrets) != set(expected_secret_files):
        raise ValueError("resolved Compose secret set does not match the reviewed production topology")
    for secret_name, variable in expected_secret_files.items():
        configured = secrets.get(secret_name)
        if not isinstance(configured, dict) or configured.get("file") != env.get(variable):
            raise ValueError(f"resolved Compose file source for {secret_name} does not match its preflighted path")

    for service, image in images.items():
        configured = services.get(service)
        if not isinstance(configured, dict) or configured.get("image") != image:
            raise ValueError(f"resolved Compose image for {service} does not match its preflighted reference")
        attached = configured.get("networks")
        if not isinstance(attached, dict) or set(attached) != expected_service_networks[service]:
            raise ValueError(f"resolved Compose network attachments for {service} do not match the reviewed topology")
        service_secrets = configured.get("secrets") or []
        sources = {item.get("source") for item in service_secrets if isinstance(item, dict)}
        if sources != expected_service_secrets[service]:
            raise ValueError(f"resolved Compose secret mounts for {service} do not match the reviewed topology")
    prometheus_command = services["prometheus"].get("command")
    if (not isinstance(prometheus_command, list)
            or f"--storage.tsdb.retention.time={retention}" not in prometheus_command
            or "--storage.tsdb.path=/prometheus" not in prometheus_command):
        raise ValueError("resolved Prometheus command must use the validated retention and persistent storage path")
    api_environment = services["api"].get("environment")
    if not isinstance(api_environment, dict) or api_environment.get("WORLDOS_ORIGINS") != env.get("WORLDOS_ORIGINS"):
        raise ValueError("resolved Compose browser origins do not match the explicitly validated setting")
    if overlay_raw:
        for variable, expected_value in WORKER_TLS_CONTAINER_VARS.items():
            if variable == WORKER_TLS_MIN_VALIDITY_ENV:
                expected_value = str(_worker_tls_min_validity_seconds(env))
            if api_environment.get(variable) != expected_value:
                raise ValueError(f"resolved Compose API setting {variable} does not match the reviewed worker mTLS overlay")
        if api_environment.get(WORKER_ALLOWED_HOSTS_ENV) != env.get(WORKER_ALLOWED_HOSTS_ENV):
            raise ValueError("resolved Compose worker host allowlist does not match its validated setting")

    for name in ("backend", "monitoring"):
        network = networks.get(name)
        if not isinstance(network, dict) or network.get("internal") is not True:
            raise ValueError(f"resolved Compose {name} network must be internal")
    for key, expected_name in expected_network_names.items():
        network = networks.get(key)
        if not isinstance(network, dict) or network.get("external") is not True or network.get("name") != expected_name:
            raise ValueError(f"resolved Compose {key} must use the configured external network")

    for service in ("api", "frontend", "postgres", "prometheus", "alertmanager"):
        configured = services[service]
        if "no-new-privileges:true" not in (configured.get("security_opt") or []):
            raise ValueError(f"resolved Compose {service} must enable no-new-privileges")
    for service in ("api", "frontend", "prometheus", "alertmanager"):
        configured = services[service]
        if configured.get("read_only") is not True or "ALL" not in (configured.get("cap_drop") or []):
            raise ValueError(f"resolved Compose {service} must use a read-only root and drop all capabilities")
    expected_mounts = {
        "api": {},
        "frontend": {},
        "postgres": {"/var/lib/postgresql/data": ("volume", None, False)},
        "prometheus": {
            "/etc/prometheus/prometheus.yml": (
                "bind", str((compose_dir / (env.get("WORLDOS_PROMETHEUS_CONFIG_FILE") or "./prometheus.yml")).resolve()), True,
            ),
            "/etc/prometheus/worldos-alerts.yml": (
                "bind", str((compose_dir / (env.get("WORLDOS_ALERT_RULES_FILE") or "../observability/worldos-alerts.yml")).resolve()), True,
            ),
            "/prometheus": ("volume", None, False),
        },
        "alertmanager": {"/alertmanager": ("volume", None, False)},
    }
    for service, expected in expected_mounts.items():
        mounts = services[service].get("volumes") or []
        if not isinstance(mounts, list):
            raise ValueError(f"resolved Compose {service} mounts must be a list")
        actual: dict[str, dict[str, Any]] = {}
        for mount in mounts:
            if not isinstance(mount, dict) or not isinstance(mount.get("target"), str):
                raise ValueError(f"resolved Compose {service} contains an invalid mount")
            if mount["target"] in actual:
                raise ValueError(f"resolved Compose {service} contains duplicate mount targets")
            actual[mount["target"]] = mount
        if set(actual) != set(expected):
            raise ValueError(f"resolved Compose {service} mount targets do not match the reviewed production topology")
        for target, (kind, source, read_only) in expected.items():
            mount = actual[target]
            if (mount.get("type") != kind or (source is not None and mount.get("source") != source)
                    or mount.get("read_only", False) is not read_only
                    or (kind == "volume" and (not isinstance(mount.get("source"), str) or not mount["source"]))):
                raise ValueError(f"resolved Compose {service} mount at {target} violates the reviewed storage policy")
    if services["api"].get("tmpfs") != ["/tmp:size=64m,noexec,nosuid,nodev"]:
        raise ValueError("resolved API must use the bounded noexec/nosuid/nodev temporary filesystem")
    api_ports = services["api"].get("ports") or []
    if len(api_ports) != 1 or api_ports[0].get("host_ip") != "127.0.0.1" or api_ports[0].get("target") != 8000:
        raise ValueError("resolved API ingress must be bound only to loopback port 8000")
    frontend_ports = services["frontend"].get("ports") or []
    if len(frontend_ports) != 1 or frontend_ports[0].get("host_ip") != "127.0.0.1" or frontend_ports[0].get("target") != 3000:
        raise ValueError("resolved frontend ingress must be bound only to loopback port 3000")
    if services["postgres"].get("ports") or services["prometheus"].get("ports") or services["alertmanager"].get("ports"):
        raise ValueError("resolved Compose model must not publish database or monitoring ports")

    return {
        "sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
        "security_topology_checked": True,
    }


def validate_config(
    env: dict[str, str], network_inspector: Callable[[str], dict[str, Any]] = _inspect_network,
    compose_inspector: Callable[[dict[str, str], dict[str, str]], dict[str, Any]] = _inspect_compose,
) -> dict[str, Any]:
    metrics_retention = _validate_metrics_retention(env)
    images = inspect_images(env)
    browser_origin_count = _validate_browser_origins(env)
    secrets: dict[str, dict[str, str]] = {}
    secret_values: dict[str, str] = {}
    alertmanager_destination_host = None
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
            alertmanager_destination_host = _https_url(_one_line(path, variable), variable)
        elif label == "alertmanager_config":
            if not path.read_bytes().strip():
                raise ValueError(f"{variable} must not be empty")
    allowed_alertmanager_hosts = _parse_exact_host_allowlist(
        env.get(ALERTMANAGER_ALLOWED_HOSTS_ENV, ""), ALERTMANAGER_ALLOWED_HOSTS_ENV,
    )
    if alertmanager_destination_host not in allowed_alertmanager_hosts:
        raise ValueError(f"Alertmanager webhook hostname must match {ALERTMANAGER_ALLOWED_HOSTS_ENV}")
    if len(set(secret_values.values())) != len(secret_values):
        raise ValueError("API, metrics, and Alertmanager bearer credentials must all differ")

    worker_tls_min_validity = (
        _worker_tls_min_validity_seconds(env)
        if env.get(WORKER_MTLS_OVERLAY_ENV, "").strip()
        else None
    )
    _validate_worker_mtls(env)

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

    defaults = {
        "WORLDOS_EGRESS_NETWORK": "worldos-worker-egress",
        "WORLDOS_ALERT_EGRESS_NETWORK": "worldos-alert-egress",
        "WORLDOS_FRONTEND_NETWORK": "worldos-frontend-ingress",
    }
    names = [env.get(variable, defaults[variable]).strip() for variable in NETWORK_VARS]
    if len(set(names)) != len(names) or any(not NETWORK_NAME.fullmatch(name) for name in names):
        raise ValueError("worker, alert, and frontend networks must have distinct valid Docker network names")
    networks = [network_inspector(name) for name in names]
    compose_model = compose_inspector(env, images)
    repository_root = Path(__file__).resolve().parents[2]
    worker_tls_monitoring = {
        "configuration_status": "CONFIGURED_UNVERIFIED" if worker_tls_min_validity is not None else "NOT_CONFIGURED",
        "runtime_state": "UNKNOWN",
        **{
            field: hashlib.sha256((repository_root / source).read_bytes()).hexdigest()
            for field, source in WORKER_TLS_MONITORING_SOURCES.items()
        },
        "monitored_bundles": WORKER_TLS_MONITORED_BUNDLES,
        "alert_names": WORKER_TLS_ALERT_NAMES,
    }
    alertmanager_policy = {
        "configuration_status": "CONFIGURED_UNVERIFIED",
        "runtime_state": "UNKNOWN",
        **{
            field: hashlib.sha256((repository_root / source).read_bytes()).hexdigest()
            for field, source in ALERTMANAGER_POLICY_SOURCES.items()
        },
        "reference_receiver": ALERTMANAGER_REFERENCE_RECEIVER,
        "acceptance_delivery": "SYNTHETIC_TEST_RECEIVER",
        "allowlist_status": "HOSTNAME_MATCHED",
        "allowlisted_host_count": len(allowed_alertmanager_hosts),
        "normalized_allowlist_sha256": hashlib.sha256(",".join(allowed_alertmanager_hosts).encode()).hexdigest(),
        "destination_state": "UNKNOWN",
    }
    return {
        "schema_version": 7,
        "decision": "PASS",
        "checked_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "scope": "local secret and endpoint configuration, Docker network existence, resolved Compose topology, and configured local Prometheus retention; does not verify image signatures, Docker host identity, OIDC provider behavior, off-host retention, or destination allowlists",
        "images": {name: {"reference": images[name], "digest_pinned": True} for name in SERVICES},
        "secret_files": secrets,
        "worker_tls": {
            "minimum_certificate_validity_seconds": worker_tls_min_validity,
            "certificate_profile_check": "PASS" if worker_tls_min_validity is not None else "NOT_CONFIGURED",
        },
        "worker_tls_monitoring": worker_tls_monitoring,
        "alertmanager_policy": alertmanager_policy,
        "reviewer_oidc": {"issuer_https": True, "introspection_https": True},
        "browser_origin_count": browser_origin_count,
        "metrics_retention": {
            "status": "CONFIGURED_UNVERIFIED",
            "prometheus_retention_time": metrics_retention,
            "storage": "named_local_volume",
            "off_host_retention": "UNKNOWN",
        },
        "external_networks": networks,
        "resolved_compose_model": compose_model,
        "destination_allowlists": "UNKNOWN",
    }


def main(
    argv: list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    network_inspector: Callable[[str], dict[str, Any]] = _inspect_network,
    compose_inspector: Callable[[dict[str, str], dict[str, str]], dict[str, Any]] = _inspect_compose,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path, help="new private JSON report path")
    args = parser.parse_args(argv)
    try:
        report = validate_config(dict(os.environ) if env is None else env, network_inspector, compose_inspector)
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
