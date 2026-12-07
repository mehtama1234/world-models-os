#!/usr/bin/env python3
"""Prepare and verify an operator-declared retention and restore handoff for a trial archive."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any

from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive
from trial_evidence_archive import MAX_ARCHIVE_BYTES, _pairs, _serialize, verify_archive

SCHEMA = "worldos-trial-archive-retention/v1"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,255}$")
EVIDENCE_KINDS = {"provider_object_capture", "access_policy_capture", "restore_capture"}
MAX_EVIDENCE_BYTES = 16 * 1024 * 1024
MAX_EVIDENCE_TOTAL = 48 * 1024 * 1024


class RetentionError(ValueError):
    """The trial archive retention handoff is incomplete, unsafe, or inconsistent."""


def _json(raw: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=lambda item: (_ for _ in ()).throw(RetentionError(item)))
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise RetentionError(f"{label} must be unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise RetentionError(f"{label} must be a JSON object")
    return value


def _parse_time(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise RetentionError(f"{label} must be a UTC timestamp ending in Z")
    try:
        result = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise RetentionError(f"{label} must be a valid UTC timestamp") from exc
    if result.utcoffset() != timedelta(0):
        raise RetentionError(f"{label} must be UTC")
    return result


def _trust(expected: dict[str, str]) -> dict[str, str]:
    required = {"auditor_principal", "auditor_policy_sha256", "seal_principal", "seal_policy_sha256"}
    if set(expected) != required:
        raise RetentionError("caller must provide all four external trial archive trust pins")
    for key in ("auditor_principal", "seal_principal"):
        value = expected[key]
        if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
            raise RetentionError(f"{key} is not a valid principal")
    for key in ("auditor_policy_sha256", "seal_policy_sha256"):
        if not isinstance(expected[key], str) or not SHA256_RE.fullmatch(expected[key]):
            raise RetentionError(f"{key} must be a lowercase SHA-256 digest")
    return dict(expected)


def _verify_archive(path: Path, trust: dict[str, str]) -> tuple[dict[str, Any], bytes]:
    raw = read_bounded_regular_file(path, MAX_ARCHIVE_BYTES, "trial evidence archive")
    report = verify_archive(
        path,
        expected_auditor_principal=trust["auditor_principal"],
        expected_auditor_policy_sha256=trust["auditor_policy_sha256"],
        expected_seal_principal=trust["seal_principal"],
        expected_seal_policy_sha256=trust["seal_policy_sha256"],
    )
    if report.get("archive_sha256") != hashlib.sha256(raw).hexdigest():
        raise RetentionError("trial archive changed between bounded capture and signature replay")
    return report, raw


def initialize_record(archive_path: Path, output_path: Path, *, trust: dict[str, str]) -> dict[str, Any]:
    trust = _trust(trust)
    report, raw = _verify_archive(archive_path, trust)
    template_path = Path(__file__).with_name("trial-archive-retention-record.template.json")
    record = _json(read_bounded_regular_file(template_path, MAX_EVIDENCE_BYTES, "trial archive retention template"),
                   "trial archive retention template")
    if record.get("schema") != SCHEMA or record.get("decision") != "NOT_RUN":
        raise RetentionError("trial archive retention template is invalid")
    digest = hashlib.sha256(raw).hexdigest()
    record["archive_source"].update({"sha256": digest, "size_bytes": len(raw),
                                     "study_ref": report["study_ref"], **trust})
    record["destination"].update({"sha256": digest, "size_bytes": len(raw)})
    write_private_file_exclusive(output_path, _serialize(record), "trial archive retention record")
    return record


def _read_evidence(record: dict[str, Any], evidence_root: Path) -> tuple[dict[str, str], int]:
    info = evidence_root.lstat()
    if not evidence_root.is_dir() or evidence_root.is_symlink() or info.st_mode & 0o077:
        raise RetentionError("evidence root must be a real private mode-0700 directory")
    rows = record.get("evidence")
    if not isinstance(rows, list):
        raise RetentionError("evidence must be an array")
    seen: set[str] = set()
    output: dict[str, str] = {}
    total = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"kind", "path", "sha256"}:
            raise RetentionError("each evidence row must contain exactly kind, path, and sha256")
        kind, relative, expected = row["kind"], row["path"], row["sha256"]
        if not isinstance(kind, str) or kind not in EVIDENCE_KINDS or kind in seen:
            raise RetentionError("evidence kinds must be recognized and unique")
        if (not isinstance(relative, str) or "\\" in relative or PurePosixPath(relative).is_absolute()
                or any(part in {"", ".", ".."} for part in relative.split("/"))):
            raise RetentionError("evidence paths must be safe relative POSIX paths")
        if not isinstance(expected, str) or not SHA256_RE.fullmatch(expected):
            raise RetentionError("evidence sha256 must be a lowercase SHA-256 digest")
        raw = read_bounded_regular_file(evidence_root / relative, MAX_EVIDENCE_BYTES, "retention capture")
        total += len(raw)
        if total > MAX_EVIDENCE_TOTAL:
            raise RetentionError("staged retention captures exceed the total size limit")
        if hashlib.sha256(raw).hexdigest() != expected:
            raise RetentionError(f"retention evidence digest mismatch: {relative}")
        seen.add(kind)
        output[kind] = expected
    return output, total


def verify_record(archive_path: Path, restored_archive_path: Path, record_path: Path,
                  evidence_root: Path, *, trust: dict[str, str]) -> dict[str, Any]:
    trust = _trust(trust)
    original_report, original = _verify_archive(archive_path, trust)
    restored_report, restored = _verify_archive(restored_archive_path, trust)
    original_digest = hashlib.sha256(original).hexdigest()
    restored_digest = hashlib.sha256(restored).hexdigest()
    if original != restored or restored_report.get("archive_manifest_sha256") != original_report.get("archive_manifest_sha256"):
        raise RetentionError("retrieved archive does not exactly match and replay as the source archive")
    raw_record = read_bounded_regular_file(record_path, MAX_EVIDENCE_BYTES, "trial archive retention record")
    record = _json(raw_record, "trial archive retention record")
    exact = {"schema", "decision", "archive_source", "destination", "protection", "policy", "restore", "operator", "evidence"}
    if set(record) != exact or record.get("schema") != SCHEMA or record.get("decision") != "NOT_RUN":
        raise RetentionError("retention record must use schema v1 and preserve decision NOT_RUN")
    source = record["archive_source"]
    source_expected = {"sha256": original_digest, "size_bytes": len(original),
                      "study_ref": original_report["study_ref"], **trust}
    if source != source_expected:
        raise RetentionError("archive_source does not bind the exact verified archive and caller trust pins")

    dest, protection, policy, restore, operator = (record[name] for name in ("destination", "protection", "policy", "restore", "operator"))
    shapes = (
        (dest, {"provider_ref", "object_ref", "version_ref", "sha256", "size_bytes"}, "destination"),
        (protection, {"server_side_encrypted", "versioning_enabled", "lock_mode", "retain_until_utc"}, "protection"),
        (policy, {"minimum_retention_days", "access_policy_ref"}, "policy"),
        (restore, {"target_ref", "started_utc", "completed_utc", "retrieved_sha256"}, "restore"),
        (operator, {"principal", "observed_utc"}, "operator"),
    )
    for value, keys, label in shapes:
        if not isinstance(value, dict) or set(value) != keys:
            raise RetentionError(f"{label} fields do not match schema v1")

    missing: list[str] = []
    for label, value in (("provider_ref", dest["provider_ref"]), ("object_ref", dest["object_ref"]),
                         ("version_ref", dest["version_ref"]), ("access_policy_ref", policy["access_policy_ref"]),
                         ("operator.principal", operator["principal"]), ("restore.target_ref", restore["target_ref"])):
        if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
            missing.append(label)
    if dest["sha256"] != original_digest or dest["size_bytes"] != len(original):
        raise RetentionError("destination digest and size must match the exact source archive")
    if protection["server_side_encrypted"] is not True or protection["versioning_enabled"] is not True:
        missing.append("declared encryption/versioning")
    if protection["lock_mode"] not in {"COMPLIANCE", "GOVERNANCE"}:
        missing.append("protection.lock_mode")
    min_days = policy["minimum_retention_days"]
    if type(min_days) is not int or not 30 <= min_days <= 36500:
        missing.append("policy.minimum_retention_days")
    if restore["retrieved_sha256"] is None:
        missing.append("restore.retrieved_sha256")
    elif restore["retrieved_sha256"] != restored_digest:
        raise RetentionError("restore.retrieved_sha256 does not match the verified restored archive")
    if restore["started_utc"] is None:
        missing.append("restore.started_utc")
    if restore["completed_utc"] is None:
        missing.append("restore.completed_utc")
    if operator["observed_utc"] is None:
        missing.append("operator.observed_utc")

    if operator["observed_utc"] is not None:
        observed = _parse_time(operator["observed_utc"], "operator.observed_utc")
        retain = protection["retain_until_utc"]
        if retain is None:
            missing.append("protection.retain_until_utc")
        elif type(min_days) is int and 30 <= min_days <= 36500:
            if _parse_time(retain, "protection.retain_until_utc") < observed + timedelta(days=min_days):
                raise RetentionError("declared retain-until is shorter than the minimum retention period")
    else:
        observed = None
    if restore["started_utc"] is not None and restore["completed_utc"] is not None:
        started = _parse_time(restore["started_utc"], "restore.started_utc")
        completed = _parse_time(restore["completed_utc"], "restore.completed_utc")
        if completed < started:
            raise RetentionError("restore completion precedes its start")

    captures, _ = _read_evidence(record, evidence_root)
    missing.extend(f"evidence.{kind}" for kind in sorted(EVIDENCE_KINDS - set(captures)))
    ready = not missing
    return {
        "schema": "worldos-trial-archive-retention-verification/v1",
        "decision": "READY_FOR_INDEPENDENT_REVIEW" if ready else "NOT_RUN",
        "study_ref": original_report["study_ref"],
        "archive_sha256": original_digest,
        "archive_size_bytes": len(original),
        "restore_sha256": restored_digest,
        "capture_count": len(captures),
        "missing": sorted(set(missing)),
        "assertions_authenticated": False,
        "offhost_retention_verified": False,
        "provider_authenticity_verified": False,
        "reviewer_identity_verified": False,
        "scope": "READY_FOR_INDEPENDENT_REVIEW means supplied declarations, capture bytes, and exact restored archive are internally linked. It does not prove provider responses, object-version immutability, encryption, access controls, off-host custody, operator or reviewer identity, qualification, or the truth/representativeness of field outcomes.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initialize", action="store_true")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--restored-archive", type=Path)
    parser.add_argument("--evidence-root", type=Path)
    parser.add_argument("--report-out", type=Path)
    parser.add_argument("--auditor-principal", required=True)
    parser.add_argument("--auditor-policy-sha256", required=True)
    parser.add_argument("--seal-principal", required=True)
    parser.add_argument("--seal-policy-sha256", required=True)
    args = parser.parse_args(argv)
    trust = {"auditor_principal": args.auditor_principal,
             "auditor_policy_sha256": args.auditor_policy_sha256,
             "seal_principal": args.seal_principal,
             "seal_policy_sha256": args.seal_policy_sha256}
    try:
        if args.initialize:
            if args.restored_archive or args.evidence_root or args.report_out:
                raise RetentionError("initialization accepts only --archive, --record, and trust pins")
            result = initialize_record(args.archive, args.record, trust=trust)
        else:
            if not args.restored_archive or not args.evidence_root:
                raise RetentionError("verification requires --restored-archive and --evidence-root")
            result = verify_record(args.archive, args.restored_archive, args.record, args.evidence_root, trust=trust)
            if args.report_out:
                write_private_file_exclusive(args.report_out, _serialize(result), "trial archive retention report")
        sys.stdout.buffer.write(_serialize(result))
        return 0 if args.initialize or result["decision"] == "READY_FOR_INDEPENDENT_REVIEW" else 2
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: trial archive retention verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
