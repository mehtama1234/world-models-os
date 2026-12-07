#!/usr/bin/env python3
"""Export and re-verify a portable signed retention-review evidence packet."""
from __future__ import annotations

import argparse
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import Any
import zipfile

import retention
import retention_review
import capture_retention_aws_s3
import verify_packet

MANIFEST = "manifest.json"
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_MEMBER_BYTES = 110 * 1024 * 1024
MAX_MANIFEST_BYTES = 5 * 1024 * 1024
MAX_RECHECK_TREE_BYTES = 150 * 1024 * 1024
FIXED = (
    "economics-bundle.zip", "retention-record.json", "retention-report.json",
    "provider-recheck-report.json", "review-assertion.json", "review.sig",
    "review-allowed-signers", "review-verification.json", "original-capture-manifest.json",
    "original-record-patch.json",
)
AUTH_PATH_KEYS = {
    "credential": "authorization/reviewer-credential.json",
    "credential_signature": "authorization/reviewer-credential.json.sig",
    "authority_allowed_signers": "authorization/qualification-authority.allowed_signers",
    "checkpoint": "authorization/reviewer-status-checkpoint.json",
    "checkpoint_signature": "authorization/reviewer-status-checkpoint.json.sig",
    "checkpoint_allowed_signers": "authorization/checkpoint-approver.allowed_signers",
    "checkpoint_history": "authorization/reviewer-checkpoint-history.json",
    "status_history": "authorization/reviewer-status-history.json",
    "status": "authorization/reviewer-status.json",
    "status_signature": "authorization/reviewer-status.json.sig",
}
AUTH_VALUE_KEYS = {
    "authority_principal", "authority_allowed_signers_sha256", "checkpoint_sha256",
    "checkpoint_principal", "checkpoint_allowed_signers_sha256",
    "checkpoint_history_sha256", "status_history_sha256",
}
AUTH_FIELDS = set(AUTH_PATH_KEYS) | AUTH_VALUE_KEYS
POLICY_PIN_KEYS = {
    "preparer_allowed_signers_sha256", "reviewer_allowed_signers_sha256",
    "review_allowed_signers_sha256", "authority_allowed_signers_sha256",
    "checkpoint_allowed_signers_sha256",
}
CAPTURE_FILES = {
    "capture-manifest.json", "retention-record-patch.json", "retention-record.json",
    "provider-object.json", "access-policy.json", "restore.json", "retrieved-economics-evidence.zip",
}
AUTH_FLAGS = {
    "credential": "reviewer-credential",
    "credential_signature": "reviewer-credential-signature",
    "authority_allowed_signers": "qualification-authority-allowed-signers",
    "authority_principal": "qualification-authority-principal",
    "authority_allowed_signers_sha256": "qualification-authority-allowed-signers-sha256",
    "checkpoint": "reviewer-status-checkpoint",
    "checkpoint_sha256": "reviewer-status-checkpoint-sha256",
    "checkpoint_signature": "reviewer-status-checkpoint-signature",
    "checkpoint_allowed_signers": "reviewer-status-checkpoint-allowed-signers",
    "checkpoint_principal": "reviewer-status-checkpoint-principal",
    "checkpoint_allowed_signers_sha256": "reviewer-status-checkpoint-allowed-signers-sha256",
    "checkpoint_history": "reviewer-status-checkpoint-history",
    "checkpoint_history_sha256": "reviewer-status-checkpoint-history-sha256",
    "status_history": "reviewer-status-history",
    "status_history_sha256": "reviewer-status-history-sha256",
    "status": "reviewer-status",
    "status_signature": "reviewer-status-signature",
}
SCOPE = (
    "portable byte-integrity and configured-key signature checks replayed as of the signed review time; "
    "this does not establish current retention, AWS response authenticity, off-host custody, source authenticity, "
    "reviewer identity, or qualification"
)


class HandoffError(ValueError):
    """The handoff archive is incomplete, unsafe, or inconsistent."""


