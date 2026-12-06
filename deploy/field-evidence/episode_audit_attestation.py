#!/usr/bin/env python3
"""Create and verify detached OpenSSH attestations for local episode audits."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import stat
import tempfile
from pathlib import Path
from typing import Any


NAMESPACE = "worldos-episode-audit-attestation-v1"
FIELD = "auditor_attestation"
MAX_PRIVATE_KEY_BYTES = 1024 * 1024


def canonical_report(report: dict[str, Any]) -> bytes:
    """Return stable report bytes with the detached signature envelope removed."""
    core = {key: value for key, value in report.items() if key != FIELD}
    return (json.dumps(core, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def sign_report(report: dict[str, Any], key: Path, principal: str, policy_sha256: str) -> dict[str, Any]:
    """Attach a detached signature; callers must independently pin the signer policy."""
    if not principal.strip():
        raise ValueError("auditor principal must be nonempty")
    if len(policy_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in policy_sha256):
        raise ValueError("auditor policy digest must be lowercase SHA-256")
    try:
        with os.fdopen(os.open(key, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as stream:
            key_info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(key_info.st_mode) or key_info.st_size > MAX_PRIVATE_KEY_BYTES
                    or stat.S_IMODE(key_info.st_mode) & 0o077 or key_info.st_uid != os.geteuid()):
                raise ValueError("auditor signing key must be an owned regular file with private permissions")
            key_bytes = stream.read(MAX_PRIVATE_KEY_BYTES + 1)
        if len(key_bytes) > MAX_PRIVATE_KEY_BYTES:
            raise ValueError("auditor signing key exceeds 1 MiB")
    except ValueError:
        raise
    except OSError as exc:
        raise ValueError("cannot safely read auditor signing key") from exc
    with tempfile.TemporaryDirectory(prefix="worldos-audit-sign-") as directory:
        payload = Path(directory) / "report.json"
        temporary_key = Path(directory) / "auditor-key"
        payload.write_bytes(canonical_report(report))
        temporary_key.write_bytes(key_bytes)
        temporary_key.chmod(0o600)
        try:
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(temporary_key), "-n", NAMESPACE, str(payload)],
                           check=True, capture_output=True, timeout=60)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"auditor report signing failed: {type(exc).__name__}") from exc
        signature = Path(str(payload) + ".sig").read_bytes()
    result = dict(report)
    result[FIELD] = {
        "schema": "worldos-episode-audit-attestation/v1",
        "principal": principal,
        "allowed_signers_sha256": policy_sha256,
        "report_sha256": hashlib.sha256(canonical_report(report)).hexdigest(),
        "signature_openssh": signature.decode("ascii"),
    }
    return result


def verify_report(report: dict[str, Any], allowed_signers: Path, principal: str, policy_sha256: str) -> None:
    """Verify the report's exact canonical content against a pinned OpenSSH policy."""
    envelope = report.get(FIELD)
    if not isinstance(envelope, dict) or envelope.get("schema") != "worldos-episode-audit-attestation/v1":
        raise ValueError("episode audit report is missing a supported auditor attestation")
    if envelope.get("principal") != principal:
        raise ValueError("episode audit attestation principal does not match configured principal")
    if envelope.get("allowed_signers_sha256") != policy_sha256:
        raise ValueError("episode audit attestation policy digest does not match configured pin")
    try:
        info = allowed_signers.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            raise ValueError("episode audit allowed-signers policy must be a regular file no larger than 1 MiB")
        policy = allowed_signers.read_bytes()
    except OSError as exc:
        raise ValueError("cannot read episode audit allowed-signers policy") from exc
    actual_policy_sha256 = hashlib.sha256(policy).hexdigest()
    if actual_policy_sha256 != policy_sha256:
        raise ValueError("episode audit allowed-signers policy does not match its pinned digest")
    payload_bytes = canonical_report(report)
    signature_text = envelope.get("signature_openssh")
    if not isinstance(signature_text, str) or len(signature_text) > 64 * 1024:
        raise ValueError("episode audit attestation signature must be a bounded string")
    if set(envelope) != {"schema", "principal", "allowed_signers_sha256", "report_sha256", "signature_openssh"}:
        raise ValueError("episode audit attestation has unexpected or missing fields")
    if envelope.get("report_sha256") != hashlib.sha256(payload_bytes).hexdigest():
        raise ValueError("episode audit attestation report digest does not match its content")
    with tempfile.TemporaryDirectory(prefix="worldos-audit-verify-") as directory:
        payload = Path(directory) / "report.json"
        signature = Path(directory) / "report.sig"
        pinned_policy = Path(directory) / "allowed_signers"
        payload.write_bytes(payload_bytes)
        pinned_policy.write_bytes(policy)
        try:
            signature.write_text(signature_text, encoding="ascii")
            result = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-f", str(pinned_policy), "-I", principal,
                 "-n", NAMESPACE, "-s", str(signature)],
                check=False, capture_output=True, input=payload_bytes, timeout=60,
            )
        except (KeyError, OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"episode audit attestation verification failed: {type(exc).__name__}") from exc
        if result.returncode:
            raise ValueError("episode audit attestation signature verification failed")
