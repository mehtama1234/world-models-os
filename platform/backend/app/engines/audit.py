"""Tamper-evident hash-chained & Ed25519-signed audit ledger engine.

Zero third-party crypto dependencies: uses Python 3.12 stdlib (`hashlib`, `json`,
`base64`, `subprocess`, `tempfile`) plus system `openssl` for optional Ed25519
signing and verification.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import tempfile
from datetime import timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from .. import db

AUDIT_SCHEMA_VERSION = "worldos-audit-chain/v1"
GENESIS_HASH = "0" * 64
SIGNATURE_ALG_ED25519 = "ED25519"
EPISTEMIC_NOTE = (
    "Cryptographic hash-chain and optional Ed25519 signature attest only to persisted "
    "artifact integrity and ordering; they do not imply human Meaning Review approval "
    "or production claim authorization."
)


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


def build_audit_chain(conn, limit: int | None = 200) -> dict[str, Any]:
    """Build a deterministic hash-chained audit bundle from persisted artifacts."""
    stmt = select(
        db.records.c.id,
        db.records.c.kind,
        db.records.c.inputs,
        db.records.c.result,
        db.records.c.created_at,
    ).order_by(db.records.c.created_at.asc(), db.records.c.id.asc())
    if limit is not None:
        stmt = stmt.limit(limit)

    rows = conn.execute(stmt).all()

    entries: list[dict[str, Any]] = []
    prev_hash = GENESIS_HASH
    for seq, row in enumerate(rows, start=1):
        payload_sha256 = db.digest({"inputs": row.inputs, "result": row.result})
        entry_hash = compute_entry_hash(
            seq=seq,
            prev_hash=prev_hash,
            kind=row.kind,
            artifact_id=row.id,
            payload_sha256=payload_sha256,
        )
        created_at = row.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        entries.append(
            {
                "seq": seq,
                "prev_hash": prev_hash,
                "kind": row.kind,
                "artifact_id": row.id,
                "created_at": created_at.astimezone(timezone.utc).isoformat(),
                "payload_sha256": payload_sha256,
                "entry_hash": entry_hash,
            }
        )
        prev_hash = entry_hash

    return {
        "schema_version": AUDIT_SCHEMA_VERSION,
        "genesis_hash": GENESIS_HASH,
        "chain_head_hash": prev_hash,
        "entry_count": len(entries),
        "entries": entries,
        "integrity_status": "INTACT",
        "claims_allowed": False,
        "epistemic_note": EPISTEMIC_NOTE,
    }


def generate_ed25519_keypair() -> tuple[str, str]:
    """Generate a PEM-encoded Ed25519 (private_key_pem, public_key_pem) pair via openssl."""
    with tempfile.TemporaryDirectory(prefix="worldos-ed25519-") as tmpdir:
        tmp = Path(tmpdir)
        priv_path = tmp / "private.pem"
        pub_path = tmp / "public.pem"

        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(priv_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            ["openssl", "pkey", "-in", str(priv_path), "-pubout", "-out", str(pub_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        return priv_path.read_text(encoding="utf-8"), pub_path.read_text(encoding="utf-8")


def sign_audit_chain_bundle(bundle: dict[str, Any], private_key_pem: str) -> dict[str, Any]:
    """Return a copy of the audit bundle signed with Ed25519 over its canonical unsigned body."""
    unsigned = _unsigned_bundle_body(bundle)
    payload_bytes = canonical_json_bytes(unsigned)

    with tempfile.TemporaryDirectory(prefix="worldos-audit-sign-") as tmpdir:
        tmp = Path(tmpdir)
        key_path = tmp / "private.pem"
        msg_path = tmp / "payload.json"
        sig_path = tmp / "payload.sig"

        key_path.write_text(private_key_pem, encoding="utf-8")
        os.chmod(key_path, 0o600)
        msg_path.write_bytes(payload_bytes)

        proc = subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-sign",
                "-inkey",
                str(key_path),
                "-rawin",
                "-in",
                str(msg_path),
                "-out",
                str(sig_path),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"openssl Ed25519 signing failed: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        signature_b64 = base64.b64encode(sig_path.read_bytes()).decode("ascii")

    return {
        **unsigned,
        "signature_alg": SIGNATURE_ALG_ED25519,
        "signature_b64": signature_b64,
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

    with tempfile.TemporaryDirectory(prefix="worldos-audit-verify-") as tmpdir:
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
