#!/usr/bin/env python3
"""Verify a signed runtime monitoring observation packet.

The signature proves allowlisted key possession and exact packet bytes only.
It does not authenticate the observer's identity, role, runtime source, or
the truth of the reported process state.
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
from pathlib import Path
from typing import Any, Callable

MAX_PACKET_BYTES = 256 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
UTC_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
SIGNATURE_NAMESPACE = "worldos-monitoring-runtime-observation-v1"
FIELDS = {"schema_version", "decision", "observation_id", "observed_from_utc",
          "observed_until_utc", "deployment", "observer", "components"}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON contains duplicate keys")
        result[key] = value
    return result


def _load(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("runtime observation is not unambiguous UTF-8 JSON") from exc


def _time(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not UTC_RE.fullmatch(value):
        raise ValueError(f"{label} must be a UTC RFC 3339 timestamp ending in Z")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError(f"{label} is invalid") from exc


def validate_observation(packet: Any, monitoring_attestation: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(packet, dict) or set(packet) != FIELDS:
        raise ValueError("runtime observation fields do not match schema version 1")
    if packet["schema_version"] != 1 or isinstance(packet["schema_version"], bool):
        raise ValueError("runtime observation schema_version must equal 1")
    if not isinstance(packet["observation_id"], str) or not ID_RE.fullmatch(packet["observation_id"]):
        raise ValueError("observation_id is invalid")
    decision = packet["decision"]
    if decision not in {"PASS", "NOT_RUN", "HOLD"}:
        raise ValueError("runtime observation decision must be PASS, NOT_RUN, or HOLD")
    if decision != "PASS":
        return {"schema_version": 1, "observation_id": packet["observation_id"],
                "decision": decision, "checks_valid": True, "signature_verified": False,
                "assertions_authenticated": False, "components_verified": 0,
                "scope": "no production runtime observation asserted"}

    start, end = (_time(packet[key], key) for key in ("observed_from_utc", "observed_until_utc"))
    if start > end or (end - start).total_seconds() > 24 * 3600:
        raise ValueError("runtime observation window must be ordered and no longer than 24 hours")
    deployment = packet["deployment"]
    if not isinstance(deployment, dict) or set(deployment) != {
            "deployment_ref", "source_commit", "image_digest", "monitoring_attestation_sha256"}:
        raise ValueError("runtime observation deployment fields are invalid")
    if not isinstance(deployment["deployment_ref"], str) or not deployment["deployment_ref"].strip():
        raise ValueError("deployment_ref must be non-empty")
    if not isinstance(deployment["source_commit"], str) or not COMMIT_RE.fullmatch(deployment["source_commit"]):
        raise ValueError("source_commit must be a full lowercase Git SHA")
    if not isinstance(deployment["image_digest"], str) or not IMAGE_RE.fullmatch(deployment["image_digest"]):
        raise ValueError("image_digest must be sha256-pinned")
    if not isinstance(deployment["monitoring_attestation_sha256"], str) or not SHA256_RE.fullmatch(deployment["monitoring_attestation_sha256"]):
        raise ValueError("monitoring_attestation_sha256 must be a lowercase SHA-256")

    observer = packet["observer"]
    if not isinstance(observer, dict) or set(observer) != {"principal", "role"}:
        raise ValueError("observer fields are invalid")
    if not isinstance(observer["principal"], str) or not PRINCIPAL_RE.fullmatch(observer["principal"]):
        raise ValueError("observer principal is invalid")
    if observer["role"] != "independent_runtime_monitoring_observer":
        raise ValueError("observer role must be independent_runtime_monitoring_observer")

    components = packet["components"]
    if not isinstance(components, dict) or set(components) != {"prometheus", "alert_rules", "alertmanager"}:
        raise ValueError("runtime components must include exactly Prometheus, alert rules, and Alertmanager")
    verified: dict[str, dict[str, str]] = {}
    for name, expected in (("prometheus", "prometheus_config_sha256"),
                           ("alert_rules", "alert_rules_sha256"),
                           ("alertmanager", "alertmanager_config_sha256")):
        item = components[name]
        if not isinstance(item, dict) or set(item) != {"source_ref", "loaded_config_sha256"}:
            raise ValueError(f"{name} runtime observation fields are invalid")
        ref, digest = item["source_ref"], item["loaded_config_sha256"]
        if (not isinstance(ref, str) or not ref.startswith("evidence://")
                or len(ref) > 512 or len(ref) <= len("evidence://") or ref.endswith("/")):
            raise ValueError(f"{name}.source_ref must be a bounded evidence:// reference")
        if any(ord(char) < 32 for char in ref):
            raise ValueError(f"{name}.source_ref contains control characters")
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise ValueError(f"{name}.loaded_config_sha256 must be a lowercase SHA-256")
        if monitoring_attestation is not None:
            if (monitoring_attestation.get("signature_verified") is not True
                    or monitoring_attestation.get("decision") != "PASS"
                    or monitoring_attestation.get("assertions_authenticated") is not False):
                raise ValueError("runtime observation requires a signature-verified monitoring attestation report")
            expected_digest = monitoring_attestation.get(expected)
            if digest != expected_digest:
                raise ValueError(f"{name} loaded config digest does not match the signed monitoring attestation")
        verified[name] = {"source_ref": ref, "loaded_config_sha256": digest}
    return {"schema_version": 1, "observation_id": packet["observation_id"],
            "decision": "PASS", "checks_valid": True,
            "deployment_ref": deployment["deployment_ref"],
            "source_commit": deployment["source_commit"], "image_digest": deployment["image_digest"],
            "monitoring_attestation_sha256": deployment["monitoring_attestation_sha256"],
            "observed_from_utc": packet["observed_from_utc"],
            "observed_until_utc": packet["observed_until_utc"],
            "observer_principal": observer["principal"], "observer_role_asserted": observer["role"],
            "components": verified, "components_verified": 3,
            "signature_verified": False, "assertions_authenticated": False,
            "scope": "signed observer declaration of runtime config hashes and source references; signature proves allowlisted key possession only, not runtime source truth, identity, or role qualification"}


def verify_observation(packet_path: Path, signature: Path, allowed_signers: Path,
                       monitoring_attestation_report: Path,
                       principal: str, *, runner: Callable[..., Any] = subprocess.run) -> tuple[dict[str, Any], str]:
    if packet_path.is_symlink() or not packet_path.is_file() or packet_path.stat().st_size > MAX_PACKET_BYTES:
        raise ValueError("runtime observation packet must be a regular file no larger than 256 KiB")
    raw = packet_path.read_bytes()
    packet = _load(raw)
    if (monitoring_attestation_report.is_symlink() or not monitoring_attestation_report.is_file()
            or monitoring_attestation_report.stat().st_size > MAX_PACKET_BYTES):
        raise ValueError("monitoring attestation report must be a regular file no larger than 256 KiB")
    attestation = _load(monitoring_attestation_report.read_bytes())
    report = validate_observation(packet)
    digest = hashlib.sha256(raw).hexdigest()
    if packet["decision"] == "PASS":
        if not isinstance(attestation, dict):
            raise ValueError("monitoring attestation report must be a JSON object")
        if packet["observer"]["principal"] != principal:
            raise ValueError("runtime observer does not match the expected principal")
        if signature.is_symlink() or not signature.is_file():
            raise ValueError("runtime observation signature must be a regular file")
        if allowed_signers.is_symlink() or not allowed_signers.is_file():
            raise ValueError("runtime allowed-signers must be a regular file")
        try:
            result = runner(["ssh-keygen", "-Y", "verify", "-f", str(allowed_signers.resolve()),
                             "-I", principal, "-n", SIGNATURE_NAMESPACE, "-s", str(signature.resolve())],
                            check=False, capture_output=True, input=raw, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"runtime observation signature verification could not complete: {type(exc).__name__}") from exc
        if result.returncode != 0:
            raise ValueError("runtime observation signature verification failed")
    report = validate_observation(packet, attestation if packet["decision"] == "PASS" else None)
    report["record_sha256"] = digest
    if packet["decision"] == "PASS":
        if packet["deployment"].get("monitoring_attestation_sha256") != attestation.get("record_sha256"):
            raise ValueError("runtime observation does not bind the exact signed monitoring attestation")
        for key in ("deployment_ref", "source_commit", "image_digest"):
            if packet["deployment"].get(key) != attestation.get(key):
                raise ValueError(f"runtime observation {key} does not match monitoring attestation")
        report["signature_verified"] = True
        report["signer_principal"] = principal
    return report, digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("--signature", type=Path, required=True)
    parser.add_argument("--monitoring-attestation-report", type=Path, required=True)
    parser.add_argument("--allowed-signers", type=Path, required=True)
    parser.add_argument("--principal", required=True)
    parser.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report, _ = verify_observation(args.record, args.signature, args.allowed_signers,
                                       args.monitoring_attestation_report, args.principal)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(args.report_out, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(report, output, sort_keys=True, indent=2)
            output.write("\n")
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
