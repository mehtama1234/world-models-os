#!/usr/bin/env python3
"""Export and verify a deterministic, digest-bound WorldOS monitoring evidence bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

PRODUCTION_DIR = Path(__file__).resolve().parents[1] / "production"
sys.path.insert(0, str(PRODUCTION_DIR))
from monitoring_live_reconciliation_acceptance import validate_receipt  # noqa: E402
from validate_record import validate_record  # noqa: E402

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MEMBERS = (
    "receipt.json",
    "artifact-verification.json",
    "ci-verification.json",
    "prepared-release-record.json",
)
MAX_MEMBER_BYTES = 1024 * 1024
MAX_BUNDLE_BYTES = 5 * 1024 * 1024
SCOPE = (
    "portable copies with local byte-integrity and provenance linkage checks only; "
    "no provider custody, off-host retention, reviewer qualification, production identity, or field evidence verified"
)


class BundleError(ValueError):
    """A portable evidence archive is malformed or its source records disagree."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BundleError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json(raw: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(BundleError(item)))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError(f"{label} must be unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise BundleError(f"{label} must be a JSON object")
    return value


def _read_source(path: Path, label: str) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MEMBER_BYTES:
        raise BundleError(f"{label} must be a regular file no larger than 1 MiB")
    return path.read_bytes()


def _check_release_bindings(receipt: dict[str, Any], artifact: dict[str, Any], ci: dict[str, Any],
                            record: dict[str, Any], receipt_raw: bytes, artifact_raw: bytes,
                            ci_raw: bytes) -> None:
    required_artifact_fields = {
        "schema_version", "decision", "repository", "source_commit", "workflow_run_id",
        "verification_run_id", "artifact_id", "artifact_name", "artifact_archive_sha256",
        "artifact_size_bytes", "receipt_sha256", "acceptance_script_sha256",
        "artifact_created_at", "artifact_expires_at", "github_metadata_source",
        "assertions_authenticated", "production_identity_verified", "scope",
    }
    if set(artifact) != required_artifact_fields or artifact.get("schema_version") != 1:
        raise BundleError("artifact-verification report fields do not match schema version 1")
    if artifact.get("decision") != "ACCEPTED_SYNTHETIC_MONITORING_RECONCILIATION_ARTIFACT":
        raise BundleError("artifact-verification report does not accept the exact synthetic receipt scope")
    for field in ("source_commit", "repository", "workflow_run_id"):
        if receipt.get(field) != artifact.get(field):
            raise BundleError(f"receipt and artifact-verification {field} do not match")
    if (not SHA256_RE.fullmatch(str(artifact.get("artifact_archive_sha256", "")))
            or not SHA256_RE.fullmatch(str(artifact.get("acceptance_script_sha256", "")))
            or artifact.get("receipt_sha256") != hashlib.sha256(receipt_raw).hexdigest()
            or receipt.get("acceptance_script_sha256") != artifact.get("acceptance_script_sha256")
            or artifact.get("assertions_authenticated") is not False
            or artifact.get("production_identity_verified") is not False):
        raise BundleError("artifact-verification report digests or epistemic limits are invalid")
    try:
        validate_receipt(receipt, source_commit=artifact["source_commit"],
                         repository=artifact["repository"], workflow_run_id=artifact["workflow_run_id"])
    except (TypeError, ValueError) as exc:
        raise BundleError("monitoring receipt failed its strict digest-only schema") from exc

    expected_jobs = {"platform-acceptance": "success", "postgres-backup-integration": "success",
                     "zero-gpu-labs": "success"}
    if (set(ci) != {"repository", "run_id", "workflow_name", "workflow_path", "event", "head_branch",
                   "source_commit", "run_conclusion", "jobs"}
            or ci.get("repository") != artifact.get("repository")
            or ci.get("run_id") != artifact.get("workflow_run_id")
            or ci.get("source_commit") != artifact.get("source_commit")
            or ci.get("run_conclusion") != "success" or ci.get("head_branch") != "main"
            or ci.get("workflow_name") != "WorldOS CI Gate"
            or ci.get("workflow_path") != ".github/workflows/worldos-ci.yml"
            or ci.get("event") not in {"push", "workflow_dispatch"}
            or ci.get("jobs") != expected_jobs):
        raise BundleError("completed CI verification report does not match the receipt's exact successful run")

    if (record.get("schema_version") != 6 or record.get("decision") != "NOT_RUN"
            or record.get("source_commit") != artifact.get("source_commit")):
        raise BundleError("prepared release record must remain schema-v6 NOT_RUN for this source commit")
    errors = validate_record(record)
    if errors:
        raise BundleError("prepared release record is structurally invalid: " + "; ".join(errors))
    ci_digest = hashlib.sha256(ci_raw).hexdigest()
    artifact_digest = hashlib.sha256(artifact_raw).hexdigest()
    checks = record.get("checks")
    ci_block = record.get("ci")
    if (not isinstance(checks, dict) or not isinstance(ci_block, dict)
            or ci_block.get("repository") != artifact.get("repository")
            or ci_block.get("run_id") != artifact.get("workflow_run_id")
            or ci_block.get("source_commit") != artifact.get("source_commit")
            or ci_block.get("jobs") != expected_jobs):
        raise BundleError("prepared record CI binding does not match the verified run")
    for check_name, digest in (("exact_commit_ci", ci_digest),
                               ("private_telemetry_and_alerting", artifact_digest)):
        check = checks.get(check_name)
        if (not isinstance(check, dict) or check.get("status") != "NOT_RUN"
                or not any(isinstance(item, dict) and item.get("sha256") == digest
                           for item in check.get("evidence", []))):
            raise BundleError(f"prepared record does not pin {check_name} report while keeping it NOT_RUN")


