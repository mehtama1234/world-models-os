#!/usr/bin/env python3
"""Bind portable monitoring evidence to an operator-declared retained object and restore."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from monitoring_evidence_bundle import BundleError, verify_bundle  # noqa: E402

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_FIELDS = {
    "repository", "source_commit", "source_workflow_run_id", "verification_workflow_run_id",
    "github_artifact_id", "github_artifact_archive_sha256", "github_artifact_expires_at",
    "bundle_sha256", "bundle_size_bytes",
}
EVIDENCE_KINDS = {"provider_object_capture", "access_policy_capture", "restore_capture"}
MAX_EVIDENCE_FILE = 20 * 1024 * 1024
MAX_EVIDENCE_TOTAL = 100 * 1024 * 1024


class RetentionError(ValueError):
    """The operator retention packet is malformed or inconsistent with its bundle."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RetentionError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_EVIDENCE_FILE:
        raise RetentionError("record must be a regular file no larger than 20 MiB")
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(RetentionError(item)))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RetentionError("record must be unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise RetentionError("record must be a JSON object")
    return value


def _utc(value: Any, label: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.endswith("Z"):
        raise RetentionError(f"{label} must be a UTC RFC 3339 timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise RetentionError(f"{label} must be a UTC RFC 3339 timestamp ending in Z") from exc
    if parsed.utcoffset() != timedelta(0):
        raise RetentionError(f"{label} must be UTC")
    return parsed


def initialize_record(bundle_path: Path, output_path: Path) -> dict[str, Any]:
    verified = verify_bundle(bundle_path)
    template_path = Path(__file__).with_name("monitoring-evidence-retention-record.template.json")
    record = _read_json(template_path)
    record["bundle_source"] = {
        name: verified[name] for name in SOURCE_FIELDS - {"bundle_size_bytes"}
    }
    record["bundle_source"]["bundle_size_bytes"] = bundle_path.stat().st_size
    parent = output_path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) & 0o077):
        raise RetentionError("record output directory must be a real mode-0700 directory")
    raw = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("utf-8")
    fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
    return record


def _validate_evidence(rows: Any, root: Path) -> tuple[list[dict[str, str]], list[str]]:
    if not isinstance(rows, list):
        raise RetentionError("evidence must be an array")
    root_stat = root.lstat()
    if (not stat.S_ISDIR(root_stat.st_mode) or stat.S_ISLNK(root_stat.st_mode)
            or stat.S_IMODE(root_stat.st_mode) & 0o077):
        raise RetentionError("evidence root must be a private mode-0700 directory")
    total = 0
    kinds: set[str] = set()
    normalized: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"kind", "path", "sha256"}:
            raise RetentionError("each evidence entry must contain exactly kind, path, and sha256")
        kind, relative, expected = row["kind"], row["path"], row["sha256"]
        if not isinstance(kind, str) or kind not in EVIDENCE_KINDS:
            raise RetentionError("evidence kind is unsupported")
        if kind in kinds:
            raise RetentionError(f"duplicate evidence kind: {kind}")
        if (not isinstance(relative, str) or not relative or "\\" in relative
                or PurePosixPath(relative).is_absolute()
                or any(part in {"", ".", ".."} for part in PurePosixPath(relative).parts)):
            raise RetentionError("evidence path must be a safe relative POSIX path")
        if not isinstance(expected, str) or not SHA256_RE.fullmatch(expected):
            raise RetentionError("evidence sha256 must be a lowercase SHA-256 digest")
        target = root.joinpath(*PurePosixPath(relative).parts)
        current = root
        for part in PurePosixPath(relative).parts:
            current = current / part
            if current.is_symlink():
                raise RetentionError("evidence paths cannot traverse symlinks")
        if not target.is_file() or target.stat().st_size > MAX_EVIDENCE_FILE:
            raise RetentionError("each evidence file must be regular and no larger than 20 MiB")
        raw = target.read_bytes()
        total += len(raw)
        if total > MAX_EVIDENCE_TOTAL:
            raise RetentionError("total staged evidence exceeds 100 MiB")
        if hashlib.sha256(raw).hexdigest() != expected:
            raise RetentionError(f"evidence digest mismatch: {relative}")
        kinds.add(kind)
        normalized.append({"kind": kind, "path": relative, "sha256": expected})
    missing = sorted(EVIDENCE_KINDS - kinds)
    return normalized, missing


