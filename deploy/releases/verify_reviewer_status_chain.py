#!/usr/bin/env python3
"""Verify a digest-pinned, signed history of reviewer credential status snapshots."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from reviewer_authorization import (
    MAX_ALLOWED_SIGNERS_BYTES, MAX_CREDENTIAL_BYTES, RetentionError,
    REVIEWER_AUTHORIZATION_STATUS_NAMESPACE, SHA256_RE, _utc,
)
from verify_reviewer_checkpoint_chain import MAX_HISTORY_BYTES, MAX_CHECKPOINTS, _input_path, _json


def verify_status_chain(manifest_path: Path, expected_sha256: str, *, runner: Any = subprocess.run) -> dict[str, Any]:
    manifest, manifest_raw = _json(manifest_path, MAX_HISTORY_BYTES)
    manifest_digest = hashlib.sha256(manifest_raw).hexdigest()
    if not isinstance(expected_sha256, str) or not SHA256_RE.fullmatch(expected_sha256):
        raise RetentionError("status history manifest digest must be lowercase SHA-256")
    if manifest_digest != expected_sha256:
        raise RetentionError("reviewer status history manifest does not match its governed digest")
    fields = {"schema_version", "history_id", "qualification_authority_principal", "statuses"}
    if (not isinstance(manifest, dict) or set(manifest) != fields
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or not isinstance(manifest["history_id"], str) or not manifest["history_id"].strip()
            or not isinstance(manifest["qualification_authority_principal"], str)
            or not manifest["qualification_authority_principal"].strip()):
        raise RetentionError("reviewer status history manifest fields do not match schema version 1")
    entries = manifest["statuses"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_CHECKPOINTS:
        raise RetentionError("reviewer status history must contain 1 to 1000 entries")
    root = manifest_path.parent.resolve(strict=True)
    prior_digest: str | None = None
    prior_sequence = 0
    prior_issued: datetime | None = None
    prior_revocations: dict[str, str] = {}
    seen_ids: set[str] = set()
    verified: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        expected_fields = {"status", "signature", "allowed_signers", "principal", "allowed_signers_sha256", "expected_sha256"}
        if not isinstance(entry, dict) or set(entry) != expected_fields:
            raise RetentionError(f"reviewer status history entry {index} fields do not match schema version 1")
        status_path = _input_path(root, entry["status"])
        signature_path = _input_path(root, entry["signature"])
        signers_path = _input_path(root, entry["allowed_signers"])
        status, raw = _json(status_path, MAX_CREDENTIAL_BYTES)
        status_fields = {"schema_version", "status_id", "sequence", "previous_status_sha256", "issued_utc", "valid_until_utc", "revoked_credentials"}
        if not isinstance(status, dict) or set(status) != status_fields:
            raise RetentionError(f"reviewer status history entry {index} has invalid snapshot fields")
        if type(status["schema_version"]) is not int or status["schema_version"] != 1:
            raise RetentionError(f"reviewer status history entry {index} has an unsupported schema version")
        digest = hashlib.sha256(raw).hexdigest()
        if not isinstance(entry["expected_sha256"], str) or not SHA256_RE.fullmatch(entry["expected_sha256"]):
            raise RetentionError(f"reviewer status history entry {index} digest pin is invalid")
        if entry["expected_sha256"] != digest:
            raise RetentionError(f"reviewer status history entry {index} digest does not match")
        if status["previous_status_sha256"] != prior_digest:
            raise RetentionError(f"reviewer status history entry {index} does not link to its predecessor")
        if type(status["sequence"]) is not int or status["sequence"] <= prior_sequence:
            raise RetentionError(f"reviewer status history entry {index} sequence is not strictly increasing")
        status_id = status["status_id"]
        if not isinstance(status_id, str) or not status_id.strip() or status_id in seen_ids:
            raise RetentionError(f"reviewer status history entry {index} has a missing or repeated status ID")
        seen_ids.add(status_id)
        issued = _utc(status["issued_utc"], f"status[{index}].issued_utc")
        valid_until = _utc(status["valid_until_utc"], f"status[{index}].valid_until_utc")
        if issued is None or valid_until is None or issued >= valid_until or valid_until - issued > timedelta(hours=24):
            raise RetentionError(f"reviewer status history entry {index} has an invalid validity window")
        if prior_issued is not None and issued < prior_issued:
            raise RetentionError(f"reviewer status history entry {index} predates its predecessor")
        revocations = status["revoked_credentials"]
        if not isinstance(revocations, list):
            raise RetentionError(f"reviewer status history entry {index} revocations must be an array")
        current_revocations: dict[str, str] = {}
        for item in revocations:
            if not isinstance(item, dict) or set(item) != {"credential_id", "revoked_utc"}:
                raise RetentionError(f"reviewer status history entry {index} has malformed revocation data")
            credential_id = item["credential_id"]
            revoked_utc = item["revoked_utc"]
            parsed_revoked = _utc(revoked_utc, f"status[{index}].revoked_utc")
            if (not isinstance(credential_id, str) or not credential_id.strip() or parsed_revoked is None
                    or credential_id in current_revocations):
                raise RetentionError(f"reviewer status history entry {index} has duplicate or invalid revocation data")
            current_revocations[credential_id] = revoked_utc
        if any(current_revocations.get(key) != value for key, value in prior_revocations.items()):
            raise RetentionError(f"reviewer status history entry {index} removes or rewrites an earlier revocation")
        prior_revocations = current_revocations
        policy = entry["allowed_signers_sha256"]
        if not isinstance(policy, str) or not SHA256_RE.fullmatch(policy):
            raise RetentionError(f"reviewer status history entry {index} signer policy digest is invalid")
        if signers_path.is_symlink() or not signers_path.is_file() or signers_path.stat().st_size > MAX_ALLOWED_SIGNERS_BYTES:
            raise RetentionError(f"reviewer status history entry {index} signer policy is invalid")
        if hashlib.sha256(signers_path.read_bytes()).hexdigest() != policy:
            raise RetentionError(f"reviewer status history entry {index} signer policy digest does not match")
        principal = entry["principal"]
        if not isinstance(principal, str) or not principal.strip():
            raise RetentionError(f"reviewer status history entry {index} authority principal is invalid")
        if signature_path.is_symlink() or not signature_path.is_file() or signature_path.stat().st_size > MAX_CREDENTIAL_BYTES:
            raise RetentionError(f"reviewer status history entry {index} signature is invalid")
        try:
            result = runner(["ssh-keygen", "-Y", "verify", "-f", str(signers_path.resolve()), "-I", principal,
                             "-n", REVIEWER_AUTHORIZATION_STATUS_NAMESPACE, "-s", str(signature_path.resolve())],
                            check=False, capture_output=True, input=raw, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RetentionError(f"reviewer status signature verification failed: {type(exc).__name__}") from exc
        if result.returncode:
            raise RetentionError(f"reviewer status history entry {index} signature verification failed")
        verified.append({"index": index, "status_id": status_id, "status_sha256": digest,
                         "previous_status_sha256": prior_digest, "sequence": status["sequence"],
                         "authority_principal": principal, "allowed_signers_sha256": policy,
                         "signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest(),
                         "revocation_count": len(current_revocations)})
        prior_digest, prior_sequence, prior_issued = digest, status["sequence"], issued
    if verified[-1]["authority_principal"] != manifest["qualification_authority_principal"]:
        raise RetentionError("reviewer status history tip principal does not match its manifest")
    return {"schema_version": 1, "history_id": manifest["history_id"], "manifest_sha256": manifest_digest,
            "status_count": len(verified), "status_chain_integrity_verified": True,
            "status_history": verified, "authority_latest_sequence_verified": False,
            "authority_identity_verified": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = verify_status_chain(args.manifest, args.manifest_sha256)
        parent = args.report_out.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode) or stat.S_IMODE(parent.st_mode) & 0o077:
            raise RetentionError("report output directory must be a private mode-0700 directory")
        fd = os.open(args.report_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, sort_keys=True, indent=2)
            stream.write("\n")
    except (OSError, RetentionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"OK: verified {report['status_count']} signed status snapshots")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