def _manifest(members: dict[str, bytes], artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "decision": "PORTABLE_SYNTHETIC_EVIDENCE_BUNDLE",
        "repository": artifact["repository"],
        "source_commit": artifact["source_commit"],
        "source_workflow_run_id": artifact["workflow_run_id"],
        "verification_workflow_run_id": artifact["verification_run_id"],
        "github_artifact_id": artifact["artifact_id"],
        "github_artifact_archive_sha256": artifact["artifact_archive_sha256"],
        "github_artifact_expires_at": artifact["artifact_expires_at"],
        "members": [{"path": name, "sha256": hashlib.sha256(members[name]).hexdigest(),
                     "size_bytes": len(members[name])} for name in MEMBERS],
        "assertions_authenticated": False,
        "production_identity_verified": False,
        "offhost_retention_verified": False,
        "restore_scope": SCOPE,
    }


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def export_bundle(*, receipt_path: Path, artifact_report_path: Path, ci_report_path: Path,
                  release_record_path: Path, output_path: Path) -> tuple[str, dict[str, Any]]:
    source_paths = (receipt_path, artifact_report_path, ci_report_path, release_record_path)
    members = {name: _read_source(path, name) for name, path in zip(MEMBERS, source_paths, strict=True)}
    receipt = _json(members["receipt.json"], "monitoring receipt")
    artifact = _json(members["artifact-verification.json"], "artifact verification report")
    ci = _json(members["ci-verification.json"], "CI verification report")
    record = _json(members["prepared-release-record.json"], "prepared release record")
    _check_release_bindings(receipt, artifact, ci, record, members["receipt.json"],
                            members["artifact-verification.json"], members["ci-verification.json"])
    if (not isinstance(artifact.get("verification_run_id"), int) or isinstance(artifact.get("verification_run_id"), bool)
            or artifact["verification_run_id"] < 1 or not isinstance(artifact.get("artifact_id"), int)
            or isinstance(artifact.get("artifact_id"), bool) or artifact["artifact_id"] < 1):
        raise BundleError("monitoring artifact IDs must be positive integers")
    manifest = _manifest(members, artifact)
    manifest_raw = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED, strict_timestamps=True) as bundle:
        for name in MEMBERS:
            bundle.writestr(_zip_info(name), members[name])
        bundle.writestr(_zip_info("manifest.json"), manifest_raw)
    raw = archive.getvalue()
    if len(raw) > MAX_BUNDLE_BYTES:
        raise BundleError("portable evidence bundle exceeds 5 MiB")
    parent = output_path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) & 0o077):
        raise BundleError("bundle output directory must be a real mode-0700 directory")
    fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest(), manifest


