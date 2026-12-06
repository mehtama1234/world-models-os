#!/usr/bin/env python3
"""Bind an economics evidence bundle to an operator-supplied retention and restore record."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
import re
import stat
import sys
from typing import Any

import evidence_bundle

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_RECORD_BYTES = 1024 * 1024
MAX_EVIDENCE_BYTES = 20 * 1024 * 1024
MAX_EVIDENCE_TOTAL = 60 * 1024 * 1024
EVIDENCE_KINDS = {"provider_object_capture", "access_policy_capture", "restore_capture"}


class RetentionError(ValueError):
    """The retention record or staged evidence is incomplete or inconsistent."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RetentionError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_regular(path: Path, label: str, limit: int) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise RetentionError("platform does not support no-follow evidence reads")
    try:
        fd = os.open(path, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise RetentionError(f"{label} must be a regular non-symlink file") from exc
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_size > limit
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise RetentionError(f"{label} must be a private regular file no larger than {limit} bytes")
        chunks: list[bytes] = []
        size = 0
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            while chunk := stream.read(min(1024 * 1024, limit + 1 - size)):
                size += len(chunk)
                if size > limit:
                    raise RetentionError(f"{label} exceeds its byte limit")
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if fd >= 0:
            os.close(fd)


def _read_beneath(root: Path, relative: str, label: str, limit: int) -> bytes:
    """Read a private evidence file through pinned, no-follow directory descriptors."""
    if (not isinstance(relative, str) or not relative or relative.startswith("/")
            or "\\" in relative or any(part in {"", ".", ".."} for part in relative.split("/"))):
        raise RetentionError("evidence path must be a safe relative POSIX path")
    nofollow = getattr(os, "O_NOFOLLOW", None)
    directory = getattr(os, "O_DIRECTORY", None)
    if nofollow is None or directory is None or os.open not in os.supports_dir_fd:
        raise RetentionError("platform does not support race-safe evidence path verification")
    root_fd = file_fd = -1
    try:
        root_fd = os.open(root, os.O_RDONLY | directory | nofollow)
        root_info = os.fstat(root_fd)
        if (not stat.S_ISDIR(root_info.st_mode) or stat.S_IMODE(root_info.st_mode) & 0o077):
            raise RetentionError("evidence root must be a real private mode-0700 directory")
        parts = relative.split("/")
        for part in parts[:-1]:
            child_fd = os.open(part, os.O_RDONLY | directory | nofollow, dir_fd=root_fd)
            os.close(root_fd)
            root_fd = child_fd
        file_fd = os.open(parts[-1], os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0),
                          dir_fd=root_fd)
        before = os.fstat(file_fd)
        if not stat.S_ISREG(before.st_mode) or stat.S_IMODE(before.st_mode) & 0o077:
            raise RetentionError(f"{label} must be a private regular file")
        content = bytearray()
        while chunk := os.read(file_fd, min(1024 * 1024, limit + 1 - len(content))):
            content.extend(chunk)
            if len(content) > limit:
                raise RetentionError(f"{label} exceeds its byte limit")
        after = os.fstat(file_fd)
        identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if identity_before != identity_after or len(content) != before.st_size:
            raise RetentionError(f"{label} changed while being read")
        return bytes(content)
    except OSError as exc:
        raise RetentionError(f"cannot safely read {label}; symlinks and unsafe paths are rejected") from exc
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        if root_fd >= 0:
            os.close(root_fd)


