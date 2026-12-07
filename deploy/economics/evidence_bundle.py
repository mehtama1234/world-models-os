#!/usr/bin/env python3
"""Export and restore a deterministic, integrity-checked economics evidence bundle."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import Any
from io import BytesIO
import zipfile

import reconcile
import verify_packet

FIXED_MEMBERS = (
    "measurement.json",
    "packet.json",
    "packet.sig",
    "preparer-allowed-signers",
    "review-assertion.json",
    "review.sig",
    "reviewer-allowed-signers",
    "reconciliation-report.json",
    "packet-verification.json",
)
MANIFEST = "manifest.json"
MAX_BUNDLE_BYTES = 110 * 1024 * 1024
MAX_MANIFEST_BYTES = 5 * 1024 * 1024
SCOPE = (
    "portable byte-integrity and local signature-policy checks only; no provider custody, "
    "off-host retention, source authenticity, reviewer qualification, or production identity verified"
)


class BundleError(ValueError):
    """The archive is unsafe, incomplete, or inconsistent with its signed packet."""


def _json(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=verify_packet._pairs,
                          parse_constant=verify_packet._reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise BundleError(f"{label} must be bounded, unambiguous UTF-8 JSON") from exc


def _read_regular(path: Path, label: str, limit: int) -> bytes:
    try:
        return verify_packet._read_file(path, label, limit)
    except ValueError as exc:
        raise BundleError(str(exc)) from exc


def _read_private_bundle(path: Path) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise BundleError("platform does not support race-safe bundle input verification")
    try:
        fd = os.open(path, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise BundleError("economics bundle must be a regular non-symlink file") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
            raise BundleError("economics bundle must be regular and private (no group or world access)")
        if info.st_size > MAX_BUNDLE_BYTES:
            raise BundleError("economics bundle exceeds the 110 MiB limit")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            chunks = []
            size = 0
            while True:
                chunk = stream.read(min(1024 * 1024, MAX_BUNDLE_BYTES + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BUNDLE_BYTES:
                    raise BundleError("economics bundle exceeds the 110 MiB limit")
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if fd >= 0:
            os.close(fd)


def _verify_files(
    files: dict[str, bytes], evidence_root: Path, *,
    preparer_policy_sha256: str, reviewer_policy_sha256: str, ssh_keygen: str,
) -> tuple[dict[str, Any], bytes, dict[str, bytes]]:
    packet = _json(files["packet.json"], "economics packet")
    sources = packet.get("source_artifacts") if isinstance(packet, dict) else None
    if not isinstance(sources, list):
        raise BundleError("packet source_artifacts must be a list")
    source_bytes: dict[str, bytes] = {}
    for item in sources:
        if not isinstance(item, dict) or set(item) != {"source_ref", "path", "sha256"}:
            raise BundleError("packet source artifact fields do not match schema version 1")
        try:
            path_parts = verify_packet._safe_relative_path(item["path"])
            raw = verify_packet._read_rooted(evidence_root, item["path"])
        except (TypeError, ValueError, OSError) as exc:
            raise BundleError(f"packet source artifact could not be read safely: {exc}") from exc
        relative = "/".join(path_parts)
        existing = source_bytes.get(relative)
        if existing is not None and existing != raw:
            raise BundleError("one packet source path resolves to inconsistent bytes")
        source_bytes[relative] = raw

    try:
        verification = verify_packet.verify_packet(
            files["packet.json"], files["measurement.json"], evidence_root,
            packet_signature=_materialize_file(files["packet.sig"], "packet.sig"),
            preparer_allowed_signers=_materialize_file(files["preparer-allowed-signers"], "preparer-allowed-signers"),
            preparer_allowed_signers_sha256=preparer_policy_sha256,
            review_assertion_bytes=files["review-assertion.json"],
            review_signature=_materialize_file(files["review.sig"], "review.sig"),
            reviewer_allowed_signers=_materialize_file(files["reviewer-allowed-signers"], "reviewer-allowed-signers"),
            reviewer_allowed_signers_sha256=reviewer_policy_sha256,
            ssh_keygen=ssh_keygen,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise BundleError(f"signed economics packet did not verify: {exc}") from exc
    report = (json.dumps(verification, sort_keys=True, indent=2) + "\n").encode("utf-8")
    packet_obj = _json(files["packet.json"], "economics packet")
    measurement, _ = verify_packet._reconcile_bytes(files["measurement.json"])
    source_bytes_by_ref = {}
    for item in packet_obj.get("source_artifacts", []):
        relative = "/".join(verify_packet._safe_relative_path(item.get("path")))
        source_bytes_by_ref[item["source_ref"]] = source_bytes[relative]
    reconciled, _ = verify_packet._reconciliation_report_bytes(measurement, source_bytes_by_ref)
    if hashlib.sha256(reconciled).hexdigest() != packet_obj.get("reconciliation_report_sha256"):
        raise BundleError("reconciliation report digest does not match the packet")
    return verification, report, source_bytes


_TEMP_ROOT: Path | None = None


def _materialize_file(raw: bytes, name: str) -> Path:
    """Store a bounded signature/policy input in the current private temp root."""
    if _TEMP_ROOT is None:
        raise BundleError("internal temporary evidence root is unavailable")
    path = _TEMP_ROOT / name
    path.write_bytes(raw)
    path.chmod(0o600)
    return path


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def _output_file(path: Path, raw: bytes) -> None:
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode) or stat.S_IMODE(parent.st_mode) & 0o077:
        raise BundleError("bundle output directory must be a real private directory with mode 0700")
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise BundleError("platform does not support race-safe output creation")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o600)
    except OSError as exc:
        raise BundleError("bundle output must be a new, non-symlink path") from exc
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def export_bundle(
    *, packet_path: Path, measurement_path: Path, evidence_root: Path,
    packet_signature_path: Path, preparer_allowed_signers_path: Path,
    preparer_allowed_signers_sha256: str, review_assertion_path: Path,
    review_signature_path: Path, reviewer_allowed_signers_path: Path,
    reviewer_allowed_signers_sha256: str, output_path: Path,
    ssh_keygen: str = "ssh-keygen",
) -> tuple[str, dict[str, Any]]:
    global _TEMP_ROOT
    files = {
        "packet.json": _read_regular(packet_path, "economics packet", verify_packet.MAX_PACKET_BYTES),
        "measurement.json": reconcile._read_bounded_regular_file(measurement_path, "measurement input"),
        "packet.sig": _read_regular(packet_signature_path, "packet signature", verify_packet.MAX_SIGNATURE_BYTES),
        "preparer-allowed-signers": _read_regular(preparer_allowed_signers_path, "preparer policy", verify_packet.MAX_REVIEW_BYTES),
        "review-assertion.json": _read_regular(review_assertion_path, "review assertion", verify_packet.MAX_REVIEW_BYTES),
        "review.sig": _read_regular(review_signature_path, "review signature", verify_packet.MAX_SIGNATURE_BYTES),
        "reviewer-allowed-signers": _read_regular(reviewer_allowed_signers_path, "reviewer policy", verify_packet.MAX_REVIEW_BYTES),
    }
    try:
        with tempfile.TemporaryDirectory(prefix="worldos-economics-bundle-") as directory:
            root = Path(directory)
            _TEMP_ROOT = root
            try:
                verification, verification_raw, source_bytes = _verify_files(
                    files, evidence_root,
                    preparer_policy_sha256=preparer_allowed_signers_sha256,
                    reviewer_policy_sha256=reviewer_allowed_signers_sha256,
                    ssh_keygen=ssh_keygen,
                )
            finally:
                _TEMP_ROOT = None
            packet_obj = _json(files["packet.json"], "economics packet")
            measurement, _ = verify_packet._reconcile_bytes(files["measurement.json"])
            source_bytes_by_ref = {}
            for item in packet_obj.get("source_artifacts", []):
                relative = "/".join(verify_packet._safe_relative_path(item.get("path")))
                source_bytes_by_ref[item["source_ref"]] = source_bytes[relative]
            reconciliation_raw, _ = verify_packet._reconciliation_report_bytes(measurement, source_bytes_by_ref)
            files["reconciliation-report.json"] = reconciliation_raw
            files["packet-verification.json"] = verification_raw
            members: dict[str, bytes] = {name: files[name] for name in FIXED_MEMBERS}
            for relative, raw in source_bytes.items():
                members[f"sources/{relative}"] = raw
            manifest = {
                "schema_version": 1,
                "decision": "PORTABLE_ECONOMICS_EVIDENCE_BUNDLE",
                "measurement_status": verification["measurement_status"],
                "packet_sha256": hashlib.sha256(files["packet.json"]).hexdigest(),
                "reconciliation_report_sha256": hashlib.sha256(reconciliation_raw).hexdigest(),
                "review_assertion_sha256": hashlib.sha256(files["review-assertion.json"]).hexdigest(),
                "review_outcome": verification["review_outcome"],
                "source_artifacts": _json(files["packet.json"], "economics packet")["source_artifacts"],
                "members": [{"path": name, "sha256": hashlib.sha256(members[name]).hexdigest(),
                             "size_bytes": len(members[name])} for name in sorted(members)],
                "source_authenticity_verified": False,
                "reviewer_identity_verified": False,
                "reviewer_qualification_verified": False,
                "offhost_retention_verified": False,
                "restore_scope": SCOPE,
            }
            manifest_raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")
            members[MANIFEST] = manifest_raw
            archive = BytesIO()
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED, strict_timestamps=True) as bundle:
                for name in sorted(members):
                    bundle.writestr(_zip_info(name), members[name])
            raw = archive.getvalue()
            if len(raw) > MAX_BUNDLE_BYTES:
                raise BundleError("economics evidence bundle exceeds the 110 MiB limit")
            _output_file(output_path, raw)
            return hashlib.sha256(raw).hexdigest(), manifest
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        if isinstance(exc, BundleError):
            raise
        raise BundleError(f"economics evidence bundle export failed: {exc}") from exc


def verify_bundle(
    bundle_path: Path,
    *,
    preparer_allowed_signers_sha256: str,
    reviewer_allowed_signers_sha256: str,
    ssh_keygen: str = "ssh-keygen",
) -> dict[str, Any]:
    global _TEMP_ROOT
    raw = _read_private_bundle(bundle_path)
    try:
        archive = zipfile.ZipFile(BytesIO(raw), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise BundleError("economics evidence bundle is not a valid ZIP archive") from exc
    with archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise BundleError("bundle members contain duplicate paths")
        contents: dict[str, bytes] = {}
        total = 0
        for info in infos:
            name = info.filename
            if (not isinstance(name, str) or not name or name.startswith("/") or "\\" in name
                    or any(part in {"", ".", ".."} for part in name.split("/"))):
                raise BundleError("bundle contains an unsafe archive path")
            mode = (info.external_attr >> 16) & 0xFFFF
            member_limit = MAX_MANIFEST_BYTES if info.filename == MANIFEST else (
                verify_packet.MAX_EVIDENCE_FILE_BYTES if info.filename.startswith("sources/") else MAX_MANIFEST_BYTES
            )
            if (info.is_dir() or stat.S_ISLNK(mode) or not stat.S_ISREG(mode)
                    or info.compress_type != zipfile.ZIP_STORED or info.file_size != info.compress_size
                    or info.file_size > member_limit):
                raise BundleError("bundle contains a symlink, non-regular, compressed, or oversized member")
            total += info.file_size
            if total > MAX_BUNDLE_BYTES:
                raise BundleError("bundle uncompressed content exceeds the 110 MiB limit")
            contents[name] = archive.read(info)
    if not set(FIXED_MEMBERS).issubset(contents) or MANIFEST not in contents:
        raise BundleError("bundle is missing a required evidence member")
    packet = _json(contents["packet.json"], "economics packet")
    source_rows = packet.get("source_artifacts") if isinstance(packet, dict) else None
    if not isinstance(source_rows, list):
        raise BundleError("packet source_artifacts must be a list")
    source_paths: dict[str, str] = {}
    for item in source_rows:
        if not isinstance(item, dict) or set(item) != {"source_ref", "path", "sha256"}:
            raise BundleError("packet source artifact fields do not match schema version 1")
        try:
            relative = "/".join(verify_packet._safe_relative_path(item["path"]))
        except (TypeError, ValueError) as exc:
            raise BundleError(f"packet source path is unsafe: {exc}") from exc
        previous = source_paths.setdefault(relative, item["sha256"])
        if previous != item["sha256"]:
            raise BundleError("packet maps one source path to conflicting digests")
    expected = set(FIXED_MEMBERS) | {f"sources/{path}" for path in source_paths} | {MANIFEST}
    if set(contents) != expected or names != sorted(expected):
        raise BundleError("bundle members are missing, unexpected, or not in deterministic order")

    manifest = _json(contents[MANIFEST], "economics bundle manifest")
    required_manifest = {
        "schema_version", "decision", "measurement_status", "packet_sha256",
        "reconciliation_report_sha256", "review_assertion_sha256", "review_outcome",
        "source_artifacts", "members", "source_authenticity_verified",
        "reviewer_identity_verified", "reviewer_qualification_verified",
        "offhost_retention_verified", "restore_scope",
    }
    if not isinstance(manifest, dict) or set(manifest) != required_manifest or manifest.get("schema_version") != 1:
        raise BundleError("economics bundle manifest fields do not match schema version 1")
    if (manifest.get("decision") != "PORTABLE_ECONOMICS_EVIDENCE_BUNDLE"
            or any(manifest.get(field) is not False for field in (
                "source_authenticity_verified", "reviewer_identity_verified",
                "reviewer_qualification_verified", "offhost_retention_verified"))
            or manifest.get("restore_scope") != SCOPE):
        raise BundleError("bundle manifest must preserve evidence and retention limitations")
    member_rows = [{"path": name, "sha256": hashlib.sha256(contents[name]).hexdigest(),
                    "size_bytes": len(contents[name])} for name in sorted(expected - {MANIFEST})]
    if manifest.get("members") != member_rows or manifest.get("source_artifacts") != source_rows:
        raise BundleError("bundle member hashes or source list do not match the manifest")
    for path, digest in source_paths.items():
        if hashlib.sha256(contents[f"sources/{path}"]).hexdigest() != digest:
            raise BundleError("bundled source bytes do not match the signed packet digest")

    with tempfile.TemporaryDirectory(prefix="worldos-economics-restore-") as directory:
        root = Path(directory)
        evidence = root / "evidence"
        evidence.mkdir(mode=0o700)
        files = {name: contents[name] for name in FIXED_MEMBERS}
        for relative in source_paths:
            target = evidence.joinpath(*relative.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.write_bytes(contents[f"sources/{relative}"])
            target.chmod(0o600)
        _TEMP_ROOT = root
        try:
            try:
                verification, verification_raw, restored_source_bytes = _verify_files(
                    files, evidence,
                    preparer_policy_sha256=preparer_allowed_signers_sha256,
                    reviewer_policy_sha256=reviewer_allowed_signers_sha256,
                    ssh_keygen=ssh_keygen,
                )
            finally:
                _TEMP_ROOT = None
        except BundleError:
            raise
        except (OSError, ValueError) as exc:
            raise BundleError(f"restored economics evidence did not verify: {exc}") from exc
        if verification_raw != contents["packet-verification.json"]:
            raise BundleError("restored verification report differs from the bundled report")
        packet_obj = _json(contents["packet.json"], "economics packet")
        measurement, _ = verify_packet._reconcile_bytes(contents["measurement.json"])
        source_bytes_by_ref = {}
        for item in packet_obj.get("source_artifacts", []):
            relative = "/".join(verify_packet._safe_relative_path(item.get("path")))
            source_bytes_by_ref[item["source_ref"]] = restored_source_bytes[relative]
        expected_reconciliation, _ = verify_packet._reconciliation_report_bytes(measurement, source_bytes_by_ref)
        if (contents["reconciliation-report.json"] != expected_reconciliation
                or manifest.get("measurement_status") != verification.get("measurement_status")
                or manifest.get("packet_sha256") != hashlib.sha256(contents["packet.json"]).hexdigest()
                or manifest.get("reconciliation_report_sha256") != hashlib.sha256(contents["reconciliation-report.json"]).hexdigest()
                or manifest.get("review_assertion_sha256") != hashlib.sha256(contents["review-assertion.json"]).hexdigest()
                or manifest.get("review_outcome") != verification.get("review_outcome")):
            raise BundleError("bundle manifest scope or deterministic reconciliation report is inconsistent")
    return {
        "schema_version": 1,
        "decision": "VERIFIED_PORTABLE_ECONOMICS_EVIDENCE_BUNDLE",
        "bundle_sha256": hashlib.sha256(raw).hexdigest(),
        "bundle_size_bytes": len(raw),
        "measurement_status": verification["measurement_status"],
        "latency_status": verification.get("latency_status", "UNKNOWN"),
        "latency_decision": verification.get("latency_decision", "NOT_DECLARED"),
        "packet_sha256": manifest["packet_sha256"],
        "review_outcome": manifest["review_outcome"],
        "member_count": len(contents) - 1,
        "source_artifact_count": len(source_paths),
        "cost_source_reconciliation": verification.get("cost_source_reconciliation", []),
        "latency_source_reconciliation": verification.get("latency_source_reconciliation", []),
        "source_authenticity_verified": False,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "offhost_retention_verified": False,
        "preparer_key_fingerprint": verification["preparer"]["key_fingerprint"],
        "packet_reviewer_key_fingerprint": verification["reviewer"]["key_fingerprint"],
        "restore_scope": SCOPE,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="create a deterministic signed-evidence archive")
    for name, help_text in (
        ("packet", "signed economics packet"), ("measurement", "normalized measurement input"),
        ("evidence-root", "root directory containing source exports"),
        ("packet-signature", "preparer signature"),
        ("preparer-allowed-signers", "preparer signer policy"),
        ("review-assertion", "reviewer assertion"), ("review-signature", "reviewer signature"),
        ("reviewer-allowed-signers", "reviewer signer policy"),
    ):
        export.add_argument(f"--{name}", type=Path, required=True, help=help_text)
    export.add_argument("--preparer-allowed-signers-sha256", required=True)
    export.add_argument("--reviewer-allowed-signers-sha256", required=True)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--ssh-keygen", default="ssh-keygen")
    verify = commands.add_parser("verify", help="verify and restore the evidence archive")
    verify.add_argument("--bundle", type=Path, required=True)
    verify.add_argument("--preparer-allowed-signers-sha256", required=True)
    verify.add_argument("--reviewer-allowed-signers-sha256", required=True)
    verify.add_argument("--report-out", type=Path, required=True)
    verify.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            digest, manifest = export_bundle(
                packet_path=args.packet, measurement_path=args.measurement, evidence_root=args.evidence_root,
                packet_signature_path=args.packet_signature,
                preparer_allowed_signers_path=args.preparer_allowed_signers,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                review_assertion_path=args.review_assertion, review_signature_path=args.review_signature,
                reviewer_allowed_signers_path=args.reviewer_allowed_signers,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
                output_path=args.output, ssh_keygen=args.ssh_keygen,
            )
            result = {"decision": manifest["decision"], "bundle_sha256": digest,
                      "measurement_status": manifest["measurement_status"], "offhost_retention_verified": False}
            print(json.dumps(result, sort_keys=True))
        else:
            result = verify_bundle(
                args.bundle,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
                ssh_keygen=args.ssh_keygen,
            )
            report = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode("utf-8")
            reconcile.write_report_exclusive(args.report_out, report)
            print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(json.dumps({"decision": "HOLD", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
