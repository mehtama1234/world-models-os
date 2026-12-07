#!/usr/bin/env python3
"""Create and verify a portable offline PostgreSQL recovery evidence packet.

The packet preserves the exact recovery record, its staged evidence, and an
optional detached reviewer signature. It verifies bytes and declared checks;
it cannot authenticate deployment or storage-provider facts.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from verify_recovery_record import (
    MAX_EVIDENCE_FILE_BYTES,
    MAX_EVIDENCE_TOTAL_BYTES,
    MAX_RECORD_BYTES,
    _read_evidence_snapshot,
    _unique_object,
    validate_recovery_record,
    verify_record_signature,
)


MANIFEST = "manifest.json"
RECORD = "recovery-record.json"
SIGNATURE = "recovery-record.json.sig"
ALLOWED_SIGNERS = "recovery-allowed-signers"
MAX_POLICY_BYTES = 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_MEMBER_PATH_BYTES = 4096
MAX_BUNDLE_BYTES = MAX_EVIDENCE_TOTAL_BYTES + MAX_RECORD_BYTES + MAX_POLICY_BYTES + 1024 * 1024
MAX_MEMBERS = 516


def _strict_json(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {value}")))
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is invalid JSON: {exc}") from exc


def _read_regular(path: str | Path, label: str, limit: int) -> bytes:
    path = Path(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"{label} must be a regular non-symlink file")
        if before.st_size > limit:
            raise ValueError(f"{label} exceeds its {limit}-byte limit")
        chunks: list[bytes] = []
        remaining = limit + 1
        while remaining:
            chunk = os.read(fd, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        after = os.fstat(fd)
        before_id = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        after_id = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if len(raw) > limit:
            raise ValueError(f"{label} exceeds its {limit}-byte limit")
        if before_id != after_id or len(raw) != before.st_size:
            raise ValueError(f"{label} changed while being read")
        return raw
    finally:
        os.close(fd)


def _evidence_paths(record: dict[str, Any]) -> list[str]:
    paths: set[str] = set()
    checks = record.get("checks")
    if isinstance(checks, dict):
        for check in checks.values():
            if isinstance(check, dict) and isinstance(check.get("evidence"), list):
                for entry in check["evidence"]:
                    if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                        paths.add(entry["path"])
    if len(paths) > MAX_MEMBERS - 4:
        raise ValueError("recovery record references too many evidence files for a portable bundle")
    return sorted(paths)


def _manifest_bytes(members: dict[str, bytes], *, record_sha256: str,
                    allowed_signers_sha256: str | None, principal: str | None) -> bytes:
    inventory = [{"path": name, "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}
        for name, raw in sorted(members.items())]
    document = {"schema_version": 1, "format": "worldos_postgres_recovery_evidence_v1",
        "record_sha256": record_sha256, "allowed_signers_sha256": allowed_signers_sha256,
        "reviewer_principal": principal, "members": inventory}
    raw = (json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError("bundle manifest exceeds its 1 MiB limit")
    return raw


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, raw in sorted(members.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, raw)
    raw = output.getvalue()
    if len(raw) > MAX_BUNDLE_BYTES:
        raise ValueError("portable recovery evidence bundle exceeds the total size limit")
    return raw


def _write_exclusive(path: Path, raw: bytes) -> None:
    path = path.absolute()
    if path.is_symlink():
        raise ValueError("bundle output must not be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".worldos-recovery-bundle-", dir=path.parent) as temp:
        staged = Path(temp) / "bundle.zip"
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            view = memoryview(raw)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.link(staged, path)


def create_bundle(*, record_path: str | Path, evidence_root: str | Path,
                  output_path: str | Path, signature_path: str | Path | None = None,
                  allowed_signers_path: str | Path | None = None,
                  allowed_signers_sha256: str | None = None,
                  principal: str | None = None) -> dict[str, Any]:
    """Validate and package a record and every referenced evidence file."""
    raw_record = _read_regular(record_path, "recovery record", MAX_RECORD_BYTES)
    record = _strict_json(raw_record, "recovery record")
    report = validate_recovery_record(record, evidence_root)
    supplied = (signature_path is not None, allowed_signers_path is not None,
        allowed_signers_sha256 is not None, principal is not None)
    if any(supplied) and not all(supplied):
        raise ValueError("signature packaging requires signature, allowed-signers file, its SHA-256 pin, and principal")
    if report["decision"] == "PASS" and not all(supplied):
        raise ValueError("PASS recovery records require a signed reviewer packet")
    members: dict[str, bytes] = {RECORD: raw_record}
    policy_digest = None
    reviewer_principal = None
    if all(supplied):
        policy_raw = _read_regular(allowed_signers_path, "allowed-signers policy", MAX_POLICY_BYTES)
        policy_digest = hashlib.sha256(policy_raw).hexdigest()
        if policy_digest != allowed_signers_sha256:
            raise ValueError("allowed-signers policy does not match its caller-supplied digest")
        signature_raw = _read_regular(signature_path, "recovery-record signature", 1024 * 1024)
        reviewer = record.get("review", {}).get("independent_reviewer_principal")
        if reviewer != principal:
            raise ValueError("signature principal must match the record's independent reviewer")
        with tempfile.TemporaryDirectory(prefix=".worldos-recovery-policy-") as temp:
            policy_copy = Path(temp) / "allowed_signers"
            signature_copy = Path(temp) / "record.sig"
            policy_copy.write_bytes(policy_raw)
            signature_copy.write_bytes(signature_raw)
            policy_copy.chmod(0o600)
            signature_copy.chmod(0o600)
            verify_record_signature(raw_record, signature_copy, policy_copy, principal=principal)
        members[SIGNATURE] = signature_raw
        members[ALLOWED_SIGNERS] = policy_raw
        reviewer_principal = principal
    root = Path(evidence_root)
    for relative in _evidence_paths(record):
        members[f"evidence/{relative}"] = _read_evidence_snapshot(root.resolve(strict=True), relative)
    bundle_members = {name: data for name, data in members.items() if name != MANIFEST}
    manifest = _manifest_bytes(bundle_members,
        record_sha256=hashlib.sha256(raw_record).hexdigest(),
        allowed_signers_sha256=policy_digest, principal=reviewer_principal)
    archive_bytes = _zip_bytes({**bundle_members, MANIFEST: manifest})
    _write_exclusive(Path(output_path), archive_bytes)
    return {"decision": report["decision"], "record_sha256": hashlib.sha256(raw_record).hexdigest(),
        "bundle_sha256": hashlib.sha256(archive_bytes).hexdigest(), "bundle_created": True,
        "signature_verified": bool(reviewer_principal), "assertions_authenticated": False}


def _valid_member_name(name: str) -> bool:
    if len(name.encode("utf-8")) > MAX_MEMBER_PATH_BYTES or "\x00" in name:
        return False
    if name in {RECORD, SIGNATURE, ALLOWED_SIGNERS}:
        return True
    if not name.startswith("evidence/") or "\\" in name:
        return False
    relative = PurePosixPath(name[len("evidence/"):])
    return bool(relative.parts) and not relative.is_absolute() and all(part not in {"", ".", ".."} for part in relative.parts)


def _read_archive(bundle_path: str | Path) -> tuple[dict[str, bytes], dict[str, Any], str]:
    raw = _read_regular(bundle_path, "recovery evidence bundle", MAX_BUNDLE_BYTES)
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r") as archive:
            infos = archive.infolist()
            if not 1 <= len(infos) <= MAX_MEMBERS:
                raise ValueError("bundle has an invalid member count")
            names = [info.filename for info in infos]
            if len(names) != len(set(names)) or names.count(MANIFEST) != 1:
                raise ValueError("bundle has duplicate members or no unique manifest")
            for info in infos:
                mode = info.external_attr >> 16
                if (info.orig_filename != info.filename or info.is_dir()
                        or stat.S_IFMT(mode) != stat.S_IFREG or info.flag_bits & 1
                        or info.compress_type != zipfile.ZIP_STORED or info.file_size != info.compress_size):
                    raise ValueError("bundle contains an unsupported member type or encoding")
                if info.filename != MANIFEST and not _valid_member_name(info.filename):
                    raise ValueError("bundle contains an unsafe member path")
                limit = MAX_RECORD_BYTES if info.filename == RECORD else MAX_EVIDENCE_FILE_BYTES
                if info.filename == ALLOWED_SIGNERS:
                    limit = MAX_POLICY_BYTES
                if info.filename == SIGNATURE:
                    limit = 1024 * 1024
                if info.filename == MANIFEST:
                    limit = MAX_MANIFEST_BYTES
                if info.file_size > limit or info.file_size > MAX_BUNDLE_BYTES:
                    raise ValueError("bundle member exceeds its size limit")
            contents = {info.filename: archive.read(info.filename) for info in infos}
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError(f"recovery evidence bundle is invalid: {type(exc).__name__}") from exc
    manifest = _strict_json(contents.pop(MANIFEST), "bundle manifest")
    expected_fields = {"schema_version", "format", "record_sha256", "allowed_signers_sha256",
        "reviewer_principal", "members"}
    if not isinstance(manifest, dict) or set(manifest) != expected_fields or manifest.get("schema_version") != 1 or manifest.get("format") != "worldos_postgres_recovery_evidence_v1":
        raise ValueError("bundle manifest does not match the supported schema")
    entries = manifest.get("members")
    if not isinstance(entries, list) or len(entries) != len(contents):
        raise ValueError("bundle member inventory does not match archive contents")
    expected: dict[str, tuple[str, int]] = {}
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size_bytes"}
                or not isinstance(entry["path"], str) or not _valid_member_name(entry["path"])
                or not isinstance(entry["sha256"], str) or len(entry["sha256"]) != 64
                or any(ch not in "0123456789abcdef" for ch in entry["sha256"])
                or not isinstance(entry["size_bytes"], int) or isinstance(entry["size_bytes"], bool)
                or entry["size_bytes"] < 0):
            raise ValueError("bundle manifest contains an invalid inventory entry")
        if entry["path"] in expected:
            raise ValueError("bundle manifest contains duplicate member paths")
        expected[entry["path"]] = (entry["sha256"], entry["size_bytes"])
    if set(expected) != set(contents) or list(expected) != sorted(expected):
        raise ValueError("bundle member inventory is not the exact sorted archive inventory")
    for name, data in contents.items():
        digest, size = expected[name]
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("bundle member digest or size mismatch")
    if RECORD not in contents:
        raise ValueError("bundle is missing the recovery record")
    if hashlib.sha256(contents[RECORD]).hexdigest() != manifest["record_sha256"]:
        raise ValueError("bundle record digest does not match the pinned manifest")
    if not isinstance(manifest["allowed_signers_sha256"], (str, type(None))) or not isinstance(manifest["reviewer_principal"], (str, type(None))):
        raise ValueError("bundle manifest reviewer pins are malformed")
    return contents, manifest, hashlib.sha256(raw).hexdigest()


def verify_bundle(*, bundle_path: str | Path, allowed_signers_sha256: str | None = None,
                  principal: str | None = None) -> dict[str, Any]:
    """Verify member inventory, recovery evidence, and optional signed review."""
    members, manifest, bundle_sha256 = _read_archive(bundle_path)
    policy_present = ALLOWED_SIGNERS in members
    signature_present = SIGNATURE in members
    if policy_present != signature_present:
        raise ValueError("bundle must include both signature and allowed-signers policy")
    record = _strict_json(members[RECORD], "recovery record")
    if not isinstance(record, dict) or not isinstance(record.get("review"), dict):
        raise ValueError("recovery record must be an object with a review object")
    if policy_present:
        if not allowed_signers_sha256 or not principal:
            raise ValueError("offline signature verification requires caller-pinned policy digest and principal")
        policy_digest = hashlib.sha256(members[ALLOWED_SIGNERS]).hexdigest()
        if policy_digest != allowed_signers_sha256 or policy_digest != manifest["allowed_signers_sha256"]:
            raise ValueError("allowed-signers policy does not match the caller-pinned digest")
        if manifest["reviewer_principal"] != principal:
            raise ValueError("bundle reviewer principal does not match the caller-pinned principal")
        if manifest["reviewer_principal"] != record["review"].get("independent_reviewer_principal"):
            raise ValueError("bundle reviewer principal does not match the recovery record")
        with tempfile.TemporaryDirectory(prefix=".worldos-recovery-verify-") as temp:
            policy_path = Path(temp) / "allowed_signers"
            signature_path = Path(temp) / "record.sig"
            policy_path.write_bytes(members[ALLOWED_SIGNERS])
            signature_path.write_bytes(members[SIGNATURE])
            policy_path.chmod(0o600)
            signature_path.chmod(0o600)
            verify_record_signature(members[RECORD], signature_path, policy_path, principal=principal)
    elif allowed_signers_sha256 is not None or principal is not None:
        raise ValueError("caller supplied reviewer trust pins but bundle has no signature")

    expected_evidence = {f"evidence/{path}" for path in _evidence_paths(record)}
    actual_evidence = {name for name in members if name.startswith("evidence/")}
    if actual_evidence != expected_evidence:
        raise ValueError("bundle evidence inventory does not match the recovery record references")
    if not signature_present and (manifest["allowed_signers_sha256"] is not None or manifest["reviewer_principal"] is not None):
        raise ValueError("unsigned bundle manifest must not declare reviewer trust pins")
    if record.get("decision") == "PASS" and not signature_present:
        raise ValueError("PASS recovery records require a signed reviewer packet")
    with tempfile.TemporaryDirectory(prefix=".worldos-recovery-evidence-") as temp:
        root = Path(temp) / "evidence"
        root.mkdir(mode=0o700)
        for name, data in members.items():
            if not name.startswith("evidence/"):
                continue
            relative = PurePosixPath(name[len("evidence/"):])
            destination = root.joinpath(*relative.parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                view = memoryview(data)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
            finally:
                os.close(fd)
        report = validate_recovery_record(record, root)
    return {**report, "record_sha256": manifest["record_sha256"],
        "bundle_sha256": bundle_sha256,
        "bundle_verified": True, "signature_verified": signature_present,
        "assertions_authenticated": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--record", type=Path, required=True)
    create.add_argument("--evidence-root", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--bundle", type=Path, required=True)
    for command in (create, verify):
        command.add_argument("--allowed-signers-sha256")
        command.add_argument("--principal")
    create.add_argument("--signature", type=Path)
    create.add_argument("--allowed-signers", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            result = create_bundle(record_path=args.record, evidence_root=args.evidence_root,
                output_path=args.output, signature_path=args.signature,
                allowed_signers_path=args.allowed_signers,
                allowed_signers_sha256=args.allowed_signers_sha256, principal=args.principal)
        else:
            result = verify_bundle(bundle_path=args.bundle,
                allowed_signers_sha256=args.allowed_signers_sha256, principal=args.principal)
        sys.stdout.buffer.write((json.dumps(result, sort_keys=True, indent=2) + "\n").encode())
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: recovery evidence bundle failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
