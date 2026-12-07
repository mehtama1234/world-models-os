#!/usr/bin/env python3
"""Create or replay a portable S3 recheck packet with its signed review."""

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

from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive
from trial_archive_retention import RetentionError
from trial_evidence_archive import MAX_ARCHIVE_BYTES
from verify_authorized_trial_archive_review import AUTH_FIELDS, verify_authorized_packet
from verify_trial_archive_recheck_review import verify_packet

SCHEMA = "worldos-trial-archive-s3-recheck-bundle/v1"
AUTHORIZED_SCHEMA = "worldos-trial-archive-s3-recheck-bundle/v2"
MAX_MEMBER_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BYTES = 300 * 1024 * 1024
MAX_BUNDLE_BYTES = 320 * 1024 * 1024
CAPTURE_FILES = (
    "access-policy.json", "capture-manifest.json", "provider-object.json", "restore.json",
    "retrieved-trial-archive.zip", "trial-archive-retention-record.json",
    "trial-archive-retention-report.json",
)
FIXED_FILES = (
    "review/allowed-signers", "review/recheck-report.json", "review/review-receipt.json",
    "source/trial-evidence-archive.zip", "verification/packet.json",
)
AUTH_FILE_MEMBERS = {
    "credential": "authorization/credential.json",
    "credential_signature": "authorization/credential.sig",
    "authority_allowed_signers": "authorization/authority-allowed-signers",
    "checkpoint": "authorization/checkpoint.json",
    "checkpoint_signature": "authorization/checkpoint.sig",
    "checkpoint_allowed_signers": "authorization/checkpoint-allowed-signers",
    "checkpoint_history": "authorization/checkpoint-history.json",
    "status_history": "authorization/status-history.json",
    "status": "authorization/status.json",
    "status_signature": "authorization/status.sig",
}
AUTH_SCALAR_FIELDS = (
    "authority_principal", "authority_allowed_signers_sha256", "checkpoint_sha256",
    "checkpoint_principal", "checkpoint_allowed_signers_sha256",
    "checkpoint_history_sha256", "status_history_sha256",
)


