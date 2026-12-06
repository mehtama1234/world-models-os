#!/usr/bin/env python3
"""Verify a signed, hash-linked history of reviewer status checkpoints."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from reviewer_authorization import (
    MAX_ALLOWED_SIGNERS_BYTES, MAX_CREDENTIAL_BYTES, RetentionError,
    REVIEWER_AUTHORIZATION_CHECKPOINT_NAMESPACE, SHA256_RE, _utc, _unique_object,
)

MAX_HISTORY_BYTES = 1024 * 1024
MAX_CHECKPOINTS = 1000


def _json(path: Path, limit: int) -> tuple[Any, bytes]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise RetentionError("history input must be a regular file within its size limit")
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(RetentionError(item)))
    except (UnicodeDecodeError, json.JSONDecodeError, RetentionError) as exc:
        raise RetentionError("history input must be unambiguous UTF-8 JSON") from exc
    return value, raw


def _input_path(root: Path, name: Any) -> Path:
    if not isinstance(name, str) or not name:
        raise RetentionError("history paths must be nonempty relative paths")
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise RetentionError("history paths must stay inside the manifest directory")
    path = root.joinpath(*relative.parts)
    if path.is_symlink():
        raise RetentionError("history inputs must not be symlinks")
    try:
        path.resolve(strict=True).relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise RetentionError("history inputs must stay inside the manifest directory") from exc
    return path


def verify_chain(manifest_path: Path, expected_manifest_sha256: str, *, runner: Any = subprocess.run) -> dict[str, Any]:
    manifest, manifest_raw = _json(manifest_path, MAX_HISTORY_BYTES)
    manifest_digest = hashlib.sha256(manifest_raw).hexdigest()
    if not isinstance(expected_manifest_sha256, str) or not SHA256_RE.fullmatch(expected_manifest_sha256):
        raise RetentionError("manifest digest must be lowercase SHA-256")
    if manifest_digest != expected_manifest_sha256:
        raise RetentionError("checkpoint history manifest does not match its governed digest")
    if (not isinstance(manifest, dict) or set(manifest) != {"schema_version", "history_id", "qualification_authority_principal", "checkpoints"}
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or not isinstance(manifest["history_id"], str) or not manifest["history_id"].strip()
            or not isinstance(manifest["qualification_authority_principal"], str)
            or not manifest["qualification_authority_principal"].strip()):
        raise RetentionError("checkpoint history manifest fields do not match schema version 1")
    entries = manifest["checkpoints"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_CHECKPOINTS:
        raise RetentionError("checkpoint history must contain 1 to 1000 entries")
    root = manifest_path.parent.resolve(strict=True)
    verified: list[dict[str, Any]] = []
    prior_digest: str | None = None
    prior_sequence = 0
    prior_status_tip_sequence = 0
    prior_issued: datetime | None = None
    seen_ids: set[str] = set()
    for index, entry in enumerate(entries):
        fields = {"checkpoint", "signature", "allowed_signers", "principal", "allowed_signers_sha256",
                  "authority_allowed_signers_sha256", "expected_sha256"}
        if not isinstance(entry, dict) or set(entry) != fields:
            raise RetentionError(f"checkpoint history entry {index} fields do not match schema version 1")
        checkpoint_path = _input_path(root, entry["checkpoint"])
        signature_path = _input_path(root, entry["signature"])
        signers_path = _input_path(root, entry["allowed_signers"])
        checkpoint, raw = _json(checkpoint_path, MAX_CREDENTIAL_BYTES)
        if not isinstance(checkpoint, dict) or set(checkpoint) != {
                "schema_version", "checkpoint_id", "minimum_sequence", "previous_checkpoint_sha256",
                "authority_allowed_signers_sha256", "status_history_manifest_sha256",
                "status_tip_sha256", "status_tip_sequence", "issued_utc", "valid_until_utc"}:
            raise RetentionError(f"checkpoint history entry {index} has invalid checkpoint fields")
        if type(checkpoint["schema_version"]) is not int or checkpoint["schema_version"] != 1:
            raise RetentionError(f"checkpoint history entry {index} has an unsupported schema version")
        digest = hashlib.sha256(raw).hexdigest()
        if entry["expected_sha256"] != digest or not SHA256_RE.fullmatch(str(entry["expected_sha256"])):
            raise RetentionError(f"checkpoint history entry {index} digest does not match")
        if checkpoint["previous_checkpoint_sha256"] != prior_digest:
            raise RetentionError(f"checkpoint history entry {index} does not link to its predecessor")
        if type(checkpoint["minimum_sequence"]) is not int or checkpoint["minimum_sequence"] < 1:
            raise RetentionError(f"checkpoint history entry {index} has an invalid sequence floor")
        if checkpoint["minimum_sequence"] < prior_sequence:
            raise RetentionError(f"checkpoint history entry {index} lowers the accepted sequence floor")
        if (not isinstance(checkpoint["status_history_manifest_sha256"], str)
                or not SHA256_RE.fullmatch(checkpoint["status_history_manifest_sha256"])
                or not isinstance(checkpoint["status_tip_sha256"], str)
                or not SHA256_RE.fullmatch(checkpoint["status_tip_sha256"])
                or type(checkpoint["status_tip_sequence"]) is not int
                or checkpoint["status_tip_sequence"] < 1):
            raise RetentionError(f"checkpoint history entry {index} has invalid credential-status history bindings")
        if checkpoint["status_tip_sequence"] < prior_status_tip_sequence:
            raise RetentionError(f"checkpoint history entry {index} lowers the anchored credential-status sequence")
        checkpoint_id = checkpoint["checkpoint_id"]
        if not isinstance(checkpoint_id, str) or not checkpoint_id.strip() or checkpoint_id in seen_ids:
            raise RetentionError(f"checkpoint history entry {index} has a missing or repeated ID")
        seen_ids.add(checkpoint_id)
        issued = _utc(checkpoint["issued_utc"], f"checkpoint[{index}].issued_utc")
        valid_until = _utc(checkpoint["valid_until_utc"], f"checkpoint[{index}].valid_until_utc")
        if issued is None or valid_until is None or issued >= valid_until or valid_until - issued > timedelta(hours=24):
            raise RetentionError(f"checkpoint history entry {index} has an invalid validity window")
        if prior_issued is not None and issued < prior_issued:
            raise RetentionError(f"checkpoint history entry {index} predates its predecessor")
        policy = entry["allowed_signers_sha256"]
        if not isinstance(policy, str) or not SHA256_RE.fullmatch(policy):
            raise RetentionError(f"checkpoint history entry {index} signer policy digest is invalid")
        if signers_path.is_symlink() or not signers_path.is_file() or signers_path.stat().st_size > MAX_ALLOWED_SIGNERS_BYTES:
            raise RetentionError(f"checkpoint history entry {index} signer policy is invalid")
        if hashlib.sha256(signers_path.read_bytes()).hexdigest() != policy:
            raise RetentionError(f"checkpoint history entry {index} signer policy digest does not match")
        principal = entry["principal"]
        if not isinstance(principal, str) or not principal.strip() or principal == manifest["qualification_authority_principal"]:
            raise RetentionError(f"checkpoint history entry {index} approver principal is invalid")
        authority_policy = entry["authority_allowed_signers_sha256"]
        if (not isinstance(authority_policy, str) or not SHA256_RE.fullmatch(authority_policy)
                or checkpoint["authority_allowed_signers_sha256"] != authority_policy):
            raise RetentionError(f"checkpoint history entry {index} does not match its pinned authority policy")
        if signature_path.is_symlink() or not signature_path.is_file() or signature_path.stat().st_size > MAX_CREDENTIAL_BYTES:
            raise RetentionError(f"checkpoint history entry {index} signature is invalid")
        try:
            result = runner(["ssh-keygen", "-Y", "verify", "-f", str(signers_path.resolve()), "-I", principal,
                             "-n", REVIEWER_AUTHORIZATION_CHECKPOINT_NAMESPACE, "-s", str(signature_path.resolve())],
                            check=False, capture_output=True, input=raw, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RetentionError(f"checkpoint signature verification failed: {type(exc).__name__}") from exc
        if result.returncode:
            raise RetentionError(f"checkpoint history entry {index} signature verification failed")
        verified.append({"index": index, "checkpoint_id": checkpoint_id, "checkpoint_sha256": digest,
                         "previous_checkpoint_sha256": prior_digest, "minimum_sequence": checkpoint["minimum_sequence"],
                         "status_history_manifest_sha256": checkpoint["status_history_manifest_sha256"],
                         "status_tip_sha256": checkpoint["status_tip_sha256"],
                         "status_tip_sequence": checkpoint["status_tip_sequence"],
                         "approver_principal": principal, "allowed_signers_sha256": policy,
                         "authority_allowed_signers_sha256": authority_policy,
                         "signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest()})
        prior_digest, prior_sequence, prior_status_tip_sequence, prior_issued = (
            digest, checkpoint["minimum_sequence"], checkpoint["status_tip_sequence"], issued)
    return {"schema_version": 1, "history_id": manifest["history_id"], "manifest_sha256": manifest_digest,
            "checkpoint_count": len(verified),
            "chain_integrity_verified": True, "checkpoint_history": verified,
            "authority_latest_sequence_verified": False, "approver_identity_or_role_verified": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = verify_chain(args.manifest, args.manifest_sha256)
        output = args.report_out
        parent = output.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode) or stat.S_IMODE(parent.st_mode) & 0o077:
            raise RetentionError("report output directory must be a private mode-0700 directory")
        fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, sort_keys=True, indent=2)
            stream.write("\n")
    except (OSError, RetentionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"OK: verified {report['checkpoint_count']} signed checkpoints")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
