#!/usr/bin/env python3
"""Verify a signed, staged operator packet for production alert delivery.

Signature verification establishes possession of allowed signing keys and exact
packet-byte binding only. It does not authenticate deployment facts, destination
ownership, reviewer qualification, or the truth of the supplied receipts.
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

MAX_PACKET_BYTES = 1024 * 1024
MAX_RECEIPT_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 10 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
UTC_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
ALERTS = {
    "WorldOSWorkerTLSMaterialChanged",
    "WorldOSWorkerTLSCertificateMonitorUnavailable",
    "WorldOSWorkerTLSCertificateRenewalRequired",
}
SIGNATURE_NAMESPACE = "worldos-production-alert-delivery-v1"
RECORD_FIELDS = {
    "schema_version", "record_id", "decision", "observed_utc", "environment",
    "deployment", "destination", "retention", "window", "deliveries", "review",
}
RECEIPT_FIELDS = {
    "schema_version", "event_id", "alert_name", "status", "destination_ref",
    "deployment_ref", "source_commit", "prometheus_config_sha256", "alert_rules_sha256",
    "alertmanager_config_sha256", "rule_name", "rule_evaluation_ref", "evaluated_utc",
    "delivered_utc", "delivery_result",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("JSON contains duplicate keys")
        out[key] = value
    return out


def _json(raw: bytes, label: str) -> Any:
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


def _text(value: Any, label: str, maximum: int = 512) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{label} must be a non-empty bounded string")
    return value


def _safe_file(root: Path, relative: Any) -> Path:
    if not isinstance(relative, str) or not relative:
        raise ValueError("receipt path must be a non-empty relative path")
    rel = PurePosixPath(relative)
    if rel.is_absolute() or ".." in rel.parts or "\\" in relative:
        raise ValueError("receipt path must stay beneath evidence root")
    cursor = root
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("receipt path must not traverse symlinks")
    path = cursor.resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("receipt must be a regular file beneath evidence root")
    return path


def validate_packet(record: Any, evidence_root: str | Path) -> dict[str, Any]:
    """Validate a production delivery packet and its exact staged receipts."""
    root = Path(evidence_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("evidence root must be a directory")
    if not isinstance(record, dict) or set(record) != RECORD_FIELDS:
        raise ValueError("alert delivery packet fields do not match schema version 1")
    if record["schema_version"] != 1 or isinstance(record["schema_version"], bool):
        raise ValueError("alert delivery schema_version must equal 1")
    if not isinstance(record["record_id"], str) or not ID_RE.fullmatch(record["record_id"]):
        raise ValueError("alert delivery record_id is invalid")
    if not isinstance(record["decision"], str) or record["decision"] not in {"PASS", "NOT_RUN", "HOLD"}:
        raise ValueError("alert delivery decision must be PASS, NOT_RUN, or HOLD")
    if record["decision"] != "PASS":
        return {"schema_version": 1, "record_id": record["record_id"],
                "decision": record["decision"], "checks_valid": True,
                "signature_verified": False, "assertions_authenticated": False,
                "evidence_files_verified": 0,
                "scope": "not a production alert delivery acceptance"}

    observed = _time(record["observed_utc"], "observed_utc")
    if record["environment"] != "production":
        raise ValueError("alert delivery packet environment must be declared production")
    deployment = record["deployment"]
    if not isinstance(deployment, dict) or set(deployment) != {
        "deployment_ref", "source_commit", "image_digest", "prometheus_config_sha256",
        "alert_rules_sha256", "alertmanager_config_sha256", "monitoring_attestation_packet_sha256",
    }:
        raise ValueError("deployment fields are invalid")
    deployment_ref = _text(deployment["deployment_ref"], "deployment_ref")
    source_commit = deployment["source_commit"]
    image_digest = deployment["image_digest"]
    if not isinstance(source_commit, str) or not COMMIT_RE.fullmatch(source_commit):
        raise ValueError("deployment.source_commit must be a full lowercase Git SHA")
    if not isinstance(image_digest, str) or not IMAGE_RE.fullmatch(image_digest):
        raise ValueError("deployment.image_digest must be sha256-pinned")
    for field in ("prometheus_config_sha256", "alert_rules_sha256", "alertmanager_config_sha256"):
        if not isinstance(deployment[field], str) or not SHA256_RE.fullmatch(deployment[field]):
            raise ValueError(f"deployment.{field} must be a lowercase SHA-256")
    if (not isinstance(deployment["monitoring_attestation_packet_sha256"], str)
            or not SHA256_RE.fullmatch(deployment["monitoring_attestation_packet_sha256"])):
        raise ValueError("deployment.monitoring_attestation_packet_sha256 must be a lowercase SHA-256")

    destination = record["destination"]
    if not isinstance(destination, dict) or set(destination) != {"destination_ref", "authorization_policy_ref"}:
        raise ValueError("destination fields are invalid")
    destination_ref = _text(destination["destination_ref"], "destination_ref")
    _text(destination["authorization_policy_ref"], "destination.authorization_policy_ref")

    retention = record["retention"]
    if not isinstance(retention, dict) or set(retention) != {
        "policy_ref", "evidence_store_ref", "retain_until_utc", "telemetry_packet_sha256",
        "telemetry_object_version_ref",
    }:
        raise ValueError("alert evidence retention fields are invalid")
    _text(retention["policy_ref"], "retention.policy_ref")
    _text(retention["evidence_store_ref"], "retention.evidence_store_ref")
    retain_until = _time(retention["retain_until_utc"], "retention.retain_until_utc")
    if retain_until <= observed:
        raise ValueError("alert evidence retention must extend beyond observed_utc")
    if (not isinstance(retention["telemetry_packet_sha256"], str)
            or not SHA256_RE.fullmatch(retention["telemetry_packet_sha256"])):
        raise ValueError("retention.telemetry_packet_sha256 must be a lowercase SHA-256")
    _text(retention["telemetry_object_version_ref"], "retention.telemetry_object_version_ref")

    window = record["window"]
    if not isinstance(window, dict) or set(window) != {"start_utc", "end_utc"}:
        raise ValueError("delivery window fields are invalid")
    start, end = _time(window["start_utc"], "window.start_utc"), _time(window["end_utc"], "window.end_utc")
    if not start < end <= observed:
        raise ValueError("delivery window must be ordered and end no later than observed_utc")

    deliveries = record["deliveries"]
    if not isinstance(deliveries, list) or not deliveries or len(deliveries) > 10000:
        raise ValueError("PASS requires 1 to 10000 redacted delivery receipts")
    event_ids: set[str] = set()
    receipt_digests: set[str] = set()
    total_bytes = 0
    for item in deliveries:
        if not isinstance(item, dict) or set(item) != {
            "event_id", "alert_name", "status", "evaluated_utc", "rule_evaluation_ref",
            "delivered_utc", "receipt_path", "receipt_sha256",
        }:
            raise ValueError("delivery entries must contain only normalized redacted fields")
        event_id = item["event_id"]
        if not isinstance(event_id, str) or not ID_RE.fullmatch(event_id) or event_id in event_ids:
            raise ValueError("delivery event IDs must be valid and unique")
        event_ids.add(event_id)
        if item["alert_name"] not in ALERTS or item["status"] not in {"firing", "resolved"}:
            raise ValueError("delivery alert name or status is unsupported")
        delivered = _time(item["delivered_utc"], "delivery.delivered_utc")
        if not start <= delivered <= end:
            raise ValueError("delivery timestamp falls outside the declared window")
        evaluated = _time(item["evaluated_utc"], "delivery.evaluated_utc")
        if not start <= evaluated <= delivered:
            raise ValueError("rule evaluation timestamp must precede delivery inside the declared window")
        evaluation_ref = _text(item["rule_evaluation_ref"], "delivery.rule_evaluation_ref")
        if not evaluation_ref.startswith("evidence://"):
            raise ValueError("rule_evaluation_ref must be an opaque governed evidence:// reference")
        digest = item["receipt_sha256"]
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest) or digest in receipt_digests:
            raise ValueError("receipt digests must be unique lowercase SHA-256 values")
        receipt_digests.add(digest)
        path = _safe_file(root, item["receipt_path"])
        size = path.stat().st_size
        if size > MAX_RECEIPT_BYTES:
            raise ValueError("receipt exceeds 1 MiB")
        total_bytes += size
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("receipt bytes do not match declared SHA-256")
        receipt = _json(raw, "delivery receipt")
        if not isinstance(receipt, dict) or set(receipt) != RECEIPT_FIELDS:
            raise ValueError("receipt fields are invalid or contain unapproved data")
        expected = {
            "schema_version": 1, "event_id": event_id, "alert_name": item["alert_name"],
            "status": item["status"], "destination_ref": destination_ref,
            "deployment_ref": deployment_ref, "source_commit": source_commit,
            "prometheus_config_sha256": deployment["prometheus_config_sha256"],
            "alert_rules_sha256": deployment["alert_rules_sha256"],
            "alertmanager_config_sha256": deployment["alertmanager_config_sha256"],
            "rule_name": item["alert_name"], "rule_evaluation_ref": evaluation_ref,
            "evaluated_utc": item["evaluated_utc"],
            "delivered_utc": item["delivered_utc"], "delivery_result": "accepted",
        }
        if (receipt != expected or isinstance(receipt.get("schema_version"), bool)
                or not isinstance(receipt.get("schema_version"), int)):
            raise ValueError("receipt does not match normalized event, destination, and deployment binding")
    if total_bytes > MAX_TOTAL_BYTES:
        raise ValueError("total receipt evidence exceeds 10 MiB")

    review = record["review"]
    if not isinstance(review, dict) or set(review) != {
        "operator_principal", "independent_reviewer_principal", "reviewed_utc", "review_status",
    }:
        raise ValueError("review fields are invalid")
    operator = review["operator_principal"]
    reviewer = review["independent_reviewer_principal"]
    if (not isinstance(operator, str) or not PRINCIPAL_RE.fullmatch(operator)
            or not isinstance(reviewer, str) or not PRINCIPAL_RE.fullmatch(reviewer)
            or operator == reviewer):
        raise ValueError("operator and independent reviewer principals must be valid and distinct")
    reviewed = _time(review["reviewed_utc"], "review.reviewed_utc")
    if reviewed < end or reviewed > observed or review["review_status"] != "OPERATOR_REPORTED_UNVERIFIED":
        raise ValueError("review must follow delivery and preserve OPERATOR_REPORTED_UNVERIFIED")
    return {
        "schema_version": 1, "record_id": record["record_id"], "decision": "PASS",
        "checks_valid": True, "packet_sha256": None,
        "deployment_ref": deployment_ref, "source_commit": source_commit,
        "image_digest": image_digest, "destination_ref": destination_ref,
        "prometheus_config_sha256": deployment["prometheus_config_sha256"],
        "alert_rules_sha256": deployment["alert_rules_sha256"],
        "alertmanager_config_sha256": deployment["alertmanager_config_sha256"],
        "monitoring_attestation_packet_sha256": deployment["monitoring_attestation_packet_sha256"],
        "retention": {
            "policy_ref": retention["policy_ref"],
            "evidence_store_ref": retention["evidence_store_ref"],
            "retain_until_utc": retention["retain_until_utc"],
            "telemetry_packet_sha256": retention["telemetry_packet_sha256"],
            "telemetry_object_version_ref": retention["telemetry_object_version_ref"],
        },
        "window_start_utc": window["start_utc"], "window_end_utc": window["end_utc"],
        "delivery_count": len(deliveries), "evidence_files_verified": len(deliveries),
        "rule_evaluation_refs_verified": len(deliveries),
        "evidence_bytes_verified": total_bytes, "operator_principal": operator,
        "independent_reviewer_principal": reviewer,
        "reviewed_utc": review["reviewed_utc"], "review_assertions_authenticated": False,
        "signature_verified": False, "signer_principals": [],
        "rule_evaluation_assertions_authenticated": False, "assertions_authenticated": False,
        "scope": "packet structure, exact staged redacted receipt bytes, and declared rule/config bindings; signatures prove key possession and packet binding only, not deployment facts, Prometheus evaluation origin, destination ownership, delivery truth, or reviewer qualification",
    }


def verify_signature(raw: bytes, signature: str | Path, allowed_signers: str | Path,
                     principal: str, namespace: str,
                     runner: Callable[..., Any] = subprocess.run) -> None:
    signature_path, signers_path = Path(signature), Path(allowed_signers)
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("signature principal is invalid")
    if signature_path.is_symlink() or not signature_path.is_file():
        raise ValueError("signature must be a regular non-symlink file")
    if signers_path.is_symlink() or not signers_path.is_file():
        raise ValueError("allowed-signers must be a regular non-symlink file")
    try:
        result = runner(["ssh-keygen", "-Y", "verify", "-f", str(signers_path.resolve()),
                         "-I", principal, "-n", namespace, "-s", str(signature_path.resolve())],
                        check=False, capture_output=True, input=raw, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"signature verification could not complete: {type(exc).__name__}") from exc
    if result.returncode:
        raise ValueError("alert delivery packet signature verification failed")


def verify_packet(packet_path: Path, evidence_root: Path, operator_signature: Path | None,
                  reviewer_signature: Path | None, allowed_signers: Path | None,
                  *, runner: Callable[..., Any] = subprocess.run) -> tuple[dict[str, Any], str]:
    if packet_path.is_symlink() or not packet_path.is_file() or packet_path.stat().st_size > MAX_PACKET_BYTES:
        raise ValueError("alert delivery packet must be a regular file no larger than 1 MiB")
    raw = packet_path.read_bytes()
    packet = _json(raw, "alert delivery packet")
    report = validate_packet(packet, evidence_root)
    digest = hashlib.sha256(raw).hexdigest()
    report["packet_sha256"] = digest
    if packet["decision"] == "PASS":
        if any(value is None for value in (operator_signature, reviewer_signature, allowed_signers)):
            raise ValueError("PASS requires operator and reviewer signatures and allowed-signers")
        review = packet["review"]
        operator, reviewer = review["operator_principal"], review["independent_reviewer_principal"]
        verify_signature(raw, operator_signature, allowed_signers, operator,
                         SIGNATURE_NAMESPACE + "-operator", runner=runner)
        verify_signature(raw, reviewer_signature, allowed_signers, reviewer,
                         SIGNATURE_NAMESPACE + "-reviewer", runner=runner)
        report["signature_verified"] = True
        report["signer_principals"] = [operator, reviewer]
    return report, digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("--evidence-root", required=True, type=Path)
    parser.add_argument("--operator-signature", type=Path)
    parser.add_argument("--reviewer-signature", type=Path)
    parser.add_argument("--allowed-signers", type=Path)
    parser.add_argument("--report-out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.packet.is_symlink() or not args.packet.is_file() or args.packet.stat().st_size > MAX_PACKET_BYTES:
            raise ValueError("alert delivery packet must be a regular file no larger than 1 MiB")
        packet = _json(args.packet.read_bytes(), "alert delivery packet")
        if isinstance(packet, dict) and packet.get("decision") == "PASS" and any(
            value is None for value in (args.operator_signature, args.reviewer_signature, args.allowed_signers)
        ):
            raise ValueError("PASS requires operator and reviewer signatures and allowed-signers")
        report, _ = verify_packet(args.packet, args.evidence_root, args.operator_signature,
                                  args.reviewer_signature, args.allowed_signers)
        payload = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        fd = os.open(args.report_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"OK: alert delivery packet checks valid; decision={report['decision']}; assertions_authenticated=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