def _json_bytes(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RetentionError(f"duplicate JSON key in portable bundle manifest: {key}")
        result[key] = value
    return result


def _manifest(members: dict[str, bytes], *, trust: dict[str, str], reviewer_principal: str,
              reviewer_policy_sha256: str, authorization: dict[str, Any] | None = None) -> dict[str, Any]:
    result = {"schema": AUTHORIZED_SCHEMA if authorization is not None else SCHEMA,
        "members": [{"path": name, "sha256": hashlib.sha256(content).hexdigest(),
                     "size_bytes": len(content)} for name, content in sorted(members.items())],
        "auditor_principal": trust["auditor_principal"],
        "auditor_policy_sha256": trust["auditor_policy_sha256"],
        "seal_principal": trust["seal_principal"],
        "seal_policy_sha256": trust["seal_policy_sha256"],
        "reviewer_principal": reviewer_principal,
        "reviewer_policy_sha256": reviewer_policy_sha256,
        "provider_responses_authenticated": False, "caller_identity_authenticated": False,
        "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
        "assertions_authenticated": False, "offhost_retention_verified": False}
    if authorization is not None:
        result["reviewer_scope_authorized"] = True
        result["reviewer_authorization_pins"] = {key: authorization[key] for key in AUTH_SCALAR_FIELDS}
    return result


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def _read_capture(capture_dir: Path, prefix: str) -> dict[str, bytes]:
    root_info = capture_dir.lstat()
    if not stat.S_ISDIR(root_info.st_mode) or stat.S_ISLNK(root_info.st_mode):
        raise RetentionError(f"{prefix} capture root must be a real directory")
    try:
        entries = list(os.scandir(capture_dir))
    except OSError as exc:
        raise RetentionError(f"cannot list {prefix} capture files") from exc
    if {entry.name for entry in entries} != set(CAPTURE_FILES):
        raise RetentionError(f"{prefix} capture directory has missing or unexpected files")
    result: dict[str, bytes] = {}
    for name in CAPTURE_FILES:
        result[f"captures/{prefix}/{name}"] = read_bounded_regular_file(
            capture_dir / name, MAX_MEMBER_BYTES, f"{prefix} capture {name}")
    return result


def _materialize_authorization_history_aliases(root: Path) -> None:
    """Restore history-relative filenames inside the private replay directory.

    Signed history manifests pin their exact original bytes and refer to sibling
    filenames. The bundle uses canonical member names, so create checked copies
    under those referenced relative paths without changing the pinned manifests.
    """
    history_sources = (
        ("checkpoint-history.json", {"checkpoint": "checkpoint.json",
            "signature": "checkpoint.sig", "allowed_signers": "checkpoint-allowed-signers"}),
        ("status-history.json", {"status": "status.json", "signature": "status.sig",
            "allowed_signers": "authority-allowed-signers"}),
    )
    auth_root = root / "authorization"
    for history_name, source_names in history_sources:
        history_path = auth_root / history_name
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"), object_pairs_hook=_pairs)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RetentionError("portable reviewer authorization history is invalid") from exc
        if not isinstance(history, dict):
            raise RetentionError("portable reviewer authorization history must be an object")
        entries_name = "checkpoints" if history_name.startswith("checkpoint") else "statuses"
        entries = history.get(entries_name)
        if not isinstance(entries, list) or not 1 <= len(entries) <= 1000:
            raise RetentionError("portable reviewer authorization history entries are invalid")
        alias_bytes = 0
        for entry in entries:
            if not isinstance(entry, dict):
                raise RetentionError("portable reviewer authorization history entry is invalid")
            for field, canonical in source_names.items():
                relative = entry.get(field)
                if not isinstance(relative, str) or not _safe_name(relative):
                    raise RetentionError("portable reviewer authorization history paths must be safe relative names")
                source = auth_root / canonical
                target = auth_root / relative
                try:
                    target.resolve().relative_to(auth_root.resolve())
                except ValueError as exc:
                    raise RetentionError("portable reviewer authorization history path escapes its bundle") from exc
                content = source.read_bytes()
                if target.exists():
                    if target.is_symlink() or not target.is_file() or target.read_bytes() != content:
                        raise RetentionError("portable reviewer authorization history path collides with another member")
                    continue
                alias_bytes += len(content)
                if alias_bytes > MAX_TOTAL_BYTES:
                    raise RetentionError("portable reviewer authorization history aliases exceed the size limit")
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                target.write_bytes(content)
                target.chmod(0o600)


def _verify_member_inputs(members: dict[str, bytes], *, trust: dict[str, str],
                          reviewer_principal: str, reviewer_policy_sha256: str,
                          authorization: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        review = json.loads(members["review/review-receipt.json"].decode("utf-8"), object_pairs_hook=_pairs)
    except (KeyError, UnicodeError, json.JSONDecodeError) as exc:
        raise RetentionError("portable bundle review receipt is invalid") from exc
    if not isinstance(review, dict):
        raise RetentionError("portable bundle review receipt must be an object")
    if review.get("schema") == "worldos-trial-archive-review/v3" and authorization is None:
        raise RetentionError("qualification-bound review bundles require the complete authorization chain")
    if authorization is not None and review.get("schema") != "worldos-trial-archive-review/v3":
        raise RetentionError("reviewer authorization bundle requires a qualification-bound review schema v3")
    with tempfile.TemporaryDirectory(prefix="worldos-s3-recheck-inputs-") as temp_name:
        root = Path(temp_name)
        root.chmod(0o700)
        for name, content in members.items():
            path = root / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_bytes(content)
            path.chmod(0o600)
        if authorization is not None:
            _materialize_authorization_history_aliases(root)
        args = {"archive_path": root / "source/trial-evidence-archive.zip",
            "capture_dir": root / "captures/original", "recheck_dir": root / "captures/recheck",
            "report_path": root / "review/recheck-report.json", "review_path": root / "review/review-receipt.json",
            "allowed_signers_path": root / "review/allowed-signers", "trust": trust,
            "reviewer_principal": reviewer_principal, "reviewer_policy_sha256": reviewer_policy_sha256}
        if authorization is None:
            return verify_packet(**args)
        auth_for_verify = {**authorization}
        for name, member in AUTH_FILE_MEMBERS.items():
            auth_for_verify[name] = root / member
        return verify_authorized_packet(**args, authorization=auth_for_verify)


def _source_members(*, archive_path: Path, capture_dir: Path, recheck_dir: Path,
                    report_path: Path, review_path: Path, allowed_signers_path: Path,
                    trust: dict[str, str], reviewer_principal: str,
                    reviewer_policy_sha256: str,
                    authorization: dict[str, Any] | None = None) -> dict[str, bytes]:
    members = {
        "source/trial-evidence-archive.zip": read_bounded_regular_file(
            archive_path, MAX_ARCHIVE_BYTES, "source trial evidence archive"),
        "review/recheck-report.json": read_bounded_regular_file(report_path, MAX_MEMBER_BYTES, "S3 recheck report"),
        "review/review-receipt.json": read_bounded_regular_file(review_path, MAX_MEMBER_BYTES, "S3 recheck review"),
        "review/allowed-signers": read_bounded_regular_file(allowed_signers_path, 1024 * 1024,
            "reviewer allowed-signers policy"),
    }
    members.update(_read_capture(capture_dir, "original"))
    members.update(_read_capture(recheck_dir, "recheck"))
    if authorization is not None:
        if set(authorization) != set(AUTH_FIELDS):
            raise RetentionError("portable authorization requires the complete credential and current status/checkpoint chain")
        for name, member in AUTH_FILE_MEMBERS.items():
            members[member] = read_bounded_regular_file(Path(authorization[name]), MAX_MEMBER_BYTES,
                f"reviewer authorization {name}")
    if sum(len(value) for value in members.values()) > MAX_TOTAL_BYTES:
        raise RetentionError("portable recheck bundle exceeds total member size limit")
    packet = _verify_member_inputs(members, trust=trust, reviewer_principal=reviewer_principal,
        reviewer_policy_sha256=reviewer_policy_sha256, authorization=authorization)
    members["verification/packet.json"] = _json_bytes(packet)
    return members


def _encode(members: dict[str, bytes], manifest: dict[str, Any]) -> bytes:
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for name, content in sorted(members.items()):
            archive.writestr(_zip_info(name), content)
        archive.writestr(_zip_info("manifest.json"), _json_bytes(manifest))
    result = stream.getvalue()
    if len(result) > MAX_BUNDLE_BYTES:
        raise RetentionError("portable recheck bundle exceeds archive size limit")
    return result


def export_bundle(*, archive_path: Path, capture_dir: Path, recheck_dir: Path,
                  report_path: Path, review_path: Path, allowed_signers_path: Path,
                  output_path: Path, trust: dict[str, str], reviewer_principal: str,
                  reviewer_policy_sha256: str,
                  authorization: dict[str, Any] | None = None) -> dict[str, Any]:
    members = _source_members(archive_path=archive_path, capture_dir=capture_dir,
        recheck_dir=recheck_dir, report_path=report_path, review_path=review_path,
        allowed_signers_path=allowed_signers_path, trust=trust,
        reviewer_principal=reviewer_principal, reviewer_policy_sha256=reviewer_policy_sha256,
        authorization=authorization)
    manifest = _manifest(members, trust=trust, reviewer_principal=reviewer_principal,
        reviewer_policy_sha256=reviewer_policy_sha256, authorization=authorization)
    bundle = _encode(members, manifest)
    write_private_file_exclusive(output_path, bundle, "portable S3 recheck review bundle")
    return {"schema": manifest["schema"], "decision": "EXPORTED_VERIFIED_PACKET",
        "bundle_sha256": hashlib.sha256(bundle).hexdigest(), "bundle_size_bytes": len(bundle),
        "member_count": len(members), "assertions_authenticated": False,
        "reviewer_scope_authorized": authorization is not None,
        "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
        "provider_responses_authenticated": False, "offhost_retention_verified": False,
        "scope": "Deterministic portable bundle of an internally consistent S3 recheck and signed reviewer decision. Export does not authenticate provider responses, caller or reviewer identity, qualification, assertion truth, or off-host custody."}


def _safe_name(name: str) -> bool:
    if not isinstance(name, str) or "\\" in name or name.startswith("/"):
        return False
    parts = name.split("/")
    return all(part not in {"", ".", ".."} for part in parts) and PurePosixPath(name).as_posix() == name


def _read_bundle(path: Path) -> tuple[dict[str, bytes], dict[str, Any], bytes]:
    raw = read_bounded_regular_file(path, MAX_BUNDLE_BYTES, "portable recheck bundle")
    try:
        archive = zipfile.ZipFile(BytesIO(raw), "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise RetentionError("portable recheck bundle is not a valid ZIP archive") from exc
    with archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)) or any(not _safe_name(name) for name in names):
            raise RetentionError("portable recheck bundle has duplicate or unsafe member paths")
        if "manifest.json" not in names or len(names) not in {
            len(FIXED_FILES) + len(CAPTURE_FILES) * 2 + 1,
            len(FIXED_FILES) + len(CAPTURE_FILES) * 2 + len(AUTH_FILE_MEMBERS) + 1,
        }:
            raise RetentionError("portable recheck bundle has an incomplete member inventory")
        members: dict[str, bytes] = {}
        total = 0
        for info in infos:
            name = info.filename
            if name == "manifest.json":
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode not in {0, stat.S_IFREG} or info.is_dir() or info.compress_type != zipfile.ZIP_STORED:
                raise RetentionError("portable recheck bundle contains a non-regular or compressed member")
            if info.file_size > MAX_MEMBER_BYTES or info.file_size != info.compress_size:
                raise RetentionError("portable recheck bundle member exceeds its size or encoding limit")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise RetentionError("portable recheck bundle exceeds total member size limit")
            try:
                members[name] = archive.read(info)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise RetentionError("portable recheck bundle member failed ZIP integrity checks") from exc
        manifest_info = archive.getinfo("manifest.json")
        if manifest_info.file_size > 1024 * 1024 or manifest_info.compress_type != zipfile.ZIP_STORED:
            raise RetentionError("portable recheck bundle manifest exceeds its size or encoding limit")
        try:
            manifest_raw = archive.read(manifest_info)
        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
            raise RetentionError("portable recheck bundle manifest failed ZIP integrity checks") from exc
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"), object_pairs_hook=_pairs,
            parse_constant=lambda value: (_ for _ in ()).throw(RetentionError(value)))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RetentionError("portable recheck bundle manifest is invalid UTF-8 JSON") from exc
    if not isinstance(manifest, dict):
        raise RetentionError("portable recheck bundle manifest must be an object")
    return members, manifest, raw


