#!/usr/bin/env python3
"""Audit a local episode/receipt/source-file link without contacting WorldOS."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

from verify_source_files import BOUND_RECEIPT_SCHEMA, RECEIPT_SCHEMA, verify_sources
from episode_audit_attestation import canonical_report, sign_report, verify_report


AUDIT_SCHEMA = "worldos-episode-source-receipt-audit/v3"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_EPISODE_BYTES = 4 * 1024 * 1024
MAX_RECEIPT_BYTES = 64 * 1024 * 1024
MAX_AUDIT_BYTES = 4 * 1024 * 1024
MAX_SIGNATURE_BYTES = 64 * 1024
MAX_ALLOWED_SIGNERS_BYTES = 1024 * 1024
SIGNATURE_NAMESPACE = "worldos-field-evidence-source-verification-v1"


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_object(path: Path, limit: int, label: str) -> tuple[bytes, dict[str, Any]]:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"{label} must be a regular file")
            if info.st_size > limit:
                raise ValueError(f"{label} exceeds {limit} bytes")
            raw = stream.read(limit + 1)
    except ValueError:
        raise
    except OSError as exc:
        raise ValueError(f"{label} must be a readable regular file without symlink traversal") from exc
    if len(raw) > limit:
        raise ValueError(f"{label} exceeds {limit} bytes")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return raw, value


def _serialize(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _write_private_exclusive(path: Path, content: bytes) -> None:
    """Create a report only inside a private directory, without following or replacing paths."""
    try:
        parent = path.parent.lstat()
    except OSError as exc:
        raise ValueError("audit output directory must exist and be private") from exc
    if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode) or stat.S_IMODE(parent.st_mode) & 0o077:
        raise ValueError("audit output directory must be a private mode-0700 directory")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
    except FileExistsError as exc:
        raise ValueError("audit output already exists; refusing to overwrite") from exc


def _required_hash(value: Any, field: str) -> str:
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise ValueError(f"episode field {field} must be a lowercase SHA-256 digest")
    return value


def _audit_link_core(
    episode_path: Path,
    receipt_path: Path,
    manifest_path: Path,
    evidence_root: Path,
    signature_path: Path,
    allowed_signers_path: Path,
    principal: str,
    allowed_signers_sha256: str,
) -> dict[str, Any]:
    _, episode = _load_object(episode_path, MAX_EPISODE_BYTES, "episode response")
    receipt_bytes, receipt = _load_object(receipt_path, MAX_RECEIPT_BYTES, "source verification receipt")

    episode_id = episode.get("episode_manifest_id")
    episode_manifest_sha256 = _required_hash(episode.get("manifest_sha256"), "manifest_sha256")
    if not isinstance(episode_id, str) or not episode_id.startswith("episode_manifest_"):
        raise ValueError("episode response must contain an episode_manifest_id")
    if episode.get("source_hash_status") != "OPERATOR_SUPPLIED_UNVERIFIED":
        raise ValueError("episode source hash status is not the expected unverified state")
    if episode.get("source_verification_receipt_link_status") != "REFERENCE_RECORDED_UNVERIFIED":
        raise ValueError("episode does not contain an unverified source-receipt link")
    if episode.get("source_verification_receipt_content_status") != "NOT_FETCHED":
        raise ValueError("episode receipt content status is not NOT_FETCHED")

    receipt_reference = episode.get("source_verification_receipt_ref")
    if not isinstance(receipt_reference, str) or not receipt_reference:
        raise ValueError("episode response is missing the partner receipt reference")
    expected_receipt_sha256 = _required_hash(
        episode.get("source_verification_receipt_sha256"),
        "source_verification_receipt_sha256",
    )
    actual_receipt_sha256 = hashlib.sha256(receipt_bytes).hexdigest()
    if actual_receipt_sha256 != expected_receipt_sha256:
        raise ValueError("local receipt bytes do not match the episode's recorded receipt digest")

    if signature_path.is_symlink() or not signature_path.is_file() or signature_path.stat().st_size > MAX_SIGNATURE_BYTES:
        raise ValueError("receipt signature must be a regular file no larger than 64 KiB")
    if (allowed_signers_path.is_symlink() or not allowed_signers_path.is_file()
            or allowed_signers_path.stat().st_size > MAX_ALLOWED_SIGNERS_BYTES):
        raise ValueError("receipt allowed-signers policy must be a regular file no larger than 1 MiB")
    if not isinstance(principal, str) or not principal.strip():
        raise ValueError("receipt signer principal must be nonempty")
    if not isinstance(allowed_signers_sha256, str) or not SHA256.fullmatch(allowed_signers_sha256):
        raise ValueError("receipt allowed-signers digest must be lowercase SHA-256")
    actual_policy_sha256 = hashlib.sha256(allowed_signers_path.read_bytes()).hexdigest()
    if actual_policy_sha256 != allowed_signers_sha256:
        raise ValueError("receipt allowed-signers policy does not match its pinned digest")
    try:
        verification = subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-f", str(allowed_signers_path.resolve()), "-I", principal,
             "-n", SIGNATURE_NAMESPACE, "-s", str(signature_path.resolve())],
            check=False, capture_output=True, input=receipt_bytes, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"receipt signature verification failed: {type(exc).__name__}") from exc
    if verification.returncode:
        raise ValueError("source verification receipt signature verification failed")

    source_sha256 = _required_hash(episode.get("source_episode_sha256"), "source_episode_sha256")
    claimed_source_sha256 = _required_hash(
        episode.get("source_verification_claimed_source_sha256"),
        "source_verification_claimed_source_sha256",
    )
    if claimed_source_sha256 != source_sha256:
        raise ValueError("receipt's claimed source digest does not match the episode source digest")

    if receipt.get("schema") != BOUND_RECEIPT_SCHEMA or receipt.get("decision") != "PASS":
        raise ValueError("receipt must be a passing v2 episode-bound source-byte verification receipt")
    binding = receipt.get("episode_binding")
    binding_fields = ("site", "task_family", "episode_id", "physical_run_ref", "policy_revision", "setup_id",
                      "sampling_frame_ref", "recorded_at", "study_ref", "trial_ref")
    if not isinstance(binding, dict) or any(episode.get(key) != binding.get(key) for key in binding_fields):
        raise ValueError("source receipt episode binding does not match the saved episode response")
    recomputed_receipt = verify_sources(manifest_path, evidence_root)
    if receipt != recomputed_receipt:
        raise ValueError("receipt contents do not match the current source manifest and evidence bytes")
    if receipt.get("manifest_sha256") is None:
        raise ValueError("receipt is missing its source manifest digest")
    matching_sources = [
        item for item in receipt.get("files", [])
        if isinstance(item, dict) and item.get("sha256") == source_sha256
    ]
    if len(matching_sources) != 1:
        raise ValueError("receipt must contain exactly one verified source matching the episode digest")

    source = matching_sources[0]
    report = {
        "schema": AUDIT_SCHEMA,
        "decision": "PASS",
        "episode_manifest_id": episode_id,
        "episode_manifest_sha256": episode_manifest_sha256,
        "study_ref": episode.get("study_ref"),
        "trial_ref": episode.get("trial_ref"),
        "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
        "receipt_reference": receipt_reference,
        "receipt_sha256": actual_receipt_sha256,
        "receipt_content_status": "LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY",
        "receipt_signature_verified": True,
        "receipt_signature_sha256": hashlib.sha256(signature_path.read_bytes()).hexdigest(),
        "receipt_signer_principal": principal,
        "receipt_allowed_signers_sha256": actual_policy_sha256,
        "receipt_signer_identity_verified": False,
        "source_manifest_binding_verified": True,
        "source_reference_in_receipt": source["reference"],
        "source_sha256": source_sha256,
        "source_size_bytes": source["size_bytes"],
        "verified_file_count": receipt["verified_file_count"],
        "scope": "The supplied episode response, signed local receipt, manifest, and local source bytes agree; the signature proves configured-key possession and exact receipt bytes only. This audit does not authenticate the API response, signer identity or role, governed reference, source origin, consent, privacy, retention, field validity, or population coverage.",
    }
    return report


def audit_link(
    episode_path: Path,
    receipt_path: Path,
    manifest_path: Path,
    evidence_root: Path,
    signature_path: Path,
    allowed_signers_path: Path,
    principal: str,
    allowed_signers_sha256: str,
    auditor_signing_key: Path,
    auditor_principal: str,
    auditor_allowed_signers_sha256: str,
    auditor_allowed_signers: Path,
) -> dict[str, Any]:
    report = _audit_link_core(episode_path, receipt_path, manifest_path, evidence_root, signature_path,
                              allowed_signers_path, principal, allowed_signers_sha256)
    signed = sign_report(report, auditor_signing_key, auditor_principal, auditor_allowed_signers_sha256)
    verify_report(signed, auditor_allowed_signers, auditor_principal, auditor_allowed_signers_sha256)
    return signed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", type=Path, help="write a deterministic local cross-check report")
    mode.add_argument("--verify", type=Path, help="compare a saved report with current inputs")
    parser.add_argument("--episode", type=Path, required=True, help="saved metadata-only episode API response")
    parser.add_argument("--receipt", type=Path, required=True, help="local partner-held verification receipt")
    parser.add_argument("--manifest", type=Path, required=True, help="source manifest used by the verifier")
    parser.add_argument("--root", type=Path, required=True, help="trusted local evidence root")
    parser.add_argument("--signature", type=Path, required=True, help="detached OpenSSH signature over exact receipt bytes")
    parser.add_argument("--allowed-signers", type=Path, required=True, help="governed receipt signer allowlist")
    parser.add_argument("--principal", required=True, help="configured principal expected in the receipt signature")
    parser.add_argument("--allowed-signers-sha256", required=True, help="governed SHA-256 of the receipt signer allowlist")
    parser.add_argument("--auditor-signing-key", type=Path, help="private key required only when creating a report")
    parser.add_argument("--auditor-allowed-signers", type=Path, required=True,
                        help="pinned auditor public-key policy used to self-verify created and saved reports")
    parser.add_argument("--auditor-principal", required=True, help="configured auditor principal recorded in the report signature")
    parser.add_argument("--auditor-allowed-signers-sha256", required=True, help="pinned digest of the downstream auditor allowlist")
    args = parser.parse_args(argv)
    try:
        if args.create:
            if args.auditor_signing_key is None:
                raise ValueError("--create requires --auditor-signing-key")
            expected = _serialize(audit_link(args.episode, args.receipt, args.manifest, args.root,
                                             args.signature, args.allowed_signers, args.principal,
                                             args.allowed_signers_sha256, args.auditor_signing_key,
                                             args.auditor_principal, args.auditor_allowed_signers_sha256,
                                             args.auditor_allowed_signers))
            _write_private_exclusive(args.create, expected)
            print(f"OK: wrote local episode/receipt audit to {args.create}")
        else:
            _, observed = _load_object(args.verify, MAX_AUDIT_BYTES, "saved episode audit")
            verify_report(observed, args.auditor_allowed_signers, args.auditor_principal,
                          args.auditor_allowed_signers_sha256)
            expected = _audit_link_core(args.episode, args.receipt, args.manifest, args.root,
                                        args.signature, args.allowed_signers, args.principal,
                                        args.allowed_signers_sha256)
            if canonical_report(observed) != canonical_report(expected):
                raise ValueError("saved audit does not match the current episode response and evidence bytes")
            print("OK: episode link, receipt digest, and source bytes agree")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: episode receipt-link audit failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