def _decode_record(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=lambda token: (_ for _ in ()).throw(RetentionError(token)))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise RetentionError("retention record must be bounded, unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise RetentionError("retention record must be a JSON object")
    return value


def _read_record(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = _read_regular(path, "retention record", MAX_RECORD_BYTES)
    return _decode_record(raw), raw


def _write_private_exclusive(path: Path, raw: bytes) -> None:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise RetentionError("platform does not support race-safe output creation")
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode)
            or stat.S_IMODE(parent.st_mode) & 0o077):
        raise RetentionError("output directory must be a real private mode-0700 directory")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o600)
    except OSError as exc:
        raise RetentionError("output path must be new and must not be a symlink") from exc
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _utc(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise RetentionError(f"{label} must be an RFC 3339 UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise RetentionError(f"{label} must be an RFC 3339 UTC timestamp ending in Z") from exc
    if parsed.utcoffset() != timedelta(0):
        raise RetentionError(f"{label} must be UTC")
    return parsed


def initialize_record(bundle_path: Path, output_path: Path, *,
                      preparer_allowed_signers_sha256: str,
                      reviewer_allowed_signers_sha256: str) -> dict[str, Any]:
    verified = evidence_bundle.verify_bundle(
        bundle_path,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )
    template_path = Path(__file__).with_name("retention-record.template.json")
    try:
        record = json.loads(template_path.read_text(encoding="utf-8"), object_pairs_hook=_pairs)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RetentionError("retention record template is unavailable or invalid") from exc
    if not isinstance(record, dict) or record.get("schema_version") != 2:
        raise RetentionError("retention record template has an unsupported schema")
    record["bundle"] = {
        "sha256": verified["bundle_sha256"],
        "size_bytes": verified["bundle_size_bytes"],
        "packet_sha256": verified["packet_sha256"],
        "measurement_status": verified["measurement_status"],
        "review_outcome": verified["review_outcome"],
    }
    raw = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("utf-8")
    _write_private_exclusive(output_path, raw)
    return record


def _validate_evidence(rows: Any, root: Path) -> tuple[list[dict[str, str]], list[str]]:
    if not isinstance(rows, list):
        raise RetentionError("evidence must be an array")
    kinds: set[str] = set()
    normalized: list[dict[str, str]] = []
    total = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"kind", "path", "sha256"}:
            raise RetentionError("each evidence entry must contain exactly kind, path, and sha256")
        kind, relative, digest = row["kind"], row["path"], row["sha256"]
        if not isinstance(kind, str) or kind not in EVIDENCE_KINDS or kind in kinds:
            raise RetentionError("evidence kind is unsupported or duplicated")
        if (not isinstance(relative, str) or not relative or "\\" in relative
                or PurePosixPath(relative).is_absolute()
                or any(part in {"", ".", ".."} for part in PurePosixPath(relative).parts)):
            raise RetentionError("evidence path must be a safe relative POSIX path")
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise RetentionError("evidence sha256 must be a lowercase SHA-256 digest")
        raw = _read_beneath(root, relative, f"evidence {relative}", MAX_EVIDENCE_BYTES)
        total += len(raw)
        if total > MAX_EVIDENCE_TOTAL:
            raise RetentionError("staged evidence exceeds the 60 MiB total limit")
        if hashlib.sha256(raw).hexdigest() != digest:
            raise RetentionError(f"evidence digest mismatch: {relative}")
        kinds.add(kind)
        normalized.append({"kind": kind, "path": relative, "sha256": digest})
    return normalized, sorted(EVIDENCE_KINDS - kinds)


def verify_record(bundle_path: Path, record_path: Path, evidence_root: Path,
                  restored_bundle_path: Path | None = None, *,
                  preparer_allowed_signers_sha256: str,
                  reviewer_allowed_signers_sha256: str,
                  now: datetime | None = None) -> dict[str, Any]:
    bundle = evidence_bundle.verify_bundle(
        bundle_path,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
    )
    record, record_bytes = _read_record(record_path)
    top_fields = {"schema_version", "decision", "bundle", "object", "protection",
                  "policy", "restore", "operator", "evidence", "assertions_authenticated", "provider_queried"}
    if set(record) != top_fields or record.get("schema_version") != 2 or type(record.get("schema_version")) is not int:
        raise RetentionError("retention record fields do not match schema version 2")
    if record.get("decision") != "NOT_RUN" or record.get("assertions_authenticated") is not False or record.get("provider_queried") is not False:
        raise RetentionError("input record must preserve NOT_RUN and unauthenticated provider scope")
    expected_bundle = {"sha256": bundle["bundle_sha256"], "size_bytes": bundle["bundle_size_bytes"],
                       "packet_sha256": bundle["packet_sha256"],
                       "measurement_status": bundle["measurement_status"],
                       "review_outcome": bundle["review_outcome"]}
    if record.get("bundle") != expected_bundle:
        raise RetentionError("record bundle binding does not match the verified archive")

    obj, protection, policy, restore, operator = (record.get("object"), record.get("protection"),
                                                  record.get("policy"), record.get("restore"),
                                                  record.get("operator"))
    shapes = (
        (obj, {"provider_ref", "object_ref", "version_id", "sha256", "size_bytes"}, "object"),
        (protection, {"server_side_encrypted", "versioning_enabled", "lock_mode", "retain_until_utc", "observed_utc"}, "protection"),
        (policy, {"minimum_retention_days", "access_policy_ref"}, "policy"),
        (restore, {"target_ref", "retrieved_bundle_sha256", "started_utc", "completed_utc"}, "restore"),
        (operator, {"principal", "observed_utc"}, "operator"),
    )
    for value, fields, label in shapes:
        if not isinstance(value, dict) or set(value) != fields:
            raise RetentionError(f"{label} fields do not match schema version 1")
    missing: list[str] = []
    if not isinstance(operator["principal"], str) or not operator["principal"].strip():
        missing.append("operator.principal")
    operator_observed = None
    if operator["observed_utc"] is None:
        missing.append("operator.observed_utc")
    else:
        operator_observed = _utc(operator["observed_utc"], "operator.observed_utc")
    for field in ("provider_ref", "object_ref", "version_id"):
        if not isinstance(obj[field], str) or not obj[field].strip():
            missing.append(f"object.{field}")
    if obj["sha256"] is None:
        missing.append("object.sha256")
    elif obj["sha256"] != bundle["bundle_sha256"]:
        raise RetentionError("object.sha256 does not match the portable economics bundle")
    if obj["size_bytes"] is None:
        missing.append("object.size_bytes")
    elif type(obj["size_bytes"]) is not int or obj["size_bytes"] != expected_bundle["size_bytes"]:
        raise RetentionError("object.size_bytes does not match the portable economics bundle")

    if protection["server_side_encrypted"] is not True:
        missing.append("protection.server_side_encrypted")
    if protection["versioning_enabled"] is not True:
        missing.append("protection.versioning_enabled")
    try:
        observed = _utc(protection["observed_utc"], "protection.observed_utc")
    except RetentionError:
        observed = None
        missing.append("protection.observed_utc")
    try:
        retain_until = _utc(protection["retain_until_utc"], "protection.retain_until_utc")
    except RetentionError:
        retain_until = None
        missing.append("protection.retain_until_utc")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise RetentionError("verification time must be timezone-aware")
    if observed and observed > current:
        raise RetentionError("retention observation is in the future")
    if operator_observed and operator_observed > current:
        raise RetentionError("operator observation is in the future")
    if not isinstance(protection["lock_mode"], str) or protection["lock_mode"] not in {"COMPLIANCE", "GOVERNANCE"}:
        missing.append("protection.lock_mode")
    if (type(policy["minimum_retention_days"]) is not int
            or not 1 <= policy["minimum_retention_days"] <= 36_500):
        missing.append("policy.minimum_retention_days")
        minimum_days = None
    else:
        minimum_days = policy["minimum_retention_days"]
    if not isinstance(policy["access_policy_ref"], str) or not policy["access_policy_ref"].strip():
        missing.append("policy.access_policy_ref")
    if observed and retain_until and minimum_days is not None and retain_until < observed + timedelta(days=minimum_days):
        raise RetentionError("retain_until_utc is shorter than the declared minimum retention")

    if restore["target_ref"] is None:
        missing.append("restore.target_ref")
    elif not isinstance(restore["target_ref"], str) or not restore["target_ref"].strip():
        raise RetentionError("restore.target_ref must be a non-empty string")
    if restore["retrieved_bundle_sha256"] != bundle["bundle_sha256"]:
        if restore["retrieved_bundle_sha256"] is None:
            missing.append("restore.retrieved_bundle_sha256")
        else:
            raise RetentionError("restore digest does not match the source economics bundle")
    for label in ("started_utc", "completed_utc"):
        if restore[label] is None:
            missing.append(f"restore.{label}")
        else:
            _utc(restore[label], f"restore.{label}")
    if all(restore[field] for field in ("started_utc", "completed_utc")):
        if _utc(restore["completed_utc"], "restore.completed_utc") < _utc(restore["started_utc"], "restore.started_utc"):
            raise RetentionError("restore completion precedes restore start")
    if restored_bundle_path is None:
        missing.append("restore.retrieved_bundle_bytes")
    else:
        restored = evidence_bundle.verify_bundle(
            restored_bundle_path,
            preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
            reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
        )
        if restored["bundle_sha256"] != bundle["bundle_sha256"]:
            raise RetentionError("retrieved bundle bytes differ from the source economics bundle")

    evidence, missing_kinds = _validate_evidence(record.get("evidence"), evidence_root)
    missing.extend(f"evidence.{kind}" for kind in missing_kinds)
    if retain_until and retain_until <= current:
        raise RetentionError("retention period has expired at verification time")
    missing = sorted(set(missing))
    return {
        "schema_version": 2,
        "decision": "NOT_RUN" if missing else "READY_FOR_INDEPENDENT_REVIEW",
        "record_sha256": hashlib.sha256(record_bytes).hexdigest(),
        "bundle_sha256": bundle["bundle_sha256"],
        "bundle_size_bytes": expected_bundle["size_bytes"],
        "object_version_id": obj["version_id"],
        "operator_principal": operator["principal"],
        "operator_observed_utc": operator["observed_utc"],
        "preparer_key_fingerprint": bundle["preparer_key_fingerprint"],
        "packet_reviewer_key_fingerprint": bundle["packet_reviewer_key_fingerprint"],
        "retention_lock_mode": protection["lock_mode"],
        "minimum_retention_days": minimum_days,
        "missing": missing,
        "evidence": evidence,
        "provider_queried": False,
        "assertions_authenticated": False,
        "offhost_retention_verified": False,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "scope": "operator-declared retention and retrieved-byte consistency only",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--bundle", type=Path, required=True)
    init.add_argument("--record-out", type=Path, required=True)
    init.add_argument("--preparer-allowed-signers-sha256", required=True)
    init.add_argument("--reviewer-allowed-signers-sha256", required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--bundle", type=Path, required=True)
    verify.add_argument("--restored-bundle", type=Path)
    verify.add_argument("--record", type=Path, required=True)
    verify.add_argument("--evidence-root", type=Path, required=True)
    verify.add_argument("--preparer-allowed-signers-sha256", required=True)
    verify.add_argument("--reviewer-allowed-signers-sha256", required=True)
    verify.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            result = initialize_record(args.bundle, args.record_out,
                                       preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                                       reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256)
            output = {"decision": result["decision"], "bundle": result["bundle"]}
        else:
            result = verify_record(args.bundle, args.record, args.evidence_root, args.restored_bundle,
                                   preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                                   reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256)
            raw = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode("utf-8")
            _write_private_exclusive(args.report_out, raw)
            output = result
        print(json.dumps(output, sort_keys=True))
    except (OSError, ValueError) as exc:
        print(json.dumps({"decision": "HOLD", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
