#!/usr/bin/env python3
"""Standalone offline verifier for WorldOS v8 hash-chained & Ed25519-signed audit bundles.

Zero third-party dependencies (pure Python 3.12 stdlib + system `openssl`).
Does NOT import FastAPI or SQLAlchemy so external auditors can run it offline anywhere.

Usage:
    python3 scripts/verify_audit_chain.py <bundle.json> [--pubkey <ed25519.pub.pem>]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

AUDIT_SCHEMA_VERSION = "worldos-audit-chain/v1"
GENESIS_HASH = "0" * 64
SIGNATURE_ALG_ED25519 = "ED25519"


def canonical_json_bytes(obj: Any) -> bytes:
    """Serialize any JSON-compatible object to deterministic canonical UTF-8 bytes."""
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def compute_entry_hash(
    seq: int,
    prev_hash: str,
    kind: str,
    artifact_id: str,
    payload_sha256: str,
) -> str:
    """Compute the SHA-256 hash linking one audit chain entry to its predecessor."""
    record = {
        "seq": seq,
        "prev_hash": prev_hash,
        "kind": kind,
        "artifact_id": artifact_id,
        "payload_sha256": payload_sha256,
    }
    return hashlib.sha256(canonical_json_bytes(record)).hexdigest()


def _unsigned_bundle_body(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in bundle.items()
        if k not in ("signature_alg", "signature_b64")
    }


def _verify_ed25519_signature(
    payload_bytes: bytes,
    signature_b64: str,
    public_key_pem: str,
) -> tuple[bool, str | None]:
    try:
        sig_bytes = base64.b64decode(signature_b64, validate=True)
    except Exception:
        return False, "signature_b64 is not valid base64"

    with tempfile.TemporaryDirectory(prefix="worldos-audit-cli-verify-") as tmpdir:
        tmp = Path(tmpdir)
        pub_path = tmp / "public.pem"
        msg_path = tmp / "payload.json"
        sig_path = tmp / "payload.sig"

        pub_path.write_text(public_key_pem, encoding="utf-8")
        msg_path.write_bytes(payload_bytes)
        sig_path.write_bytes(sig_bytes)

        proc = subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-verify",
                "-pubin",
                "-inkey",
                str(pub_path),
                "-rawin",
                "-in",
                str(msg_path),
                "-sigfile",
                str(sig_path),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            return True, None
        return False, "Ed25519 signature verification failed"


def verify_audit_chain_bundle(
    bundle: dict[str, Any],
    *,
    public_key_pem: str | None = None,
) -> dict[str, Any]:
    """Verify hash-chain integrity and optional Ed25519 signature of an audit bundle."""
    if not isinstance(bundle, dict):
        return {
            "valid": False,
            "checked_entries": 0,
            "chain_head_hash": "",
            "first_broken_seq": None,
            "signature_verified": None,
            "error": "bundle must be a JSON object",
        }

    reported_head = bundle.get("chain_head_hash")
    reported_head_str = reported_head if isinstance(reported_head, str) else ""

    if bundle.get("schema_version") != AUDIT_SCHEMA_VERSION:
        return {
            "valid": False,
            "checked_entries": 0,
            "chain_head_hash": reported_head_str,
            "first_broken_seq": None,
            "signature_verified": None,
            "error": f"unsupported schema_version: {bundle.get('schema_version')!r}",
        }

    if bundle.get("genesis_hash") != GENESIS_HASH:
        return {
            "valid": False,
            "checked_entries": 0,
            "chain_head_hash": reported_head_str,
            "first_broken_seq": None,
            "signature_verified": None,
            "error": "genesis_hash does not match expected 64-zero genesis digest",
        }

    entries = bundle.get("entries")
    if not isinstance(entries, list):
        return {
            "valid": False,
            "checked_entries": 0,
            "chain_head_hash": reported_head_str,
            "first_broken_seq": None,
            "signature_verified": None,
            "error": "entries must be a list",
        }

    entry_count = bundle.get("entry_count")
    if not isinstance(entry_count, int) or isinstance(entry_count, bool):
        return {
            "valid": False,
            "checked_entries": 0,
            "chain_head_hash": reported_head_str,
            "first_broken_seq": None,
            "signature_verified": None,
            "error": "entry_count must be an integer",
        }

    prev_hash = GENESIS_HASH
    checked = 0
    for expected_seq, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": reported_head_str,
                "first_broken_seq": expected_seq,
                "signature_verified": None,
                "error": f"entry at position {expected_seq} is not an object",
            }

        seq = entry.get("seq")
        if seq != expected_seq or isinstance(seq, bool):
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": reported_head_str,
                "first_broken_seq": expected_seq,
                "signature_verified": None,
                "error": f"seq mismatch at position {expected_seq}: expected {expected_seq}, got {seq!r}",
            }

        entry_prev = entry.get("prev_hash")
        if entry_prev != prev_hash:
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": reported_head_str,
                "first_broken_seq": expected_seq,
                "signature_verified": None,
                "error": f"prev_hash mismatch at seq {expected_seq}",
            }

        kind = entry.get("kind")
        artifact_id = entry.get("artifact_id")
        payload_sha256 = entry.get("payload_sha256")
        entry_hash = entry.get("entry_hash")
        if not all(
            isinstance(field, str) and field
            for field in (kind, artifact_id, payload_sha256, entry_hash)
        ):
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": reported_head_str,
                "first_broken_seq": expected_seq,
                "signature_verified": None,
                "error": f"missing or invalid required string fields at seq {expected_seq}",
            }

        expected_hash = compute_entry_hash(
            seq=seq,
            prev_hash=entry_prev,
            kind=kind,
            artifact_id=artifact_id,
            payload_sha256=payload_sha256,
        )
        if entry_hash != expected_hash:
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": reported_head_str,
                "first_broken_seq": expected_seq,
                "signature_verified": None,
                "error": f"entry_hash mismatch at seq {expected_seq}",
            }

        prev_hash = entry_hash
        checked += 1

    if entry_count != len(entries):
        return {
            "valid": False,
            "checked_entries": checked,
            "chain_head_hash": reported_head_str,
            "first_broken_seq": None,
            "signature_verified": None,
            "error": f"entry_count mismatch: declared {entry_count}, found {len(entries)}",
        }

    if reported_head_str != prev_hash:
        return {
            "valid": False,
            "checked_entries": checked,
            "chain_head_hash": reported_head_str,
            "first_broken_seq": len(entries) if entries else None,
            "signature_verified": None,
            "error": "chain_head_hash does not match final entry hash",
        }

    signature_verified: bool | None = None
    if public_key_pem is not None:
        sig_alg = bundle.get("signature_alg")
        sig_b64 = bundle.get("signature_b64")
        if sig_alg != SIGNATURE_ALG_ED25519 or not isinstance(sig_b64, str) or not sig_b64:
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": prev_hash,
                "first_broken_seq": None,
                "signature_verified": False,
                "error": "bundle is missing a valid ED25519 signature",
            }

        try:
            payload_bytes = canonical_json_bytes(_unsigned_bundle_body(bundle))
        except (TypeError, ValueError) as exc:
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": prev_hash,
                "first_broken_seq": None,
                "signature_verified": False,
                "error": f"bundle body could not be canonicalized: {exc}",
            }

        ok, sig_error = _verify_ed25519_signature(payload_bytes, sig_b64, public_key_pem)
        signature_verified = ok
        if not ok:
            return {
                "valid": False,
                "checked_entries": checked,
                "chain_head_hash": prev_hash,
                "first_broken_seq": None,
                "signature_verified": False,
                "error": sig_error,
            }

    return {
        "valid": True,
        "checked_entries": checked,
        "chain_head_hash": prev_hash,
        "first_broken_seq": None,
        "signature_verified": signature_verified,
        "error": None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify a WorldOS v8 hash-chained (and optionally Ed25519-signed) audit bundle."
    )
    parser.add_argument("bundle", type=Path, help="Path to the audit chain bundle JSON file.")
    parser.add_argument(
        "--pubkey",
        type=Path,
        default=None,
        help="Optional path to an Ed25519 public key PEM file.",
    )
    args = parser.parse_args(argv)

    try:
        raw_bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    except Exception as exc:
        verdict = {
            "valid": False,
            "checked_entries": 0,
            "chain_head_hash": "",
            "first_broken_seq": None,
            "signature_verified": None,
            "error": f"failed to read bundle JSON: {exc}",
        }
        print(json.dumps(verdict, indent=2, sort_keys=True))
        return 1

    public_key_pem: str | None = None
    if args.pubkey is not None:
        try:
            public_key_pem = args.pubkey.read_text(encoding="utf-8")
        except Exception as exc:
            verdict = {
                "valid": False,
                "checked_entries": 0,
                "chain_head_hash": "",
                "first_broken_seq": None,
                "signature_verified": False,
                "error": f"failed to read public key PEM: {exc}",
            }
            print(json.dumps(verdict, indent=2, sort_keys=True))
            return 1

    verdict = verify_audit_chain_bundle(raw_bundle, public_key_pem=public_key_pem)
    print(json.dumps(verdict, indent=2, sort_keys=True))
    return 0 if verdict["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
