#!/usr/bin/env python3
"""Validate and authenticate a staged off-host telemetry retention packet.

The verifier checks exact staged bytes, declared object metadata, policy windows,
and an OpenSSH signature. It does not authenticate the storage provider or the
person/qualification represented by an allowed-signers principal.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any


MAX_PACKET_BYTES = 5 * 1024 * 1024
MAX_EVIDENCE_FILE_BYTES = 20 * 1024 * 1024
MAX_EVIDENCE_TOTAL_BYTES = 100 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
SIGNATURE_NAMESPACE = "worldos-telemetry-retention-v1"
UTC_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
DURATION_RE = re.compile(r"([1-9][0-9]*)(ms|s|m|h|d|w|y)")
DURATION_UNITS = {"ms": .001, "s": 1, "m": 60, "h": 3600, "d": 86400,
                   "w": 604800, "y": 31536000}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not UTC_RE.fullmatch(value):
        raise ValueError(f"{label} must be a UTC RFC 3339 timestamp ending in Z")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError(f"{label} must be a valid UTC timestamp") from exc


def _duration_seconds(value: Any, label: str) -> float:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a duration such as 30d")
    position = 0
    seconds = 0.0
    for match in DURATION_RE.finditer(value):
        if match.start() != position:
            raise ValueError(f"{label} is invalid")
        seconds += int(match.group(1)) * DURATION_UNITS[match.group(2)]
        position = match.end()
    if position != len(value):
        raise ValueError(f"{label} is invalid")
    return seconds


def _safe_evidence_file(root: Path, value: Any) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("evidence path must be a non-empty relative path")
    rel = PurePosixPath(value)
    if rel.is_absolute() or ".." in rel.parts or "\\" in value:
        raise ValueError("evidence path must stay beneath the evidence root")
    cursor = root
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("evidence paths must not contain symlinks")
    resolved = cursor.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError("evidence path must resolve to a regular file beneath the evidence root")
    return resolved


def validate_telemetry_retention_record(
    record: Any, evidence_root: str | Path, *, expected_retention: str,
) -> dict[str, Any]:
    """Check normalized receipt and exact staged source files without authenticating facts."""
    root = Path(evidence_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("evidence root must be a directory")
    if not isinstance(record, dict) or set(record) != {
        "schema_version", "record_id", "decision", "observed_utc", "scope", "object",
        "protection", "policy", "restore", "review", "evidence",
    }:
        raise ValueError("telemetry retention record fields do not match schema version 2")
    if record["schema_version"] != 2:
        raise ValueError("telemetry retention schema_version must equal 2")
    if not isinstance(record["record_id"], str) or not IDENTIFIER_RE.fullmatch(record["record_id"]):
        raise ValueError("telemetry retention record_id is invalid")
    if not isinstance(record["decision"], str) or record["decision"] not in {"PASS", "NOT_RUN", "HOLD"}:
        raise ValueError("telemetry retention decision must be PASS, HOLD, or NOT_RUN")
    if record["decision"] != "PASS":
        return {"schema_version": 2, "record_id": record["record_id"],
                "decision": record["decision"], "checks_valid": True,
                "assertions_authenticated": False, "evidence_files_verified": 0,
                "scope": "not an off-host telemetry retention acceptance"}

    observed = _timestamp(record["observed_utc"], "observed_utc")
    scope = record["scope"]
    if not isinstance(scope, dict) or set(scope) != {
        "deployment_ref", "prometheus_version", "prometheus_retention_time", "coverage_start_utc",
        "coverage_end_utc", "archive_sha256",
    }:
        raise ValueError("telemetry retention scope fields are invalid")
    for key in ("deployment_ref",):
        if not isinstance(scope[key], str) or not scope[key].strip():
            raise ValueError(f"scope.{key} must be a non-empty reference")
    if not isinstance(scope["prometheus_version"], str) or not scope["prometheus_version"].strip():
        raise ValueError("scope.prometheus_version must record the source Prometheus version")
    if scope["prometheus_retention_time"] != expected_retention:
        raise ValueError("telemetry retention period must match the production preflight report")
    local_retention_seconds = _duration_seconds(expected_retention, "prometheus_retention_time")
    if local_retention_seconds < 15 * 86400:
        raise ValueError("production Prometheus retention must be at least 15d")
    coverage_start = _timestamp(scope["coverage_start_utc"], "coverage_start_utc")
    coverage_end = _timestamp(scope["coverage_end_utc"], "coverage_end_utc")
    if coverage_end > observed or coverage_start >= coverage_end:
        raise ValueError("telemetry coverage window must be ordered and end no later than observed_utc")
    if (coverage_end - coverage_start).total_seconds() < local_retention_seconds:
        raise ValueError("telemetry archive coverage must meet configured Prometheus retention")
    if not isinstance(scope["archive_sha256"], str) or not SHA256_RE.fullmatch(scope["archive_sha256"]):
        raise ValueError("scope.archive_sha256 must be a lowercase SHA-256 digest")

    obj = record["object"]
    if not isinstance(obj, dict) or set(obj) != {
        "provider_ref", "object_ref", "version_id", "sha256", "size_bytes",
    }:
        raise ValueError("telemetry object fields are invalid")
    for key in ("provider_ref", "object_ref", "version_id"):
        if not isinstance(obj[key], str) or not obj[key].strip():
            raise ValueError(f"object.{key} must be a non-empty reference")
    if obj["sha256"] != scope["archive_sha256"] or not SHA256_RE.fullmatch(str(obj["sha256"])):
        raise ValueError("object digest must match scope.archive_sha256")
    if not isinstance(obj["size_bytes"], int) or isinstance(obj["size_bytes"], bool) or obj["size_bytes"] <= 0:
        raise ValueError("object.size_bytes must be a positive integer")

    protection = record["protection"]
    if not isinstance(protection, dict) or set(protection) != {
        "server_side_encrypted", "versioning_enabled", "lock_mode", "retain_until_utc",
    }:
        raise ValueError("telemetry protection fields are invalid")
    if protection["server_side_encrypted"] is not True or protection["versioning_enabled"] is not True:
        raise ValueError("telemetry object must declare server-side encryption and versioning")
    if not isinstance(protection["lock_mode"], str) or protection["lock_mode"] not in {"COMPLIANCE", "GOVERNANCE"}:
        raise ValueError("telemetry object lock_mode must be COMPLIANCE or GOVERNANCE")
    retain_until = _timestamp(protection["retain_until_utc"], "retain_until_utc")

    policy = record["policy"]
    if not isinstance(policy, dict) or set(policy) != {"minimum_retention_days", "access_policy_ref"}:
        raise ValueError("telemetry policy fields are invalid")
    min_days = policy["minimum_retention_days"]
    if not isinstance(min_days, int) or isinstance(min_days, bool) or not 15 <= min_days <= 36500:
        raise ValueError("policy.minimum_retention_days must be an integer from 15 to 36500")
    if retain_until < observed + timedelta(days=min_days):
        raise ValueError("retain_until_utc is shorter than the declared minimum retention")
    if not isinstance(policy["access_policy_ref"], str) or not policy["access_policy_ref"].strip():
        raise ValueError("policy.access_policy_ref must be a non-empty reference")

    restore = record["restore"]
    if not isinstance(restore, dict) or set(restore) != {
        "decision", "target_deployment_ref", "prometheus_version", "archive_sha256",
        "started_utc", "completed_utc", "duration_seconds", "query_check_ref", "evidence",
    }:
        raise ValueError("telemetry restore fields are invalid")
    if restore["decision"] != "PASS":
        raise ValueError("telemetry retention PASS requires a restore drill PASS")
    target_ref = restore["target_deployment_ref"]
    if (not isinstance(target_ref, str) or not target_ref.strip()
            or target_ref == scope["deployment_ref"]):
        raise ValueError("restore target must be a distinct deployment reference")
    if restore["prometheus_version"] != scope["prometheus_version"]:
        raise ValueError("restore Prometheus version must match the archived source version")
    if restore["archive_sha256"] != scope["archive_sha256"]:
        raise ValueError("restore archive digest must match the retained telemetry archive")
    restore_started = _timestamp(restore["started_utc"], "restore.started_utc")
    restore_completed = _timestamp(restore["completed_utc"], "restore.completed_utc")
    if restore_started < observed or restore_completed < restore_started:
        raise ValueError("restore window must follow archive observation and have ordered timestamps")
    duration = restore["duration_seconds"]
    elapsed = (restore_completed - restore_started).total_seconds()
    if (not isinstance(duration, (int, float)) or isinstance(duration, bool)
            or duration < 0 or abs(duration - elapsed) > 1):
        raise ValueError("restore.duration_seconds must match the recorded UTC restore window within one second")
    if not isinstance(restore["query_check_ref"], str) or not restore["query_check_ref"].strip():
        raise ValueError("restore.query_check_ref must identify the declared query check")
    restore_evidence = restore["evidence"]
    if not isinstance(restore_evidence, list) or not restore_evidence:
        raise ValueError("telemetry restore PASS requires staged restore and query-check evidence")

    review = record["review"]
    if not isinstance(review, dict) or set(review) != {
        "operator_principal", "independent_reviewer_principal", "reviewed_utc", "review_status",
        "qualification_ref", "qualification_policy_sha256", "conflict_check_ref",
    }:
        raise ValueError("telemetry review fields are invalid")
    operator, reviewer = review["operator_principal"], review["independent_reviewer_principal"]
    if (not isinstance(operator, str) or not operator.strip() or not isinstance(reviewer, str)
            or not reviewer.strip() or operator == reviewer):
        raise ValueError("telemetry PASS requires distinct operator and reviewer principals")
    reviewed = _timestamp(review["reviewed_utc"], "reviewed_utc")
    if reviewed < restore_completed:
        raise ValueError("reviewed_utc must not precede telemetry restore completion")
    if review["review_status"] != "OPERATOR_REPORTED_UNVERIFIED":
        raise ValueError("telemetry review status must preserve OPERATOR_REPORTED_UNVERIFIED")
    if not isinstance(review["qualification_ref"], str) or not review["qualification_ref"].strip():
        raise ValueError("telemetry review qualification_ref must be a non-empty reference")
    if not isinstance(review["qualification_policy_sha256"], str) or not SHA256_RE.fullmatch(review["qualification_policy_sha256"]):
        raise ValueError("telemetry review qualification_policy_sha256 must be lowercase SHA-256")
    if not isinstance(review["conflict_check_ref"], str) or not review["conflict_check_ref"].strip():
        raise ValueError("telemetry review conflict_check_ref must be a non-empty reference")

    evidence = record["evidence"]
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("telemetry PASS requires raw provider evidence")
    evidence_bytes = 0
    digests = set()
    evidence_file_count = 0
    for category, entries in (("telemetry", evidence), ("restore", restore_evidence)):
        for item in entries:
            if (not isinstance(item, dict) or set(item) != {"path", "sha256"}
                    or not isinstance(item.get("sha256"), str)
                    or not SHA256_RE.fullmatch(item["sha256"])):
                raise ValueError(f"{category} evidence entries must contain path and lowercase SHA-256")
            path = _safe_evidence_file(root, item["path"])
            size = path.stat().st_size
            evidence_bytes += size
            if size > MAX_EVIDENCE_FILE_BYTES:
                raise ValueError(f"{category} evidence file exceeds 20 MiB")
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual != item["sha256"]:
                raise ValueError(f"{category} evidence digest does not match exact file bytes")
            if actual in digests:
                raise ValueError("telemetry and restore evidence must reference unique file digests")
            digests.add(actual)
            evidence_file_count += 1
    if evidence_bytes > MAX_EVIDENCE_TOTAL_BYTES:
        raise ValueError("telemetry evidence exceeds 100 MiB total")

    return {"schema_version": 2, "record_id": record["record_id"], "decision": "PASS",
            "checks_valid": True, "observed_utc": record["observed_utc"],
            "deployment_ref": scope["deployment_ref"],
            "source_prometheus_version": scope["prometheus_version"],
            "prometheus_retention_time": expected_retention,
            "coverage_start_utc": scope["coverage_start_utc"],
            "coverage_end_utc": scope["coverage_end_utc"],
            "archive_sha256": scope["archive_sha256"], "object_version_ref": obj["version_id"],
            "object_provider_ref": obj["provider_ref"], "object_ref": obj["object_ref"],
            "access_policy_ref": policy["access_policy_ref"],
            "minimum_retention_days": min_days,
            "retain_until_utc": protection["retain_until_utc"],
            "restore_target_ref": target_ref, "prometheus_version": restore["prometheus_version"],
            "restore_started_utc": restore["started_utc"],
            "restore_completed_utc": restore["completed_utc"],
            "restore_duration_seconds": elapsed, "query_check_ref": restore["query_check_ref"],
            "evidence_files_verified": evidence_file_count, "evidence_bytes_verified": evidence_bytes,
            "independent_reviewer_principal": reviewer,
            "reviewed_utc": review["reviewed_utc"],
            "qualification_ref": review["qualification_ref"],
            "qualification_policy_sha256": review["qualification_policy_sha256"],
            "conflict_check_ref": review["conflict_check_ref"],
            "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
            "signature_verified": False, "signer_principal": None,
            "assertions_authenticated": False,
            "scope": "declared telemetry object metadata and exact staged evidence bytes; provider facts and reviewer qualification are not authenticated"}


def verify_signature(raw: bytes, signature: str | Path, allowed_signers: str | Path,
                     principal: str, *, runner=subprocess.run) -> None:
    signature_path, signers_path = Path(signature), Path(allowed_signers)
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("telemetry signature principal is invalid")
    if signature_path.is_symlink() or not signature_path.is_file():
        raise ValueError("telemetry signature must be a regular non-symlink file")
    if signers_path.is_symlink() or not signers_path.is_file():
        raise ValueError("telemetry allowed-signers must be a regular non-symlink file")
    try:
        result = runner(["ssh-keygen", "-Y", "verify", "-f", str(signers_path.resolve()),
                         "-I", principal, "-n", SIGNATURE_NAMESPACE, "-s", str(signature_path.resolve())],
                       check=False, capture_output=True, input=raw, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"telemetry signature verification could not complete: {type(exc).__name__}") from exc
    if result.returncode:
        raise ValueError("telemetry retention packet signature verification failed")
