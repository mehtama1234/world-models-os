#!/usr/bin/env python3
"""Validate a PostgreSQL recovery packet and its exact staged evidence bytes.

This checks packet structure, evidence digests, and internal threshold consistency.
It cannot authenticate deployment facts, reviewer qualification, or production recovery.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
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
MAX_RECORD_BYTES = 5 * 1024 * 1024
MAX_INTERVAL_SECONDS = 1_000_000_000_000
SIGNATURE_NAMESPACE = "worldos-postgres-recovery-record-v1"
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")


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


def _valid_interval(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and (not isinstance(value, float) or math.isfinite(value))
            and 0 <= value <= MAX_INTERVAL_SECONDS)


def _validate_offhost_receipt(raw: bytes, backup_ref: Any, backup_sha256: Any) -> list[str]:
    """Check the normalized object-retention declaration bound to this backup.

    This validates declared metadata only. It does not authenticate a storage provider.
    """
    errors: list[str] = []
    try:
        if len(raw) > 1024 * 1024:
            return ["offhost retention receipt exceeds the 1 MiB limit"]
        receipt = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        return [f"offhost retention receipt is invalid JSON: {type(exc).__name__}"]
    required = {"schema_version", "receipt_id", "observed_utc", "object", "protection", "policy"}
    if not isinstance(receipt, dict) or set(receipt) != required:
        return ["offhost retention receipt fields do not match schema version 1"]
    if receipt["schema_version"] != 1:
        errors.append("offhost receipt schema_version must equal 1")
    if not isinstance(receipt["receipt_id"], str) or not RECORD_ID_RE.fullmatch(receipt["receipt_id"]):
        errors.append("offhost receipt receipt_id is invalid")
    observed = receipt["observed_utc"]
    if not _utc_timestamp(observed, "offhost receipt observed_utc"):
        errors.append("offhost receipt observed_utc must be UTC RFC 3339 ending in Z")
    obj = receipt["object"]
    if not isinstance(obj, dict) or set(obj) != {"provider_ref", "object_ref", "version_id", "sha256", "size_bytes"}:
        errors.append("offhost receipt object fields are invalid")
        obj = {}
    for key in ("provider_ref", "object_ref", "version_id"):
        if not isinstance(obj.get(key), str) or not obj[key].strip():
            errors.append(f"offhost receipt object.{key} must be a non-empty reference")
    if not isinstance(obj.get("sha256"), str) or not SHA256_RE.fullmatch(obj["sha256"]):
        errors.append("offhost receipt object.sha256 must be a lowercase SHA-256 digest")
    elif backup_sha256 is not None and obj["sha256"] != backup_sha256:
        errors.append("offhost receipt digest does not match scope.encrypted_backup_sha256")
    if backup_sha256 is None:
        errors.append("offhost retention PASS requires scope.encrypted_backup_sha256")
    if not isinstance(backup_ref, str) or not backup_ref.strip():
        errors.append("offhost retention PASS requires scope.encrypted_backup_ref")
    if isinstance(backup_ref, str) and obj.get("object_ref") != backup_ref:
        errors.append("offhost receipt object reference does not match scope.encrypted_backup_ref")
    if (not isinstance(obj.get("size_bytes"), int) or isinstance(obj.get("size_bytes"), bool)
            or obj["size_bytes"] <= 0):
        errors.append("offhost receipt object.size_bytes must be a positive integer")
    protection = receipt["protection"]
    if not isinstance(protection, dict) or set(protection) != {"server_side_encrypted", "versioning_enabled", "lock_mode", "retain_until_utc"}:
        errors.append("offhost receipt protection fields are invalid")
        protection = {}
    for key in ("server_side_encrypted", "versioning_enabled"):
        if protection.get(key) is not True:
            errors.append(f"offhost receipt protection.{key} must be true")
    if protection.get("lock_mode") not in {"COMPLIANCE", "GOVERNANCE"}:
        errors.append("offhost receipt protection.lock_mode must be COMPLIANCE or GOVERNANCE")
    retained = protection.get("retain_until_utc")
    if not _utc_timestamp(retained, "offhost receipt retain_until_utc"):
        errors.append("offhost receipt retain_until_utc must be UTC RFC 3339 ending in Z")
    policy = receipt["policy"]
    if not isinstance(policy, dict) or set(policy) != {"minimum_retention_days", "access_policy_ref"}:
        errors.append("offhost receipt policy fields are invalid")
        policy = {}
    days = policy.get("minimum_retention_days")
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 36500:
        errors.append("offhost receipt policy.minimum_retention_days must be an integer from 1 to 36500")
    if not isinstance(policy.get("access_policy_ref"), str) or not policy["access_policy_ref"].strip():
        errors.append("offhost receipt policy.access_policy_ref must be a non-empty reference")
    if (_utc_timestamp(observed, "observed_utc") and _utc_timestamp(retained, "retain_until_utc")
            and isinstance(days, int) and not isinstance(days, bool)):
        observed_dt = datetime.fromisoformat(observed[:-1] + "+00:00")
        retained_dt = datetime.fromisoformat(retained[:-1] + "+00:00")
        if (retained_dt - observed_dt).total_seconds() < days * 86400:
            errors.append("offhost receipt retain_until_utc is shorter than the declared minimum retention")
    return errors


def _read_evidence_snapshot(root: Path, value: Any) -> bytes:
    """Read one bounded regular evidence file through no-follow directory descriptors."""
    if not isinstance(value, str) or not value:
        raise ValueError("evidence path must be a non-empty relative path")
    relative = PurePosixPath(value)
    if relative.is_absolute() or not relative.parts or "." in relative.parts or ".." in relative.parts or "\\" in value:
        raise ValueError("evidence path must stay beneath the evidence root")
    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(root, directory_flags)
    try:
        for part in relative.parts[:-1]:
            next_descriptor = os.open(part, directory_flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        evidence_fd = os.open(relative.parts[-1], file_flags, dir_fd=descriptor)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise ValueError("evidence paths must not contain symlinks or non-directory parents") from exc
        raise
    finally:
        os.close(descriptor)
    try:
        before = os.fstat(evidence_fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("evidence path must resolve to a regular file")
        if before.st_size > MAX_EVIDENCE_FILE_BYTES:
            raise ValueError("evidence file exceeds the 20 MiB limit")
        chunks = []
        remaining = MAX_EVIDENCE_FILE_BYTES + 1
        while remaining:
            chunk = os.read(evidence_fd, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        after = os.fstat(evidence_fd)
        if len(raw) > MAX_EVIDENCE_FILE_BYTES:
            raise ValueError("evidence file exceeds the 20 MiB limit")
        identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if identity_before != identity_after or len(raw) != before.st_size:
            raise ValueError("evidence file changed while being read")
        return raw
    finally:
        os.close(evidence_fd)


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
        if check_id == "offhost_retention" and status == "PASS":
            if len(evidence) < 2:
                errors.append("checks.offhost_retention PASS requires a normalized receipt and raw provider evidence")
        for entry in evidence:
            if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
                errors.append(f"checks.{check_id} evidence entries must contain exactly path and sha256")
                continue
            if not isinstance(entry["sha256"], str) or not SHA256_RE.fullmatch(entry["sha256"]):
                errors.append(f"checks.{check_id} evidence sha256 must be a lowercase SHA-256 digest")
                continue
            try:
                evidence_bytes = _read_evidence_snapshot(root, entry["path"])
                size = len(evidence_bytes)
                total_evidence_size += size
                if hashlib.sha256(evidence_bytes).hexdigest() != entry["sha256"]:
                    errors.append(f"checks.{check_id} evidence digest does not match exact file bytes")
                if check_id == "offhost_retention" and entry is evidence[0]:
                    errors.extend(_validate_offhost_receipt(
                        evidence_bytes, scope.get("encrypted_backup_ref"),
                        scope.get("encrypted_backup_sha256")))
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


def _ssh_keygen(command: list[str], *, runner: Any, input_bytes: bytes | None = None) -> None:
    try:
        result = runner(command, check=False, capture_output=True, timeout=60, input=input_bytes)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"OpenSSH signature operation could not complete: {type(exc).__name__}") from exc
    if result.returncode != 0:
        raise ValueError(f"OpenSSH signature operation failed with exit code {result.returncode}.")


def sign_record_bytes(
    raw: bytes,
    signature_output: str | Path,
    *,
    signing_key: str | Path,
    principal: str,
    ssh_keygen: str = "ssh-keygen",
    runner: Any = subprocess.run,
) -> dict[str, Any]:
    """Sign the exact already-validated record bytes without replacing outputs."""
    key_path = Path(signing_key)
    output = Path(signature_output).absolute()
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple allowlist identity")
    if key_path.is_symlink() or not key_path.is_file():
        raise ValueError("signing key must be a regular non-symlink file")
    key_path = key_path.resolve()
    if key_path.stat().st_mode & 0o077:
        raise ValueError("signing key permissions must exclude group and other access")
    if output.is_symlink():
        raise ValueError("signature output must not be a symlink")
    output.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with tempfile.TemporaryDirectory(prefix=".worldos-recovery-sign-", dir=output.parent) as temp_dir:
            record_path = Path(temp_dir) / "recovery-record.json"
            record_path.write_bytes(raw)
            record_path.chmod(0o600)
            _ssh_keygen(
                [ssh_keygen, "-Y", "sign", "-f", str(key_path), "-n", SIGNATURE_NAMESPACE,
                 "-O", "hashalg=sha512", str(record_path)], runner=runner,
            )
            generated = Path(f"{record_path}.sig")
            if not generated.is_file() or generated.is_symlink():
                raise ValueError("OpenSSH did not create a regular signature file")
            os.link(generated, output)
            created = True
    except BaseException:
        if created:
            output.unlink(missing_ok=True)
        raise
    return {
        "record_sha256": hashlib.sha256(raw).hexdigest(),
        "signature_created": True,
        "signer_principal": principal,
    }


def verify_record_signature(
    raw: bytes,
    signature: str | Path,
    allowed_signers: str | Path,
    *,
    principal: str,
    ssh_keygen: str = "ssh-keygen",
    runner: Any = subprocess.run,
) -> dict[str, Any]:
    """Verify a record's exact bytes against the configured principal allowlist."""
    signature_path = Path(signature)
    signers_path = Path(allowed_signers)
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple allowlist identity")
    if signature_path.is_symlink() or not signature_path.is_file():
        raise ValueError("signature must be a regular non-symlink file")
    if signers_path.is_symlink() or not signers_path.is_file():
        raise ValueError("allowed signers must be a regular non-symlink file")
    _ssh_keygen(
        [ssh_keygen, "-Y", "verify", "-f", str(signers_path.resolve()), "-I", principal,
         "-n", SIGNATURE_NAMESPACE, "-s", str(signature_path.resolve())],
        runner=runner, input_bytes=raw,
    )
    return {
        "record_sha256": hashlib.sha256(raw).hexdigest(),
        "signature_verified": True,
        "signer_principal": principal,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--signing-key", type=Path)
    parser.add_argument("--signature-out", type=Path)
    parser.add_argument("--signature", type=Path)
    parser.add_argument("--allowed-signers", type=Path)
    parser.add_argument("--principal")
    parser.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args(argv)
    try:
        if args.record.is_symlink() or not args.record.is_file():
            raise ValueError("recovery record must be a regular non-symlink file")
        if args.record.stat().st_size > MAX_RECORD_BYTES:
            raise ValueError("recovery record exceeds the 5 MiB limit")
        raw = args.record.read_bytes()
        record = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {value}")),
        )
        result = validate_recovery_record(record, args.evidence_root)
        result["record_sha256"] = hashlib.sha256(raw).hexdigest()
        signing = (args.signing_key, args.signature_out)
        verification = (args.signature, args.allowed_signers)
        if any(signing) and (not all(signing) or any(verification) or not args.principal):
            raise ValueError("signing requires --signing-key, --signature-out, and --principal only")
        if any(verification) and (not all(verification) or any(signing) or not args.principal):
            raise ValueError("verification requires --signature, --allowed-signers, and --principal only")
        if args.principal and not any(signing + verification):
            raise ValueError("--principal requires signing or signature verification options")
        if all(signing):
            result.update(sign_record_bytes(
                raw, args.signature_out, signing_key=args.signing_key, principal=args.principal,
                ssh_keygen=args.ssh_keygen,
            ))
        elif all(verification):
            result.update(verify_record_signature(
                raw, args.signature, args.allowed_signers, principal=args.principal,
                ssh_keygen=args.ssh_keygen,
            ))
        else:
            result["signature_verified"] = False
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: PostgreSQL recovery record validation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