def verify_bundle(*, bundle_path: Path, trust: dict[str, str], reviewer_principal: str,
                  reviewer_policy_sha256: str,
                  authorization: dict[str, Any] | None = None) -> dict[str, Any]:
    members, manifest, bundle_raw = _read_bundle(bundle_path)
    expected_names = set(FIXED_FILES)
    expected_names.update(f"captures/{prefix}/{name}" for prefix in ("original", "recheck") for name in CAPTURE_FILES)
    if authorization is not None:
        expected_names.update(AUTH_FILE_MEMBERS.values())
    if set(members) != expected_names:
        raise RetentionError("portable recheck bundle has missing or unexpected members")
    inventory = [{"path": name, "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content)}
                 for name, content in sorted(members.items())]
    expected_manifest_fields = {"schema", "members", "auditor_principal", "auditor_policy_sha256",
        "seal_principal", "seal_policy_sha256", "reviewer_principal", "reviewer_policy_sha256",
        "provider_responses_authenticated", "caller_identity_authenticated", "reviewer_identity_verified",
        "reviewer_qualification_verified", "assertions_authenticated", "offhost_retention_verified"}
    if authorization is not None:
        expected_manifest_fields.update({"reviewer_scope_authorized", "reviewer_authorization_pins"})
    if set(manifest) != expected_manifest_fields:
        raise RetentionError("portable recheck bundle manifest has unsupported or missing fields")
    expected_schema = AUTHORIZED_SCHEMA if authorization is not None else SCHEMA
    if manifest.get("schema") != expected_schema or manifest.get("members") != inventory:
        raise RetentionError("portable recheck bundle manifest or member digests do not match")
    expected_pins = {"auditor_principal": trust["auditor_principal"],
        "auditor_policy_sha256": trust["auditor_policy_sha256"],
        "seal_principal": trust["seal_principal"], "seal_policy_sha256": trust["seal_policy_sha256"],
        "reviewer_principal": reviewer_principal, "reviewer_policy_sha256": reviewer_policy_sha256}
    if any(manifest.get(key) != value for key, value in expected_pins.items()):
        raise RetentionError("portable recheck bundle trust pins do not match caller-supplied values")
    if authorization is not None and (manifest.get("reviewer_scope_authorized") is not True
        or manifest.get("reviewer_authorization_pins") != {key: authorization[key] for key in AUTH_SCALAR_FIELDS}):
        raise RetentionError("portable reviewer authorization pins do not match caller-supplied values")
    for flag in ("provider_responses_authenticated", "caller_identity_authenticated",
                 "reviewer_identity_verified", "reviewer_qualification_verified",
                 "assertions_authenticated", "offhost_retention_verified"):
        if manifest.get(flag) is not False:
            raise RetentionError("portable recheck bundle must preserve all unverified limitation flags")
    offline = _verify_member_inputs(members, trust=trust, reviewer_principal=reviewer_principal,
        reviewer_policy_sha256=reviewer_policy_sha256, authorization=authorization)
    stored_packet = members["verification/packet.json"]
    if stored_packet != _json_bytes(offline):
        raise RetentionError("stored packet verification report differs from replay")
    return {"schema": expected_schema, "decision": "PASS", "bundle_sha256": hashlib.sha256(bundle_raw).hexdigest(),
        "member_count": len(members), "review_decision": offline["decision"],
        "signature_verified": True, "saved_recheck_claims_consistent": True,
        "reviewer_scope_authorized": authorization is not None,
        "reviewer_authorization_credential_signature_verified": authorization is not None,
        "reviewer_authorization_status_sequence": offline.get("reviewer_authorization_status_sequence"),
        "provider_queried": False, "provider_responses_authenticated": False,
        "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
        "assertions_authenticated": False, "offhost_retention_verified": False,
        "scope": "Portable member hashes, saved S3 capture replay, exact recheck report, and signed reviewer receipt verify under caller-supplied trust pins. No AWS request was made; provider behavior, identity, qualification, independence, assertion truth, and off-host custody remain unverified."}


def _trust(args: argparse.Namespace) -> dict[str, str]:
    return {"auditor_principal": args.auditor_principal,
        "auditor_policy_sha256": args.auditor_policy_sha256,
        "seal_principal": args.seal_principal, "seal_policy_sha256": args.seal_policy_sha256}


def _add_authorization_arguments(command: argparse.ArgumentParser) -> None:
    path_fields = {"credential", "credential_signature", "authority_allowed_signers", "checkpoint",
        "checkpoint_signature", "checkpoint_allowed_signers", "checkpoint_history", "status_history",
        "status", "status_signature"}
    for name in AUTH_FIELDS:
        command.add_argument(f"--{name.replace('_', '-')}", type=Path if name in path_fields else str)


def _authorization(args: argparse.Namespace) -> dict[str, Any] | None:
    values = {name: getattr(args, name) for name in AUTH_FIELDS}
    supplied = [value is not None for value in values.values()]
    if not any(supplied):
        return None
    if not all(supplied):
        raise RetentionError("reviewer authorization options must be supplied as a complete chain")
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    verify = sub.add_parser("verify")
    for command in (create, verify):
        command.add_argument("--auditor-principal", required=True)
        command.add_argument("--auditor-policy-sha256", required=True)
        command.add_argument("--seal-principal", required=True)
        command.add_argument("--seal-policy-sha256", required=True)
        command.add_argument("--reviewer-principal", required=True)
        command.add_argument("--reviewer-policy-sha256", required=True)
    create.add_argument("--archive", type=Path, required=True)
    create.add_argument("--capture-dir", type=Path, required=True)
    create.add_argument("--recheck-dir", type=Path, required=True)
    create.add_argument("--recheck-report", type=Path, required=True)
    create.add_argument("--review", type=Path, required=True)
    create.add_argument("--allowed-signers", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    verify.add_argument("--bundle", type=Path, required=True)
    _add_authorization_arguments(create)
    _add_authorization_arguments(verify)
    args = parser.parse_args(argv)
    trust = _trust(args)
    try:
        authorization = _authorization(args)
        if args.command == "create":
            result = export_bundle(archive_path=args.archive, capture_dir=args.capture_dir,
                recheck_dir=args.recheck_dir, report_path=args.recheck_report,
                review_path=args.review, allowed_signers_path=args.allowed_signers,
                output_path=args.output, trust=trust, reviewer_principal=args.reviewer_principal,
                reviewer_policy_sha256=args.reviewer_policy_sha256, authorization=authorization)
        else:
            result = verify_bundle(bundle_path=args.bundle, trust=trust,
                reviewer_principal=args.reviewer_principal,
                reviewer_policy_sha256=args.reviewer_policy_sha256, authorization=authorization)
        sys.stdout.buffer.write(_json_bytes(result))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: trial archive recheck bundle failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
