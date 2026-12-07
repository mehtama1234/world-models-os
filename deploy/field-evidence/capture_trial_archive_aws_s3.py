#!/usr/bin/env python3
"""Capture a version-pinned AWS S3 restore handoff for a trial archive.

AWS CLI responses and caller identity are local operator captures. This tool
checks their consistency and the exact restored archive bytes; it does not
authenticate AWS responses, account ownership, or human identity.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import sys
from typing import Any

ECONOMICS_ROOT = Path(__file__).resolve().parents[1] / "economics"
if str(ECONOMICS_ROOT) not in sys.path:
    sys.path.insert(0, str(ECONOMICS_ROOT))

from capture_retention_aws_s3 import (  # noqa: E402
    BUCKET_RE, IPV4_RE, MAX_PROVIDER_RESPONSE_BYTES, CaptureError,
    _call_aws, _validate_capture,
)
from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive  # noqa: E402
from trial_archive_retention import (  # noqa: E402
    MAX_EVIDENCE_BYTES, RetentionError, _json, _parse_time, _trust, _verify_archive, verify_record,
)
from trial_evidence_archive import MAX_ARCHIVE_BYTES, _serialize  # noqa: E402

MINIMUM_RETENTION_DAYS = 30
S3_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,1023}$")


def capture(*, archive_path: Path, output_dir: Path, bucket: str, key: str, version_id: str,
            trust: dict[str, str], aws_cli: str = "aws", profile: str | None = None,
            region: str | None = None) -> dict[str, Any]:
    trust = _trust(trust)
    source_report, source = _verify_archive(archive_path, trust)
    if (not BUCKET_RE.fullmatch(bucket) or ".." in bucket or ".-" in bucket or "-." in bucket
            or IPV4_RE.fullmatch(bucket)):
        raise CaptureError("bucket must be a valid lowercase S3 bucket name")
    if not isinstance(key, str) or not S3_KEY_RE.fullmatch(key):
        raise CaptureError("key must use the supported opaque S3 key characters and be at most 1024 bytes")
    if not isinstance(version_id, str) or not version_id or version_id == "null" or not S3_KEY_RE.fullmatch(version_id):
        raise CaptureError("an immutable non-null version ID using the supported characters is required")

    parent = output_dir.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode) or stat.S_IMODE(parent.st_mode) & 0o077:
        raise CaptureError("output parent must be a real private directory")
    try:
        output_dir.mkdir(mode=0o700)
    except OSError as exc:
        raise CaptureError("capture output directory must be new") from exc
    try:
        if stat.S_IMODE(output_dir.stat().st_mode) != 0o700:
            raise CaptureError("capture output directory must have mode 0700")
        global_args: list[str] = []
        if profile:
            global_args.extend(("--profile", profile))
        if region:
            global_args.extend(("--region", region))
        started = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        identity = _call_aws(aws_cli, global_args, ["sts", "get-caller-identity"])
        object_data = _call_aws(aws_cli, global_args, ["s3api", "head-object", "--bucket", bucket,
            "--key", key, "--version-id", version_id])
        retention_data = _call_aws(aws_cli, global_args, ["s3api", "get-object-retention", "--bucket", bucket,
            "--key", key, "--version-id", version_id])
        legal_hold = _call_aws(aws_cli, global_args, ["s3api", "get-object-legal-hold", "--bucket", bucket,
            "--key", key, "--version-id", version_id])
        versioning = _call_aws(aws_cli, global_args, ["s3api", "get-bucket-versioning", "--bucket", bucket])
        lock_config = _call_aws(aws_cli, global_args, ["s3api", "get-object-lock-configuration", "--bucket", bucket])
        encryption = _call_aws(aws_cli, global_args, ["s3api", "get-bucket-encryption", "--bucket", bucket])
        kms_capture = None
        if object_data.get("ServerSideEncryption") in {"aws:kms", "aws:kms:dsse"}:
            kms_id = object_data.get("SSEKMSKeyId")
            if not isinstance(kms_id, str) or not kms_id:
                raise CaptureError("SSE-KMS object does not identify its encryption key")
            describe = _call_aws(aws_cli, global_args, ["kms", "describe-key", "--key-id", kms_id])
            metadata = describe.get("KeyMetadata", {})
            if not isinstance(metadata, dict):
                raise CaptureError("KMS DescribeKey response is malformed")
            rotation = (_call_aws(aws_cli, global_args, ["kms", "get-key-rotation-status", "--key-id", kms_id])
                        if metadata.get("KeyManager") == "CUSTOMER" else {"status": "NOT_APPLICABLE"})
            kms_capture = {"describe_key": describe, "rotation_status": rotation}
        public_access = _call_aws(aws_cli, global_args, ["s3api", "get-public-access-block", "--bucket", bucket])
        policy_status = _call_aws(aws_cli, global_args, ["s3api", "get-bucket-policy-status", "--bucket", bucket])
        acl = _call_aws(aws_cli, global_args, ["s3api", "get-object-acl", "--bucket", bucket,
            "--key", key, "--version-id", version_id])
        restored_path = output_dir / "retrieved-trial-archive.zip"
        get_response = _call_aws(aws_cli, global_args, ["s3api", "get-object", "--bucket", bucket,
            "--key", key, "--version-id", version_id], output_file=restored_path)
        restored_path.chmod(0o600)
        restored = read_bounded_regular_file(restored_path, MAX_ARCHIVE_BYTES, "retrieved trial archive")
        restore_report, _ = _verify_archive(restored_path, trust)
        if restored != source or get_response.get("VersionId") != version_id:
            raise CaptureError("retrieved S3 version does not exactly match and replay as the source archive")
        if restore_report.get("archive_manifest_sha256") != source_report.get("archive_manifest_sha256"):
            raise CaptureError("retrieved archive manifest differs from the verified source")
        operator_arn, retain_until = _validate_capture(
            bucket, version_id,
            {"bundle_sha256": hashlib.sha256(source).hexdigest(), "bundle_size_bytes": len(source)},
            identity, object_data, retention_data, legal_hold, versioning, lock_config, encryption,
            public_access, policy_status, acl, MINIMUM_RETENTION_DAYS, kms_capture,
        )
        completed = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        capture_values = {
            "provider-object.json": {"schema_version": 1, "provider": "aws-s3", "queried_utc": started,
                "bucket": bucket, "key": key, "version_id": version_id, "caller_identity": identity,
                "head_object": object_data, "object_retention": retention_data, "object_legal_hold": legal_hold,
                "bucket_versioning": versioning, "bucket_object_lock": lock_config,
                "bucket_encryption": encryption, "kms_key_capture": kms_capture},
            "access-policy.json": {"schema_version": 1, "provider": "aws-s3", "queried_utc": started,
                "bucket": bucket, "public_access_block": public_access,
                "bucket_policy_status": policy_status, "object_acl": acl},
            "restore.json": {"schema_version": 1, "provider": "aws-s3", "queried_utc": completed,
                "bucket": bucket, "key": key, "version_id": version_id, "get_object_response": get_response,
                "retrieved_archive_sha256": hashlib.sha256(restored).hexdigest(),
                "retrieved_archive_size_bytes": len(restored)},
        }
        evidence = []
        for name, value in capture_values.items():
            raw = _serialize(value)
            write_private_file_exclusive(output_dir / name, raw, "AWS S3 trial archive capture")
            evidence.append({"kind": {"provider-object.json": "provider_object_capture",
                "access-policy.json": "access_policy_capture", "restore.json": "restore_capture"}[name],
                "path": name, "sha256": hashlib.sha256(raw).hexdigest()})

        template_path = Path(__file__).with_name("trial-archive-retention-record.template.json")
        record = _json(read_bounded_regular_file(template_path, MAX_EVIDENCE_BYTES,
            "trial archive retention template"), "trial archive retention template")
        digest, size = hashlib.sha256(source).hexdigest(), len(source)
        record["archive_source"].update({"sha256": digest, "size_bytes": size,
            "study_ref": source_report["study_ref"], **trust})
        record["destination"].update({"provider_ref": f"arn:aws:s3:::{bucket}",
            "object_ref": f"s3://{bucket}/{key}", "version_ref": f"aws-s3-version:{version_id}",
            "sha256": digest, "size_bytes": size})
        record["protection"].update({"server_side_encrypted": True, "versioning_enabled": True,
            "lock_mode": retention_data["Retention"]["Mode"], "retain_until_utc": retain_until})
        record["policy"].update({"minimum_retention_days": MINIMUM_RETENTION_DAYS,
            "access_policy_ref": f"arn:aws:s3:::{bucket}"})
        record["restore"].update({"target_ref": f"s3://{bucket}/{key}/{version_id}",
            "started_utc": started, "completed_utc": completed, "retrieved_sha256": digest})
        record["operator"].update({"principal": operator_arn, "observed_utc": started})
        record["evidence"] = evidence
        record_path = output_dir / "trial-archive-retention-record.json"
        write_private_file_exclusive(record_path, _serialize(record), "trial archive retention record")
        report = verify_record(archive_path, restored_path, record_path, output_dir, trust=trust)
        if report["decision"] != "READY_FOR_INDEPENDENT_REVIEW":
            raise CaptureError("captured packet did not reach READY_FOR_INDEPENDENT_REVIEW")
        report.update({"provider_capture": "aws-s3", "provider_queried": True,
            "assertions_authenticated": False, "offhost_retention_verified": False,
            "provider_authenticity_verified": False,
            "scope": "READY_FOR_INDEPENDENT_REVIEW: AWS CLI queried one immutable S3 version and exact restore bytes were replayed. Captured responses are local operator evidence, not AWS-signed responses; account ownership, provider authenticity, human identity, qualification, independence, and off-host custody are unverified."})
        write_private_file_exclusive(output_dir / "trial-archive-retention-report.json",
            _serialize(report), "trial archive retention report")
        manifest = {"schema": "worldos-trial-archive-s3-capture/v1", "decision": report["decision"],
            "archive_sha256": digest, "archive_size_bytes": size, "study_ref": source_report["study_ref"],
            "bucket": bucket, "key": key, "version_id": version_id, "caller_principal": operator_arn,
            "aws_profile": profile, "aws_region": region,
            "started_utc": started, "completed_utc": completed,
            "output_files": ["retrieved-trial-archive.zip", "provider-object.json", "access-policy.json",
                "restore.json", "trial-archive-retention-record.json", "trial-archive-retention-report.json"],
            "assertions_authenticated": False, "offhost_retention_verified": False,
            "provider_authenticity_verified": False}
        write_private_file_exclusive(output_dir / "capture-manifest.json", _serialize(manifest),
            "trial archive S3 capture manifest")
        return report
    except Exception:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise


def verify_capture(*, archive_path: Path, capture_dir: Path, trust: dict[str, str]) -> dict[str, Any]:
    """Replay the saved S3 packet offline; this function makes no provider calls."""
    trust = _trust(trust)
    info = capture_dir.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700:
        raise CaptureError("capture directory must be a real mode-0700 directory")

    def load(name: str, limit: int = MAX_EVIDENCE_BYTES) -> tuple[dict[str, Any], bytes]:
        raw = read_bounded_regular_file(capture_dir / name, limit, f"S3 capture {name}")
        return _json(raw, f"S3 capture {name}"), raw

    manifest, manifest_raw = load("capture-manifest.json")
    exact_manifest = {"schema", "decision", "archive_sha256", "archive_size_bytes", "study_ref", "bucket",
        "key", "version_id", "caller_principal", "aws_profile", "aws_region", "started_utc", "completed_utc",
        "output_files", "assertions_authenticated", "offhost_retention_verified", "provider_authenticity_verified"}
    expected_files = ["retrieved-trial-archive.zip", "provider-object.json", "access-policy.json", "restore.json",
        "trial-archive-retention-record.json", "trial-archive-retention-report.json"]
    if (set(manifest) != exact_manifest or manifest.get("schema") != "worldos-trial-archive-s3-capture/v1"
            or manifest.get("decision") != "READY_FOR_INDEPENDENT_REVIEW"
            or manifest.get("output_files") != expected_files
            or any(manifest.get(flag) is not False for flag in ("assertions_authenticated",
                "offhost_retention_verified", "provider_authenticity_verified"))):
        raise CaptureError("S3 capture manifest does not match its exact supported schema")
    if (manifest.get("aws_profile") is not None and not isinstance(manifest["aws_profile"], str)
            or manifest.get("aws_region") is not None and not isinstance(manifest["aws_region"], str)):
        raise CaptureError("AWS profile and region references must be strings or null")
    started = _parse_time(manifest.get("started_utc"), "capture-manifest.started_utc")
    completed = _parse_time(manifest.get("completed_utc"), "capture-manifest.completed_utc")
    if completed < started:
        raise CaptureError("S3 capture completion precedes its start")

    source_report, source_bytes = _verify_archive(archive_path, trust)
    digest, size = hashlib.sha256(source_bytes).hexdigest(), len(source_bytes)
    if (manifest.get("archive_sha256") != digest or manifest.get("archive_size_bytes") != size
            or manifest.get("study_ref") != source_report["study_ref"]):
        raise CaptureError("S3 capture manifest does not bind the exact caller-verified source archive")

    provider, provider_raw = load("provider-object.json", MAX_PROVIDER_RESPONSE_BYTES)
    access, access_raw = load("access-policy.json", MAX_PROVIDER_RESPONSE_BYTES)
    restore, restore_raw = load("restore.json", MAX_PROVIDER_RESPONSE_BYTES)
    required_provider = {"schema_version", "provider", "queried_utc", "bucket", "key", "version_id",
        "caller_identity", "head_object", "object_retention", "object_legal_hold", "bucket_versioning",
        "bucket_object_lock", "bucket_encryption", "kms_key_capture"}
    if set(provider) != required_provider or provider.get("schema_version") != 1 or provider.get("provider") != "aws-s3":
        raise CaptureError("provider capture does not match its exact schema")
    if set(access) != {"schema_version", "provider", "queried_utc", "bucket", "public_access_block",
            "bucket_policy_status", "object_acl"} or access.get("schema_version") != 1 or access.get("provider") != "aws-s3":
        raise CaptureError("access-policy capture does not match its exact schema")
    if set(restore) != {"schema_version", "provider", "queried_utc", "bucket", "key", "version_id",
            "get_object_response", "retrieved_archive_sha256", "retrieved_archive_size_bytes"} or restore.get("schema_version") != 1 or restore.get("provider") != "aws-s3":
        raise CaptureError("restore capture does not match its exact schema")
    bucket, key, version = manifest.get("bucket"), manifest.get("key"), manifest.get("version_id")
    if (not isinstance(bucket, str) or not BUCKET_RE.fullmatch(bucket) or ".." in bucket or ".-" in bucket
            or "-." in bucket or IPV4_RE.fullmatch(bucket) or not isinstance(key, str)
            or not S3_KEY_RE.fullmatch(key) or not isinstance(version, str)
            or not S3_KEY_RE.fullmatch(version)):
        raise CaptureError("manifest bucket, key, or version ID is malformed")
    if ((provider.get("bucket"), provider.get("key"), provider.get("version_id")) != (bucket, key, version)
            or access.get("bucket") != bucket
            or (restore.get("bucket"), restore.get("key"), restore.get("version_id")) != (bucket, key, version)):
        raise CaptureError("provider, access, restore, and manifest objects do not match")
    queried = _parse_time(provider.get("queried_utc"), "provider-capture.queried_utc")
    if (provider.get("queried_utc") != manifest["started_utc"] or access.get("queried_utc") != manifest["started_utc"]
            or restore.get("queried_utc") != manifest["completed_utc"]):
        raise CaptureError("capture timestamps do not match the manifest window")
    identity = provider.get("caller_identity")
    if not isinstance(identity, dict) or identity.get("Arn") != manifest.get("caller_principal"):
        raise CaptureError("manifest caller does not match captured STS identity")
    try:
        _validate_capture(bucket, version, {"bundle_sha256": digest, "bundle_size_bytes": size}, identity,
            provider["head_object"], provider["object_retention"], provider["object_legal_hold"],
            provider["bucket_versioning"], provider["bucket_object_lock"], provider["bucket_encryption"],
            access["public_access_block"], access["bucket_policy_status"], access["object_acl"],
            MINIMUM_RETENTION_DAYS, provider["kms_key_capture"], observed_at=queried)
    except (KeyError, TypeError, ValueError) as exc:
        raise CaptureError(f"saved AWS S3 response captures fail consistency checks: {exc}") from exc
    get_response = restore.get("get_object_response")
    if (not isinstance(get_response, dict) or restore.get("retrieved_archive_sha256") != digest
            or restore.get("retrieved_archive_size_bytes") != size or get_response.get("VersionId") != version
            or get_response.get("ContentLength") != size):
        raise CaptureError("restore capture does not bind the exact retrieved S3 archive version")
    restored_path = capture_dir / "retrieved-trial-archive.zip"
    restored = read_bounded_regular_file(restored_path, MAX_ARCHIVE_BYTES, "retrieved trial archive")
    if restored != source_bytes:
        raise CaptureError("saved restored archive bytes differ from the source archive")
    restored_report, _ = _verify_archive(restored_path, trust)
    if restored_report.get("archive_manifest_sha256") != source_report.get("archive_manifest_sha256"):
        raise CaptureError("saved restored archive does not replay as the source")

    record, record_raw = load("trial-archive-retention-record.json")
    if (record.get("evidence") != [
            {"kind": "provider_object_capture", "path": "provider-object.json", "sha256": hashlib.sha256(provider_raw).hexdigest()},
            {"kind": "access_policy_capture", "path": "access-policy.json", "sha256": hashlib.sha256(access_raw).hexdigest()},
            {"kind": "restore_capture", "path": "restore.json", "sha256": hashlib.sha256(restore_raw).hexdigest()}]):
        raise CaptureError("retention record does not link the exact three saved AWS capture files")
    destination, protection = record.get("destination"), record.get("protection")
    policy, restore_record, operator = (record.get(name) for name in ("policy", "restore", "operator"))
    if (not isinstance(destination, dict) or not isinstance(protection, dict) or not isinstance(policy, dict)
            or not isinstance(restore_record, dict) or not isinstance(operator, dict)):
        raise CaptureError("retention record storage, protection, policy, restore, and operator fields are malformed")
    if (destination.get("provider_ref") != f"arn:aws:s3:::{bucket}"
            or destination.get("object_ref") != f"s3://{bucket}/{key}"
            or destination.get("version_ref") != f"aws-s3-version:{version}"
            or destination.get("sha256") != digest or destination.get("size_bytes") != size
            or protection.get("server_side_encrypted") is not True
            or protection.get("versioning_enabled") is not True
            or protection.get("lock_mode") != provider["object_retention"].get("Retention", {}).get("Mode")
            or protection.get("retain_until_utc") != provider["object_retention"].get("Retention", {}).get("RetainUntilDate")
            or policy.get("minimum_retention_days") != MINIMUM_RETENTION_DAYS
            or policy.get("access_policy_ref") != f"arn:aws:s3:::{bucket}"
            or restore_record.get("target_ref") != f"s3://{bucket}/{key}/{version}"
            or restore_record.get("started_utc") != manifest["started_utc"]
            or restore_record.get("completed_utc") != manifest["completed_utc"]
            or restore_record.get("retrieved_sha256") != digest
            or operator.get("principal") != manifest.get("caller_principal")
            or operator.get("observed_utc") != manifest["started_utc"]):
        raise CaptureError("retention record declarations do not match the exact S3 captures")
    record_path = capture_dir / "trial-archive-retention-record.json"
    report = verify_record(archive_path, restored_path, record_path, capture_dir, trust=trust)
    if report["decision"] != "READY_FOR_INDEPENDENT_REVIEW":
        raise CaptureError("saved trial retention record is not ready for independent review")
    capture_report = dict(report)
    capture_report.update({"provider_capture": "aws-s3", "provider_queried": True,
        "assertions_authenticated": False, "offhost_retention_verified": False,
        "provider_authenticity_verified": False,
        "scope": "READY_FOR_INDEPENDENT_REVIEW: AWS CLI queried one immutable S3 version and exact restore bytes were replayed. Captured responses are local operator evidence, not AWS-signed responses; account ownership, provider authenticity, human identity, qualification, independence, and off-host custody are unverified."})
    stored_report, stored_raw = load("trial-archive-retention-report.json")
    if stored_report != capture_report:
        raise CaptureError("stored capture report differs from the deterministically replayed report")
    return {"schema": "worldos-trial-archive-s3-capture-verification/v1", "decision": report["decision"],
        "capture_manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
        "retention_record_sha256": hashlib.sha256(record_raw).hexdigest(),
        "retention_report_sha256": hashlib.sha256(stored_raw).hexdigest(),
        "archive_sha256": digest, "provider_queried": False, "signature_verified": False,
        "assertions_authenticated": False, "provider_authenticity_verified": False,
        "offhost_retention_verified": False, "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "scope": "Local byte, declared-response consistency, and archive replay only. No AWS request was made; captures remain unauthenticated operator evidence."}


def recheck_capture(*, archive_path: Path, capture_dir: Path, recheck_dir: Path,
                    trust: dict[str, str], profile: str, region: str | None = None,
                    aws_cli: str = "aws", report_out: Path | None = None) -> dict[str, Any]:
    """Capture the same S3 version with a second AWS profile and compare offline."""
    if not isinstance(profile, str) or not profile.strip():
        raise CaptureError("an explicit second AWS CLI profile is required")
    verify_capture(archive_path=archive_path, capture_dir=capture_dir, trust=trust)
    original_manifest = _json(read_bounded_regular_file(capture_dir / "capture-manifest.json",
        MAX_EVIDENCE_BYTES, "original capture manifest"), "original capture manifest")
    original_provider = _json(read_bounded_regular_file(capture_dir / "provider-object.json",
        MAX_PROVIDER_RESPONSE_BYTES, "original provider capture"), "original provider capture")
    if profile == original_manifest.get("aws_profile"):
        raise CaptureError("second AWS profile must differ from the original profile reference")
    if region is None:
        region = original_manifest.get("aws_region")
    elif region != original_manifest.get("aws_region"):
        raise CaptureError("second-profile recheck must use the original AWS region reference")
    bucket, key, version = (original_manifest.get("bucket"), original_manifest.get("key"),
                            original_manifest.get("version_id"))
    if not all(isinstance(value, str) for value in (bucket, key, version)):
        raise CaptureError("original capture does not identify one immutable S3 object version")
    fresh_report = capture(archive_path=archive_path, output_dir=recheck_dir, bucket=bucket,
        key=key, version_id=version, trust=trust, aws_cli=aws_cli, profile=profile, region=region)
    result = verify_recheck_capture(archive_path=archive_path, capture_dir=capture_dir,
        recheck_dir=recheck_dir, trust=trust)
    if fresh_report.get("archive_sha256") != result.get("archive_sha256"):
        raise CaptureError("fresh capture report archive digest changed during recheck")
    if report_out is not None:
        write_private_file_exclusive(report_out, _serialize(result), "trial archive AWS S3 recheck report")
    return result


def verify_recheck_capture(*, archive_path: Path, capture_dir: Path, recheck_dir: Path,
                           trust: dict[str, str]) -> dict[str, Any]:
    """Recompute a second-profile S3 recheck from two preserved capture directories."""
    verify_capture(archive_path=archive_path, capture_dir=capture_dir, trust=trust)
    verify_capture(archive_path=archive_path, capture_dir=recheck_dir, trust=trust)

    def load(directory: Path, name: str, limit: int = MAX_PROVIDER_RESPONSE_BYTES) -> tuple[dict[str, Any], bytes]:
        raw = read_bounded_regular_file(directory / name, limit, name)
        return _json(raw, name), raw

    original_manifest, original_manifest_raw = load(capture_dir, "capture-manifest.json", MAX_EVIDENCE_BYTES)
    fresh_manifest, fresh_manifest_raw = load(recheck_dir, "capture-manifest.json", MAX_EVIDENCE_BYTES)
    original_provider, _ = load(capture_dir, "provider-object.json")
    fresh_provider, _ = load(recheck_dir, "provider-object.json")
    original_access, _ = load(capture_dir, "access-policy.json")
    fresh_access, _ = load(recheck_dir, "access-policy.json")
    original_restore, _ = load(capture_dir, "restore.json")
    fresh_restore, _ = load(recheck_dir, "restore.json")
    original_caller = original_provider.get("caller_identity", {}).get("Arn")
    fresh_caller = fresh_provider.get("caller_identity", {}).get("Arn")
    if not isinstance(original_caller, str) or not isinstance(fresh_caller, str) or original_caller == fresh_caller:
        raise CaptureError("second-profile recheck must report a different caller ARN")
    if not fresh_manifest.get("aws_profile") or fresh_manifest.get("aws_profile") == original_manifest.get("aws_profile"):
        raise CaptureError("second capture does not record a distinct AWS CLI profile reference")
    if fresh_manifest.get("aws_region") != original_manifest.get("aws_region"):
        raise CaptureError("second capture does not use the original AWS region reference")

    def without_query_time(value: dict[str, Any], *, omit_identity: bool = False) -> dict[str, Any]:
        result = {key: item for key, item in value.items() if key != "queried_utc"}
        if omit_identity:
            result.pop("caller_identity", None)
        return result

    if without_query_time(original_provider, omit_identity=True) != without_query_time(fresh_provider, omit_identity=True):
        raise CaptureError("second-profile recheck observed different object protection or encryption state")
    if without_query_time(original_access) != without_query_time(fresh_access):
        raise CaptureError("second-profile recheck observed different public-access policy")
    restore_fields = ("bucket", "key", "version_id", "retrieved_archive_sha256", "retrieved_archive_size_bytes")
    if any(original_restore.get(field) != fresh_restore.get(field) for field in restore_fields):
        raise CaptureError("second-profile recheck restored different S3 object bytes or version")
    digest = original_manifest.get("archive_sha256")
    report = {"schema": "worldos-trial-archive-s3-recheck/v1", "decision": "READY_FOR_INDEPENDENT_REVIEW",
        "archive_sha256": digest, "bucket": original_manifest["bucket"], "key": original_manifest["key"],
        "version_id": original_manifest["version_id"], "original_caller_principal": original_caller,
        "recheck_caller_principal": fresh_caller, "original_profile_ref": original_manifest.get("aws_profile"),
        "recheck_profile_ref": fresh_manifest["aws_profile"], "distinct_caller_claimed": True,
        "object_protection_matches": True, "public_access_policy_matches": True,
        "restored_archive_matches": True,
        "original_capture_manifest_sha256": hashlib.sha256(original_manifest_raw).hexdigest(),
        "recheck_capture_manifest_sha256": hashlib.sha256(fresh_manifest_raw).hexdigest(),
        "provider_rechecked": True, "provider_responses_authenticated": False,
        "offhost_retention_verified": False, "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "scope": "A second AWS CLI profile produced locally consistent responses for the same pinned object version and archive bytes. Distinct profile and ARN claims do not authenticate separate people, accounts, AWS endpoints, provider responses, independence, or off-host custody."}
    return report


def verify_saved_recheck_report(*, archive_path: Path, capture_dir: Path, recheck_dir: Path,
                               report_path: Path, trust: dict[str, str]) -> dict[str, Any]:
    """Replay both saved captures and require the saved report to match exactly."""
    report = verify_recheck_capture(archive_path=archive_path, capture_dir=capture_dir,
                                    recheck_dir=recheck_dir, trust=trust)
    expected = _serialize(report)
    actual = read_bounded_regular_file(report_path, MAX_EVIDENCE_BYTES, "recheck report")
    if actual != expected:
        raise CaptureError("saved recheck report differs from the deterministically replayed report")
    return {"schema": "worldos-trial-archive-s3-recheck-offline-verification/v1",
        "decision": "PASS", "saved_recheck_report_sha256": hashlib.sha256(actual).hexdigest(),
        "original_capture_manifest_sha256": report["original_capture_manifest_sha256"],
        "recheck_capture_manifest_sha256": report["recheck_capture_manifest_sha256"],
        "saved_recheck_claims_consistent": True, "provider_queried": False,
        "provider_responses_authenticated": False, "caller_identity_authenticated": False,
        "offhost_retention_verified": False,
        "scope": "Local byte, saved-response consistency, and archive replay only. The saved recheck report claims a second profile queried the provider; this verifier made no AWS request and does not authenticate that claim."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-capture", action="store_true", help="offline replay of an existing capture; makes no AWS requests")
    parser.add_argument("--verify-recheck-capture", action="store_true", help="offline replay of two saved captures and their exact report; makes no AWS requests")
    parser.add_argument("--recheck-capture", action="store_true", help="query and compare the same version under a second AWS profile")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, help="new private output directory for live AWS capture")
    parser.add_argument("--capture-dir", type=Path, help="existing private capture directory for offline replay")
    parser.add_argument("--recheck-output-dir", type=Path, help="new private directory for the second-profile capture")
    parser.add_argument("--recheck-profile", help="separately configured AWS CLI profile for the second capture")
    parser.add_argument("--report-out", type=Path, help="optional private no-overwrite path for the recheck report")
    parser.add_argument("--bucket")
    parser.add_argument("--key")
    parser.add_argument("--version-id")
    parser.add_argument("--auditor-principal", required=True)
    parser.add_argument("--auditor-policy-sha256", required=True)
    parser.add_argument("--seal-principal", required=True)
    parser.add_argument("--seal-policy-sha256", required=True)
    parser.add_argument("--aws-cli", default="aws")
    parser.add_argument("--profile")
    parser.add_argument("--region")
    args = parser.parse_args(argv)
    trust = {"auditor_principal": args.auditor_principal, "auditor_policy_sha256": args.auditor_policy_sha256,
        "seal_principal": args.seal_principal, "seal_policy_sha256": args.seal_policy_sha256}
    try:
        if args.verify_capture:
            if (args.verify_recheck_capture or args.recheck_capture or args.output_dir or args.bucket or args.key or args.version_id
                    or args.profile or args.region or args.recheck_output_dir or args.recheck_profile or args.report_out):
                raise CaptureError("offline replay accepts only --archive, --capture-dir, and trust pins")
            if not args.capture_dir:
                raise CaptureError("offline replay requires --capture-dir")
            result = verify_capture(archive_path=args.archive, capture_dir=args.capture_dir, trust=trust)
        elif args.verify_recheck_capture:
            if (args.verify_capture or args.recheck_capture or args.output_dir or args.bucket or args.key
                    or args.version_id or args.profile or args.region or args.recheck_profile):
                raise CaptureError("offline recheck replay accepts only --archive, --capture-dir, --recheck-output-dir, --report-out, and trust pins")
            if not args.capture_dir or not args.recheck_output_dir or not args.report_out:
                raise CaptureError("offline recheck replay requires --capture-dir, --recheck-output-dir, and existing --report-out")
            result = verify_saved_recheck_report(archive_path=args.archive, capture_dir=args.capture_dir,
                recheck_dir=args.recheck_output_dir, report_path=args.report_out, trust=trust)
        elif args.recheck_capture:
            if (args.output_dir or args.bucket or args.key or args.version_id or args.profile
                    or not args.recheck_output_dir or not args.recheck_profile):
                raise CaptureError("recheck requires --archive, original --capture-dir, --recheck-output-dir, --recheck-profile, and trust pins")
            if not args.capture_dir:
                raise CaptureError("recheck requires the original --capture-dir")
            result = recheck_capture(archive_path=args.archive, capture_dir=args.capture_dir,
                recheck_dir=args.recheck_output_dir, trust=trust, profile=args.recheck_profile,
                region=args.region, aws_cli=args.aws_cli, report_out=args.report_out)
        else:
            if (not args.output_dir or not args.bucket or not args.key or not args.version_id or args.capture_dir
                    or args.recheck_output_dir or args.recheck_profile or args.report_out):
                raise CaptureError("live capture requires --output-dir, --bucket, --key, and --version-id")
            result = capture(archive_path=args.archive, output_dir=args.output_dir, bucket=args.bucket,
                key=args.key, version_id=args.version_id, trust=trust, aws_cli=args.aws_cli,
                profile=args.profile, region=args.region)
    except (CaptureError, RetentionError, OSError, ValueError) as exc:
        print(f"ERROR: trial archive S3 capture failed: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(_serialize(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
