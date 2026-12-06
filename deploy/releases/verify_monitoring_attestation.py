#!/usr/bin/env python3
"""Verify a signed deployment monitoring-config attestation.

Signatures authenticate allowed-key possession and exact packet bytes, not the
truth of a deployment/runtime observation or the signing principal's role.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable

MAX_PACKET_BYTES = 256 * 1024
MAX_CONFIG_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 5 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
UTC_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
SIGNATURE_NAMESPACE = "worldos-monitoring-deployment-v1"
CONFIG_NAMES = ("prometheus_config", "alert_rules", "alertmanager_config")
FIELDS = {
    "schema_version", "decision", "attestation_id", "observed_utc", "valid_from_utc",
    "valid_until_utc", "deployment", "signer", "configs",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("JSON contains duplicate keys")
        out[key] = value
    return out


def _load_json(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not unambiguous UTF-8 JSON") from exc


def _time(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not UTC_RE.fullmatch(value):
        raise ValueError(f"{label} must be a UTC RFC 3339 timestamp ending in Z")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError(f"{label} is invalid") from exc


def _safe_file(root: Path, relative: Any) -> Path:
    if not isinstance(relative, str) or not relative:
        raise ValueError("config evidence path must be a non-empty relative path")
    rel = PurePosixPath(relative)
    if rel.is_absolute() or ".." in rel.parts or "\\" in relative:
        raise ValueError("config evidence path must stay beneath evidence root")
    cursor = root
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("config evidence path must not traverse symlinks")
    path = cursor.resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("config evidence must be a regular file beneath evidence root")
    return path


def validate_attestation(packet: Any, evidence_root: str | Path) -> dict[str, Any]:
    root = Path(evidence_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("evidence root must be a directory")
    if not isinstance(packet, dict) or set(packet) != FIELDS:
        raise ValueError("monitoring attestation fields do not match schema version 1")
    if packet["schema_version"] != 1 or isinstance(packet["schema_version"], bool):
        raise ValueError("monitoring attestation schema_version must equal 1")
    if not isinstance(packet["attestation_id"], str) or not ID_RE.fullmatch(packet["attestation_id"]):
        raise ValueError("monitoring attestation_id is invalid")
    if not isinstance(packet["decision"], str) or packet["decision"] not in {"PASS", "NOT_RUN", "HOLD"}:
        raise ValueError("monitoring attestation decision must be PASS, NOT_RUN, or HOLD")
    if packet["decision"] != "PASS":
        return {"schema_version": 1, "attestation_id": packet["attestation_id"],
                "decision": packet["decision"], "checks_valid": True,
                "signature_verified": False, "assertions_authenticated": False,
                "config_files_verified": 0,
                "scope": "not a production monitoring configuration attestation"}

    observed = _time(packet["observed_utc"], "observed_utc")
    valid_from = _time(packet["valid_from_utc"], "valid_from_utc")
    valid_until = _time(packet["valid_until_utc"], "valid_until_utc")
    if valid_from > observed or observed > valid_until or valid_until <= valid_from:
        raise ValueError("attestation observation must fall inside an ordered validity window")
    if (valid_until - valid_from).total_seconds() > 90 * 86400:
        raise ValueError("monitoring attestation validity window must not exceed 90 days")

    deployment = packet["deployment"]
    if not isinstance(deployment, dict) or set(deployment) != {
        "deployment_ref", "source_commit", "image_digest",
    }:
        raise ValueError("monitoring attestation deployment fields are invalid")
    if (not isinstance(deployment["deployment_ref"], str)
            or not deployment["deployment_ref"].strip()):
        raise ValueError("deployment_ref must be non-empty")
    if not isinstance(deployment["source_commit"], str) or not COMMIT_RE.fullmatch(deployment["source_commit"]):
        raise ValueError("source_commit must be a full lowercase Git SHA")
    if not isinstance(deployment["image_digest"], str) or not IMAGE_RE.fullmatch(deployment["image_digest"]):
        raise ValueError("image_digest must be sha256-pinned")

    signer = packet["signer"]
    if not isinstance(signer, dict) or set(signer) != {"principal", "role"}:
        raise ValueError("monitoring attestation signer fields are invalid")
    principal = signer["principal"]
    if not isinstance(principal, str) or not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("monitoring attestation signer principal is invalid")
    if signer["role"] != "deployment_monitoring_attestor":
        raise ValueError("signer role must be deployment_monitoring_attestor")

    configs = packet["configs"]
    if not isinstance(configs, dict) or set(configs) != set(CONFIG_NAMES):
        raise ValueError("monitoring configs must include exactly Prometheus, alert rules, and Alertmanager")
    digests: dict[str, str] = {}
    total = 0
    for name in CONFIG_NAMES:
        item = configs[name]
        if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
            raise ValueError(f"{name} evidence must contain path and sha256 only")
        digest = item["sha256"]
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise ValueError(f"{name}.sha256 must be a lowercase SHA-256")
        path = _safe_file(root, item["path"])
        size = path.stat().st_size
        if size == 0:
            raise ValueError(f"{name} evidence must not be empty")
        if size > MAX_CONFIG_BYTES:
            raise ValueError(f"{name} evidence exceeds 2 MiB")
        total += size
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} bytes do not match the declared config digest")
        digests[name] = digest
    if total > MAX_TOTAL_BYTES:
        raise ValueError("monitoring config evidence exceeds 5 MiB total")

    return {
        "schema_version": 1, "attestation_id": packet["attestation_id"],
        "decision": "PASS", "checks_valid": True,
        "deployment_ref": deployment["deployment_ref"],
        "source_commit": deployment["source_commit"], "image_digest": deployment["image_digest"],
        "prometheus_config_sha256": digests["prometheus_config"],
        "alert_rules_sha256": digests["alert_rules"],
        "alertmanager_config_sha256": digests["alertmanager_config"],
        "observed_utc": packet["observed_utc"], "valid_from_utc": packet["valid_from_utc"],
        "valid_until_utc": packet["valid_until_utc"], "config_files_verified": len(CONFIG_NAMES),
        "evidence_bytes_verified": total, "signer_principal": principal,
        "signer_role_asserted": signer["role"], "signature_verified": False,
        "assertions_authenticated": False,
        "scope": "exact staged config bytes and signed deployment declarations; signature proves allowed-key possession only, not runtime origin, deployment state, principal identity, or role qualification",
    }


def verify_attestation(packet_path: Path, evidence_root: Path, signature: Path,
                       allowed_signers: Path, principal: str,
                       *, runner: Callable[..., Any] = subprocess.run) -> tuple[dict[str, Any], str]:
    if packet_path.is_symlink() or not packet_path.is_file() or packet_path.stat().st_size > MAX_PACKET_BYTES:
        raise ValueError("monitoring attestation packet must be a regular file no larger than 256 KiB")
    raw = packet_path.read_bytes()
    packet = _load_json(raw, "monitoring attestation packet")
    report = validate_attestation(packet, evidence_root)
    record_digest = hashlib.sha256(raw).hexdigest()
    report["record_sha256"] = record_digest
    if packet["decision"] == "PASS":
        if packet["signer"]["principal"] != principal:
            raise ValueError("monitoring attestation signer does not match the expected principal")
        if signature.is_symlink() or not signature.is_file():
            raise ValueError("monitoring attestation signature must be a regular file")
        if allowed_signers.is_symlink() or not allowed_signers.is_file():
            raise ValueError("monitoring allowed-signers must be a regular file")
        try:
            result = runner(["ssh-keygen", "-Y", "verify", "-f", str(allowed_signers.resolve()),
                             "-I", principal, "-n", SIGNATURE_NAMESPACE, "-s", str(signature.resolve())],
                            check=False, capture_output=True, input=raw, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"monitoring signature verification failed: {type(exc).__name__}") from exc
        if result.returncode:
            raise ValueError("monitoring attestation signature verification failed")
        report["signature_verified"] = True
    return report, record_digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--signature", type=Path)
    parser.add_argument("--allowed-signers", type=Path)
    parser.add_argument("--principal")
    parser.add_argument("--report-out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.packet.is_symlink() or not args.packet.is_file() or args.packet.stat().st_size > MAX_PACKET_BYTES:
            raise ValueError("monitoring attestation packet must be a regular file no larger than 256 KiB")
        packet = _load_json(args.packet.read_bytes(), "monitoring attestation packet")
        if isinstance(packet, dict) and packet.get("decision") == "PASS" and any(
            value is None for value in (args.signature, args.allowed_signers, args.principal)
        ):
            raise ValueError("PASS requires signature, allowed-signers, and expected principal")
        report, _ = verify_attestation(
            args.packet, args.evidence_root, args.signature, args.allowed_signers,
            args.principal,  # type: ignore[arg-type]
        )
        payload = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        fd = os.open(args.report_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"OK: monitoring attestation checks valid; decision={report['decision']}; assertions_authenticated=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
