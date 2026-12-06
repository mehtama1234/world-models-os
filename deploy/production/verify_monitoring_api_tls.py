#!/usr/bin/env python3
"""Preflight operator-managed mTLS for the Prometheus and Alertmanager APIs.

This validates protected inputs, the exact repository web-config profiles, and
server certificate chains. It does not authenticate a running service or
establish the client CA's deployment ownership.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_FILE_BYTES = 2 * 1024 * 1024
CERT_PATTERN = re.compile(rb"-----BEGIN CERTIFICATE-----\s+.*?-----END CERTIFICATE-----", re.DOTALL)
INPUTS = {
    "prometheus_web_config": "WORLDOS_PROMETHEUS_WEB_CONFIG_SOURCE",
    "prometheus_server_cert": "WORLDOS_PROMETHEUS_SERVER_CERT_SOURCE",
    "prometheus_server_key": "WORLDOS_PROMETHEUS_SERVER_KEY_SOURCE",
    "prometheus_mtls_config": "WORLDOS_PROMETHEUS_MTLS_CONFIG_SOURCE",
    "prometheus_alertmanager_client_cert": "WORLDOS_PROMETHEUS_ALERTMANAGER_CLIENT_CERT_SOURCE",
    "prometheus_alertmanager_client_key": "WORLDOS_PROMETHEUS_ALERTMANAGER_CLIENT_KEY_SOURCE",
    "alertmanager_web_config": "WORLDOS_ALERTMANAGER_WEB_CONFIG_SOURCE",
    "alertmanager_server_cert": "WORLDOS_ALERTMANAGER_SERVER_CERT_SOURCE",
    "alertmanager_server_key": "WORLDOS_ALERTMANAGER_SERVER_KEY_SOURCE",
    "monitoring_client_ca": "WORLDOS_MONITORING_CLIENT_CA_SOURCE",
    "monitoring_server_ca": "WORLDOS_MONITORING_SERVER_CA_SOURCE",
}
SERVICE_NAMES = {"prometheus": "prometheus", "alertmanager": "alertmanager"}
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_DIGEST_RE = re.compile(r"@(?P<digest>sha256:[0-9a-f]{64})$")


def _protected_file(env: dict[str, str], variable: str) -> Path:
    raw = env.get(variable, "").strip()
    if not raw:
        raise ValueError(f"{variable} is required")
    path = Path(raw)
    if not path.is_absolute():
        raise ValueError(f"{variable} must be an absolute path")
    try:
        info = path.lstat()
        parent = path.parent.lstat()
    except OSError as exc:
        raise ValueError(f"{variable} must point to an existing protected file") from exc
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise ValueError(f"{variable} must point to a regular non-symlink file")
    if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode):
        raise ValueError(f"{variable} parent must be a real directory")
    if stat.S_IMODE(parent.st_mode) & 0o077:
        raise ValueError(f"{variable} parent directory must have mode 0700 or stricter")
    if info.st_size <= 0 or info.st_size > MAX_FILE_BYTES:
        raise ValueError(f"{variable} must be non-empty and no larger than 2 MiB")
    if stat.S_IMODE(info.st_mode) & 0o022 or not stat.S_IMODE(info.st_mode) & 0o004:
        raise ValueError(f"{variable} must be container-readable and not group/world-writable")
    return path


def _certificates(path: Path, variable: str) -> list[bytes]:
    raw = path.read_bytes()
    try:
        raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{variable} must contain PEM certificates only") from exc
    matches = list(CERT_PATTERN.finditer(raw))
    if not matches or raw[:matches[0].start()].strip() or raw[matches[-1].end():].strip():
        raise ValueError(f"{variable} must contain PEM certificates only")
    if any(raw[a.end():b.start()].strip() for a, b in zip(matches, matches[1:])):
        raise ValueError(f"{variable} contains unsupported data between certificates")
    return [match.group(0) + b"\n" for match in matches]


def _run_openssl(args: list[str], *, data: bytes | None = None) -> subprocess.CompletedProcess[str]:
    try:
        text_input = data.decode("ascii") if data is not None else None
        return subprocess.run(args, input=text_input, capture_output=True, text=True,
                              check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"OpenSSL certificate verification failed: {type(exc).__name__}") from exc


def _verify_server_identity(service: str, cert: Path, key: Path, ca: Path,
                            min_validity_seconds: int) -> str:
    chain = _certificates(cert, f"{service} server certificate")
    if len(chain) != 1:
        raise ValueError(f"{service} server cert file must contain one leaf; issue it directly from the configured CA")
    _certificates(ca, "monitoring server CA")
    try:
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=str(ca))
        context.load_cert_chain(certfile=str(cert), keyfile=str(key))
    except (OSError, ssl.SSLError) as exc:
        raise ValueError(f"{service} server certificate and private key are invalid or mismatched") from exc
    expiry = _run_openssl(["openssl", "x509", "-noout", "-checkend", str(min_validity_seconds)], data=chain[0])
    if expiry.returncode:
        raise ValueError(f"{service} server certificate expires before the required validity window")
    purpose = _run_openssl(["openssl", "x509", "-noout", "-purpose"], data=chain[0])
    if purpose.returncode or "SSL server : Yes" not in purpose.stdout.splitlines():
        raise ValueError(f"{service} certificate is not valid for TLS server authentication")
    hostname = SERVICE_NAMES[service]
    host = _run_openssl(["openssl", "x509", "-noout", "-checkhost", hostname], data=chain[0])
    if host.returncode:
        raise ValueError(f"{service} server certificate SAN must include {hostname}")
    verified = _run_openssl(["openssl", "verify", "-purpose", "sslserver", "-CAfile", str(ca), str(cert)])
    if verified.returncode:
        raise ValueError(f"{service} server certificate chain does not verify against the configured server CA")
    return hashlib.sha256(chain[0]).hexdigest()


def _verify_ca_bundle(certificates: list[bytes], label: str, min_validity_seconds: int) -> None:
    for certificate in certificates:
        expiry = _run_openssl(["openssl", "x509", "-noout", "-checkend", str(min_validity_seconds)],
                              data=certificate)
        constraints = _run_openssl(["openssl", "x509", "-noout", "-ext", "basicConstraints"],
                                   data=certificate)
        if expiry.returncode or constraints.returncode or "CA:TRUE" not in constraints.stdout:
            raise ValueError(f"{label} must contain CA certificates valid for the required window")


def _expected_web_config(service: str) -> bytes:
    return (
        "tls_server_config:\n"
        f"  cert_file: /run/secrets/worldos_{service}_server_cert\n"
        f"  key_file: /run/secrets/worldos_{service}_server_key\n"
        "  client_auth_type: RequireAndVerifyClientCert\n"
        "  client_ca_file: /run/secrets/worldos_monitoring_client_ca\n"
    ).encode("ascii")


def validate_config(env: dict[str, str], *, min_validity_seconds: int = 604800) -> dict[str, Any]:
    if not 60 <= min_validity_seconds <= 31536000:
        raise ValueError("minimum certificate validity must be from 60 seconds to one year")
    overlay_raw = env.get("WORLDOS_MONITORING_MTLS_OVERLAY_FILE", "").strip()
    if not overlay_raw:
        raise ValueError("WORLDOS_MONITORING_MTLS_OVERLAY_FILE is required")
    overlay = Path(overlay_raw)
    if not overlay.is_absolute() or overlay.is_symlink() or not overlay.is_file():
        raise ValueError("WORLDOS_MONITORING_MTLS_OVERLAY_FILE must be an absolute regular non-symlink file")
    reviewed_overlay = Path(__file__).with_name("compose.monitoring-mtls.yaml.example")
    if overlay.read_bytes() != reviewed_overlay.read_bytes():
        raise ValueError("WORLDOS_MONITORING_MTLS_OVERLAY_FILE must match the reviewed monitoring mTLS overlay exactly")
    deployment_ref = env.get("WORLDOS_DEPLOYMENT_REF", "").strip()
    source_commit = env.get("WORLDOS_SOURCE_COMMIT", "").strip()
    image_match = IMAGE_DIGEST_RE.search(env.get("WORLDOS_API_IMAGE", "").strip())
    if not deployment_ref:
        raise ValueError("WORLDOS_DEPLOYMENT_REF is required when monitoring mTLS is enabled")
    if not COMMIT_RE.fullmatch(source_commit):
        raise ValueError("WORLDOS_SOURCE_COMMIT must be a full lowercase Git commit SHA")
    if image_match is None:
        raise ValueError("WORLDOS_API_IMAGE must be an immutable digest-pinned image reference")
    files = {key: _protected_file(env, variable) for key, variable in INPUTS.items()}
    prometheus_template = Path(__file__).with_name("prometheus.mtls.yml.example")
    if files["prometheus_mtls_config"].read_bytes() != prometheus_template.read_bytes():
        raise ValueError("WORLDOS_PROMETHEUS_MTLS_CONFIG_SOURCE must match the reviewed Prometheus mTLS config exactly")
    for service, key in (("prometheus", "prometheus_web_config"),
                         ("alertmanager", "alertmanager_web_config")):
        template = Path(__file__).with_name(f"{service}-web.yml.example")
        if files[key].read_bytes() != _expected_web_config(service) or files[key].read_bytes() != template.read_bytes():
            raise ValueError(f"{INPUTS[key]} must match the reviewed {service} mTLS web config exactly")
    client_certs = _certificates(files["monitoring_client_ca"], INPUTS["monitoring_client_ca"])
    server_cas = _certificates(files["monitoring_server_ca"], INPUTS["monitoring_server_ca"])
    client_ca_digest = hashlib.sha256(files["monitoring_client_ca"].read_bytes()).hexdigest()
    server_ca_digest = hashlib.sha256(files["monitoring_server_ca"].read_bytes()).hexdigest()
    if client_ca_digest == server_ca_digest:
        raise ValueError("monitoring client and server CA bundles must be distinct trust roots")
    _verify_ca_bundle(client_certs, "monitoring client CA", min_validity_seconds)
    _verify_ca_bundle(server_cas, "monitoring server CA", min_validity_seconds)
    prometheus_client_fingerprint = _verify_client_identity(
        files["prometheus_alertmanager_client_cert"], files["prometheus_alertmanager_client_key"],
        files["monitoring_client_ca"], min_validity_seconds,
    )
    fingerprints = {
        service: _verify_server_identity(
            service, files[f"{service}_server_cert"], files[f"{service}_server_key"],
            files["monitoring_server_ca"], min_validity_seconds,
        ) for service in SERVICE_NAMES
    }
    # Compose resolves every source path and validates the overlay syntax before start.sh uses it.
    compose = Path(__file__).with_name("compose.yaml")
    try:
        resolved = subprocess.run(["docker", "compose", "--file", str(compose), "--file", str(overlay), "config", "--quiet"],
                                  capture_output=True, text=True, check=False, timeout=30, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Docker Compose could not validate the monitoring mTLS overlay: {type(exc).__name__}") from exc
    if resolved.returncode:
        raise ValueError("Docker Compose rejected the monitoring mTLS overlay or a configured secret source")
    return {
        "schema_version": 2, "decision": "PASS",
        "deployment": {"deployment_ref": deployment_ref, "source_commit": source_commit,
                       "image_digest": image_match.group("digest")},
        "reviewed_compose_overlay_sha256": hashlib.sha256(reviewed_overlay.read_bytes()).hexdigest(),
        "reviewed_config_sha256": {
            "prometheus_web_config": hashlib.sha256(files["prometheus_web_config"].read_bytes()).hexdigest(),
            "prometheus_mtls_config": hashlib.sha256(files["prometheus_mtls_config"].read_bytes()).hexdigest(),
            "alertmanager_web_config": hashlib.sha256(files["alertmanager_web_config"].read_bytes()).hexdigest(),
        },
        "checked_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "services": {service: {"server_certificate_sha256": fingerprints[service],
                                "server_name": service, "client_certificate_required": True}
                     for service in SERVICE_NAMES},
        "client_ca_certificate_count": len(client_certs),
        "server_ca_certificate_count": len(server_cas),
        "client_ca_bundle_sha256": client_ca_digest,
        "server_ca_bundle_sha256": server_ca_digest,
        "prometheus_alertmanager_client_certificate_sha256": prometheus_client_fingerprint,
        "minimum_certificate_validity_seconds": min_validity_seconds,
        "runtime_identity": "UNKNOWN", "assertions_authenticated": False,
        "scope": "protected TLS inputs, reviewed web config, certificate purpose/SAN/chain, and Compose syntax only; does not verify running endpoint identity, client issuance, trust-root ownership, or runtime state",
    }


def _verify_client_identity(cert: Path, key: Path, ca: Path, min_validity_seconds: int) -> str:
    chain = _certificates(cert, "Prometheus to Alertmanager client certificate")
    if len(chain) != 1:
        raise ValueError("Prometheus to Alertmanager client cert file must contain one leaf issued directly from the client CA")
    try:
        context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=str(ca))
        context.load_cert_chain(certfile=str(cert), keyfile=str(key))
    except (OSError, ssl.SSLError) as exc:
        raise ValueError("Prometheus to Alertmanager client certificate and key are invalid or mismatched") from exc
    leaf = chain[0]
    expiry = _run_openssl(["openssl", "x509", "-noout", "-checkend", str(min_validity_seconds)], data=leaf)
    purpose = _run_openssl(["openssl", "x509", "-noout", "-purpose"], data=leaf)
    if expiry.returncode or purpose.returncode or "SSL client : Yes" not in purpose.stdout.splitlines():
        raise ValueError("Prometheus to Alertmanager certificate must be a valid TLS client certificate")
    verified = _run_openssl(["openssl", "verify", "-purpose", "sslclient", "-CAfile", str(ca), str(cert)])
    if verified.returncode:
        raise ValueError("Prometheus to Alertmanager client chain does not verify against the configured client CA")
    return hashlib.sha256(leaf).hexdigest()


def main(argv: list[str] | None = None, *, env: dict[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--minimum-validity-seconds", type=int, default=604800)
    args = parser.parse_args(argv)
    try:
        report = validate_config(dict(os.environ) if env is None else env,
                                 min_validity_seconds=args.minimum_validity_seconds)
        raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        fd = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
