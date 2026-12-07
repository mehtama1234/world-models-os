#!/usr/bin/env python3
"""Export and replay a deterministic portable archive of a sealed trial evidence chain."""

from __future__ import annotations

import argparse
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys
import tempfile
from typing import Any
import zipfile

from seal_trial_evidence_bundle import (
    _serialize,
    create_seal_manifest,
    verify_seal,
    verify_trial_bundle,
)
from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive

MANIFEST = "manifest.json"
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_MEMBER_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 60 * 1024 * 1024
SCOPE = (
    "portable exact-byte replay of the frozen trial chain and configured-key signatures only; "
    "does not authenticate signer identity, WorldOS, source origin, physical outcomes, consent, privacy, "
    "retention, or representative sampling"
)


class ArchiveError(ValueError):
    """The archive is unsafe, incomplete, or does not replay to its sealed result."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ArchiveError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json(raw: bytes, label: str) -> dict[str, Any]:
    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                            parse_constant=lambda value: (_ for _ in ()).throw(ArchiveError(value)))
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise ArchiveError(f"{label} must be unambiguous UTF-8 JSON") from exc
    if not isinstance(result, dict):
        raise ArchiveError(f"{label} must be a JSON object")
    return result


def _safe_name(value: Any) -> str:
    if (not isinstance(value, str) or "\\" in value or value.startswith("/")
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise ArchiveError("archive member path must be a safe relative POSIX path")
    path = PurePosixPath(value)
    if path.is_absolute() or path.as_posix() != value:
        raise ArchiveError("archive member path is not canonical")
    return value


def _read_tree(root: Path, expected_names: set[str]) -> dict[str, bytes]:
    root_info = root.lstat()
    if not stat.S_ISDIR(root_info.st_mode) or stat.S_ISLNK(root_info.st_mode):
        raise ArchiveError("episode audit root must be a real directory")
    result: dict[str, bytes] = {}
    total = 0
    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        dirs.sort()
        files.sort()
        for name in dirs:
            child = Path(current) / name
            if child.is_symlink() or not child.is_dir():
                raise ArchiveError("episode audit tree contains a symlink or non-directory")
        for name in files:
            child = Path(current) / name
            if child.is_symlink() or not child.is_file():
                raise ArchiveError("episode audit tree contains a symlink or non-regular file")
            relative = child.relative_to(root).as_posix()
            if not relative.endswith(".json"):
                raise ArchiveError("episode audit tree may contain only indexed JSON reports")
            data = read_bounded_regular_file(child, MAX_MEMBER_BYTES, "episode audit report")
            result[f"audits/{relative}"] = data
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise ArchiveError("episode audit tree exceeds total archive size limit")
    if set(result) != expected_names:
        raise ArchiveError("episode audit tree does not exactly match the indexed report paths")
    return result


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def _manifest(members: dict[str, bytes], *, auditor_principal: str | None,
              auditor_policy_sha256: str | None, seal_principal: str,
              seal_policy_sha256: str) -> dict[str, Any]:
    return {
        "schema": "worldos-trial-evidence-archive/v1",
        "members": [{"path": name, "sha256": hashlib.sha256(content).hexdigest(),
                     "size_bytes": len(content)} for name, content in members.items()],
        "auditor_principal": auditor_principal,
        "auditor_policy_sha256": auditor_policy_sha256,
        "seal_principal": seal_principal,
        "seal_policy_sha256": seal_policy_sha256,
        "assertions_authenticated": False,
        "signer_identity_verified": False,
        "physical_evidence_authenticity_verified": False,
        "offhost_retention_verified": False,
        "restore_scope": SCOPE,
    }


def _encode(members: dict[str, bytes], manifest: dict[str, Any]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", allowZip64=False) as archive:
        for name, data in members.items():
            archive.writestr(_zip_info(name), data)
        archive.writestr(_zip_info(MANIFEST), _serialize(manifest))
    data = buffer.getvalue()
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ArchiveError("portable trial archive exceeds 64 MiB")
    return data


def _read_sources(*, frame: Path, assignments: Path, ledger: Path, report: Path,
                  index: Path, audit_root: Path, auditor_policy: Path, seal: Path,
                  seal_policy: Path) -> dict[str, bytes]:
    fixed = {
        "frame.json": frame, "assignments.json": assignments, "ledger.json": ledger,
        "reconciliation.json": report, "audit-index.json": index,
        "auditor-allowed-signers": auditor_policy, "seal.json": seal,
        "seal-allowed-signers": seal_policy,
    }
    members = {name: read_bounded_regular_file(path, MAX_MEMBER_BYTES, name)
               for name, path in fixed.items()}
    idx = _json(members["audit-index.json"], "trial episode audit index")
    rows = idx.get("audits")
    if not isinstance(rows, list):
        raise ArchiveError("trial episode audit index must contain an audits array")
    expected = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ArchiveError("trial episode audit index entries must be objects")
        relative = _safe_name(row.get("audit_report_path"))
        if not relative.endswith(".json"):
            raise ArchiveError("indexed audit report path must end in .json")
        expected.add(f"audits/{relative}")
    if len(expected) != len(rows):
        raise ArchiveError("trial episode audit index contains duplicate paths")
    members.update(_read_tree(audit_root, expected))
    if sum(map(len, members.values())) > MAX_TOTAL_BYTES:
        raise ArchiveError("portable trial evidence exceeds total member size limit")
    return members


def _replay(members: dict[str, bytes], manifest: dict[str, Any], *, ssh_keygen: str,
            expected_auditor_principal: str, expected_auditor_policy_sha256: str,
            expected_seal_principal: str, expected_seal_policy_sha256: str) -> dict[str, Any]:
    if manifest.get("schema") != "worldos-trial-evidence-archive/v1":
        raise ArchiveError("portable trial archive manifest schema is unsupported")
    expected_members = manifest.get("members")
    actual = [{"path": name, "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content)}
              for name, content in members.items()]
    if expected_members != actual:
        raise ArchiveError("portable archive member inventory or digest does not match")
    if (manifest.get("assertions_authenticated") is not False
            or manifest.get("signer_identity_verified") is not False
            or manifest.get("physical_evidence_authenticity_verified") is not False
            or manifest.get("offhost_retention_verified") is not False
            or manifest.get("restore_scope") != SCOPE):
        raise ArchiveError("portable archive scope or limitation flags are invalid")
    if (manifest.get("auditor_principal") != expected_auditor_principal
            or manifest.get("auditor_policy_sha256") != expected_auditor_policy_sha256
            or manifest.get("seal_principal") != expected_seal_principal
            or manifest.get("seal_policy_sha256") != expected_seal_policy_sha256):
        raise ArchiveError("portable archive signer configuration does not match caller-supplied trust pins")
    fixed = {"frame.json", "assignments.json", "ledger.json", "reconciliation.json",
             "audit-index.json", "auditor-allowed-signers", "seal.json", "seal-allowed-signers"}
    if not fixed.issubset(members):
        raise ArchiveError("portable archive is missing required trial evidence members")
    with tempfile.TemporaryDirectory(prefix="worldos-trial-archive-replay-") as temp_name:
        root = Path(temp_name)
        paths: dict[str, Path] = {}
        for name in fixed:
            path = root / name
            path.write_bytes(members[name])
            path.chmod(0o600)
            paths[name] = path
        audit_root = root / "audits"
        audit_root.mkdir(mode=0o700)
        for name, data in members.items():
            if name.startswith("audits/"):
                relative = _safe_name(name[len("audits/"):])
                target = audit_root / relative
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                target.write_bytes(data)
                target.chmod(0o600)
        auditor_principal = manifest.get("auditor_principal")
        auditor_policy_sha = manifest.get("auditor_policy_sha256")
        report = verify_trial_bundle(
            paths["frame.json"], paths["assignments.json"], paths["ledger.json"], paths["reconciliation.json"],
            audit_index_path=paths["audit-index.json"], audit_root=audit_root,
            auditor_allowed_signers=paths["auditor-allowed-signers"],
            auditor_principal=auditor_principal, auditor_policy_sha256=auditor_policy_sha,
        )
        seal_principal = manifest.get("seal_principal")
        seal_policy_sha = manifest.get("seal_policy_sha256")
        if not isinstance(seal_principal, str) or not isinstance(seal_policy_sha, str):
            raise ArchiveError("portable archive bundle signer configuration is missing")
        seal_manifest = create_seal_manifest(report, seal_principal)
        seal_result = verify_seal(paths["seal.json"], seal_manifest, paths["seal-allowed-signers"],
                                  seal_policy_sha, seal_principal, ssh_keygen)
    return {
        "schema": "worldos-trial-evidence-archive-verification/v1",
        "decision": report["decision"],
        "study_ref": report["study_ref"],
        "archive_manifest_sha256": hashlib.sha256(_serialize(manifest)).hexdigest(),
        "member_count": len(members),
        "episode_audit_count": len(report["episode_audit_reports"]),
        "seal_sha256": seal_result["seal_sha256"],
        "signature_verified": True,
        "assertions_authenticated": False,
        "signer_identity_verified": False,
        "physical_evidence_authenticity_verified": False,
        "offhost_retention_verified": False,
        "scope": SCOPE,
    }


def export_archive(*, frame: Path, assignments: Path, ledger: Path, report: Path,
                   index: Path, audit_root: Path, auditor_policy: Path,
                   auditor_principal: str, auditor_policy_sha256: str,
                   seal: Path, seal_policy: Path, seal_principal: str,
                   seal_policy_sha256: str, output: Path, ssh_keygen: str = "ssh-keygen") -> tuple[bytes, dict[str, Any]]:
    members = _read_sources(frame=frame, assignments=assignments, ledger=ledger, report=report,
                            index=index, audit_root=audit_root, auditor_policy=auditor_policy,
                            seal=seal, seal_policy=seal_policy)
    verified = verify_trial_bundle(
        frame, assignments, ledger, report, audit_index_path=index, audit_root=audit_root,
        auditor_allowed_signers=auditor_policy, auditor_principal=auditor_principal,
        auditor_policy_sha256=auditor_policy_sha256,
    )
    seal_manifest = create_seal_manifest(verified, seal_principal)
    seal_bytes = members["seal.json"]
    with tempfile.TemporaryDirectory(prefix="worldos-trial-archive-input-") as temp:
        seal_path = Path(temp) / "seal.json"
        seal_path.write_bytes(seal_bytes)
        seal_path.chmod(0o600)
        verify_seal(seal_path, seal_manifest, seal_policy, seal_policy_sha256, seal_principal, ssh_keygen)
    policy_sha = hashlib.sha256(members["auditor-allowed-signers"]).hexdigest()
    seal_policy_sha = hashlib.sha256(members["seal-allowed-signers"]).hexdigest()
    if policy_sha != auditor_policy_sha256 or seal_policy_sha != seal_policy_sha256:
        raise ArchiveError("configured signer policy digest does not match archived policy bytes")
    manifest = _manifest(members, auditor_principal=auditor_principal,
                         auditor_policy_sha256=auditor_policy_sha256, seal_principal=seal_principal,
                         seal_policy_sha256=seal_policy_sha256)
    data = _encode(members, manifest)
    replay = _replay(
        members, manifest, ssh_keygen=ssh_keygen,
        expected_auditor_principal=auditor_principal,
        expected_auditor_policy_sha256=auditor_policy_sha256,
        expected_seal_principal=seal_principal,
        expected_seal_policy_sha256=seal_policy_sha256,
    )
    write_private_file_exclusive(output, data, "portable trial evidence archive")
    return data, replay


def verify_archive(archive_path: Path, *, expected_auditor_principal: str,
                   expected_auditor_policy_sha256: str, expected_seal_principal: str,
                   expected_seal_policy_sha256: str, output_report: Path | None = None,
                   ssh_keygen: str = "ssh-keygen") -> dict[str, Any]:
    raw = read_bounded_regular_file(archive_path, MAX_ARCHIVE_BYTES, "portable trial archive")
    try:
        with zipfile.ZipFile(BytesIO(raw), "r") as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)) or not names or names[-1] != MANIFEST:
                raise ArchiveError("portable archive member order or uniqueness is invalid")
            if len(infos) > 4097 or sum(info.file_size for info in infos) > MAX_TOTAL_BYTES + MAX_MEMBER_BYTES:
                raise ArchiveError("portable archive exceeds its member-count or expanded-size limit")
            if any(info.is_dir() or info.file_size > MAX_MEMBER_BYTES or info.compress_type != zipfile.ZIP_STORED
                   or stat.S_IFMT(info.external_attr >> 16) != stat.S_IFREG
                   for info in infos):
                raise ArchiveError("portable archive contains unsafe file metadata")
            members: dict[str, bytes] = {}
            for info in infos[:-1]:
                _safe_name(info.filename)
                members[info.filename] = archive.read(info)
            manifest_raw = archive.read(infos[-1])
    except (OSError, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        raise ArchiveError("portable trial archive is not a valid bounded ZIP file") from exc
    manifest = _json(manifest_raw, "portable trial archive manifest")
    if manifest_raw != _serialize(manifest):
        raise ArchiveError("portable trial archive manifest is not canonical JSON")
    rows = manifest.get("members")
    if not isinstance(rows, list) or names[:-1] != [row.get("path") if isinstance(row, dict) else None for row in rows]:
        raise ArchiveError("portable archive order does not match its canonical manifest inventory")
    result = _replay(
        members, manifest, ssh_keygen=ssh_keygen,
        expected_auditor_principal=expected_auditor_principal,
        expected_auditor_policy_sha256=expected_auditor_policy_sha256,
        expected_seal_principal=expected_seal_principal,
        expected_seal_policy_sha256=expected_seal_policy_sha256,
    )
    result["archive_sha256"] = hashlib.sha256(raw).hexdigest()
    if output_report is not None:
        write_private_file_exclusive(output_report, _serialize(result), "portable trial archive report")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-archive", type=Path, help="offline verify and replay a portable archive")
    parser.add_argument("--report-out", type=Path)
    parser.add_argument("--expected-auditor-principal")
    parser.add_argument("--expected-auditor-policy-sha256")
    parser.add_argument("--expected-seal-principal")
    parser.add_argument("--expected-seal-policy-sha256")
    parser.add_argument("--ssh-keygen", default="ssh-keygen")
    parser.add_argument("--frame", type=Path)
    parser.add_argument("--assignments", type=Path)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--reconciliation", type=Path)
    parser.add_argument("--audit-index", type=Path)
    parser.add_argument("--audit-root", type=Path)
    parser.add_argument("--auditor-allowed-signers", type=Path)
    parser.add_argument("--auditor-principal")
    parser.add_argument("--auditor-policy-sha256")
    parser.add_argument("--seal", type=Path)
    parser.add_argument("--seal-allowed-signers", type=Path)
    parser.add_argument("--seal-principal")
    parser.add_argument("--seal-policy-sha256")
    parser.add_argument("--archive-out", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.verify_archive:
            if any((args.frame, args.assignments, args.ledger, args.reconciliation, args.audit_index,
                    args.audit_root, args.auditor_allowed_signers, args.auditor_principal,
                    args.auditor_policy_sha256, args.seal, args.seal_allowed_signers,
                    args.seal_principal, args.seal_policy_sha256, args.archive_out)):
                raise ArchiveError("archive verification accepts the archive, caller trust pins, and optional --report-out")
            if not all((args.expected_auditor_principal, args.expected_auditor_policy_sha256,
                        args.expected_seal_principal, args.expected_seal_policy_sha256)):
                raise ArchiveError("offline replay requires caller-supplied auditor and bundle signer principal and policy digest pins")
            result = verify_archive(
                args.verify_archive,
                expected_auditor_principal=args.expected_auditor_principal,
                expected_auditor_policy_sha256=args.expected_auditor_policy_sha256,
                expected_seal_principal=args.expected_seal_principal,
                expected_seal_policy_sha256=args.expected_seal_policy_sha256,
                output_report=args.report_out, ssh_keygen=args.ssh_keygen,
            )
        else:
            required = (args.frame, args.assignments, args.ledger, args.reconciliation, args.audit_index,
                        args.audit_root, args.auditor_allowed_signers, args.auditor_principal,
                        args.auditor_policy_sha256, args.seal, args.seal_allowed_signers,
                        args.seal_principal, args.seal_policy_sha256, args.archive_out)
            if not all(required) or any((args.expected_auditor_principal, args.expected_auditor_policy_sha256,
                                         args.expected_seal_principal, args.expected_seal_policy_sha256)):
                raise ArchiveError("archive creation requires all trial, audit, seal, policy, and output inputs")
            if args.report_out:
                raise ArchiveError("--report-out is available only with --verify-archive")
            raw, result = export_archive(
                frame=args.frame, assignments=args.assignments, ledger=args.ledger, report=args.reconciliation,
                index=args.audit_index, audit_root=args.audit_root,
                auditor_policy=args.auditor_allowed_signers, auditor_principal=args.auditor_principal,
                auditor_policy_sha256=args.auditor_policy_sha256, seal=args.seal,
                seal_policy=args.seal_allowed_signers, seal_principal=args.seal_principal,
                seal_policy_sha256=args.seal_policy_sha256, output=args.archive_out, ssh_keygen=args.ssh_keygen,
            )
            result["archive_sha256"] = hashlib.sha256(raw).hexdigest()
        sys.stdout.buffer.write(_serialize(result))
        if result["decision"] == "INCOMPLETE":
            return 2
        return 0
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, zipfile.BadZipFile) as exc:
        print(f"ERROR: portable trial evidence archive failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
