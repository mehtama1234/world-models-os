#!/usr/bin/env python3
"""Validate a PostgreSQL recovery packet and its exact staged evidence bytes.

This checks packet structure, evidence digests, and internal threshold consistency.
It cannot authenticate deployment facts, reviewer qualification, or production recovery.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any


CHECK_IDS = (
    "source_scope", "signed_backup", "offhost_retention", "empty_target",
    "restore", "application_smoke", "rpo_rto", "independent_review",
)
STATUSES = {"PASS", "FAIL", "NOT_RUN", "UNKNOWN"}
DECISIONS = {"PASS", "HOLD", "NOT_RUN"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RECORD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
MAX_EVIDENCE_FILE_BYTES = 20 * 1024 * 1024
MAX_EVIDENCE_TOTAL_BYTES = 100 * 1024 * 1024
MAX_INTERVAL_SECONDS = 1_000_000_000_000


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _utc_timestamp(value: Any, label: str) -> bool:
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        return False
    return parsed.utcoffset() is not None


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_interval(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and (not isinstance(value, float) or math.isfinite(value))
            and 0 <= value <= MAX_INTERVAL_SECONDS)


def _safe_evidence_path(root: Path, value: Any) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("evidence path must be a non-empty relative path")
    relative = PurePosixPath(value)
    if relative.is_absolute() or ".." in relative.parts or "\\" in value:
        raise ValueError("evidence path must stay beneath the evidence root")
    candidate = root.joinpath(*relative.parts)
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("evidence paths must not contain symlinks")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("evidence path escapes the evidence root")
    if not resolved.is_file():
        raise ValueError("evidence path must resolve to a regular file")
    return resolved


def validate_recovery_record(record: dict[str, Any], evidence_root: str | Path) -> dict[str, Any]:
    """Validate a record, recompute referenced artifact hashes, and derive decision state."""
    errors: list[str] = []
    root = Path(evidence_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("evidence root must be a directory")
    if not isinstance(record, dict):
        raise ValueError("recovery record must be a JSON object")
    required = {"schema_version", "record_id", "decision", "scope", "objectives", "review", "checks"}
    if set(record) != required:
        raise ValueError("recovery record fields do not match schema version 1")
    if record["schema_version"] != 1:
        errors.append("schema_version must equal 1")
    if not isinstance(record["record_id"], str) or not RECORD_ID_RE.fullmatch(record["record_id"]):
        errors.append("record_id must be a stable 3 to 128 character identifier")
    if not isinstance(record["decision"], str) or record["decision"] not in DECISIONS:
        errors.append("decision must be PASS, HOLD, or NOT_RUN")

    scope = record["scope"]
    scope_fields = {"source_deployment_ref", "source_backup_utc", "encrypted_backup_ref",
                    "encrypted_backup_sha256", "restore_target_ref", "recovery_started_utc",
                    "recovery_completed_utc"}
    if not isinstance(scope, dict) or set(scope) != scope_fields:
        errors.append("scope fields do not match schema version 1")
        scope = {}
    for field in ("source_deployment_ref", "encrypted_backup_ref", "restore_target_ref"):
        if scope.get(field) is not None and (not isinstance(scope[field], str) or not scope[field].strip()):
            errors.append(f"scope.{field} must be a non-empty reference or null")
    digest = scope.get("encrypted_backup_sha256")
    if digest is not None and (not isinstance(digest, str) or not SHA256_RE.fullmatch(digest)):
        errors.append("scope.encrypted_backup_sha256 must be a lowercase SHA-256 digest or null")
    for field in ("source_backup_utc", "recovery_started_utc", "recovery_completed_utc"):
        value = scope.get(field)
        if value is not None and not _utc_timestamp(value, field):
            errors.append(f"scope.{field} must be a UTC RFC 3339 timestamp ending in Z or null")
    if (_utc_timestamp(scope.get("recovery_started_utc"), "recovery_started_utc")
            and _utc_timestamp(scope.get("recovery_completed_utc"), "recovery_completed_utc")):
        started = datetime.fromisoformat(scope["recovery_started_utc"][:-1] + "+00:00")
        completed = datetime.fromisoformat(scope["recovery_completed_utc"][:-1] + "+00:00")
        if completed < started:
            errors.append("recovery completion must not precede recovery start")
        if (_utc_timestamp(scope.get("source_backup_utc"), "source_backup_utc")
                and datetime.fromisoformat(scope["source_backup_utc"][:-1] + "+00:00") > started):
            errors.append("source backup time must not follow recovery start")

    objectives = record["objectives"]
    objective_fields = {"rpo_limit_seconds", "rpo_actual_seconds", "rto_limit_seconds", "rto_actual_seconds"}
    if not isinstance(objectives, dict) or set(objectives) != objective_fields:
        errors.append("objectives fields do not match schema version 1")
        objectives = {}
    for field in objective_fields:
        value = objectives.get(field)
        if value is not None and not _valid_interval(value):
            errors.append(f"objectives.{field} must be a finite 0 to {MAX_INTERVAL_SECONDS} seconds or null")
    if (_utc_timestamp(scope.get("recovery_started_utc"), "recovery_started_utc")
            and _utc_timestamp(scope.get("recovery_completed_utc"), "recovery_completed_utc")
            and isinstance(objectives.get("rto_actual_seconds"), (int, float))
            and not isinstance(objectives.get("rto_actual_seconds"), bool)):
        started = datetime.fromisoformat(scope["recovery_started_utc"][:-1] + "+00:00")
        completed = datetime.fromisoformat(scope["recovery_completed_utc"][:-1] + "+00:00")
        measured = (completed - started).total_seconds()
        if not _valid_interval(objectives["rto_actual_seconds"]) or abs(
                objectives["rto_actual_seconds"] - measured) > 1:
            errors.append("RTO actual must match the UTC recovery window within one second")

    review = record["review"]
    review_fields = {"operator_principal", "independent_reviewer_principal", "reviewed_utc",
                     "review_status"}
    if not isinstance(review, dict) or set(review) != review_fields:
        errors.append("review fields do not match schema version 1")
        review = {}
    review_status = review.get("review_status")
    if not isinstance(review_status, str) or review_status not in {"NOT_RUN", "OPERATOR_REPORTED_UNVERIFIED"}:
        errors.append("review.review_status must preserve its unverified boundary")
    for field in ("operator_principal", "independent_reviewer_principal"):
        value = review.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(f"review.{field} must be a non-empty principal reference or null")
    if review.get("reviewed_utc") is not None and not _utc_timestamp(review["reviewed_utc"], "reviewed_utc"):
        errors.append("review.reviewed_utc must be a UTC RFC 3339 timestamp ending in Z or null")

    checks = record["checks"]
    if not isinstance(checks, dict) or set(checks) != set(CHECK_IDS):
        errors.append("checks must contain exactly the required recovery criteria")
        checks = {}
    statuses: list[str] = []
    total_evidence_size = 0
    for check_id in CHECK_IDS:
        item = checks.get(check_id)
        if not isinstance(item, dict) or set(item) != {"status", "evidence"}:
            errors.append(f"checks.{check_id} must contain exactly status and evidence")
            continue
        status = item["status"]
        evidence = item["evidence"]
        if not isinstance(status, str) or status not in STATUSES:
            errors.append(f"checks.{check_id}.status is invalid")
            continue
        statuses.append(status)
        if not isinstance(evidence, list):
            errors.append(f"checks.{check_id}.evidence must be a list")
            continue
        if status == "PASS" and not evidence:
            errors.append(f"checks.{check_id} PASS requires at least one evidence artifact")
        for entry in evidence:
            if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
                errors.append(f"checks.{check_id} evidence entries must contain exactly path and sha256")
                continue
            if not isinstance(entry["sha256"], str) or not SHA256_RE.fullmatch(entry["sha256"]):
                errors.append(f"checks.{check_id} evidence sha256 must be a lowercase SHA-256 digest")
                continue
            try:
                evidence_path = _safe_evidence_path(root, entry["path"])
                size = evidence_path.stat().st_size
                total_evidence_size += size
                if size > MAX_EVIDENCE_FILE_BYTES:
                    errors.append(f"checks.{check_id} evidence file exceeds the 20 MiB limit")
                if _hash_file(evidence_path) != entry["sha256"]:
                    errors.append(f"checks.{check_id} evidence digest does not match exact file bytes")
            except (OSError, ValueError) as exc:
                errors.append(f"checks.{check_id} evidence cannot be verified: {exc}")
    if total_evidence_size > MAX_EVIDENCE_TOTAL_BYTES:
        errors.append("total staged evidence exceeds the 100 MiB limit")

    rpo_check = checks.get("rpo_rto")
    if isinstance(rpo_check, dict) and rpo_check.get("status") == "PASS":
        for metric in ("rpo_limit_seconds", "rpo_actual_seconds", "rto_limit_seconds", "rto_actual_seconds"):
            if objectives.get(metric) is None:
                errors.append(f"checks.rpo_rto PASS requires objectives.{metric}")
        if all(isinstance(objectives.get(key), (int, float)) and not isinstance(objectives.get(key), bool)
               for key in objective_fields):
            if objectives["rpo_actual_seconds"] > objectives["rpo_limit_seconds"]:
                errors.append("RPO actual exceeds the predeclared limit")
            if objectives["rto_actual_seconds"] > objectives["rto_limit_seconds"]:
                errors.append("RTO actual exceeds the predeclared limit")
    review_check = checks.get("independent_review")
    if isinstance(review_check, dict) and review_check.get("status") == "PASS":
        operator = review.get("operator_principal")
        reviewer = review.get("independent_reviewer_principal")
        if not operator or not reviewer or operator == reviewer or not review.get("reviewed_utc"):
            errors.append("independent review PASS requires a distinct operator/reviewer and review timestamp")
        if review.get("review_status") != "OPERATOR_REPORTED_UNVERIFIED":
            errors.append("review PASS must remain OPERATOR_REPORTED_UNVERIFIED")

    computed = "HOLD" if any(status == "FAIL" for status in statuses) else (
        "PASS" if len(statuses) == len(CHECK_IDS) and all(status == "PASS" for status in statuses)
        else "NOT_RUN"
    )
    if computed == "PASS":
        for field in ("source_deployment_ref", "source_backup_utc", "encrypted_backup_ref",
                      "encrypted_backup_sha256", "restore_target_ref", "recovery_started_utc",
                      "recovery_completed_utc"):
            if not scope.get(field):
                errors.append(f"decision PASS requires scope.{field}")
        for field in objective_fields:
            if objectives.get(field) is None:
                errors.append(f"decision PASS requires objectives.{field}")
        if not review.get("operator_principal") or not review.get("independent_reviewer_principal"):
            errors.append("decision PASS requires operator and independent reviewer principals")
        if not review.get("reviewed_utc") or review.get("review_status") != "OPERATOR_REPORTED_UNVERIFIED":
            errors.append("decision PASS requires a timestamped unverified reviewer assertion")
    if record["decision"] != computed:
        errors.append(f"decision must be {computed} based on required check states")
    if errors:
        raise ValueError("\n".join(errors))
    return {
        "schema_version": 1,
        "record_id": record["record_id"],
        "decision": computed,
        "checks_valid": True,
        "evidence_files_verified": sum(len(item.get("evidence", [])) for item in checks.values()),
        "evidence_bytes_verified": total_evidence_size,
        "assertions_authenticated": False,
        "scope": "record structure, staged evidence bytes, and declared thresholds only; deployment facts and reviewer qualification are not authenticated",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("--evidence-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        record = json.loads(
            args.record.read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {value}")),
        )
        result = validate_recovery_record(record, args.evidence_root)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: PostgreSQL recovery record validation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
