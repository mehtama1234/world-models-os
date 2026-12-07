#!/usr/bin/env python3
"""Recompute and sign a frozen field-trial evidence bundle manifest."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from reconcile_trial_frame import _read_beneath, reconcile
from secure_file_paths import (
    read_bounded_regular_file,
    read_owned_private_regular_file,
    write_private_file_exclusive,
)

NAMESPACE = "worldos-trial-evidence-bundle-v1"
SEAL_SCHEMA = "worldos-trial-evidence-bundle-seal/v1"
RESULT_SCHEMA = "worldos-trial-evidence-bundle-verification/v1"
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_SEAL_BYTES = 2 * 1024 * 1024
MAX_SIGNATURE_BYTES = 1024 * 1024


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _serialize(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def _load_object(path: Path, label: str, limit: int) -> tuple[bytes, dict[str, Any]]:
    raw = read_bounded_regular_file(path, limit, label)
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(f"invalid number: {item}")))
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not readable unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return raw, value


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise ValueError(f"{label} must be a lowercase SHA-256 digest")
    return value


def _validate_optional_audits(
    audit_index: Path | None, audit_root: Path | None, auditor_allowed_signers: Path | None,
    auditor_principal: str | None, auditor_policy_sha256: str | None,
) -> None:
    values = (audit_index, audit_root, auditor_allowed_signers, auditor_principal, auditor_policy_sha256)
    if any(item is not None for item in values) and not all(item is not None for item in values):
        raise ValueError("episode-audit verification requires the index, root, auditor policy, principal, and policy digest together")


def verify_trial_bundle(
    frame_path: Path, assignments_path: Path, ledger_path: Path, report_path: Path,
    *, audit_index_path: Path | None = None, audit_root: Path | None = None,
    auditor_allowed_signers: Path | None = None, auditor_principal: str | None = None,
    auditor_policy_sha256: str | None = None,
) -> dict[str, Any]:
    """Recompute all trial derivatives and bind their exact current file bytes."""
    _validate_optional_audits(audit_index_path, audit_root, auditor_allowed_signers,
                              auditor_principal, auditor_policy_sha256)
    paths: dict[str, Path] = {
        "frame": frame_path, "assignments": assignments_path, "ledger": ledger_path,
    }
    if audit_index_path is not None:
        paths["episode_audit_index"] = audit_index_path
    before = {name: read_bounded_regular_file(path, 16 * 1024 * 1024, f"{name} input")
              for name, path in paths.items()}
    report_bytes, saved_report = _load_object(report_path, "trial reconciliation report", 4 * 1024 * 1024)
    expected = reconcile(
        frame_path, assignments_path, ledger_path, audit_index_path, audit_root,
        auditor_allowed_signers, auditor_principal, auditor_policy_sha256,
    )
    if report_bytes != _serialize(expected) or saved_report != expected:
        raise ValueError("trial reconciliation report does not match the frozen frame, assignments, ledger, or configured episode audits")
    after = {name: read_bounded_regular_file(path, 16 * 1024 * 1024, f"{name} input")
             for name, path in paths.items()}
    if before != after:
        raise ValueError("trial evidence inputs changed while the bundle was being verified")

    if audit_index_path is not None and audit_root is not None:
        index_raw = before["episode_audit_index"]
        try:
            index = json.loads(index_raw.decode("utf-8"), object_pairs_hook=_pairs)
        except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"episode audit index is not valid unambiguous JSON: {exc}") from exc
        entries = index.get("audits") if isinstance(index, dict) else None
        bindings = {
            item["trial_ref"]: item["audit_report_sha256"]
            for item in expected.get("episode_audit_links", {}).get("bindings", [])
        }
        if not isinstance(entries, list):
            raise ValueError("episode audit index must contain an audits array")
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("episode audit index entries must be objects")
            raw = _read_beneath(audit_root, item["audit_report_path"], "episode audit report")
            digest = hashlib.sha256(raw).hexdigest()
            if digest != item["audit_report_sha256"] or bindings.get(item.get("trial_ref")) != digest:
                raise ValueError("episode audit report changed after reconciliation verification")

    artifacts = {f"{name}_sha256": hashlib.sha256(raw).hexdigest() for name, raw in before.items()}
    artifacts["reconciliation_report_sha256"] = hashlib.sha256(report_bytes).hexdigest()
    links = expected.get("episode_audit_links")
    audit_reports = []
    if isinstance(links, dict):
        audit_reports = [
            {"trial_ref": item["trial_ref"], "audit_report_sha256": item["audit_report_sha256"]}
            for item in links.get("bindings", [])
        ]
    complete = (
        expected.get("decision") == "TARGET_COUNT_MET"
        and isinstance(links, dict)
        and links.get("status") == "ALL_EVALUABLE_TRIALS_LINKED_TO_SIGNED_LOCAL_AUDITS"
        and links.get("evaluable_trial_count") == links.get("linked_evaluable_trial_count")
    )
    return {
        "schema": RESULT_SCHEMA,
        "decision": "PASS" if complete else "INCOMPLETE",
        "study_ref": expected["study_ref"],
        "reconciliation_decision": expected["decision"],
        "assigned_trial_count": expected["assigned_trial_count"],
        "evaluable_trial_count": links.get("evaluable_trial_count", 0) if isinstance(links, dict) else 0,
        "linked_evaluable_trial_count": links.get("linked_evaluable_trial_count", 0) if isinstance(links, dict) else 0,
        "artifacts": artifacts,
        "episode_audit_reports": audit_reports,
        "auditor_policy_sha256": auditor_policy_sha256,
        "assertions_authenticated": False,
        "signer_identity_verified": False,
        "physical_evidence_authenticity_verified": False,
        "scope": "PASS means the frozen frame, assignments, trial ledger, deterministic reconciliation, and signed local episode-audit reports are internally consistent. Signatures prove configured-key possession and exact-byte binding only; they do not establish signer identity, WorldOS response authenticity, source origin, physical outcome validity, consent, privacy, retention, or representative sampling. INCOMPLETE preserves a target gap, unaccounted trial, or missing episode-audit chain.",
    }


def create_seal_manifest(report: dict[str, Any], principal: str) -> dict[str, Any]:
    if not isinstance(principal, str) or not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple configured signing identity")
    if report.get("schema") != RESULT_SCHEMA or report.get("decision") not in {"PASS", "INCOMPLETE"}:
        raise ValueError("trial evidence verification report has an unexpected schema or decision")
    artifacts = report.get("artifacts")
    required = {"frame_sha256", "assignments_sha256", "ledger_sha256", "reconciliation_report_sha256"}
    if not isinstance(artifacts, dict) or not required.issubset(artifacts):
        raise ValueError("trial evidence report is missing required artifact digests")
    for name, digest in artifacts.items():
        _digest(digest, f"artifacts.{name}")
    reports = report.get("episode_audit_reports")
    if not isinstance(reports, list):
        raise ValueError("trial evidence report episode_audit_reports must be an array")
    return {
        "schema": SEAL_SCHEMA,
        "study_ref": report["study_ref"],
        "decision": report["decision"],
        "signer_principal": principal,
        "artifacts": artifacts,
        "episode_audit_reports": reports,
        "auditor_policy_sha256": report.get("auditor_policy_sha256"),
        "scope": "The signature binds the exact supplied frame, assignments, ledger, reconciliation report, and audit references. It proves possession of the configured key only and does not authenticate signer identity, WorldOS, source origin, physical outcomes, consent, privacy, retention, or representativeness.",
    }


def _run_ssh_keygen(args: list[str], *, input_bytes: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(args, input=input_bytes, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=False)
    except OSError as exc:
        raise ValueError(f"cannot run ssh-keygen: {exc}") from exc
    if result.returncode != 0:
        reason = result.stderr.decode("utf-8", errors="replace").strip() or "OpenSSH signature operation failed"
        raise ValueError(reason)
    return result.stdout


def sign_manifest(manifest: dict[str, Any], signing_key: Path, principal: str,
                  ssh_keygen: str = "ssh-keygen") -> bytes:
    if not isinstance(principal, str) or not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple configured signing identity")
    key_bytes = read_owned_private_regular_file(signing_key, 64 * 1024, "signing key")
    manifest_bytes = _serialize(manifest)
    with tempfile.TemporaryDirectory(prefix="worldos-trial-evidence-seal-") as temp:
        root = Path(temp)
        key_path, manifest_path = root / "signing-key", root / "seal-manifest.json"
        key_path.write_bytes(key_bytes)
        key_path.chmod(0o600)
        manifest_path.write_bytes(manifest_bytes)
        manifest_path.chmod(0o600)
        _run_ssh_keygen([ssh_keygen, "-Y", "sign", "-f", str(key_path), "-n", NAMESPACE,
                         "-O", "hashalg=sha512", str(manifest_path)])
        signature_path = Path(f"{manifest_path}.sig")
        signature = read_bounded_regular_file(signature_path, MAX_SIGNATURE_BYTES, "OpenSSH signature")
    envelope = {
        "schema": SEAL_SCHEMA,
        "manifest": manifest,
        "signature_base64": base64.b64encode(signature).decode("ascii"),
    }
    return _serialize(envelope)


def verify_seal(envelope_path: Path, expected_manifest: dict[str, Any], allowed_signers: Path,
                expected_policy_sha256: str, principal: str,
                ssh_keygen: str = "ssh-keygen") -> dict[str, str]:
    policy = read_bounded_regular_file(allowed_signers, 1024 * 1024, "allowed-signers policy")
    if hashlib.sha256(policy).hexdigest() != _digest(expected_policy_sha256, "allowed-signers digest"):
        raise ValueError("allowed-signers policy does not match its out-of-band SHA-256 pin")
    envelope_bytes, envelope = _load_object(envelope_path, "trial evidence seal", MAX_SEAL_BYTES)
    if set(envelope) != {"schema", "manifest", "signature_base64"} or envelope.get("schema") != SEAL_SCHEMA:
        raise ValueError("trial evidence seal fields do not match schema v1")
    if envelope["manifest"] != expected_manifest:
        raise ValueError("signed manifest does not match the current verified trial evidence inputs")
    signature_encoded = envelope["signature_base64"]
    if not isinstance(signature_encoded, str) or len(signature_encoded) > 4 * MAX_SIGNATURE_BYTES:
        raise ValueError("signature_base64 must be a bounded string")
    try:
        signature = base64.b64decode(signature_encoded, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ValueError("signature_base64 is invalid") from exc
    if len(signature) > MAX_SIGNATURE_BYTES:
        raise ValueError("OpenSSH signature exceeds the configured size limit")
    if not isinstance(principal, str) or not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple configured signing identity")
    if expected_manifest.get("signer_principal") != principal:
        raise ValueError("configured principal does not match the signed manifest")
    manifest_bytes = _serialize(expected_manifest)
    with tempfile.TemporaryDirectory(prefix="worldos-trial-evidence-verify-") as temp:
        root = Path(temp)
        policy_path, signature_path = root / "allowed_signers", root / "signature.sig"
        policy_path.write_bytes(policy)
        signature_path.write_bytes(signature)
        policy_path.chmod(0o600)
        signature_path.chmod(0o600)
        _run_ssh_keygen([ssh_keygen, "-Y", "verify", "-f", str(policy_path), "-I", principal,
                         "-n", NAMESPACE, "-s", str(signature_path)], input_bytes=manifest_bytes)
    return {"seal_sha256": hashlib.sha256(envelope_bytes).hexdigest(),
            "signature_sha256": hashlib.sha256(signature).hexdigest(),
            "allowed_signers_sha256": hashlib.sha256(policy).hexdigest()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frame", type=Path, required=True)
    parser.add_argument("--assignments", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True, help="saved deterministic trial reconciliation report")
    parser.add_argument("--episode-audit-index", type=Path)
    parser.add_argument("--audit-root", type=Path)
    parser.add_argument("--auditor-allowed-signers", type=Path)
    parser.add_argument("--auditor-principal")
    parser.add_argument("--auditor-allowed-signers-sha256")
    parser.add_argument("--principal")
    parser.add_argument("--signing-key", type=Path)
    parser.add_argument("--seal-out", type=Path, help="create a new signed seal envelope")
    parser.add_argument("--seal", type=Path, help="verify an existing signed seal envelope")
    parser.add_argument("--allowed-signers", type=Path)
    parser.add_argument("--allowed-signers-sha256")
    parser.add_argument("--report-out", type=Path, help="write a new deterministic verification report")
    parser.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args(argv)
    try:
        report = verify_trial_bundle(
            args.frame, args.assignments, args.ledger, args.report,
            audit_index_path=args.episode_audit_index, audit_root=args.audit_root,
            auditor_allowed_signers=args.auditor_allowed_signers,
            auditor_principal=args.auditor_principal,
            auditor_policy_sha256=args.auditor_allowed_signers_sha256,
        )
        signing = (args.seal_out, args.signing_key)
        verifying = (args.seal, args.allowed_signers, args.allowed_signers_sha256)
        if any(signing) and (not all(signing) or any(verifying) or not args.principal):
            raise ValueError("sealing requires --seal-out, --signing-key, and --principal only")
        if any(verifying) and (not all(verifying) or any(signing) or not args.principal):
            raise ValueError("seal verification requires --seal, --allowed-signers, --allowed-signers-sha256, and --principal")
        if args.principal and not any(signing + verifying):
            raise ValueError("--principal requires sealing or signature verification options")
        if all(signing):
            manifest = create_seal_manifest(report, args.principal)
            seal_bytes = sign_manifest(manifest, args.signing_key, args.principal, args.ssh_keygen)
            write_private_file_exclusive(args.seal_out, seal_bytes, "trial evidence seal")
            report.update({"signature_created": True, "signer_principal": args.principal,
                           "seal_sha256": hashlib.sha256(seal_bytes).hexdigest()})
        elif all(verifying):
            manifest = create_seal_manifest(report, args.principal)
            signature_info = verify_seal(args.seal, manifest, args.allowed_signers,
                                         args.allowed_signers_sha256, args.principal, args.ssh_keygen)
            report.update({"signature_verified": True, "signer_principal": args.principal,
                           **signature_info})
        else:
            report["signature_verified"] = False
        encoded = _serialize(report)
        if args.report_out:
            write_private_file_exclusive(args.report_out, encoded, "trial evidence report")
        sys.stdout.buffer.write(encoded)
        if report["decision"] == "INCOMPLETE":
            print("INCOMPLETE: trial evidence is internally consistent but target or audit evidence is incomplete", file=sys.stderr)
            return 2
        print("PASS: trial evidence bundle is internally consistent", file=sys.stderr)
        return 0
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: trial evidence bundle verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
