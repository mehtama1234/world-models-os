#!/usr/bin/env python3
"""Verify the saved pilot receipt, sample ledger, source-audit index, and local audit files."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from build_pilot_episode_audit_index import build_index
from export_pilot_field_ledger import _load as _load_receipt
from export_pilot_field_ledger import _serialize as _serialize_ledger
from export_pilot_field_ledger import export as export_ledger
from reconcile_trial_frame import _serialize as _serialize_index


SIGNATURE_NAMESPACE = "worldos-pilot-evidence-bundle-v1"
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")


def _load_object(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    try:
        with path.open("rb") as stream:
            raw = stream.read(64 * 1024 * 1024 + 1)
        if len(raw) > 64 * 1024 * 1024:
            raise ValueError(f"{label} exceeds 67108864 bytes")
        value = json.loads(raw, object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(f"invalid number: {item}")))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not readable unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return raw, value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def verify_bundle(
    receipt_path: Path, ledger_path: Path, index_path: Path, audit_root: Path,
    auditor_allowed_signers: Path, auditor_principal: str, auditor_allowed_signers_sha256: str,
) -> dict[str, Any]:
    receipt_bytes, receipt = _load_receipt(receipt_path)
    expected_ledger = export_ledger(receipt_bytes, receipt)
    ledger_bytes, ledger = _load_object(ledger_path, "pilot field ledger")
    if ledger_bytes != _serialize_ledger(expected_ledger) or ledger != expected_ledger:
        raise ValueError("pilot field ledger does not exactly match the saved receipt")

    expected_index = build_index(ledger_path, audit_root, auditor_allowed_signers, auditor_principal,
                                 auditor_allowed_signers_sha256)
    index_bytes, index = _load_object(index_path, "pilot episode audit index")
    if index_bytes != _serialize_index(expected_index) or index != expected_index:
        raise ValueError("pilot episode audit index does not exactly match the ledger and local audit files")

    audits = index["audits"]
    unresolved = sum(row["audit_status"] != "MATCHED_LOCAL_SOURCE_AUDIT" for row in audits)
    decision = "PASS" if index["decision"] == "PASS" and unresolved == 0 else "INCOMPLETE"
    return {
        "schema": "worldos-pilot-evidence-bundle-verification/v1",
        "decision": decision,
        "pilot_ref": index["pilot_ref"],
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        "index_sha256": hashlib.sha256(index_bytes).hexdigest(),
        "sample_count": len(audits),
        "unresolved_count": unresolved,
        "scope": "PASS verifies exact internal consistency across the unsigned pilot receipt, derived ledger, index, and local audit reports whose detached attestations validate against the configured auditor policy. INCOMPLETE means at least one sampled outcome is missing or has no episode link. The attestations prove configured-key possession and exact report content only; neither result authenticates signer identity, the API response, operators, source origin, physical outcomes, consent/privacy/retention, or sampling frame.",
    }


def _serialize(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def create_seal_manifest(report: dict[str, Any], index: dict[str, Any], principal: str) -> dict[str, Any]:
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple allowlist identity")
    if not isinstance(index.get("audits"), list):
        raise ValueError("pilot audit index must contain an audits array")
    canonical_index = _serialize_index(index)
    if hashlib.sha256(canonical_index).hexdigest() != report.get("index_sha256"):
        raise ValueError("pilot audit index changed after bundle verification")
    if index.get("ledger_sha256") != report.get("ledger_sha256"):
        raise ValueError("pilot audit index no longer binds the verified ledger")
    audits = []
    for entry in index["audits"]:
        if not isinstance(entry, dict):
            raise ValueError("pilot audit index entries must be objects")
        audit_digest = entry.get("audit_report_sha256")
        if audit_digest is not None and (not isinstance(audit_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", audit_digest)):
            raise ValueError("pilot audit index contains an invalid audit digest")
        audits.append({"physical_run_ref": entry.get("physical_run_ref"), "audit_report_sha256": audit_digest})
    return {
        "schema": "worldos-pilot-evidence-bundle-seal/v1",
        "pilot_ref": report["pilot_ref"],
        "signer_principal": principal,
        "artifacts": {
            "receipt_sha256": report["receipt_sha256"],
            "ledger_sha256": report["ledger_sha256"],
            "index_sha256": report["index_sha256"],
            "audits": audits,
        },
        "scope": "The signature proves possession of the configured signing key and binds these exact supplied bytes. It does not authenticate WorldOS, the source, physical outcomes, consent, privacy, retention, reviewer qualification, or sampling representativeness.",
    }


def _ssh_keygen(args: list[str], *, input_bytes: bytes | None = None) -> None:
    try:
        result = subprocess.run(args, input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    except OSError as exc:
        raise ValueError(f"cannot run ssh-keygen: {exc}") from exc
    if result.returncode != 0:
        reason = result.stderr.decode("utf-8", errors="replace").strip() or "OpenSSH signature operation failed"
        raise ValueError(reason)


def sign_bundle(manifest_bytes: bytes, manifest_out: Path, signature_out: Path,
                signing_key: Path, principal: str, ssh_keygen: str = "ssh-keygen") -> None:
    key = signing_key
    if key.is_symlink() or not key.is_file():
        raise ValueError("signing key must be a regular non-symlink file")
    key = key.resolve()
    if key.stat().st_mode & 0o077:
        raise ValueError("signing key permissions must exclude group and other access")
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple allowlist identity")
    manifest_out = manifest_out.absolute()
    signature_out = signature_out.absolute()
    if manifest_out == signature_out or manifest_out.exists() or manifest_out.is_symlink() or signature_out.exists() or signature_out.is_symlink():
        raise ValueError("seal manifest and signature outputs must be new, distinct files")
    manifest_out.parent.mkdir(parents=True, exist_ok=True)
    signature_out.parent.mkdir(parents=True, exist_ok=True)
    created_manifest = created_signature = False
    try:
        with tempfile.TemporaryDirectory(prefix=".worldos-pilot-seal-", dir=signature_out.parent) as temp:
            staged = Path(temp) / "pilot-evidence-seal.json"
            staged.write_bytes(manifest_bytes)
            staged.chmod(0o600)
            _ssh_keygen([ssh_keygen, "-Y", "sign", "-f", str(key), "-n", SIGNATURE_NAMESPACE,
                         "-O", "hashalg=sha512", str(staged)])
            generated = Path(f"{staged}.sig")
            if not generated.is_file() or generated.is_symlink():
                raise ValueError("OpenSSH did not create a regular signature file")
            os.link(staged, manifest_out)
            created_manifest = True
            os.link(generated, signature_out)
            created_signature = True
    except BaseException:
        if created_signature:
            signature_out.unlink(missing_ok=True)
        if created_manifest:
            manifest_out.unlink(missing_ok=True)
        raise


def verify_bundle_signature(manifest_bytes: bytes, manifest_path: Path, signature_path: Path,
                            allowed_signers: Path, principal: str, ssh_keygen: str = "ssh-keygen") -> None:
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple allowlist identity")
    for path, label in ((manifest_path, "seal manifest"), (signature_path, "signature"), (allowed_signers, "allowed signers")):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{label} must be a regular non-symlink file")
    if manifest_path.read_bytes() != manifest_bytes:
        raise ValueError("seal manifest does not bind the exact current bundle bytes")
    _ssh_keygen([ssh_keygen, "-Y", "verify", "-f", str(allowed_signers.resolve()), "-I", principal,
                 "-n", SIGNATURE_NAMESPACE, "-s", str(signature_path.resolve())], input_bytes=manifest_bytes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True, help="exact saved pilot receipt response")
    parser.add_argument("--ledger", type=Path, required=True, help="deterministic pilot field ledger")
    parser.add_argument("--index", type=Path, required=True, help="deterministic pilot episode-audit index")
    parser.add_argument("--audit-root", type=Path, required=True, help="trusted directory containing local source audit reports")
    parser.add_argument("--auditor-allowed-signers", type=Path, required=True, help="pinned policy for episode audit attestations")
    parser.add_argument("--auditor-principal", required=True, help="configured episode auditor principal")
    parser.add_argument("--auditor-allowed-signers-sha256", required=True, help="governed digest of the episode auditor policy")
    parser.add_argument("--report", type=Path, help="optional new verification report path; existing files are never overwritten")
    parser.add_argument("--principal", help="configured OpenSSH signer identity")
    parser.add_argument("--signing-key", type=Path, help="create an OpenSSH seal using this private key")
    parser.add_argument("--seal-manifest-out", type=Path, help="new deterministic signed manifest output")
    parser.add_argument("--signature-out", type=Path, help="new OpenSSH signature output")
    parser.add_argument("--signature", type=Path, help="verify an existing OpenSSH signature")
    parser.add_argument("--seal-manifest", type=Path, help="manifest to verify against current bundle bytes")
    parser.add_argument("--allowed-signers", type=Path, help="OpenSSH allowed_signers policy")
    parser.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args(argv)
    try:
        report = verify_bundle(args.receipt, args.ledger, args.index, args.audit_root, args.auditor_allowed_signers,
                               args.auditor_principal, args.auditor_allowed_signers_sha256)
        signing = (args.signing_key, args.seal_manifest_out, args.signature_out)
        verification = (args.seal_manifest, args.signature, args.allowed_signers)
        if any(signing) and (not all(signing) or any(verification) or not args.principal):
            raise ValueError("sealing requires --signing-key, --seal-manifest-out, --signature-out, and --principal")
        if any(verification) and (not all(verification) or any(signing) or not args.principal):
            raise ValueError("verification requires --seal-manifest, --signature, --allowed-signers, and --principal")
        if args.principal and not any(signing + verification):
            raise ValueError("--principal requires sealing or signature verification options")
        _, index = _load_object(args.index, "pilot episode audit index")
        if all(signing):
            manifest = create_seal_manifest(report, index, args.principal)
            manifest_bytes = _serialize(manifest)
            sign_bundle(manifest_bytes, args.seal_manifest_out, args.signature_out, args.signing_key,
                        args.principal, args.ssh_keygen)
            report.update({"signature_created": True, "signer_principal": args.principal,
                           "seal_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest()})
        elif all(verification):
            manifest = create_seal_manifest(report, index, args.principal)
            manifest_bytes = _serialize(manifest)
            verify_bundle_signature(manifest_bytes, args.seal_manifest, args.signature,
                                    args.allowed_signers, args.principal, args.ssh_keygen)
            report.update({"signature_verified": True, "signer_principal": args.principal,
                           "seal_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest()})
        else:
            report["signature_verified"] = False
        encoded = _serialize(report)
        if args.report:
            with args.report.open("xb") as stream:
                stream.write(encoded)
        sys.stdout.buffer.write(encoded)
        if report["decision"] == "INCOMPLETE":
            print("INCOMPLETE: pilot evidence bundle is internally consistent but has unresolved sample evidence", file=sys.stderr)
            return 2
        print("PASS: pilot evidence bundle is internally consistent", file=sys.stderr)
        return 0
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: pilot evidence bundle verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
