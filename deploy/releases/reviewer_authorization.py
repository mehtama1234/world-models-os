"""Verify signed reviewer authorization credential declarations."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REVIEWER_AUTHORIZATION_NAMESPACE = "worldos-reviewer-authorization-v1"
REVIEWER_AUTHORIZATION_STATUS_NAMESPACE = "worldos-reviewer-authorization-status-v1"
REVIEWER_AUTHORIZATION_CHECKPOINT_NAMESPACE = "worldos-reviewer-authorization-status-checkpoint-v1"
MAX_CREDENTIAL_BYTES = 64 * 1024
MAX_ALLOWED_SIGNERS_BYTES = 1024 * 1024
MAX_STATUS_VALIDITY = timedelta(hours=24)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def verify_status_checkpoint_binding(checkpoint: dict[str, str], history: dict[str, Any], tip: dict[str, Any]) -> None:
    """Require the independently signed checkpoint to anchor this exact history and status tip."""
    if (checkpoint.get("checkpoint_status_history_manifest_sha256") != history.get("manifest_sha256")
            or checkpoint.get("checkpoint_status_tip_sha256") != tip.get("status_sha256")
            or checkpoint.get("checkpoint_status_tip_sequence") != str(tip.get("sequence"))):
        raise RetentionError("reviewer authorization checkpoint does not bind the current status history tip")


class RetentionError(ValueError):
    """Malformed or untrusted reviewer authorization declaration."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RetentionError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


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


