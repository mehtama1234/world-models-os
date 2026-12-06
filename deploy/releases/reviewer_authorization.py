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
MAX_CREDENTIAL_BYTES = 64 * 1024
MAX_ALLOWED_SIGNERS_BYTES = 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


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
    return {
        "credential_sha256": hashlib.sha256(raw).hexdigest(),
        "signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest(),
        "authority_principal": authority_principal,
        "authority_allowed_signers_sha256": authority_allowed_signers_sha256,
    }