def verify_bundle(bundle_path: Path) -> dict[str, Any]:
    if bundle_path.is_symlink() or not bundle_path.is_file() or bundle_path.stat().st_size > MAX_BUNDLE_BYTES:
        raise BundleError("portable evidence bundle must be a regular file no larger than 5 MiB")
    raw = bundle_path.read_bytes()
    try:
        archive = zipfile.ZipFile(BytesIO(raw), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise BundleError("portable evidence bundle is not a valid ZIP archive") from exc
    with archive:
        infos = archive.infolist()
        names = [item.filename for item in infos]
        expected_names = [*MEMBERS, "manifest.json"]
        if len(names) != len(set(names)) or names != expected_names:
            raise BundleError("portable evidence bundle members are duplicated, missing, extra, or out of order")
        contents: dict[str, bytes] = {}
        for info in infos:
            mode = (info.external_attr >> 16) & 0xFFFF
            if (info.is_dir() or stat.S_ISLNK(mode) or not stat.S_ISREG(mode)
                    or info.compress_type != zipfile.ZIP_STORED or info.file_size > MAX_MEMBER_BYTES
                    or info.file_size != info.compress_size):
                raise BundleError("portable evidence bundle contains an unsafe or oversized member")
            contents[info.filename] = archive.read(info)
    manifest = _json(contents.pop("manifest.json"), "bundle manifest")
    required_manifest_fields = {
        "schema_version", "decision", "repository", "source_commit", "source_workflow_run_id",
        "verification_workflow_run_id", "github_artifact_id", "github_artifact_archive_sha256",
        "github_artifact_expires_at", "members", "assertions_authenticated",
        "production_identity_verified", "offhost_retention_verified", "restore_scope",
    }
    if set(manifest) != required_manifest_fields or manifest.get("schema_version") != 1:
        raise BundleError("bundle manifest fields do not match schema version 1")
    if (manifest.get("decision") != "PORTABLE_SYNTHETIC_EVIDENCE_BUNDLE"
            or manifest.get("assertions_authenticated") is not False
            or manifest.get("production_identity_verified") is not False
            or manifest.get("offhost_retention_verified") is not False
            or manifest.get("restore_scope") != SCOPE):
        raise BundleError("bundle manifest must preserve the synthetic-only and unknown-retention limits")
    expected_member_rows = [{"path": name, "sha256": hashlib.sha256(contents[name]).hexdigest(),
                             "size_bytes": len(contents[name])} for name in MEMBERS]
    if manifest.get("members") != expected_member_rows:
        raise BundleError("bundle members do not match the manifest's exact digests and sizes")
    receipt = _json(contents["receipt.json"], "monitoring receipt")
    artifact = _json(contents["artifact-verification.json"], "artifact verification report")
    ci = _json(contents["ci-verification.json"], "CI verification report")
    record = _json(contents["prepared-release-record.json"], "prepared release record")
    _check_release_bindings(receipt, artifact, ci, record, contents["receipt.json"],
                            contents["artifact-verification.json"], contents["ci-verification.json"])
    for manifest_key, artifact_key in (
        ("repository", "repository"), ("source_commit", "source_commit"),
        ("source_workflow_run_id", "workflow_run_id"), ("verification_workflow_run_id", "verification_run_id"),
        ("github_artifact_id", "artifact_id"), ("github_artifact_archive_sha256", "artifact_archive_sha256"),
        ("github_artifact_expires_at", "artifact_expires_at"),
    ):
        if manifest.get(manifest_key) != artifact.get(artifact_key):
            raise BundleError(f"bundle manifest {manifest_key} does not match the verified artifact report")
    return {
        "schema_version": 1,
        "decision": "VERIFIED_PORTABLE_SYNTHETIC_EVIDENCE_BUNDLE",
        "bundle_sha256": hashlib.sha256(raw).hexdigest(),
        "repository": manifest["repository"],
        "source_commit": manifest["source_commit"],
        "source_workflow_run_id": manifest["source_workflow_run_id"],
        "verification_workflow_run_id": manifest["verification_workflow_run_id"],
        "github_artifact_id": manifest["github_artifact_id"],
        "github_artifact_archive_sha256": manifest["github_artifact_archive_sha256"],
        "github_artifact_expires_at": manifest["github_artifact_expires_at"],
        "member_count": len(MEMBERS),
        "assertions_authenticated": False,
        "production_identity_verified": False,
        "offhost_retention_verified": False,
        "restore_scope": SCOPE,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export")
    export.add_argument("--receipt", type=Path, required=True)
    export.add_argument("--artifact-report", type=Path, required=True)
    export.add_argument("--ci-report", type=Path, required=True)
    export.add_argument("--release-record", type=Path, required=True)
    export.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--bundle", type=Path, required=True)
    verify.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            digest, manifest = export_bundle(
                receipt_path=args.receipt, artifact_report_path=args.artifact_report,
                ci_report_path=args.ci_report, release_record_path=args.release_record,
                output_path=args.output,
            )
            result = {"decision": manifest["decision"], "bundle_sha256": digest,
                      "repository": manifest["repository"], "source_commit": manifest["source_commit"],
                      "source_workflow_run_id": manifest["source_workflow_run_id"],
                      "offhost_retention_verified": False}
        else:
            result = verify_bundle(args.bundle)
            report_raw = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
            fd = os.open(args.report_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(report_raw)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"ERROR: portable monitoring evidence bundle failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