def verify_record(bundle_path: Path, record_path: Path, evidence_root: Path,
                  restored_bundle_path: Path | None = None) -> dict[str, Any]:
    bundle_report = verify_bundle(bundle_path)
    restored_digest: str | None = None
    if restored_bundle_path is None:
        restored_report = None
    else:
        restored_report = verify_bundle(restored_bundle_path)
        restored_digest = hashlib.sha256(restored_bundle_path.read_bytes()).hexdigest()
        for name in SOURCE_FIELDS - {"bundle_size_bytes"}:
            if restored_report.get(name) != bundle_report.get(name):
                raise RetentionError(f"restored bundle {name} differs from the source bundle")
        if restored_digest != bundle_report["bundle_sha256"]:
            raise RetentionError("retrieved bundle bytes do not match the source bundle")
    record = _read_json(record_path)
    if set(record) != {"schema_version", "decision", "bundle_source", "object", "protection",
                       "policy", "restore", "operator", "evidence"}:
        raise RetentionError("record fields do not match schema version 1")
    if type(record.get("schema_version")) is not int or record.get("schema_version") != 1 or record.get("decision") != "NOT_RUN":
        raise RetentionError("schema_version must be 1 and the record decision must stay NOT_RUN")
    expected_source = {name: bundle_report[name] for name in SOURCE_FIELDS - {"bundle_size_bytes"}}
    expected_source["bundle_size_bytes"] = bundle_path.stat().st_size
    source = record.get("bundle_source")
    if not isinstance(source, dict) or set(source) != SOURCE_FIELDS:
        raise RetentionError("bundle_source fields do not match schema version 1")
    missing: list[str] = []
    for name, expected in expected_source.items():
        actual = source[name]
        if actual is None:
            missing.append(f"bundle_source.{name}")
        elif actual != expected:
            raise RetentionError(f"bundle_source.{name} does not match the verified evidence bundle")

    obj = record.get("object")
    protection = record.get("protection")
    policy = record.get("policy")
    restore = record.get("restore")
    operator = record.get("operator")
    if not isinstance(obj, dict) or set(obj) != {"provider_ref", "object_ref", "version_id", "sha256", "size_bytes"}:
        raise RetentionError("object fields do not match schema version 1")
    if not isinstance(protection, dict) or set(protection) != {
        "server_side_encrypted", "versioning_enabled", "lock_mode", "retain_until_utc"
    }:
        raise RetentionError("protection fields do not match schema version 1")
    if not isinstance(policy, dict) or set(policy) != {"minimum_retention_days", "access_policy_ref"}:
        raise RetentionError("policy fields do not match schema version 1")
    if not isinstance(restore, dict) or set(restore) != {
        "target_ref", "retrieved_bundle_sha256", "started_utc", "completed_utc"
    }:
        raise RetentionError("restore fields do not match schema version 1")
    if not isinstance(operator, dict) or set(operator) != {"principal", "observed_utc"}:
        raise RetentionError("operator fields do not match schema version 1")

    for name in ("provider_ref", "object_ref", "version_id"):
        if not isinstance(obj[name], str) or not obj[name].strip():
            missing.append(f"object.{name}")
    if obj["sha256"] is None:
        missing.append("object.sha256")
    elif obj["sha256"] != bundle_report["bundle_sha256"]:
        raise RetentionError("object.sha256 does not match the portable evidence bundle")
    if obj["size_bytes"] is None:
        missing.append("object.size_bytes")
    elif type(obj["size_bytes"]) is not int or obj["size_bytes"] != expected_source["bundle_size_bytes"]:
        raise RetentionError("object.size_bytes does not match the portable evidence bundle")

    if protection["server_side_encrypted"] is not True:
        missing.append("protection.server_side_encrypted")
    if protection["versioning_enabled"] is not True:
        missing.append("protection.versioning_enabled")
    if not isinstance(protection["lock_mode"], str) or protection["lock_mode"] not in {"GOVERNANCE", "COMPLIANCE"}:
        missing.append("protection.lock_mode")
    retain_until = _utc(protection["retain_until_utc"], "protection.retain_until_utc")
    if retain_until is None:
        missing.append("protection.retain_until_utc")
    minimum_days = policy["minimum_retention_days"]
    if minimum_days is None:
        missing.append("policy.minimum_retention_days")
    elif type(minimum_days) is not int or minimum_days < 1:
        raise RetentionError("policy.minimum_retention_days must be a positive integer")
    observed = _utc(operator["observed_utc"], "operator.observed_utc")
    if observed is None:
        missing.append("operator.observed_utc")
    else:
        now = datetime.now(timezone.utc)
        if observed > now + timedelta(minutes=1):
            raise RetentionError("operator.observed_utc cannot be in the future")
        if retain_until is not None and retain_until <= now:
            raise RetentionError("protection.retained_until has already expired")
        if retain_until and type(minimum_days) is int and retain_until < observed + timedelta(days=minimum_days):
            raise RetentionError("protection.retained_until is shorter than the declared minimum from observation")
    for field in ("access_policy_ref",):
        if not isinstance(policy[field], str) or not policy[field].strip():
            missing.append(f"policy.{field}")
    for field in ("principal",):
        if not isinstance(operator[field], str) or not operator[field].strip():
            missing.append(f"operator.{field}")

    if not isinstance(restore["target_ref"], str) or not restore["target_ref"].strip():
        missing.append("restore.target_ref")
    if restore["retrieved_bundle_sha256"] is None:
        missing.append("restore.retrieved_bundle_sha256")
    elif restore["retrieved_bundle_sha256"] != restored_digest:
        raise RetentionError("restore.retrieved_bundle_sha256 does not match the verified bundle bytes")
    if restored_report is None:
        missing.append("restore.downloaded_bundle")
    restore_start = _utc(restore["started_utc"], "restore.started_utc")
    restore_end = _utc(restore["completed_utc"], "restore.completed_utc")
    if restore_start is None:
        missing.append("restore.started_utc")
    if restore_end is None:
        missing.append("restore.completed_utc")
    if restore_start and restore_end and restore_end < restore_start:
        raise RetentionError("restore completed_utc precedes started_utc")
    if restore_end and restore_end > datetime.now(timezone.utc) + timedelta(minutes=1):
        raise RetentionError("restore completed_utc cannot be in the future")

    normalized_evidence, missing_kinds = _validate_evidence(record["evidence"], evidence_root)
    missing.extend(f"evidence.{kind}" for kind in missing_kinds)
    if normalized_evidence and not operator["principal"]:
        missing.append("operator.principal")
    decision = "READY_FOR_INDEPENDENT_REVIEW" if not missing else "NOT_RUN"
    return {
        "schema_version": 1,
        "decision": decision,
        "source_commit": bundle_report["source_commit"],
        "repository": bundle_report["repository"],
        "source_workflow_run_id": bundle_report["source_workflow_run_id"],
        "verification_workflow_run_id": bundle_report["verification_workflow_run_id"],
        "github_artifact_id": bundle_report["github_artifact_id"],
        "github_artifact_archive_sha256": bundle_report["github_artifact_archive_sha256"],
        "github_artifact_expires_at": bundle_report["github_artifact_expires_at"],
        "bundle_sha256": bundle_report["bundle_sha256"],
        "missing": sorted(set(missing)),
        "assertions_authenticated": False,
        "production_identity_verified": False,
        "offhost_retention_verified": False,
        "reviewer_identity_verified": False,
        "restore_scope": "packet consistency and local byte-for-byte bundle verification only",
        "evidence": normalized_evidence,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init_parser = commands.add_parser("init")
    init_parser.add_argument("--bundle", type=Path, required=True)
    init_parser.add_argument("--record-out", type=Path, required=True)
    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("--bundle", type=Path, required=True)
    verify_parser.add_argument("--restored-bundle", type=Path, required=True)
    verify_parser.add_argument("--record", type=Path, required=True)
    verify_parser.add_argument("--evidence-root", type=Path, required=True)
    verify_parser.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            record = initialize_record(args.bundle, args.record_out)
            report = {"decision": "NOT_RUN", "record_out": str(args.record_out),
                      "bundle_sha256": record["bundle_source"]["bundle_sha256"],
                      "assertions_authenticated": False, "offhost_retention_verified": False}
        else:
            report = verify_record(args.bundle, args.record, args.evidence_root, args.restored_bundle)
            raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")
            fd = os.open(args.report_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
    except (OSError, ValueError, BundleError) as exc:
        print(f"ERROR: monitoring evidence retention verification failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
