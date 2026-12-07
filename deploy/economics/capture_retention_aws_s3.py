#!/usr/bin/env python3
"""Capture a version-pinned AWS S3 retention and restore evidence packet.

The command uses the AWS CLI's configured credentials and TLS transport. Its
receipt is a local operator capture, not an AWS-signed response or proof of
account ownership, independent custody, or reviewer qualification.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from typing import Any

import evidence_bundle
import retention

MAX_PROVIDER_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_CAPTURE_FILE_BYTES = 20 * 1024 * 1024
BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
IPV4_RE = re.compile(r"^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$")


class CaptureError(ValueError):
    """The provider query or capture failed closed."""


def _canonical(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, separators=(",", ": ")) + "\n").encode("utf-8")


def _private_parent(path: Path) -> None:
    try:
        info = path.parent.lstat()
    except OSError as exc:
        raise CaptureError("output parent must already exist as a private directory") from exc
    if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise CaptureError("output parent must be a real mode-0700 directory")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _call_aws(aws_cli: str, global_args: list[str], service_args: list[str], *,
              output_file: Path | None = None) -> dict[str, Any]:
    command = [aws_cli, *global_args, *service_args]
    command.extend(("--output", "json"))
    if output_file is not None:
        command.append(str(output_file))
    try:
        result = subprocess.run(command, check=False, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CaptureError(f"AWS CLI request failed to start or exceeded 120 seconds: {service_args[1]}") from exc
    if result.returncode != 0:
        raise CaptureError(f"AWS CLI request failed (exit {result.returncode}): {service_args[1]}")
    if len(result.stdout) > MAX_PROVIDER_RESPONSE_BYTES:
        raise CaptureError(f"AWS CLI response exceeds {MAX_PROVIDER_RESPONSE_BYTES} bytes: {service_args[1]}")
    try:
        value = json.loads(result.stdout.decode("utf-8"), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise CaptureError(f"AWS CLI returned invalid JSON: {service_args[1]}") from exc
    if not isinstance(value, dict):
        raise CaptureError(f"AWS CLI response must be a JSON object: {service_args[1]}")
    return value


def _validate_capture(bucket: str, version_id: str, source: dict[str, Any],
                      identity: dict[str, Any], object_data: dict[str, Any],
                      retention_data: dict[str, Any], legal_hold: dict[str, Any],
                      versioning: dict[str, Any], lock_config: dict[str, Any],
                      encryption: dict[str, Any], public_access: dict[str, Any],
                      policy_status: dict[str, Any], acl: dict[str, Any],
                      minimum_days: int, kms_capture: dict[str, Any] | None,
                      observed_at: datetime | None = None) -> tuple[str, str]:
    arn = identity.get("Arn")
    arn_match = re.fullmatch(r"arn:(aws(?:-[a-z0-9-]+)?):[a-z0-9-]+::([0-9]{12}):[^\s]+", arn or "")
    if (not arn_match or identity.get("Account") != arn_match.group(2)):
        raise CaptureError("STS caller identity does not contain an AWS ARN")
    if object_data.get("VersionId") != version_id:
        raise CaptureError("HeadObject returned a different version ID")
    if object_data.get("ContentLength") != source["bundle_size_bytes"]:
        raise CaptureError("S3 object size differs from the signed source bundle")
    if object_data.get("ServerSideEncryption") not in {"AES256", "aws:kms", "aws:kms:dsse"}:
        raise CaptureError("S3 object does not declare an accepted server-side encryption mode")
    encryption_mode = object_data["ServerSideEncryption"]
    if encryption_mode in {"aws:kms", "aws:kms:dsse"}:
        key_id = object_data.get("SSEKMSKeyId")
        description = (kms_capture or {}).get("describe_key")
        metadata = description.get("KeyMetadata", {}) if isinstance(description, dict) else None
        if not isinstance(key_id, str) or not key_id or not isinstance(metadata, dict):
            raise CaptureError("SSE-KMS object or KMS key metadata is incomplete")
        if (metadata.get("Arn") != key_id or metadata.get("KeyState") != "Enabled"
                or metadata.get("KeyUsage") != "ENCRYPT_DECRYPT"
                or metadata.get("Origin") != "AWS_KMS"
                or metadata.get("KeySpec") != "SYMMETRIC_DEFAULT"):
            raise CaptureError("S3 object's KMS key is mismatched, disabled, or unsupported")
        rotation = (kms_capture or {}).get("rotation_status")
        if metadata.get("KeyManager") == "CUSTOMER":
            if not isinstance(rotation, dict) or type(rotation.get("KeyRotationEnabled")) is not bool:
                raise CaptureError("customer-managed KMS key rotation status is missing")
        elif metadata.get("KeyManager") == "AWS":
            if not isinstance(rotation, dict) or rotation.get("status") != "NOT_APPLICABLE":
                raise CaptureError("AWS-managed KMS key rotation status must be marked not applicable")
        else:
            raise CaptureError("KMS key manager type is unsupported")
    elif kms_capture is not None:
        raise CaptureError("non-KMS S3 encryption must not carry KMS key evidence")
    if versioning.get("Status") != "Enabled":
        raise CaptureError("S3 bucket versioning is not enabled")
    if lock_config.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled") != "Enabled":
        raise CaptureError("S3 bucket Object Lock is not enabled")
    mode = retention_data.get("Retention", {}).get("Mode")
    retain_until = retention_data.get("Retention", {}).get("RetainUntilDate")
    if mode not in {"COMPLIANCE", "GOVERNANCE"} or not isinstance(retain_until, str):
        raise CaptureError("S3 object has no supported Object Lock retention declaration")
    if object_data.get("ObjectLockMode") != mode:
        raise CaptureError("HeadObject and GetObjectRetention disagree on the lock mode")
    try:
        expiry = datetime.fromisoformat(retain_until.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CaptureError("S3 retention expiry is not an RFC 3339 timestamp") from exc
    if expiry.utcoffset() is None or expiry.utcoffset().total_seconds() != 0:
        raise CaptureError("S3 retention expiry must be UTC")
    encryption_rules = encryption.get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
    if not encryption_rules:
        raise CaptureError("S3 bucket has no default server-side encryption rule")
    for rule in encryption_rules:
        algorithm = rule.get("ApplyServerSideEncryptionByDefault", {}).get("SSEAlgorithm")
        if algorithm not in {"AES256", "aws:kms", "aws:kms:dsse"}:
            raise CaptureError("S3 bucket has no supported default encryption algorithm")
    block = public_access.get("PublicAccessBlockConfiguration", {})
    required_blocks = {"BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"}
    if any(block.get(field) is not True for field in required_blocks):
        raise CaptureError("S3 bucket public-access block is missing or incomplete")
    if policy_status.get("PolicyStatus", {}).get("IsPublic") is not False:
        raise CaptureError("S3 bucket policy status is public or unknown")
    owner = acl.get("Owner", {})
    owner_id = owner.get("ID") if isinstance(owner, dict) else None
    grants = acl.get("Grants")
    if not isinstance(owner_id, str) or not owner_id or not isinstance(grants, list):
        raise CaptureError("S3 object ACL response is incomplete")
    for grant in grants:
        grantee = grant.get("Grantee", {}) if isinstance(grant, dict) else {}
        uri = grantee.get("URI", "")
        if isinstance(uri, str) and uri.endswith(("/AllUsers", "/AuthenticatedUsers")):
            raise CaptureError("S3 object ACL contains a public or authenticated-users grant")
        if (grantee.get("Type") != "CanonicalUser" or grantee.get("ID") != owner_id
                or grant.get("Permission") != "FULL_CONTROL"):
            raise CaptureError("S3 object ACL grants access beyond the bucket owner's full control")
    if legal_hold.get("LegalHold", {}).get("Status") not in {"ON", "OFF"}:
        raise CaptureError("S3 object legal-hold response is malformed")
    observed = observed_at or datetime.now(timezone.utc)
    if expiry < observed.replace(microsecond=0) + timedelta(days=minimum_days):
        raise CaptureError("S3 retention expiry is shorter than the requested minimum")
    return arn, retain_until


def capture(*, bundle_path: Path, output_dir: Path, bucket: str, key: str, version_id: str,
            minimum_retention_days: int, preparer_allowed_signers_sha256: str,
            reviewer_allowed_signers_sha256: str, aws_cli: str = "aws",
            profile: str | None = None, region: str | None = None) -> dict[str, Any]:
    if (not BUCKET_RE.fullmatch(bucket) or ".." in bucket or ".-" in bucket or "-." in bucket
            or IPV4_RE.fullmatch(bucket)):
        raise CaptureError("bucket must be a valid lowercase S3 bucket name")
    if (not isinstance(key, str) or not key or len(key.encode("utf-8")) > 1024
            or not isinstance(version_id, str) or not version_id or version_id == "null"
            or len(version_id.encode("utf-8")) > 1024):
        raise CaptureError("key and immutable non-null version ID must be provided")
    if type(minimum_retention_days) is not int or not 1 <= minimum_retention_days <= 36_500:
        raise CaptureError("minimum retention days must be an integer from 1 through 36500")
    source = evidence_bundle.verify_bundle(
        bundle_path,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )
    _private_parent(output_dir)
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
        started = _utc_now()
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
            describe_key = _call_aws(aws_cli, global_args, ["kms", "describe-key", "--key-id", kms_id])
            key_metadata = describe_key.get("KeyMetadata", {})
            if not isinstance(key_metadata, dict):
                raise CaptureError("KMS DescribeKey response is malformed")
            if key_metadata.get("KeyManager") == "CUSTOMER":
                rotation_status = _call_aws(aws_cli, global_args,
                                            ["kms", "get-key-rotation-status", "--key-id", kms_id])
            else:
                rotation_status = {"status": "NOT_APPLICABLE"}
            kms_capture = {"describe_key": describe_key, "rotation_status": rotation_status}
        public_access = _call_aws(aws_cli, global_args, ["s3api", "get-public-access-block", "--bucket", bucket])
        policy_status = _call_aws(aws_cli, global_args, ["s3api", "get-bucket-policy-status", "--bucket", bucket])
        acl = _call_aws(aws_cli, global_args, ["s3api", "get-object-acl", "--bucket", bucket,
                                               "--key", key, "--version-id", version_id])
        retrieved = output_dir / "retrieved-economics-evidence.zip"
        object_response = _call_aws(aws_cli, global_args, ["s3api", "get-object", "--bucket", bucket,
                                                           "--key", key, "--version-id", version_id],
                                    output_file=retrieved)
        retrieved.chmod(0o600)
        downloaded = retention._read_regular(retrieved, "retrieved S3 bundle", MAX_CAPTURE_FILE_BYTES)
        retrieved_sha = hashlib.sha256(downloaded).hexdigest()
        if (retrieved_sha != source["bundle_sha256"] or len(downloaded) != source["bundle_size_bytes"]
                or object_response.get("VersionId") != version_id):
            raise CaptureError("retrieved S3 version does not match the exact signed economics bundle")
        operator_arn, retain_until = _validate_capture(
            bucket, version_id, source, identity, object_data, retention_data, legal_hold,
            versioning, lock_config, encryption, public_access, policy_status, acl,
            minimum_retention_days, kms_capture,
        )
        completed = _utc_now()
        provider_capture = {
            "schema_version": 1, "provider": "aws-s3", "queried_utc": started,
            "bucket": bucket, "key": key, "version_id": version_id, "caller_identity": identity,
            "head_object": object_data, "object_retention": retention_data,
            "object_legal_hold": legal_hold, "bucket_versioning": versioning,
            "bucket_object_lock": lock_config, "bucket_encryption": encryption,
            "kms_key_capture": kms_capture,
        }
        access_capture = {
            "schema_version": 1, "provider": "aws-s3", "queried_utc": started,
            "bucket": bucket, "public_access_block": public_access,
            "bucket_policy_status": policy_status, "object_acl": acl,
        }
        restore_capture = {
            "schema_version": 1, "provider": "aws-s3", "queried_utc": completed,
            "bucket": bucket, "key": key, "version_id": version_id,
            "get_object_response": object_response, "retrieved_bundle_sha256": retrieved_sha,
            "retrieved_bundle_size_bytes": len(downloaded),
        }
        files = {
            "provider-object.json": _canonical(provider_capture),
            "access-policy.json": _canonical(access_capture),
            "restore.json": _canonical(restore_capture),
        }
        evidence = []
        for name, raw in files.items():
            retention._write_private_exclusive(output_dir / name, raw)
            kind = {"provider-object.json": "provider_object_capture",
                    "access-policy.json": "access_policy_capture",
                    "restore.json": "restore_capture"}[name]
            evidence.append({"kind": kind, "path": name, "sha256": hashlib.sha256(raw).hexdigest()})
        patch = {
            "object": {"provider_ref": f"arn:aws:s3:::{bucket}", "object_ref": f"s3://{bucket}/{key}",
                       "version_id": version_id, "sha256": source["bundle_sha256"],
                       "size_bytes": source["bundle_size_bytes"]},
            "protection": {"server_side_encrypted": True, "versioning_enabled": True,
                           "lock_mode": retention_data["Retention"]["Mode"],
                           "retain_until_utc": retain_until, "observed_utc": started},
            "policy": {"minimum_retention_days": minimum_retention_days,
                       "access_policy_ref": f"arn:aws:s3:::{bucket}"},
            "restore": {"target_ref": f"s3://{bucket}/{key}?versionId={version_id}", "retrieved_bundle_sha256": retrieved_sha,
                        "started_utc": started, "completed_utc": completed},
            "operator": {"principal": operator_arn, "observed_utc": started},
            "evidence": evidence,
        }
        try:
            record = json.loads(Path(retention.__file__).with_name("retention-record.template.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise CaptureError("retention record template is unavailable or invalid") from exc
        record["bundle"] = {
            "sha256": source["bundle_sha256"], "size_bytes": source["bundle_size_bytes"],
            "packet_sha256": source["packet_sha256"], "measurement_status": source["measurement_status"],
            "review_outcome": source["review_outcome"],
        }
        for section in ("object", "protection", "policy", "restore", "operator", "evidence"):
            record[section] = patch[section]
        retention._write_private_exclusive(output_dir / "retention-record.json", _canonical(record))
        manifest = {
            "schema_version": 1, "decision": "READY_FOR_OFFLINE_RECORD_REVIEW",
            "provider": "aws-s3", "provider_queried": True,
            "assertions_authenticated": False, "offhost_retention_verified": False,
            "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
            "scope": "AWS CLI query and exact-version byte capture; local operator receipt only",
            "source_bundle_sha256": source["bundle_sha256"], "source_bundle_size_bytes": source["bundle_size_bytes"],
            "caller_principal": operator_arn, "minimum_retention_days": minimum_retention_days,
            "started_utc": started, "completed_utc": completed,
            "output_files": {"retrieved_bundle": "retrieved-economics-evidence.zip",
                             "retention_record": "retention-record.json",
                             "record_patch": "retention-record-patch.json",
                             "provider_capture": "provider-object.json",
                             "access_policy_capture": "access-policy.json",
                             "restore_capture": "restore.json"},
        }
        retention._write_private_exclusive(output_dir / "retention-record-patch.json", _canonical(patch))
        retention._write_private_exclusive(output_dir / "capture-manifest.json", _canonical(manifest))
        return manifest
    except Exception:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise


def verify_capture(*, bundle_path: Path, capture_dir: Path,
                   preparer_allowed_signers_sha256: str,
                   reviewer_allowed_signers_sha256: str) -> dict[str, Any]:
    """Cross-check a saved S3 capture packet without contacting AWS."""
    try:
        directory_info = capture_dir.lstat()
    except OSError as exc:
        raise CaptureError("capture directory is unavailable") from exc
    if (not stat.S_ISDIR(directory_info.st_mode) or stat.S_ISLNK(directory_info.st_mode)
            or stat.S_IMODE(directory_info.st_mode) != 0o700):
        raise CaptureError("capture directory must be a real mode-0700 directory")

    def load_json(name: str, limit: int = MAX_PROVIDER_RESPONSE_BYTES) -> dict[str, Any]:
        raw = retention._read_beneath(capture_dir, name, name, limit)
        try:
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=retention._pairs,
                               parse_constant=lambda token: (_ for _ in ()).throw(ValueError(token)))
        except (UnicodeError, json.JSONDecodeError, retention.RetentionError, ValueError) as exc:
            raise CaptureError(f"{name} is not unambiguous JSON") from exc
        if not isinstance(value, dict):
            raise CaptureError(f"{name} must be a JSON object")
        return value

    manifest = load_json("capture-manifest.json")
    expected_outputs = {
        "retrieved_bundle": "retrieved-economics-evidence.zip",
        "retention_record": "retention-record.json",
        "record_patch": "retention-record-patch.json",
        "provider_capture": "provider-object.json",
        "access_policy_capture": "access-policy.json",
        "restore_capture": "restore.json",
    }
    if (manifest.get("schema_version") != 1 or manifest.get("provider") != "aws-s3"
            or manifest.get("decision") != "READY_FOR_OFFLINE_RECORD_REVIEW"
            or manifest.get("provider_queried") is not True
            or manifest.get("assertions_authenticated") is not False
            or manifest.get("offhost_retention_verified") is not False
            or manifest.get("output_files") != expected_outputs
            or type(manifest.get("minimum_retention_days")) is not int
            or not 1 <= manifest["minimum_retention_days"] <= 36_500):
        raise CaptureError("capture manifest does not match the AWS S3 capture schema")
    source = evidence_bundle.verify_bundle(
        bundle_path, preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )
    if (manifest.get("source_bundle_sha256") != source["bundle_sha256"]
            or manifest.get("source_bundle_size_bytes") != source["bundle_size_bytes"]):
        raise CaptureError("capture manifest does not bind the supplied signed bundle")

    provider = load_json(expected_outputs["provider_capture"])
    access = load_json(expected_outputs["access_policy_capture"])
    restore = load_json(expected_outputs["restore_capture"])
    record = load_json(expected_outputs["retention_record"], retention.MAX_RECORD_BYTES)
    patch = load_json(expected_outputs["record_patch"], retention.MAX_RECORD_BYTES)
    identity = provider.get("caller_identity", {})
    if any(not isinstance(value, dict) for value in (
            identity, provider.get("head_object"), provider.get("object_retention"),
            provider.get("object_legal_hold"), provider.get("bucket_versioning"),
            provider.get("bucket_object_lock"), provider.get("bucket_encryption"),
            provider.get("kms_key_capture") if provider.get("kms_key_capture") is not None else {},
            access.get("public_access_block"), access.get("bucket_policy_status"),
            access.get("object_acl"), restore.get("get_object_response"))):
        raise CaptureError("provider, access, or restore captures contain malformed response objects")
    bucket, key, version_id = provider.get("bucket"), provider.get("key"), provider.get("version_id")
    if (not isinstance(bucket, str) or not isinstance(key, str) or not isinstance(version_id, str)
            or not BUCKET_RE.fullmatch(bucket) or ".." in bucket or ".-" in bucket or "-." in bucket
            or IPV4_RE.fullmatch(bucket) or not key or not version_id or version_id == "null"
            or provider.get("schema_version") != 1 or provider.get("provider") != "aws-s3"
            or provider.get("head_object", {}).get("VersionId") != version_id
            or restore.get("version_id") != version_id or restore.get("bucket") != bucket
            or restore.get("key") != key):
        raise CaptureError("provider and restore captures disagree on the exact S3 object version")
    if (access.get("schema_version") != 1 or access.get("provider") != "aws-s3"
            or access.get("bucket") != bucket):
        raise CaptureError("access-policy capture does not match the provider capture")
    retained = provider.get("object_retention", {})
    legal_hold = provider.get("object_legal_hold", {})
    _validate_capture(
        bucket, version_id, source, identity, provider.get("head_object", {}), retained,
        legal_hold, provider.get("bucket_versioning", {}), provider.get("bucket_object_lock", {}),
        provider.get("bucket_encryption", {}), access.get("public_access_block", {}),
        access.get("bucket_policy_status", {}), access.get("object_acl", {}),
        manifest.get("minimum_retention_days"), provider.get("kms_key_capture"),
    )
    retrieved_path = capture_dir / expected_outputs["retrieved_bundle"]
    retrieved = retention._read_beneath(capture_dir, expected_outputs["retrieved_bundle"],
                                         "retrieved S3 bundle", MAX_CAPTURE_FILE_BYTES)
    retrieved_sha = hashlib.sha256(retrieved).hexdigest()
    if (retrieved_sha != source["bundle_sha256"] or len(retrieved) != source["bundle_size_bytes"]
            or restore.get("retrieved_bundle_sha256") != retrieved_sha
            or restore.get("retrieved_bundle_size_bytes") != len(retrieved)
            or restore.get("get_object_response", {}).get("VersionId") != version_id):
        raise CaptureError("retrieved bundle or restore receipt does not match the signed version")
    for section in ("object", "protection", "policy", "restore", "operator", "evidence"):
        if record.get(section) != patch.get(section):
            raise CaptureError(f"retention record and review patch disagree in {section}")
    if identity.get("Arn") != manifest.get("caller_principal"):
        raise CaptureError("capture manifest caller does not match the captured STS identity")
    report = retention.verify_record(
        bundle_path, capture_dir / expected_outputs["retention_record"], capture_dir,
        retrieved_path, preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )
    return {
        "schema_version": 1, "decision": "READY_FOR_OFFLINE_RECORD_REVIEW",
        "provider": "aws-s3", "capture_manifest_sha256": hashlib.sha256(
            retention._read_beneath(capture_dir, "capture-manifest.json", "capture manifest",
                                    MAX_PROVIDER_RESPONSE_BYTES)
        ).hexdigest(),
        "source_bundle_sha256": source["bundle_sha256"], "record_decision": report["decision"],
        "provider_queried": False, "assertions_authenticated": False,
        "offhost_retention_verified": False, "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "scope": "offline byte and record consistency only; no AWS query or provider authentication",
    }


def recheck_capture(*, bundle_path: Path, capture_dir: Path, recheck_dir: Path,
                    preparer_allowed_signers_sha256: str,
                    reviewer_allowed_signers_sha256: str,
                    aws_cli: str = "aws", profile: str | None = None,
                    region: str | None = None) -> dict[str, Any]:
    """Capture the same S3 version again under a second, separately configured caller."""
    if not profile:
        raise CaptureError("an explicit independent AWS CLI profile is required for provider recheck")
    verify_capture(
        bundle_path=bundle_path, capture_dir=capture_dir,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )

    def load(directory: Path, name: str) -> dict[str, Any]:
        try:
            raw = retention._read_beneath(directory, name, name, MAX_PROVIDER_RESPONSE_BYTES)
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=retention._pairs)
        except (OSError, UnicodeError, json.JSONDecodeError, retention.RetentionError) as exc:
            raise CaptureError(f"cannot read bounded recheck capture {name}") from exc
        if not isinstance(value, dict):
            raise CaptureError(f"recheck capture {name} must be a JSON object")
        return value

    original_manifest = load(capture_dir, "capture-manifest.json")
    original_provider = load(capture_dir, "provider-object.json")
    original_access = load(capture_dir, "access-policy.json")
    original_restore = load(capture_dir, "restore.json")
    bucket, key, version_id = (original_provider.get("bucket"), original_provider.get("key"),
                               original_provider.get("version_id"))
    if not isinstance(bucket, str) or not isinstance(key, str) or not isinstance(version_id, str):
        raise CaptureError("original capture does not name one exact S3 object version")
    capture(
        bundle_path=bundle_path, output_dir=recheck_dir, bucket=bucket, key=key,
        version_id=version_id, minimum_retention_days=original_manifest["minimum_retention_days"],
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
        aws_cli=aws_cli, profile=profile, region=region,
    )
    return verify_recheck_capture(
        bundle_path=bundle_path, capture_dir=capture_dir, recheck_dir=recheck_dir,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )


def verify_recheck_capture(*, bundle_path: Path, capture_dir: Path, recheck_dir: Path,
                           preparer_allowed_signers_sha256: str,
                           reviewer_allowed_signers_sha256: str) -> dict[str, Any]:
    """Recompute an independent-profile recheck from two preserved capture directories."""
    verify_capture(
        bundle_path=bundle_path, capture_dir=capture_dir,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )

    def load(directory: Path, name: str) -> dict[str, Any]:
        try:
            raw = retention._read_beneath(directory, name, name, MAX_PROVIDER_RESPONSE_BYTES)
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=retention._pairs)
        except (OSError, UnicodeError, json.JSONDecodeError, retention.RetentionError) as exc:
            raise CaptureError(f"cannot read bounded recheck capture {name}") from exc
        if not isinstance(value, dict):
            raise CaptureError(f"recheck capture {name} must be a JSON object")
        return value

    original_manifest = load(capture_dir, "capture-manifest.json")
    original_provider = load(capture_dir, "provider-object.json")
    original_access = load(capture_dir, "access-policy.json")
    original_restore = load(capture_dir, "restore.json")
    fresh_offline_report = verify_capture(
        bundle_path=bundle_path, capture_dir=recheck_dir,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )
    fresh_provider = load(recheck_dir, "provider-object.json")
    fresh_access = load(recheck_dir, "access-policy.json")
    fresh_restore = load(recheck_dir, "restore.json")
    bucket, key, version_id = (original_provider.get("bucket"), original_provider.get("key"),
                               original_provider.get("version_id"))
    original_arn = original_provider.get("caller_identity", {}).get("Arn")
    fresh_arn = fresh_provider.get("caller_identity", {}).get("Arn")
    if not isinstance(bucket, str) or not isinstance(key, str) or not isinstance(version_id, str):
        raise CaptureError("original capture does not name one exact S3 object version")
    if not isinstance(original_arn, str) or not isinstance(fresh_arn, str) or original_arn == fresh_arn:
        raise CaptureError("provider recheck must use a distinct caller ARN from the original capture")

    def without_query_time(value: dict[str, Any], *, identity: bool = False) -> dict[str, Any]:
        result = {name: item for name, item in value.items() if name != "queried_utc"}
        if identity:
            result.pop("caller_identity", None)
        return result

    if (without_query_time(original_provider, identity=True)
            != without_query_time(fresh_provider, identity=True)):
        raise CaptureError("independent provider recheck observed different object protection or KMS state")
    if without_query_time(original_access) != without_query_time(fresh_access):
        raise CaptureError("independent provider recheck observed different public-access policy")
    if (original_restore.get("bucket") != fresh_restore.get("bucket")
            or original_restore.get("key") != fresh_restore.get("key")
            or original_restore.get("version_id") != fresh_restore.get("version_id")
            or original_restore.get("retrieved_bundle_sha256") != fresh_restore.get("retrieved_bundle_sha256")
            or original_restore.get("retrieved_bundle_size_bytes") != fresh_restore.get("retrieved_bundle_size_bytes")):
        raise CaptureError("independent provider recheck restored different object bytes or version")
    report = {
        "schema_version": 1, "decision": "READY_FOR_INDEPENDENT_PROVIDER_RECHECK",
        "provider": "aws-s3", "bucket": bucket, "key": key, "version_id": version_id,
        "source_bundle_sha256": original_manifest["source_bundle_sha256"],
        "original_caller_arn": original_arn, "recheck_caller_arn": fresh_arn,
        "original_capture_manifest_sha256": hashlib.sha256(
            retention._read_beneath(capture_dir, "capture-manifest.json", "original capture manifest",
                                    MAX_PROVIDER_RESPONSE_BYTES)
        ).hexdigest(),
        "distinct_caller_principal_claimed": True, "object_protection_matches": True,
        "public_access_policy_matches": True, "retrieved_bundle_matches": True,
        "recheck_capture_manifest_sha256": hashlib.sha256(
            retention._read_beneath(recheck_dir, "capture-manifest.json", "capture manifest",
                                    MAX_PROVIDER_RESPONSE_BYTES)
        ).hexdigest(),
        "recheck_capture_offline_decision": fresh_offline_report["decision"],
        "provider_rechecked": True, "provider_responses_authenticated": False,
        "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
        "scope": "second AWS CLI profile capture; distinct caller claim and response consistency only",
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--version-id", required=True)
    parser.add_argument("--minimum-retention-days", type=int, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--preparer-allowed-signers-sha256", required=True)
    parser.add_argument("--reviewer-allowed-signers-sha256", required=True)
    parser.add_argument("--aws-cli", default="aws")
    parser.add_argument("--profile")
    parser.add_argument("--region")
    args = parser.parse_args(argv)
    try:
        result = capture(
            bundle_path=args.bundle, output_dir=args.output_dir, bucket=args.bucket, key=args.key,
            version_id=args.version_id, minimum_retention_days=args.minimum_retention_days,
            preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
            reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
            aws_cli=args.aws_cli, profile=args.profile, region=args.region,
        )
    except (CaptureError, retention.RetentionError, evidence_bundle.BundleError, OSError) as exc:
        print(json.dumps({"decision": "NOT_RUN", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
