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
    BUCKET_RE, IPV4_RE, CaptureError,
    _call_aws, _validate_capture,
)
from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive  # noqa: E402
from trial_archive_retention import (  # noqa: E402
    MAX_EVIDENCE_BYTES, RetentionError, _json, _trust, _verify_archive, verify_record,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--version-id", required=True)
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