def verify_reviewer_credential(
    credential_path: Path, signature_path: Path, authority_allowed_signers: Path,
    authority_principal: str, authority_allowed_signers_sha256: str,
    checkpoint_path: Path, checkpoint_sha256: str,
    checkpoint_signature_path: Path, checkpoint_allowed_signers: Path,
    checkpoint_principal: str, checkpoint_allowed_signers_sha256: str,
    checkpoint_history_path: Path, checkpoint_history_sha256: str,
    status_history_path: Path, status_history_sha256: str,
    status_path: Path, status_signature_path: Path,
    *, reviewer_principal: str, reviewer_allowed_signers_sha256: str,
    qualification_ref: str, qualification_policy_sha256: str, reviewed_utc: datetime,
    runner: Any, required_scope: str = "monitoring_evidence_retention",
) -> dict[str, str]:
    """Verify a signed reviewer authorization credential and return its byte digest.

    This checks declared credential bindings and key possession, not real-world
    authority standing, reviewer identity, or professional qualification.
    """
    if credential_path.is_symlink() or not credential_path.is_file() or credential_path.stat().st_size > MAX_CREDENTIAL_BYTES:
        raise RetentionError("reviewer authorization credential must be a regular file no larger than 64 KiB")
    if signature_path.is_symlink() or not signature_path.is_file() or signature_path.stat().st_size > MAX_CREDENTIAL_BYTES:
        raise RetentionError("reviewer authorization signature must be a regular file no larger than 64 KiB")
    if (authority_allowed_signers.is_symlink() or not authority_allowed_signers.is_file()
            or authority_allowed_signers.stat().st_size > MAX_ALLOWED_SIGNERS_BYTES):
        raise RetentionError("qualification authority allowed-signers policy must be a regular file no larger than 1 MiB")
    if not isinstance(authority_principal, str) or not authority_principal.strip():
        raise RetentionError("qualification authority principal must be nonempty")
    if not isinstance(authority_allowed_signers_sha256, str) or not SHA256_RE.fullmatch(authority_allowed_signers_sha256):
        raise RetentionError("qualification authority allowlist digest must be lowercase SHA-256")
    if hashlib.sha256(authority_allowed_signers.read_bytes()).hexdigest() != authority_allowed_signers_sha256:
        raise RetentionError("qualification authority allowed-signers policy does not match its pinned digest")
    raw = credential_path.read_bytes()
    try:
        credential = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                                parse_constant=lambda value: (_ for _ in ()).throw(RetentionError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, RetentionError) as exc:
        raise RetentionError("reviewer authorization credential must be unambiguous UTF-8 JSON") from exc
    fields = {"schema_version", "credential_id", "reviewer_principal", "review_allowed_signers_sha256",
              "qualification_ref", "qualification_policy_sha256", "scopes", "valid_from_utc", "valid_until_utc"}
    if not isinstance(credential, dict) or set(credential) != fields:
        raise RetentionError("reviewer authorization credential fields do not match schema version 1")
    if type(credential["schema_version"]) is not int or credential["schema_version"] != 1:
        raise RetentionError("reviewer authorization credential schema_version must be 1")
    for name in ("credential_id", "reviewer_principal", "qualification_ref"):
        if not isinstance(credential[name], str) or not credential[name].strip():
            raise RetentionError(f"reviewer authorization credential {name} must be nonempty")
    for name in ("review_allowed_signers_sha256", "qualification_policy_sha256"):
        if not isinstance(credential[name], str) or not SHA256_RE.fullmatch(credential[name]):
            raise RetentionError(f"reviewer authorization credential {name} must be lowercase SHA-256")
    if credential["reviewer_principal"] != reviewer_principal:
        raise RetentionError("reviewer authorization credential principal does not match the review")
    if credential["review_allowed_signers_sha256"] != reviewer_allowed_signers_sha256:
        raise RetentionError("reviewer authorization credential does not bind the review signing policy")
    if credential["qualification_ref"] != qualification_ref:
        raise RetentionError("reviewer authorization credential does not bind the qualification reference")
    if credential["qualification_policy_sha256"] != qualification_policy_sha256:
        raise RetentionError("reviewer authorization credential does not bind the qualification policy digest")
    if not isinstance(credential["scopes"], list) or credential["scopes"] != [required_scope]:
        raise RetentionError(f"reviewer authorization credential scope must be {required_scope} only")
    valid_from = _utc(credential["valid_from_utc"], "credential.valid_from_utc")
    valid_until = _utc(credential["valid_until_utc"], "credential.valid_until_utc")
    if valid_from is None or valid_until is None or valid_from >= valid_until:
        raise RetentionError("reviewer authorization credential validity window is invalid")
    if not (valid_from <= reviewed_utc < valid_until):
        raise RetentionError("reviewed_utc is outside the reviewer authorization credential validity window")
    try:
        result = runner([
            "ssh-keygen", "-Y", "verify", "-f", str(authority_allowed_signers.resolve()),
            "-I", authority_principal, "-n", REVIEWER_AUTHORIZATION_NAMESPACE,
            "-s", str(signature_path.resolve()),
        ], check=False, capture_output=True, input=raw, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RetentionError(f"reviewer authorization signature verification failed: {type(exc).__name__}") from exc
    if result.returncode:
        raise RetentionError("reviewer authorization credential signature verification failed")
    status = _verify_status_snapshot(
        status_path, status_signature_path, authority_allowed_signers, authority_principal,
        checkpoint_path, checkpoint_sha256,
        checkpoint_signature_path, checkpoint_allowed_signers, checkpoint_principal,
        checkpoint_allowed_signers_sha256,
        credential_id=credential["credential_id"], reviewed_utc=reviewed_utc,
        authority_allowed_signers_sha256=authority_allowed_signers_sha256,
        runner=runner,
    )
    from verify_reviewer_checkpoint_chain import verify_chain
    history = verify_chain(checkpoint_history_path, checkpoint_history_sha256, runner=runner)
    latest = history["checkpoint_history"][-1]
    if (latest["checkpoint_sha256"] != status["checkpoint_sha256"]
            or str(latest["minimum_sequence"]) != status["checkpoint_minimum_sequence"]
            or latest["status_history_manifest_sha256"] != status["checkpoint_status_history_manifest_sha256"]
            or latest["status_tip_sha256"] != status["checkpoint_status_tip_sha256"]
            or str(latest["status_tip_sequence"]) != status["checkpoint_status_tip_sequence"]
            or latest["approver_principal"] != status["checkpoint_approver_principal"]
            or latest["allowed_signers_sha256"] != status["checkpoint_allowed_signers_sha256"]
            or latest["authority_allowed_signers_sha256"] != status["checkpoint_authority_allowed_signers_sha256"]
            or latest["signature_sha256"] != status["checkpoint_signature_sha256"]):
        raise RetentionError("checkpoint history tip does not match the current signed checkpoint")
    from verify_reviewer_status_chain import verify_status_chain
    status_history = verify_status_chain(status_history_path, status_history_sha256, runner=runner)
    status_tip = status_history["status_history"][-1]
    if (status_tip["status_sha256"] != status["status_sha256"]
            or status_tip["signature_sha256"] != status["status_signature_sha256"]
            or str(status_tip["sequence"]) != status["status_sequence"]
            or status_tip["status_id"] != status["status_id"]
            or status_tip["authority_principal"] != authority_principal
            or status_tip["allowed_signers_sha256"] != authority_allowed_signers_sha256):
        raise RetentionError("reviewer status history tip does not match the current signed status snapshot")
    verify_status_checkpoint_binding(status, status_history, status_tip)
    return {
        "credential_sha256": hashlib.sha256(raw).hexdigest(),
        "signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest(),
        "authority_principal": authority_principal,
        "authority_allowed_signers_sha256": authority_allowed_signers_sha256,
        **status,
        "checkpoint_history_manifest_sha256": history["manifest_sha256"],
        "checkpoint_history_count": str(history["checkpoint_count"]),
        "status_history_manifest_sha256": status_history["manifest_sha256"],
        "status_history_count": str(status_history["status_count"]),
    }


def _verify_status_snapshot(
    status_path: Path, signature_path: Path, authority_allowed_signers: Path,
    authority_principal: str, checkpoint_path: Path, checkpoint_sha256: str,
    checkpoint_signature_path: Path, checkpoint_allowed_signers: Path,
    checkpoint_principal: str, checkpoint_allowed_signers_sha256: str, *,
    credential_id: str, reviewed_utc: datetime,
    authority_allowed_signers_sha256: str, runner: Any,
) -> dict[str, str]:
    checkpoint = _read_status_checkpoint(
        checkpoint_path, checkpoint_sha256, checkpoint_signature_path,
        checkpoint_allowed_signers, checkpoint_principal, checkpoint_allowed_signers_sha256,
        reviewed_utc, qualification_authority_principal=authority_principal,
        authority_allowed_signers_sha256=authority_allowed_signers_sha256,
        runner=runner,
    )
    if status_path.is_symlink() or not status_path.is_file() or status_path.stat().st_size > MAX_CREDENTIAL_BYTES:
        raise RetentionError("reviewer authorization status snapshot must be a regular file no larger than 64 KiB")
    if signature_path.is_symlink() or not signature_path.is_file() or signature_path.stat().st_size > MAX_CREDENTIAL_BYTES:
        raise RetentionError("reviewer authorization status signature must be a regular file no larger than 64 KiB")
    raw = status_path.read_bytes()
    try:
        status = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(RetentionError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, RetentionError) as exc:
        raise RetentionError("reviewer authorization status must be unambiguous UTF-8 JSON") from exc
    fields = {"schema_version", "status_id", "sequence", "previous_status_sha256", "issued_utc", "valid_until_utc", "revoked_credentials"}
    if not isinstance(status, dict) or set(status) != fields:
        raise RetentionError("reviewer authorization status fields do not match schema version 1")
    if type(status["schema_version"]) is not int or status["schema_version"] != 1:
        raise RetentionError("reviewer authorization status schema_version must be 1")
    if not isinstance(status["status_id"], str) or not status["status_id"].strip():
        raise RetentionError("reviewer authorization status_id must be nonempty")
    if type(status["sequence"]) is not int or status["sequence"] < 1:
        raise RetentionError("reviewer authorization status sequence must be a positive integer")
    previous_digest = status["previous_status_sha256"]
    if previous_digest is not None and (not isinstance(previous_digest, str) or not SHA256_RE.fullmatch(previous_digest)):
        raise RetentionError("status previous_status_sha256 must be null or lowercase SHA-256")
    issued = _utc(status["issued_utc"], "status.issued_utc")
    valid_until = _utc(status["valid_until_utc"], "status.valid_until_utc")
    if issued is None or valid_until is None or issued >= valid_until:
        raise RetentionError("reviewer authorization status validity window is invalid")
    if valid_until - issued > MAX_STATUS_VALIDITY:
        raise RetentionError("reviewer authorization status validity window exceeds 24 hours")
    if not (issued <= reviewed_utc < valid_until):
        raise RetentionError("reviewer authorization status snapshot does not cover reviewed_utc")
    if status["sequence"] < int(checkpoint["checkpoint_minimum_sequence"]):
        raise RetentionError("reviewer authorization status sequence is below the pinned checkpoint floor")
    revoked = status["revoked_credentials"]
    if not isinstance(revoked, list):
        raise RetentionError("revoked_credentials must be an array")
    seen: set[str] = set()
    revoked_at_review: datetime | None = None
    for item in revoked:
        if not isinstance(item, dict) or set(item) != {"credential_id", "revoked_utc"}:
            raise RetentionError("revoked credential entries must contain credential_id and revoked_utc only")
        item_id = item["credential_id"]
        if not isinstance(item_id, str) or not item_id.strip() or item_id in seen:
            raise RetentionError("revoked credential identifiers must be nonempty and unique")
        seen.add(item_id)
        revoked_utc = _utc(item["revoked_utc"], "revoked_credential.revoked_utc")
        if revoked_utc is None:
            raise RetentionError("revocation time is required")
        if item_id == credential_id:
            revoked_at_review = revoked_utc
    try:
        result = runner([
            "ssh-keygen", "-Y", "verify", "-f", str(authority_allowed_signers.resolve()),
            "-I", authority_principal, "-n", REVIEWER_AUTHORIZATION_STATUS_NAMESPACE,
            "-s", str(signature_path.resolve()),
        ], check=False, capture_output=True, input=raw, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RetentionError(f"reviewer authorization status signature verification failed: {type(exc).__name__}") from exc
    if result.returncode:
        raise RetentionError("reviewer authorization status signature verification failed")
    if revoked_at_review is not None and revoked_at_review <= reviewed_utc:
        raise RetentionError("reviewer authorization credential was revoked at the recorded review time")
    return {
        "status_sha256": hashlib.sha256(raw).hexdigest(),
        "status_signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest(),
        "status_id": status["status_id"],
        "status_sequence": str(status["sequence"]),
        "status_previous_sha256": previous_digest or "",
        "status_issued_utc": status["issued_utc"],
        "status_valid_until_utc": status["valid_until_utc"],
        **checkpoint,
    }


def _read_status_checkpoint(
    path: Path, expected_sha256: str, signature_path: Path,
    allowed_signers: Path, principal: str, allowed_signers_sha256: str,
    reviewed_utc: datetime, *, authority_allowed_signers_sha256: str,
    qualification_authority_principal: str, runner: Any,
) -> dict[str, str]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_CREDENTIAL_BYTES:
        raise RetentionError("reviewer authorization status checkpoint must be a regular file no larger than 64 KiB")
    if not isinstance(expected_sha256, str) or not SHA256_RE.fullmatch(expected_sha256):
        raise RetentionError("reviewer authorization status checkpoint digest must be lowercase SHA-256")
    raw = path.read_bytes()
    actual_sha256 = hashlib.sha256(raw).hexdigest()
    if actual_sha256 != expected_sha256:
        raise RetentionError("reviewer authorization status checkpoint does not match its pinned digest")
    if signature_path.is_symlink() or not signature_path.is_file() or signature_path.stat().st_size > MAX_CREDENTIAL_BYTES:
        raise RetentionError("reviewer authorization status checkpoint signature must be a regular file no larger than 64 KiB")
    if allowed_signers.is_symlink() or not allowed_signers.is_file() or allowed_signers.stat().st_size > MAX_ALLOWED_SIGNERS_BYTES:
        raise RetentionError("status checkpoint allowed-signers policy must be a regular file no larger than 1 MiB")
    if allowed_signers_sha256 == authority_allowed_signers_sha256:
        raise RetentionError("status checkpoint signer policy must differ from the qualification authority policy")
    if not isinstance(principal, str) or not principal.strip():
        raise RetentionError("status checkpoint approver principal must be nonempty")
    if principal == qualification_authority_principal:
        raise RetentionError("status checkpoint approver principal must differ from the qualification authority principal")
    if not isinstance(allowed_signers_sha256, str) or not SHA256_RE.fullmatch(allowed_signers_sha256):
        raise RetentionError("status checkpoint allowed-signers digest must be lowercase SHA-256")
    if hashlib.sha256(allowed_signers.read_bytes()).hexdigest() != allowed_signers_sha256:
        raise RetentionError("status checkpoint allowed-signers policy does not match its pinned digest")
    try:
        checkpoint = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                                parse_constant=lambda value: (_ for _ in ()).throw(RetentionError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, RetentionError) as exc:
        raise RetentionError("reviewer authorization status checkpoint must be unambiguous UTF-8 JSON") from exc
    fields = {"schema_version", "checkpoint_id", "minimum_sequence", "previous_checkpoint_sha256", "authority_allowed_signers_sha256",
              "status_history_manifest_sha256", "status_tip_sha256", "status_tip_sequence", "issued_utc", "valid_until_utc"}
    if not isinstance(checkpoint, dict) or set(checkpoint) != fields:
        raise RetentionError("reviewer authorization status checkpoint fields do not match schema version 1")
    if type(checkpoint["schema_version"]) is not int or checkpoint["schema_version"] != 1:
        raise RetentionError("reviewer authorization status checkpoint schema_version must be 1")
    if not isinstance(checkpoint["checkpoint_id"], str) or not checkpoint["checkpoint_id"].strip():
        raise RetentionError("reviewer authorization status checkpoint_id must be nonempty")
    if type(checkpoint["minimum_sequence"]) is not int or checkpoint["minimum_sequence"] < 1:
        raise RetentionError("reviewer authorization checkpoint minimum_sequence must be a positive integer")
    if (not isinstance(checkpoint["status_history_manifest_sha256"], str)
            or not SHA256_RE.fullmatch(checkpoint["status_history_manifest_sha256"])
            or not isinstance(checkpoint["status_tip_sha256"], str)
            or not SHA256_RE.fullmatch(checkpoint["status_tip_sha256"])
            or type(checkpoint["status_tip_sequence"]) is not int
            or checkpoint["status_tip_sequence"] < 1):
        raise RetentionError("reviewer authorization checkpoint status-history bindings are invalid")
    previous_digest = checkpoint["previous_checkpoint_sha256"]
    if previous_digest is not None and (not isinstance(previous_digest, str) or not SHA256_RE.fullmatch(previous_digest)):
        raise RetentionError("checkpoint previous_checkpoint_sha256 must be null or lowercase SHA-256")
    policy_sha256 = checkpoint["authority_allowed_signers_sha256"]
    if not isinstance(policy_sha256, str) or not SHA256_RE.fullmatch(policy_sha256):
        raise RetentionError("checkpoint authority allowed-signers digest must be lowercase SHA-256")
    if policy_sha256 != authority_allowed_signers_sha256:
        raise RetentionError("status checkpoint does not bind the supplied authority allowed-signers policy")
    try:
        result = runner([
            "ssh-keygen", "-Y", "verify", "-f", str(allowed_signers.resolve()),
            "-I", principal, "-n", REVIEWER_AUTHORIZATION_CHECKPOINT_NAMESPACE,
            "-s", str(signature_path.resolve()),
        ], check=False, capture_output=True, input=raw, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RetentionError(f"reviewer status checkpoint signature verification failed: {type(exc).__name__}") from exc
    if result.returncode:
        raise RetentionError("reviewer status checkpoint signature verification failed")
    issued = _utc(checkpoint["issued_utc"], "checkpoint.issued_utc")
    valid_until = _utc(checkpoint["valid_until_utc"], "checkpoint.valid_until_utc")
    if issued is None or valid_until is None or issued >= valid_until:
        raise RetentionError("reviewer authorization status checkpoint validity window is invalid")
    if valid_until - issued > MAX_STATUS_VALIDITY:
        raise RetentionError("reviewer authorization status checkpoint validity window exceeds 24 hours")
    if not (issued <= reviewed_utc < valid_until):
        raise RetentionError("reviewer authorization status checkpoint does not cover reviewed_utc")
    return {
        "checkpoint_sha256": actual_sha256,
        "checkpoint_id": checkpoint["checkpoint_id"],
        "checkpoint_minimum_sequence": str(checkpoint["minimum_sequence"]),
        "checkpoint_status_history_manifest_sha256": checkpoint["status_history_manifest_sha256"],
        "checkpoint_status_tip_sha256": checkpoint["status_tip_sha256"],
        "checkpoint_status_tip_sequence": str(checkpoint["status_tip_sequence"]),
        "checkpoint_previous_sha256": previous_digest or "",
        "checkpoint_authority_allowed_signers_sha256": policy_sha256,
        "checkpoint_signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest(),
        "checkpoint_approver_principal": principal,
        "checkpoint_allowed_signers_sha256": allowed_signers_sha256,
    }

