"""Unittest suite for the standalone offline scripts/verify_audit_chain.py CLI."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO_ROOT / "scripts" / "verify_audit_chain.py"
SCHEMA_VERSION = "worldos-audit-chain/v1"
GENESIS_HASH = "0" * 64


def _canonical_json_bytes(obj: object) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _entry_hash(seq: int, prev_hash: str, kind: str, artifact_id: str, payload_sha256: str) -> str:
    rec = {
        "seq": seq,
        "prev_hash": prev_hash,
        "kind": kind,
        "artifact_id": artifact_id,
        "payload_sha256": payload_sha256,
    }
    return hashlib.sha256(_canonical_json_bytes(rec)).hexdigest()


def _make_intact_bundle(count: int = 3) -> dict:
    entries = []
    prev_hash = GENESIS_HASH
    for seq in range(1, count + 1):
        payload_sha = hashlib.sha256(f"payload-{seq}".encode("utf-8")).hexdigest()
        artifact_id = f"audit_event_{payload_sha}"
        eh = _entry_hash(seq, prev_hash, "audit_event", artifact_id, payload_sha)
        entries.append(
            {
                "seq": seq,
                "prev_hash": prev_hash,
                "kind": "audit_event",
                "artifact_id": artifact_id,
                "created_at": f"2026-12-07T20:00:0{seq}+00:00",
                "payload_sha256": payload_sha,
                "entry_hash": eh,
            }
        )
        prev_hash = eh

    return {
        "schema_version": SCHEMA_VERSION,
        "genesis_hash": GENESIS_HASH,
        "chain_head_hash": prev_hash,
        "entry_count": len(entries),
        "entries": entries,
        "integrity_status": "INTACT",
        "claims_allowed": False,
        "epistemic_note": "Offline CLI test bundle.",
    }


def _generate_ed25519_keypair(tmp: Path, prefix: str) -> tuple[Path, Path]:
    priv_path = tmp / f"{prefix}_priv.pem"
    pub_path = tmp / f"{prefix}_pub.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(priv_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    os.chmod(priv_path, 0o600)
    subprocess.run(
        ["openssl", "pkey", "-in", str(priv_path), "-pubout", "-out", str(pub_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return priv_path, pub_path


def _sign_bundle(bundle: dict, priv_path: Path, tmp: Path) -> dict:
    unsigned = {k: v for k, v in bundle.items() if k not in ("signature_alg", "signature_b64")}
    msg_path = tmp / "sign_msg.json"
    sig_path = tmp / "sign_msg.sig"
    msg_path.write_bytes(_canonical_json_bytes(unsigned))
    subprocess.run(
        [
            "openssl",
            "pkeyutl",
            "-sign",
            "-inkey",
            str(priv_path),
            "-rawin",
            "-in",
            str(msg_path),
            "-out",
            str(sig_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    sig_b64 = base64.b64encode(sig_path.read_bytes()).decode("ascii")
    return {**unsigned, "signature_alg": "ED25519", "signature_b64": sig_b64}


def _run_cli(bundle_path: Path, pubkey_path: Path | None = None) -> tuple[int, dict]:
    cmd = [sys.executable, str(CLI_SCRIPT), str(bundle_path)]
    if pubkey_path is not None:
        cmd.extend(["--pubkey", str(pubkey_path)])
    proc = subprocess.run(cmd, capture_output=True, text=True)
    verdict = json.loads(proc.stdout)
    return proc.returncode, verdict


class TestVerifyAuditChainCLI(unittest.TestCase):
    def test_cli_has_no_fastapi_or_sqlalchemy_imports(self) -> None:
        source = CLI_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("import fastapi", source)
        self.assertNotIn("from fastapi", source)
        self.assertNotIn("import sqlalchemy", source)
        self.assertNotIn("from sqlalchemy", source)

    def test_intact_bundle_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            bundle_path = tmp / "intact.json"
            bundle = _make_intact_bundle(3)
            bundle_path.write_text(json.dumps(bundle), encoding="utf-8")

            rc, verdict = _run_cli(bundle_path)
            self.assertEqual(rc, 0)
            self.assertTrue(verdict["valid"])
            self.assertEqual(verdict["checked_entries"], 3)
            self.assertEqual(verdict["chain_head_hash"], bundle["chain_head_hash"])
            self.assertIsNone(verdict["first_broken_seq"])
            self.assertIsNone(verdict["signature_verified"])
            self.assertIsNone(verdict["error"])

    def test_tampered_bundle_exits_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            bundle = _make_intact_bundle(3)
            orig = bundle["entries"][1]["payload_sha256"]
            bundle["entries"][1]["payload_sha256"] = orig[:-1] + ("0" if orig[-1] != "0" else "1")
            bundle_path = tmp / "tampered.json"
            bundle_path.write_text(json.dumps(bundle), encoding="utf-8")

            rc, verdict = _run_cli(bundle_path)
            self.assertEqual(rc, 1)
            self.assertFalse(verdict["valid"])
            self.assertEqual(verdict["first_broken_seq"], 2)
            self.assertIsNotNone(verdict["error"])

    def test_reordered_bundle_exits_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            bundle = _make_intact_bundle(3)
            bundle["entries"][0], bundle["entries"][1] = (
                bundle["entries"][1],
                bundle["entries"][0],
            )
            bundle_path = tmp / "reordered.json"
            bundle_path.write_text(json.dumps(bundle), encoding="utf-8")

            rc, verdict = _run_cli(bundle_path)
            self.assertEqual(rc, 1)
            self.assertFalse(verdict["valid"])
            self.assertEqual(verdict["first_broken_seq"], 1)

    def test_signed_bundle_valid_and_wrong_key_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            priv_a, pub_a = _generate_ed25519_keypair(tmp, "key_a")
            _, pub_b = _generate_ed25519_keypair(tmp, "key_b")

            bundle = _make_intact_bundle(3)
            signed = _sign_bundle(bundle, priv_a, tmp)
            signed_path = tmp / "signed.json"
            signed_path.write_text(json.dumps(signed), encoding="utf-8")

            # Matching public key -> exit 0, signature_verified=True
            rc_ok, verdict_ok = _run_cli(signed_path, pubkey_path=pub_a)
            self.assertEqual(rc_ok, 0)
            self.assertTrue(verdict_ok["valid"])
            self.assertTrue(verdict_ok["signature_verified"])
            self.assertEqual(verdict_ok["checked_entries"], 3)

            # Wrong public key -> exit 1, signature_verified=False
            rc_wrong, verdict_wrong = _run_cli(signed_path, pubkey_path=pub_b)
            self.assertEqual(rc_wrong, 1)
            self.assertFalse(verdict_wrong["valid"])
            self.assertFalse(verdict_wrong["signature_verified"])

            # Forged signature -> exit 1, signature_verified=False
            forged = copy.deepcopy(signed)
            raw_sig = bytearray(base64.b64decode(forged["signature_b64"]))
            raw_sig[-1] ^= 0x01
            forged["signature_b64"] = base64.b64encode(bytes(raw_sig)).decode("ascii")
            forged_path = tmp / "forged.json"
            forged_path.write_text(json.dumps(forged), encoding="utf-8")

            rc_forged, verdict_forged = _run_cli(forged_path, pubkey_path=pub_a)
            self.assertEqual(rc_forged, 1)
            self.assertFalse(verdict_forged["valid"])
            self.assertFalse(verdict_forged["signature_verified"])

            # Unsigned bundle checked with --pubkey -> exit 1, signature_verified=False
            unsigned_path = tmp / "unsigned.json"
            unsigned_path.write_text(json.dumps(bundle), encoding="utf-8")
            rc_unsigned, verdict_unsigned = _run_cli(unsigned_path, pubkey_path=pub_a)
            self.assertEqual(rc_unsigned, 1)
            self.assertFalse(verdict_unsigned["valid"])
            self.assertFalse(verdict_unsigned["signature_verified"])


if __name__ == "__main__":
    unittest.main()