def _canonical(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _json(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=verify_packet._pairs,
                          parse_constant=verify_packet._reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise HandoffError(f"{label} must be bounded, unambiguous UTF-8 JSON") from exc


def _read(path: Path, label: str, limit: int = MAX_MEMBER_BYTES) -> bytes:
    try:
        return retention._read_regular(path, label, limit)
    except (OSError, ValueError) as exc:
        raise HandoffError(str(exc)) from exc


def _read_tree(root: Path) -> dict[str, bytes]:
    try:
        info = root.lstat()
    except OSError as exc:
        raise HandoffError("recheck evidence directory is unavailable") from exc
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700:
        raise HandoffError("recheck evidence directory must be a real mode-0700 directory")
    result: dict[str, bytes] = {}
    total = 0
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        if directories:
            raise HandoffError("recheck evidence packet must have a flat, fixed member layout")
        for name in filenames:
            child = current_path / name
            child_info = child.lstat()
            if (not stat.S_ISREG(child_info.st_mode) or stat.S_ISLNK(child_info.st_mode)
                    or stat.S_IMODE(child_info.st_mode) & 0o077):
                raise HandoffError("recheck evidence contains a non-private or non-regular file")
            relative = child.relative_to(root).as_posix()
            try:
                verify_packet._safe_relative_path(relative)
                content = retention._read_beneath(root, relative, "recheck evidence", MAX_MEMBER_BYTES)
            except (OSError, ValueError) as exc:
                raise HandoffError(f"recheck evidence could not be read safely: {exc}") from exc
            total += len(content)
            if total > MAX_RECHECK_TREE_BYTES:
                raise HandoffError("recheck evidence exceeds the 150 MiB limit")
            result[relative] = content
    if set(result) != CAPTURE_FILES:
        raise HandoffError("recheck evidence members do not match the fixed AWS capture packet")
    return result


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def _write_output(path: Path, raw: bytes) -> None:
    try:
        retention._write_private_exclusive(path, raw)
    except (OSError, ValueError) as exc:
        raise HandoffError(str(exc)) from exc


def _check_auth(authorization: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(authorization, dict) or set(authorization) != AUTH_FIELDS:
        raise HandoffError("reviewer authorization must contain the complete signed status-chain input set")
    result: dict[str, Any] = {}
    for key, relative in AUTH_PATH_KEYS.items():
        value = authorization[key]
        if not isinstance(value, Path):
            value = Path(value)
        limit = verify_packet.MAX_REVIEW_BYTES
        result[key] = _read(value, f"reviewer authorization {key}", limit)
    for key in AUTH_VALUE_KEYS:
        value = authorization[key]
        if not isinstance(value, str) or not value:
            raise HandoffError(f"reviewer authorization {key} must be a non-empty string")
        result[key] = value
    for key in ("authority_allowed_signers_sha256", "checkpoint_allowed_signers_sha256",
                "checkpoint_sha256", "checkpoint_history_sha256", "status_history_sha256"):
        if not verify_packet.SHA256_RE.fullmatch(result[key]):
            raise HandoffError(f"reviewer authorization {key} must be lowercase SHA-256")
    return result


def _restore_auth(files: dict[str, bytes], config: dict[str, Any], root: Path) -> dict[str, Any]:
    auth_config = config.get("authorization")
    if not isinstance(auth_config, dict) or set(auth_config) != AUTH_VALUE_KEYS:
        raise HandoffError("handoff manifest authorization fields do not match schema version 1")
    result = dict(auth_config)
    for key, relative in AUTH_PATH_KEYS.items():
        if relative not in files:
            raise HandoffError("handoff is missing reviewer authorization evidence")
        target = root / relative
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(files[relative])
        target.chmod(0o600)
        result[key] = target
    return result


def _run_review(root: Path, files: dict[str, bytes], config: dict[str, Any],
                *, ssh_keygen: str) -> dict[str, Any]:
    for name in FIXED:
        if name == "review-verification.json":
            continue
        if name not in files:
            raise HandoffError(f"handoff is missing {name}")
    paths: dict[str, Path] = {}
    for name in FIXED:
        if name == "review-verification.json":
            continue
        path = root / name
        path.write_bytes(files[name])
        path.chmod(0o600)
        paths[name] = path
    restored_path = root / "restored-economics-bundle.zip"
    restored_path.write_bytes(files["economics-bundle.zip"])
    restored_path.chmod(0o600)
    evidence_root = root / "evidence"
    evidence_root.mkdir(mode=0o700, exist_ok=True)
    record = retention._decode_record(files["retention-record.json"])
    rows = record.get("evidence")
    if not isinstance(rows, list):
        raise HandoffError("retention evidence list is invalid")
    evidence_names = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise HandoffError("retention evidence entry is invalid")
        relative = row["path"]
        try:
            parts = verify_packet._safe_relative_path(relative)
        except (TypeError, ValueError) as exc:
            raise HandoffError(f"retention evidence path is unsafe: {exc}") from exc
        archive_name = "evidence/" + "/".join(parts)
        if archive_name not in files:
            raise HandoffError("handoff is missing a referenced retention capture")
        evidence_names.add(archive_name)
        target = evidence_root.joinpath(*parts)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(files[archive_name])
        target.chmod(0o600)
    if set(name for name in files if name.startswith("evidence/")) != evidence_names:
        raise HandoffError("handoff contains unreferenced retention capture files")
    original_capture = root / "original-capture"
    original_capture.mkdir(mode=0o700, exist_ok=True)
    original_capture_files = {
        "capture-manifest.json": files["original-capture-manifest.json"],
        "retention-record-patch.json": files["original-record-patch.json"],
        "retention-record.json": files["retention-record.json"],
        "retrieved-economics-evidence.zip": files["economics-bundle.zip"],
    }
    for name in ("provider-object.json", "access-policy.json", "restore.json"):
        archived = "evidence/" + name
        if archived not in files:
            raise HandoffError("original AWS capture evidence does not include its exact expected files")
        original_capture_files[name] = files[archived]
    for name, content in original_capture_files.items():
        target = original_capture / name
        target.write_bytes(content)
        target.chmod(0o600)
    try:
        capture_retention_aws_s3.verify_capture(
            bundle_path=root / "economics-bundle.zip", capture_dir=original_capture,
            preparer_allowed_signers_sha256=config["preparer_allowed_signers_sha256"],
            reviewer_allowed_signers_sha256=config["reviewer_allowed_signers_sha256"],
        )
    except (OSError, ValueError) as exc:
        raise HandoffError(f"restored original AWS capture did not verify: {exc}") from exc
    recheck_capture = root / "recheck-capture"
    recheck_capture.mkdir(mode=0o700, exist_ok=True)
    for name, content in files.items():
        if name.startswith("recheck/"):
            target = recheck_capture / name.removeprefix("recheck/")
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            target.write_bytes(content)
            target.chmod(0o600)
    retrieved = recheck_capture / "retrieved-economics-evidence.zip"
    retrieved.write_bytes(files["economics-bundle.zip"])
    retrieved.chmod(0o600)
    try:
        recheck_result = capture_retention_aws_s3.verify_recheck_capture(
            bundle_path=root / "economics-bundle.zip", capture_dir=original_capture,
            recheck_dir=recheck_capture,
            preparer_allowed_signers_sha256=config["preparer_allowed_signers_sha256"],
            reviewer_allowed_signers_sha256=config["reviewer_allowed_signers_sha256"],
        )
    except (OSError, ValueError) as exc:
        raise HandoffError(f"restored independent AWS recheck did not verify: {exc}") from exc
    if _canonical(recheck_result) != files["provider-recheck-report.json"]:
        raise HandoffError("provider recheck report differs from the deterministic capture comparison")
    auth = _restore_auth(files, config, root)
    authorization = {
        "credential": auth["credential"],
        "credential_signature": auth["credential_signature"],
        "authority_allowed_signers": auth["authority_allowed_signers"],
        "authority_principal": auth["authority_principal"],
        "authority_allowed_signers_sha256": auth["authority_allowed_signers_sha256"],
        "checkpoint": auth["checkpoint"], "checkpoint_sha256": auth["checkpoint_sha256"],
        "checkpoint_signature": auth["checkpoint_signature"],
        "checkpoint_allowed_signers": auth["checkpoint_allowed_signers"],
        "checkpoint_principal": auth["checkpoint_principal"],
        "checkpoint_allowed_signers_sha256": auth["checkpoint_allowed_signers_sha256"],
        "checkpoint_history": auth["checkpoint_history"],
        "checkpoint_history_sha256": auth["checkpoint_history_sha256"],
        "status_history": auth["status_history"],
        "status_history_sha256": auth["status_history_sha256"],
        "status": auth["status"], "status_signature": auth["status_signature"],
    }
    assertion = _json(files["review-assertion.json"], "retention review assertion")
    review_time = retention_review._timestamp(assertion.get("reviewed_utc"), "reviewed_utc")
    configured_time = retention_review._timestamp(config.get("verification_time"), "verification_time")
    if configured_time != review_time:
        raise HandoffError("handoff verification time must equal the signed review time")
    try:
        result = retention_review.verify_signed_review(
            paths["economics-bundle.zip"], restored_path,
            paths["retention-record.json"], evidence_root, paths["retention-report.json"],
            paths["review-assertion.json"], paths["review.sig"], paths["review-allowed-signers"],
            preparer_allowed_signers_sha256=config["preparer_allowed_signers_sha256"],
            reviewer_allowed_signers_sha256=config["reviewer_allowed_signers_sha256"],
            review_allowed_signers_sha256=config["review_allowed_signers_sha256"],
            provider_recheck_report_path=paths["provider-recheck-report.json"],
            authorization=authorization, ssh_keygen=ssh_keygen, now=review_time,
        )
    except (OSError, ValueError) as exc:
        raise HandoffError(f"restored signed retention review did not verify: {exc}") from exc
    return result


def export_bundle(*, bundle_path: Path, record_path: Path, evidence_root: Path,
                  restored_bundle_path: Path,
                  recheck_evidence_root: Path,
                  retention_report_path: Path, provider_recheck_report_path: Path,
                  assertion_path: Path, signature_path: Path, allowed_signers_path: Path,
                  authorization: dict[str, Any], preparer_allowed_signers_sha256: str,
                  reviewer_allowed_signers_sha256: str, review_allowed_signers_sha256: str,
                  output_path: Path, ssh_keygen: str = "ssh-keygen") -> tuple[str, dict[str, Any]]:
    """Verify and package a complete signed retention review and its source captures."""
    if not all(verify_packet.SHA256_RE.fullmatch(value) for value in (
        preparer_allowed_signers_sha256, reviewer_allowed_signers_sha256,
        review_allowed_signers_sha256,
    )):
        raise HandoffError("all signer policy pins must be lowercase SHA-256 digests")
    files: dict[str, bytes] = {
        "economics-bundle.zip": _read(bundle_path, "economics bundle"),
        "retention-record.json": _read(record_path, "retention record", retention.MAX_RECORD_BYTES),
        "retention-report.json": _read(retention_report_path, "retention verification report", retention_review.MAX_ASSERTION_BYTES),
        "provider-recheck-report.json": _read(provider_recheck_report_path, "provider recheck report", retention_review.MAX_ASSERTION_BYTES),
        "review-assertion.json": _read(assertion_path, "retention review assertion", retention_review.MAX_ASSERTION_BYTES),
        "review.sig": _read(signature_path, "retention review signature", verify_packet.MAX_SIGNATURE_BYTES),
        "review-allowed-signers": _read(allowed_signers_path, "retention review signer policy", verify_packet.MAX_REVIEW_BYTES),
    }
    files["original-capture-manifest.json"] = retention._read_beneath(
        evidence_root, "capture-manifest.json", "original capture manifest", retention.MAX_EVIDENCE_BYTES,
    )
    files["original-record-patch.json"] = retention._read_beneath(
        evidence_root, "retention-record-patch.json", "original retention record patch", retention.MAX_EVIDENCE_BYTES,
    )
    if _read(restored_bundle_path, "restored economics bundle") != files["economics-bundle.zip"]:
        raise HandoffError("restored economics bundle must byte-match the signed source bundle")
    auth = _check_auth(authorization)
    for key, relative in AUTH_PATH_KEYS.items():
        files[relative] = auth[key]
    config = {
        "schema_version": 1,
        "preparer_allowed_signers_sha256": preparer_allowed_signers_sha256,
        "reviewer_allowed_signers_sha256": reviewer_allowed_signers_sha256,
        "review_allowed_signers_sha256": review_allowed_signers_sha256,
        "verification_time": verify_packet._json_bytes(files["review-assertion.json"], "review assertion")["reviewed_utc"],
        "authorization": {key: auth[key] for key in AUTH_VALUE_KEYS},
    }
    record = retention._decode_record(files["retention-record.json"])
    rows = record.get("evidence")
    if not isinstance(rows, list):
        raise HandoffError("retention record evidence must be a list")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise HandoffError("retention record evidence entry is invalid")
        relative = row["path"]
        try:
            verify_packet._safe_relative_path(relative)
            capture = retention._read_beneath(evidence_root, relative, "retention capture", retention.MAX_EVIDENCE_BYTES)
        except (OSError, ValueError) as exc:
            raise HandoffError(f"retention capture could not be read safely: {exc}") from exc
        name = "evidence/" + relative
        if name in files:
            raise HandoffError("retention record contains duplicate evidence paths")
        files[name] = capture
    source_bundle = files["economics-bundle.zip"]
    restored_bundle = _read(restored_bundle_path, "restored economics bundle")
    if restored_bundle != source_bundle:
        raise HandoffError("restored economics bundle must byte-match the signed source bundle")
    recheck_files = _read_tree(recheck_evidence_root)
    recheck_retrieved = recheck_files.pop("retrieved-economics-evidence.zip", None)
    if recheck_retrieved != source_bundle:
        raise HandoffError("independent recheck restored bundle must byte-match the signed source bundle")
    for relative, content in recheck_files.items():
        name = "recheck/" + relative
        if name in files:
            raise HandoffError("recheck evidence contains duplicate archive paths")
        files[name] = content
    with tempfile.TemporaryDirectory(prefix="worldos-retention-handoff-verify-") as directory:
        result = _run_review(Path(directory), files, config, ssh_keygen=ssh_keygen)
    files["review-verification.json"] = _canonical(result)
    member_rows = [{"path": name, "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}
                   for name, raw in sorted(files.items())]
    manifest = {
        "schema_version": 1,
        "decision": "PORTABLE_SIGNED_RETENTION_REVIEW",
        "members": member_rows,
        "review_outcome": result["review_outcome"],
        "retention_review_verified": True,
        "provider_responses_authenticated": False,
        "offhost_retention_verified": False,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "scope": SCOPE,
        "aliases": {
            "restored-economics-bundle.zip": "economics-bundle.zip",
            "recheck/retrieved-economics-evidence.zip": "economics-bundle.zip",
        },
        "verification_config": config,
    }
    files[MANIFEST] = _canonical(manifest)
    if sum(map(len, files.values())) > MAX_ARCHIVE_BYTES:
        raise HandoffError("retention review handoff exceeds the 256 MiB limit")
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED, strict_timestamps=True) as zf:
        for name in sorted(files):
            zf.writestr(_zip_info(name), files[name])
    raw = archive.getvalue()
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise HandoffError("retention review handoff exceeds the 256 MiB limit")
    _write_output(output_path, raw)
    return hashlib.sha256(raw).hexdigest(), manifest


def verify_bundle(bundle_path: Path, *, policy_pins: dict[str, str], report_out: Path,
                  ssh_keygen: str = "ssh-keygen") -> dict[str, Any]:
    """Verify archive structure, every member digest, and replay the signed review."""
    if (not isinstance(policy_pins, dict) or set(policy_pins) != POLICY_PIN_KEYS
            or any(not isinstance(value, str) or not verify_packet.SHA256_RE.fullmatch(value)
                   for value in policy_pins.values())):
        raise HandoffError("verification requires all five out-of-band signer-policy SHA-256 pins")
    raw = _read(bundle_path, "retention review handoff", MAX_ARCHIVE_BYTES)
    try:
        archive = zipfile.ZipFile(BytesIO(raw), "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise HandoffError("retention review handoff is not a valid ZIP archive") from exc
    with archive:
        infos = archive.infolist()
        names = [item.filename for item in infos]
        if len(names) != len(set(names)):
            raise HandoffError("handoff contains duplicate paths")
        files = {}
        total = 0
        for info in infos:
            name = info.filename
            if (not name or name.startswith("/") or "\\" in name
                    or any(part in {"", ".", ".."} for part in name.split("/"))):
                raise HandoffError("handoff contains an unsafe archive path")
            mode = (info.external_attr >> 16) & 0xFFFF
            member_limit = MAX_MANIFEST_BYTES if name == MANIFEST else MAX_MEMBER_BYTES
            if (info.is_dir() or not stat.S_ISREG(mode) or stat.S_ISLNK(mode)
                    or stat.S_IMODE(mode) & 0o077
                    or info.compress_type != zipfile.ZIP_STORED or info.file_size != info.compress_size
                    or info.file_size > member_limit):
                raise HandoffError("handoff contains a non-regular, compressed, or oversized member")
            total += info.file_size
            if total > MAX_ARCHIVE_BYTES:
                raise HandoffError("handoff uncompressed content exceeds the 256 MiB limit")
            files[name] = archive.read(info)
    if MANIFEST not in files:
        raise HandoffError("handoff manifest is missing")
    manifest = _json(files.pop(MANIFEST), "retention handoff manifest")
    required = {"schema_version", "decision", "members", "review_outcome", "retention_review_verified",
                "provider_responses_authenticated", "offhost_retention_verified", "reviewer_identity_verified",
                "reviewer_qualification_verified", "scope", "aliases", "verification_config"}
    if (not isinstance(manifest, dict) or set(manifest) != required
            or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1):
        raise HandoffError("retention handoff manifest fields do not match schema version 1")
    if (manifest["decision"] != "PORTABLE_SIGNED_RETENTION_REVIEW"
            or manifest["retention_review_verified"] is not True
            or any(manifest[field] is not False for field in (
                "provider_responses_authenticated", "offhost_retention_verified",
                "reviewer_identity_verified", "reviewer_qualification_verified"))
            or manifest["scope"] != SCOPE):
        raise HandoffError("handoff manifest must preserve verification and claim limits")
    if manifest.get("aliases") != {
        "restored-economics-bundle.zip": "economics-bundle.zip",
        "recheck/retrieved-economics-evidence.zip": "economics-bundle.zip",
    }:
        raise HandoffError("handoff aliases must point both restored copies to the verified source bundle")
    member_rows = [{"path": name, "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content)}
                   for name, content in sorted(files.items())]
    if member_rows != manifest.get("members"):
        raise HandoffError("handoff member inventory does not match its manifest")
    expected = set(FIXED) | set(AUTH_PATH_KEYS.values())
    record = retention._decode_record(files.get("retention-record.json", b"{}"))
    rows = record.get("evidence")
    if not isinstance(rows, list):
        raise HandoffError("retention record evidence must be a list")
    evidence_names = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise HandoffError("retention evidence entry is invalid")
        try:
            relative = "/".join(verify_packet._safe_relative_path(row["path"]))
        except (TypeError, ValueError) as exc:
            raise HandoffError("retention evidence path is unsafe") from exc
        evidence_names.add("evidence/" + relative)
    expected |= evidence_names
    recheck_names = {name for name in files if name.startswith("recheck/")}
    if recheck_names != {"recheck/" + name for name in CAPTURE_FILES - {"retrieved-economics-evidence.zip"}}:
        raise HandoffError("handoff is missing second-capture source evidence")
    expected |= recheck_names
    if set(files) != expected or names != sorted(expected | {MANIFEST}):
        raise HandoffError(
            "handoff members are missing, unexpected, or not in deterministic order "
            f"(missing={sorted(expected - set(files))}, unexpected={sorted(set(files) - expected)}, "
            f"ordered={names == sorted(expected | {MANIFEST})})"
        )
    config = manifest["verification_config"]
    config_fields = {"schema_version", "preparer_allowed_signers_sha256", "reviewer_allowed_signers_sha256",
                     "review_allowed_signers_sha256", "verification_time", "authorization"}
    if (not isinstance(config, dict) or set(config) != config_fields
            or type(config.get("schema_version")) is not int or config["schema_version"] != 1
            or any(not isinstance(config.get(name), str) or not verify_packet.SHA256_RE.fullmatch(config[name])
                   for name in ("preparer_allowed_signers_sha256", "reviewer_allowed_signers_sha256",
                                "review_allowed_signers_sha256"))):
        raise HandoffError("handoff verification config fields do not match schema version 1")
    authorization_config = config["authorization"]
    if not isinstance(authorization_config, dict) or set(authorization_config) != AUTH_VALUE_KEYS:
        raise HandoffError("handoff authorization config fields do not match schema version 1")
    embedded_pins = {
        "preparer_allowed_signers_sha256": config["preparer_allowed_signers_sha256"],
        "reviewer_allowed_signers_sha256": config["reviewer_allowed_signers_sha256"],
        "review_allowed_signers_sha256": config["review_allowed_signers_sha256"],
        "authority_allowed_signers_sha256": authorization_config["authority_allowed_signers_sha256"],
        "checkpoint_allowed_signers_sha256": authorization_config["checkpoint_allowed_signers_sha256"],
    }
    if embedded_pins != policy_pins:
        raise HandoffError("handoff signer policies do not match the out-of-band trust-anchor pins")
    with tempfile.TemporaryDirectory(prefix="worldos-retention-handoff-restore-") as directory:
        root = Path(directory)
        result = _run_review(root, files, config, ssh_keygen=ssh_keygen)
        result_raw = _canonical(result)
    if result_raw != files["review-verification.json"]:
        raise HandoffError("restored review result differs from its deterministic report")
    if result["review_outcome"] != manifest["review_outcome"]:
        raise HandoffError("handoff manifest review outcome differs from the verified assertion")
    report = {
        "schema_version": 1,
        "decision": "VERIFIED_PORTABLE_SIGNED_RETENTION_REVIEW",
        "handoff_sha256": hashlib.sha256(raw).hexdigest(),
        "handoff_size_bytes": len(raw),
        "review_outcome": result["review_outcome"],
        "member_count": len(files),
        "verified_signer_policy_pins": dict(sorted(policy_pins.items())),
        "retention_review_verified": True,
        "independent_recheck_capture_included": True,
        "provider_responses_authenticated": False,
        "offhost_retention_verified": False,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "reviewer_authorization_credential_signature_verified": result.get("reviewer_authorization_credential_signature_verified", False),
        "scope": SCOPE,
    }
    _write_output(report_out, _canonical(report))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="verify and create a portable retention-review handoff")
    for name in ("bundle", "restored-bundle", "record", "evidence-root", "recheck-evidence-root", "report", "provider-recheck-report",
                 "assertion", "signature", "allowed-signers"):
        export.add_argument(f"--{name}", type=Path, required=True)
    for name in ("preparer-allowed-signers-sha256", "reviewer-allowed-signers-sha256",
                 "review-allowed-signers-sha256"):
        export.add_argument(f"--{name}", required=True)
    for key in AUTH_FIELDS:
        export.add_argument(f"--{AUTH_FLAGS[key]}", type=Path if key in AUTH_PATH_KEYS else str, required=True)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--ssh-keygen", default="ssh-keygen")
    verify = commands.add_parser("verify", help="replay a portable retention review")
    verify.add_argument("--bundle", type=Path, required=True)
    for key in sorted(POLICY_PIN_KEYS):
        verify.add_argument(f"--{key.replace('_', '-')}", required=True)
    verify.add_argument("--report-out", type=Path, required=True)
    verify.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args(argv)
    try:
        if args.command == "verify":
            policy_pins = {key: getattr(args, key) for key in POLICY_PIN_KEYS}
            result = verify_bundle(args.bundle, policy_pins=policy_pins,
                                   report_out=args.report_out, ssh_keygen=args.ssh_keygen)
        else:
            authorization = {}
            for key in AUTH_FIELDS:
                authorization[key] = getattr(args, AUTH_FLAGS[key].replace("-", "_"))
            digest, manifest = export_bundle(
                bundle_path=args.bundle, record_path=args.record, evidence_root=args.evidence_root,
                restored_bundle_path=args.restored_bundle,
                recheck_evidence_root=args.recheck_evidence_root,
                retention_report_path=args.report, provider_recheck_report_path=args.provider_recheck_report,
                assertion_path=args.assertion, signature_path=args.signature,
                allowed_signers_path=args.allowed_signers, authorization=authorization,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
                review_allowed_signers_sha256=args.review_allowed_signers_sha256,
                output_path=args.output, ssh_keygen=args.ssh_keygen,
            )
            result = {"decision": manifest["decision"], "handoff_sha256": digest,
                      "review_outcome": manifest["review_outcome"],
                      "provider_responses_authenticated": False, "offhost_retention_verified": False}
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(json.dumps({"decision": "HOLD", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
