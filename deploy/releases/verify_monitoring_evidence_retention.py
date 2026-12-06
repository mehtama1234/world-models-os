#!/usr/bin/env python3
"""Bind portable monitoring evidence to an operator-declared retained object and restore."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from monitoring_evidence_bundle import BundleError, verify_bundle  # noqa: E402
from reviewer_authorization import (  # noqa: E402
    MAX_ALLOWED_SIGNERS_BYTES, MAX_CREDENTIAL_BYTES, RetentionError,
    verify_reviewer_credential as _verify_reviewer_credential,
)

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_FIELDS = {
    "repository", "source_commit", "source_workflow_run_id", "verification_workflow_run_id",
    "github_artifact_id", "github_artifact_archive_sha256", "github_artifact_expires_at",
    "bundle_sha256", "bundle_size_bytes",
}
EVIDENCE_KINDS = {"provider_object_capture", "access_policy_capture", "restore_capture"}
MAX_EVIDENCE_FILE = 20 * 1024 * 1024
MAX_EVIDENCE_TOTAL = 100 * 1024 * 1024
REVIEW_SIGNATURE_NAMESPACE = "worldos-monitoring-evidence-retention-v1"


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RetentionError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_EVIDENCE_FILE:
        raise RetentionError("record must be a regular file no larger than 20 MiB")
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(RetentionError(item)))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RetentionError("record must be unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise RetentionError("record must be a JSON object")
    return value


def _utc(value: Any, label: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.endswith("Z"):
        raise RetentionError(f"{label} must be a UTC RFC 3339 timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise RetentionError(f"{label} must be a UTC RFC 3339 timestamp ending in Z") from exc
    if parsed.utcoffset() != timedelta(0):
        raise RetentionError(f"{label} must be UTC")
    return parsed


def initialize_record(bundle_path: Path, output_path: Path) -> dict[str, Any]:
    verified = verify_bundle(bundle_path)
    template_path = Path(__file__).with_name("monitoring-evidence-retention-record.template.json")
    record = _read_json(template_path)
    record["bundle_source"] = {
        name: verified[name] for name in SOURCE_FIELDS - {"bundle_size_bytes"}
    }
    record["bundle_source"]["bundle_size_bytes"] = bundle_path.stat().st_size
    parent = output_path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) & 0o077):
        raise RetentionError("record output directory must be a real mode-0700 directory")
    raw = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("utf-8")
    fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
    return record


def _validate_evidence(rows: Any, root: Path) -> tuple[list[dict[str, str]], list[str]]:
    if not isinstance(rows, list):
        raise RetentionError("evidence must be an array")
    root_stat = root.lstat()
    if (not stat.S_ISDIR(root_stat.st_mode) or stat.S_ISLNK(root_stat.st_mode)
            or stat.S_IMODE(root_stat.st_mode) & 0o077):
        raise RetentionError("evidence root must be a private mode-0700 directory")
    total = 0
    kinds: set[str] = set()
    normalized: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"kind", "path", "sha256"}:
            raise RetentionError("each evidence entry must contain exactly kind, path, and sha256")
        kind, relative, expected = row["kind"], row["path"], row["sha256"]
        if not isinstance(kind, str) or kind not in EVIDENCE_KINDS:
            raise RetentionError("evidence kind is unsupported")
        if kind in kinds:
            raise RetentionError(f"duplicate evidence kind: {kind}")
        if (not isinstance(relative, str) or not relative or "\\" in relative
                or PurePosixPath(relative).is_absolute()
                or any(part in {"", ".", ".."} for part in PurePosixPath(relative).parts)):
            raise RetentionError("evidence path must be a safe relative POSIX path")
        if not isinstance(expected, str) or not SHA256_RE.fullmatch(expected):
            raise RetentionError("evidence sha256 must be a lowercase SHA-256 digest")
        target = root.joinpath(*PurePosixPath(relative).parts)
        current = root
        for part in PurePosixPath(relative).parts:
            current = current / part
            if current.is_symlink():
                raise RetentionError("evidence paths cannot traverse symlinks")
        if not target.is_file() or target.stat().st_size > MAX_EVIDENCE_FILE:
            raise RetentionError("each evidence file must be regular and no larger than 20 MiB")
        raw = target.read_bytes()
        total += len(raw)
        if total > MAX_EVIDENCE_TOTAL:
            raise RetentionError("total staged evidence exceeds 100 MiB")
        if hashlib.sha256(raw).hexdigest() != expected:
            raise RetentionError(f"evidence digest mismatch: {relative}")
        kinds.add(kind)
        normalized.append({"kind": kind, "path": relative, "sha256": expected})
    missing = sorted(EVIDENCE_KINDS - kinds)
    return normalized, missing


def verify_record(bundle_path: Path, record_path: Path, evidence_root: Path,
                  restored_bundle_path: Path | None = None, *,
                  review_signature: Path | None = None,
                  review_allowed_signers: Path | None = None,
                  review_principal: str | None = None,
                  review_allowed_signers_sha256: str | None = None,
                  reviewer_credential: Path | None = None,
                  reviewer_credential_signature: Path | None = None,
                  reviewer_authorization_checkpoint: Path | None = None,
                  reviewer_authorization_checkpoint_sha256: str | None = None,
                  reviewer_authorization_checkpoint_signature: Path | None = None,
                  reviewer_authorization_checkpoint_allowed_signers: Path | None = None,
                  reviewer_authorization_checkpoint_principal: str | None = None,
                  reviewer_authorization_checkpoint_allowed_signers_sha256: str | None = None,
                  reviewer_authorization_checkpoint_history: Path | None = None,
                  reviewer_authorization_checkpoint_history_sha256: str | None = None,
                  reviewer_authorization_status_history: Path | None = None,
                  reviewer_authorization_status_history_sha256: str | None = None,
                  reviewer_authorization_status: Path | None = None,
                  reviewer_authorization_status_signature: Path | None = None,
                  qualification_authority_allowed_signers: Path | None = None,
                  qualification_authority_principal: str | None = None,
                  qualification_authority_allowed_signers_sha256: str | None = None,
                  runner: Any = subprocess.run) -> dict[str, Any]:
    bundle_report = verify_bundle(bundle_path)
    restored_digest: str | None = None
    if restored_bundle_path is None:
        restored_report = None
    else:
        restored_report = verify_bundle(restored_bundle_path)
        restored_digest = hashlib.sha256(restored_bundle_path.read_bytes()).hexdigest()
        for name in SOURCE_FIELDS - {"bundle_size_bytes"}:
            if restored_report.get(name) != bundle_report.get(name):
                raise RetentionError(f"restored bundle {name} differs from the source bundle")
        if restored_digest != bundle_report["bundle_sha256"]:
            raise RetentionError("retrieved bundle bytes do not match the source bundle")
    record = _read_json(record_path)
    if set(record) != {"schema_version", "decision", "bundle_source", "object", "protection",
                       "policy", "restore", "operator", "review", "evidence"}:
        raise RetentionError("record fields do not match schema version 1")
    if type(record.get("schema_version")) is not int or record.get("schema_version") != 1 or record.get("decision") != "NOT_RUN":
        raise RetentionError("schema_version must be 1 and the record decision must stay NOT_RUN")
    expected_source = {name: bundle_report[name] for name in SOURCE_FIELDS - {"bundle_size_bytes"}}
    expected_source["bundle_size_bytes"] = bundle_path.stat().st_size
    source = record.get("bundle_source")
    if not isinstance(source, dict) or set(source) != SOURCE_FIELDS:
        raise RetentionError("bundle_source fields do not match schema version 1")
    missing: list[str] = []
    for name, expected in expected_source.items():
        actual = source[name]
        if actual is None:
            missing.append(f"bundle_source.{name}")
        elif actual != expected:
            raise RetentionError(f"bundle_source.{name} does not match the verified evidence bundle")

    obj = record.get("object")
    protection = record.get("protection")
    policy = record.get("policy")
    restore = record.get("restore")
    operator = record.get("operator")
    if not isinstance(obj, dict) or set(obj) != {"provider_ref", "object_ref", "version_id", "sha256", "size_bytes"}:
        raise RetentionError("object fields do not match schema version 1")
    if not isinstance(protection, dict) or set(protection) != {
        "server_side_encrypted", "versioning_enabled", "lock_mode", "retain_until_utc"
    }:
        raise RetentionError("protection fields do not match schema version 1")
    if not isinstance(policy, dict) or set(policy) != {"minimum_retention_days", "access_policy_ref"}:
        raise RetentionError("policy fields do not match schema version 1")
    if not isinstance(restore, dict) or set(restore) != {
        "target_ref", "retrieved_bundle_sha256", "started_utc", "completed_utc"
    }:
        raise RetentionError("restore fields do not match schema version 1")
    if not isinstance(operator, dict) or set(operator) != {"principal", "observed_utc"}:
        raise RetentionError("operator fields do not match schema version 1")
    review = record.get("review")
    review_fields = {"decision", "reviewer_principal", "qualification_ref", "qualification_policy_sha256",
                     "conflict_check_ref", "allowed_signers_sha256", "reviewed_utc"}
    if not isinstance(review, dict) or set(review) != review_fields:
        raise RetentionError("review fields do not match schema version 1")

    for name in ("provider_ref", "object_ref", "version_id"):
        if not isinstance(obj[name], str) or not obj[name].strip():
            missing.append(f"object.{name}")
    if obj["sha256"] is None:
        missing.append("object.sha256")
    elif obj["sha256"] != bundle_report["bundle_sha256"]:
        raise RetentionError("object.sha256 does not match the portable evidence bundle")
    if obj["size_bytes"] is None:
        missing.append("object.size_bytes")
    elif type(obj["size_bytes"]) is not int or obj["size_bytes"] != expected_source["bundle_size_bytes"]:
        raise RetentionError("object.size_bytes does not match the portable evidence bundle")

    if protection["server_side_encrypted"] is not True:
        missing.append("protection.server_side_encrypted")
    if protection["versioning_enabled"] is not True:
        missing.append("protection.versioning_enabled")
    if not isinstance(protection["lock_mode"], str) or protection["lock_mode"] not in {"GOVERNANCE", "COMPLIANCE"}:
        missing.append("protection.lock_mode")
    retain_until = _utc(protection["retain_until_utc"], "protection.retain_until_utc")
    if retain_until is None:
        missing.append("protection.retain_until_utc")
    minimum_days = policy["minimum_retention_days"]
    if minimum_days is None:
        missing.append("policy.minimum_retention_days")
    elif type(minimum_days) is not int or minimum_days < 1:
        raise RetentionError("policy.minimum_retention_days must be a positive integer")
    observed = _utc(operator["observed_utc"], "operator.observed_utc")
    if observed is None:
        missing.append("operator.observed_utc")
    else:
        now = datetime.now(timezone.utc)
        if observed > now + timedelta(minutes=1):
            raise RetentionError("operator.observed_utc cannot be in the future")
        if retain_until is not None and retain_until <= now:
            raise RetentionError("protection.retained_until has already expired")
        if retain_until and type(minimum_days) is int and retain_until < observed + timedelta(days=minimum_days):
            raise RetentionError("protection.retained_until is shorter than the declared minimum from observation")
    for field in ("access_policy_ref",):
        if not isinstance(policy[field], str) or not policy[field].strip():
            missing.append(f"policy.{field}")
    for field in ("principal",):
        if not isinstance(operator[field], str) or not operator[field].strip():
            missing.append(f"operator.{field}")

    if not isinstance(restore["target_ref"], str) or not restore["target_ref"].strip():
        missing.append("restore.target_ref")
    if restore["retrieved_bundle_sha256"] is None:
        missing.append("restore.retrieved_bundle_sha256")
    elif restore["retrieved_bundle_sha256"] != restored_digest:
        raise RetentionError("restore.retrieved_bundle_sha256 does not match the verified bundle bytes")
    if restored_report is None:
        missing.append("restore.downloaded_bundle")
    restore_start = _utc(restore["started_utc"], "restore.started_utc")
    restore_end = _utc(restore["completed_utc"], "restore.completed_utc")
    if restore_start is None:
        missing.append("restore.started_utc")
    if restore_end is None:
        missing.append("restore.completed_utc")
    if restore_start and restore_end and restore_end < restore_start:
        raise RetentionError("restore completed_utc precedes started_utc")
    if restore_end and restore_end > datetime.now(timezone.utc) + timedelta(minutes=1):
        raise RetentionError("restore completed_utc cannot be in the future")

    signature_args = (review_signature, review_allowed_signers, review_principal,
                      review_allowed_signers_sha256)
    supplied_signature_args = [item is not None for item in signature_args]
    if any(supplied_signature_args) and not all(supplied_signature_args):
        raise RetentionError("review signature verification requires signature, allowlist, principal, and allowlist digest")
    credential_args = (reviewer_credential, reviewer_credential_signature,
                       reviewer_authorization_checkpoint,
                       reviewer_authorization_checkpoint_sha256,
                       reviewer_authorization_checkpoint_signature,
                       reviewer_authorization_checkpoint_allowed_signers,
                       reviewer_authorization_checkpoint_principal,
                       reviewer_authorization_checkpoint_allowed_signers_sha256,
                       reviewer_authorization_checkpoint_history,
                       reviewer_authorization_checkpoint_history_sha256,
                       reviewer_authorization_status_history,
                       reviewer_authorization_status_history_sha256,
                       reviewer_authorization_status, reviewer_authorization_status_signature,
                       qualification_authority_allowed_signers,
                       qualification_authority_principal,
                       qualification_authority_allowed_signers_sha256)
    if any(item is not None for item in credential_args) and not all(item is not None for item in credential_args):
        raise RetentionError("reviewer authorization verification requires credential, signature, authority allowlist, authority principal, and authority allowlist digest")
    if any(item is not None for item in credential_args) and not all(supplied_signature_args):
        raise RetentionError("reviewer authorization credential cannot be checked without the signed review assertion")
    review_decision = review["decision"]
    review_signature_verified = False
    reviewer_authorization_credential_verified = False
    reviewer_authorization: dict[str, str] | None = None
    if not isinstance(review_decision, str) or review_decision not in {"NOT_RUN", "ACCEPT", "REJECT"}:
        raise RetentionError("review.decision must be NOT_RUN, ACCEPT, or REJECT")
    if review_decision == "NOT_RUN":
        if any(review[name] is not None for name in review_fields - {"decision"}):
            raise RetentionError("unrun review fields must remain null")
        if any(supplied_signature_args):
            raise RetentionError("a signature cannot be checked for a NOT_RUN review")
    else:
        for field in ("reviewer_principal", "qualification_ref", "conflict_check_ref"):
            if not isinstance(review[field], str) or not review[field].strip():
                missing.append(f"review.{field}")
        for field in ("qualification_policy_sha256", "allowed_signers_sha256"):
            if not isinstance(review[field], str) or not SHA256_RE.fullmatch(review[field]):
                missing.append(f"review.{field}")
        reviewed = _utc(review["reviewed_utc"], "review.reviewed_utc")
        if reviewed is None:
            missing.append("review.reviewed_utc")
        elif reviewed > datetime.now(timezone.utc) + timedelta(minutes=1):
            raise RetentionError("review.reviewed_utc cannot be in the future")
        if review["reviewer_principal"] and operator["principal"] and review["reviewer_principal"] == operator["principal"]:
            raise RetentionError("reviewer principal must differ from the operator principal")
        if review_allowed_signers_sha256 is not None:
            if not SHA256_RE.fullmatch(review_allowed_signers_sha256):
                raise RetentionError("expected allowed-signers digest must be lowercase SHA-256")
            if review["allowed_signers_sha256"] != review_allowed_signers_sha256:
                raise RetentionError("review allowlist digest does not match the expected digest")
        if all(supplied_signature_args) and not missing:
            assert review_signature is not None and review_allowed_signers is not None and review_principal is not None
            if review_principal != review["reviewer_principal"]:
                raise RetentionError("review principal does not match the packet assertion")
            if review_signature.is_symlink() or not review_signature.is_file() or review_signature.stat().st_size > MAX_CREDENTIAL_BYTES:
                raise RetentionError("review signature must be a regular file no larger than 64 KiB")
            if (review_allowed_signers.is_symlink() or not review_allowed_signers.is_file()
                    or review_allowed_signers.stat().st_size > MAX_ALLOWED_SIGNERS_BYTES):
                raise RetentionError("review allowed-signers policy must be a regular file no larger than 1 MiB")
            allowlist_digest = hashlib.sha256(review_allowed_signers.read_bytes()).hexdigest()
            if allowlist_digest != review["allowed_signers_sha256"]:
                raise RetentionError("review allowed-signers file does not match the packet's pinned digest")
            try:
                result = runner([
                    "ssh-keygen", "-Y", "verify", "-f", str(review_allowed_signers.resolve()),
                    "-I", review_principal, "-n", REVIEW_SIGNATURE_NAMESPACE,
                    "-s", str(review_signature.resolve()),
                ], check=False, capture_output=True, input=record_path.read_bytes(), timeout=60)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise RetentionError(f"review signature verification failed: {type(exc).__name__}") from exc
            if result.returncode:
                raise RetentionError("review signature verification failed")
            review_signature_verified = True
            if not all(item is not None for item in credential_args):
                raise RetentionError("signed review requires an authorization credential, status checkpoint and snapshot, their signatures, pinned authority policies, and authority principal")
            assert reviewer_credential is not None and reviewer_credential_signature is not None
            assert reviewer_authorization_checkpoint is not None
            assert reviewer_authorization_checkpoint_sha256 is not None
            assert reviewer_authorization_checkpoint_signature is not None
            assert reviewer_authorization_checkpoint_allowed_signers is not None
            assert reviewer_authorization_checkpoint_principal is not None
            assert reviewer_authorization_checkpoint_allowed_signers_sha256 is not None
            assert reviewer_authorization_checkpoint_history is not None
            assert reviewer_authorization_checkpoint_history_sha256 is not None
            assert reviewer_authorization_status_history is not None
            assert reviewer_authorization_status_history_sha256 is not None
            assert reviewer_authorization_status is not None and reviewer_authorization_status_signature is not None
            assert qualification_authority_allowed_signers is not None
            assert qualification_authority_principal is not None
            assert qualification_authority_allowed_signers_sha256 is not None
            assert reviewed is not None
            reviewer_authorization = _verify_reviewer_credential(
                reviewer_credential, reviewer_credential_signature,
                qualification_authority_allowed_signers, qualification_authority_principal,
                qualification_authority_allowed_signers_sha256,
                reviewer_authorization_checkpoint, reviewer_authorization_checkpoint_sha256,
                reviewer_authorization_checkpoint_signature,
                reviewer_authorization_checkpoint_allowed_signers,
                reviewer_authorization_checkpoint_principal,
                reviewer_authorization_checkpoint_allowed_signers_sha256,
                reviewer_authorization_checkpoint_history,
                reviewer_authorization_checkpoint_history_sha256,
                reviewer_authorization_status_history,
                reviewer_authorization_status_history_sha256,
                reviewer_authorization_status, reviewer_authorization_status_signature,
                reviewer_principal=review_principal,
                reviewer_allowed_signers_sha256=review["allowed_signers_sha256"],
                qualification_ref=review["qualification_ref"],
                qualification_policy_sha256=review["qualification_policy_sha256"],
                reviewed_utc=reviewed, runner=runner)
            reviewer_authorization_credential_verified = True
        elif not any(f"review.{field}" in missing for field in (
                "reviewer_principal", "qualification_ref", "qualification_policy_sha256",
                "conflict_check_ref", "allowed_signers_sha256", "reviewed_utc")):
            missing.append("review.signature_verification")

    normalized_evidence, missing_kinds = _validate_evidence(record["evidence"], evidence_root)
    missing.extend(f"evidence.{kind}" for kind in missing_kinds)
    if normalized_evidence and not operator["principal"]:
        missing.append("operator.principal")
    if missing:
        decision = "NOT_RUN"
    elif review_signature_verified:
        decision = "SIGNED_REVIEW_ASSERTION_BOUND" if review_decision == "ACCEPT" else "SIGNED_REJECTION_ASSERTION_BOUND"
    else:
        decision = "READY_FOR_INDEPENDENT_REVIEW"
    return {
        "schema_version": 1,
        "decision": decision,
        "record_sha256": hashlib.sha256(record_path.read_bytes()).hexdigest(),
        "source_commit": bundle_report["source_commit"],
        "repository": bundle_report["repository"],
        "source_workflow_run_id": bundle_report["source_workflow_run_id"],
        "verification_workflow_run_id": bundle_report["verification_workflow_run_id"],
        "github_artifact_id": bundle_report["github_artifact_id"],
        "github_artifact_archive_sha256": bundle_report["github_artifact_archive_sha256"],
        "github_artifact_expires_at": bundle_report["github_artifact_expires_at"],
        "bundle_sha256": bundle_report["bundle_sha256"],
        "missing": sorted(set(missing)),
        "review_decision": review_decision,
        "reviewer_principal": review.get("reviewer_principal"),
        "qualification_ref": review.get("qualification_ref"),
        "qualification_policy_sha256": review.get("qualification_policy_sha256"),
        "review_signature_verified": review_signature_verified,
        "review_signature_sha256": hashlib.sha256(review_signature.read_bytes()).hexdigest() if review_signature_verified and review_signature else None,
        "review_allowed_signers_sha256": review.get("allowed_signers_sha256") if review_signature_verified else None,
        "reviewer_authorization_credential_signature_verified": reviewer_authorization_credential_verified,
        "reviewer_authorization_credential_sha256": reviewer_authorization["credential_sha256"] if reviewer_authorization else None,
        "reviewer_authorization_signature_sha256": reviewer_authorization["signature_sha256"] if reviewer_authorization else None,
        "qualification_authority_principal": reviewer_authorization["authority_principal"] if reviewer_authorization else None,
        "qualification_authority_allowed_signers_sha256": reviewer_authorization["authority_allowed_signers_sha256"] if reviewer_authorization else None,
        "reviewer_authorization_status_sha256": reviewer_authorization["status_sha256"] if reviewer_authorization else None,
        "reviewer_authorization_status_signature_sha256": reviewer_authorization["status_signature_sha256"] if reviewer_authorization else None,
        "reviewer_authorization_status_id": reviewer_authorization["status_id"] if reviewer_authorization else None,
        "reviewer_authorization_status_sequence": int(reviewer_authorization["status_sequence"]) if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_sha256": reviewer_authorization.get("checkpoint_sha256") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_id": reviewer_authorization.get("checkpoint_id") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_minimum_sequence": int(reviewer_authorization["checkpoint_minimum_sequence"]) if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_status_history_manifest_sha256": reviewer_authorization.get("checkpoint_status_history_manifest_sha256") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_status_tip_sha256": reviewer_authorization.get("checkpoint_status_tip_sha256") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_status_tip_sequence": int(reviewer_authorization["checkpoint_status_tip_sequence"]) if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_authority_allowed_signers_sha256": reviewer_authorization.get("checkpoint_authority_allowed_signers_sha256") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_signature_sha256": reviewer_authorization.get("checkpoint_signature_sha256") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_approver_principal": reviewer_authorization.get("checkpoint_approver_principal") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_allowed_signers_sha256": reviewer_authorization.get("checkpoint_allowed_signers_sha256") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_signature_verified": reviewer_authorization is not None,
        "reviewer_authorization_checkpoint_history_manifest_sha256": reviewer_authorization.get("checkpoint_history_manifest_sha256") if reviewer_authorization else None,
        "reviewer_authorization_checkpoint_history_count": int(reviewer_authorization["checkpoint_history_count"]) if reviewer_authorization else None,
        "reviewer_authorization_status_history_manifest_sha256": reviewer_authorization.get("status_history_manifest_sha256") if reviewer_authorization else None,
        "reviewer_authorization_status_history_count": int(reviewer_authorization["status_history_count"]) if reviewer_authorization else None,
        "assertions_authenticated": False,
        "independent_review_authenticated": False,
        "production_identity_verified": False,
        "offhost_retention_verified": False,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "restore_scope": "packet consistency and local byte-for-byte bundle verification only",
        "evidence": normalized_evidence,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init_parser = commands.add_parser("init")
    init_parser.add_argument("--bundle", type=Path, required=True)
    init_parser.add_argument("--record-out", type=Path, required=True)
    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("--bundle", type=Path, required=True)
    verify_parser.add_argument("--restored-bundle", type=Path, required=True)
    verify_parser.add_argument("--record", type=Path, required=True)
    verify_parser.add_argument("--evidence-root", type=Path, required=True)
    verify_parser.add_argument("--report-out", type=Path, required=True)
    verify_parser.add_argument("--review-signature", type=Path)
    verify_parser.add_argument("--review-allowed-signers", type=Path)
    verify_parser.add_argument("--review-principal")
    verify_parser.add_argument("--review-allowed-signers-sha256")
    verify_parser.add_argument("--reviewer-credential", type=Path)
    verify_parser.add_argument("--reviewer-credential-signature", type=Path)
    verify_parser.add_argument("--reviewer-authorization-checkpoint", type=Path)
    verify_parser.add_argument("--reviewer-authorization-checkpoint-sha256")
    verify_parser.add_argument("--reviewer-authorization-checkpoint-signature", type=Path)
    verify_parser.add_argument("--reviewer-authorization-checkpoint-allowed-signers", type=Path)
    verify_parser.add_argument("--reviewer-authorization-checkpoint-principal")
    verify_parser.add_argument("--reviewer-authorization-checkpoint-allowed-signers-sha256")
    verify_parser.add_argument("--reviewer-authorization-checkpoint-history", type=Path)
    verify_parser.add_argument("--reviewer-authorization-checkpoint-history-sha256")
    verify_parser.add_argument("--reviewer-authorization-status-history", type=Path)
    verify_parser.add_argument("--reviewer-authorization-status-history-sha256")
    verify_parser.add_argument("--reviewer-authorization-status", type=Path)
    verify_parser.add_argument("--reviewer-authorization-status-signature", type=Path)
    verify_parser.add_argument("--qualification-authority-allowed-signers", type=Path)
    verify_parser.add_argument("--qualification-authority-principal")
    verify_parser.add_argument("--qualification-authority-allowed-signers-sha256")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            record = initialize_record(args.bundle, args.record_out)
            report = {"decision": "NOT_RUN", "record_out": str(args.record_out),
                      "bundle_sha256": record["bundle_source"]["bundle_sha256"],
                      "assertions_authenticated": False, "offhost_retention_verified": False}
        else:
            report = verify_record(
                args.bundle, args.record, args.evidence_root, args.restored_bundle,
                review_signature=args.review_signature,
                review_allowed_signers=args.review_allowed_signers,
                review_principal=args.review_principal,
                review_allowed_signers_sha256=args.review_allowed_signers_sha256,
                reviewer_credential=args.reviewer_credential,
                reviewer_credential_signature=args.reviewer_credential_signature,
                reviewer_authorization_checkpoint=args.reviewer_authorization_checkpoint,
                reviewer_authorization_checkpoint_sha256=args.reviewer_authorization_checkpoint_sha256,
                reviewer_authorization_checkpoint_signature=args.reviewer_authorization_checkpoint_signature,
                reviewer_authorization_checkpoint_allowed_signers=args.reviewer_authorization_checkpoint_allowed_signers,
                reviewer_authorization_checkpoint_principal=args.reviewer_authorization_checkpoint_principal,
                reviewer_authorization_checkpoint_allowed_signers_sha256=args.reviewer_authorization_checkpoint_allowed_signers_sha256,
                reviewer_authorization_checkpoint_history=args.reviewer_authorization_checkpoint_history,
                reviewer_authorization_checkpoint_history_sha256=args.reviewer_authorization_checkpoint_history_sha256,
                reviewer_authorization_status_history=args.reviewer_authorization_status_history,
                reviewer_authorization_status_history_sha256=args.reviewer_authorization_status_history_sha256,
                reviewer_authorization_status=args.reviewer_authorization_status,
                reviewer_authorization_status_signature=args.reviewer_authorization_status_signature,
                qualification_authority_allowed_signers=args.qualification_authority_allowed_signers,
                qualification_authority_principal=args.qualification_authority_principal,
                qualification_authority_allowed_signers_sha256=args.qualification_authority_allowed_signers_sha256,
            )
            raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")
            fd = os.open(args.report_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
    except (OSError, ValueError, BundleError) as exc:
        print(f"ERROR: monitoring evidence retention verification failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
