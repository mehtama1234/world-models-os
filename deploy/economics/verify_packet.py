#!/usr/bin/env python3
"""Verify a signed economics packet and its exact source bytes.

The verifier establishes byte integrity and OpenSSH key possession under
operator-supplied signer policies. It does not authenticate source systems,
people, reviewer qualifications, or the truth of billing and issuance claims.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import Any

import reconcile
import cost_source
import reconcile_latency
import latency_freeze
import latency_timestamp

PACKET_NAMESPACE = "worldos-economics-packet-v1"
REVIEW_NAMESPACE = "worldos-economics-review-v1"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
KEY_FINGERPRINT_RE = re.compile(r"SHA256:[A-Za-z0-9+/]+={0,2}")
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
MAX_PACKET_BYTES = 5 * 1024 * 1024
MAX_REVIEW_BYTES = 1024 * 1024
MAX_SIGNATURE_BYTES = 1024 * 1024
MAX_EVIDENCE_FILE_BYTES = 20 * 1024 * 1024
MAX_EVIDENCE_TOTAL_BYTES = 100 * 1024 * 1024


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _read_file(path: Path, label: str, limit: int) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise ValueError("platform does not support race-safe input file verification")
    try:
        fd = os.open(path, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise ValueError(f"{label} must be a regular non-symlink file") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"{label} must be a regular non-symlink file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            chunks: list[bytes] = []
            size = 0
            while True:
                chunk = stream.read(min(1024 * 1024, limit + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError(f"{label} exceeds the {limit} byte limit")
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if fd >= 0:
            os.close(fd)


def _safe_relative_path(value: Any) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value:
        raise ValueError("source artifact path must be a non-empty relative POSIX path")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("source artifact path must be normalized and stay beneath the evidence root")
    return tuple(parts)


def _read_rooted(root: Path, value: Any) -> bytes:
    parts = _safe_relative_path(value)
    nofollow = getattr(os, "O_NOFOLLOW", None)
    directory = getattr(os, "O_DIRECTORY", None)
    if nofollow is None or directory is None:
        raise ValueError("platform does not support race-safe evidence path verification")
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("evidence root must be a directory")
    directory_fd = os.open(root.anchor or "/", os.O_RDONLY | directory)
    file_fd = None
    try:
        for part in root.parts[1:]:
            next_fd = os.open(part, os.O_RDONLY | directory | nofollow, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        for part in parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | directory | nofollow, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(parts[-1], os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0),
                          dir_fd=directory_fd)
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise ValueError("source artifact must be a regular file beneath the evidence root")
        with os.fdopen(file_fd, "rb") as stream:
            file_fd = None
            chunks: list[bytes] = []
            size = 0
            while True:
                chunk = stream.read(min(1024 * 1024, MAX_EVIDENCE_FILE_BYTES + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_EVIDENCE_FILE_BYTES:
                    raise ValueError("source artifact exceeds the 20 MiB limit")
                chunks.append(chunk)
        return b"".join(chunks)
    except OSError as exc:
        raise ValueError("source artifact paths must be regular files without symlinks beneath the evidence root") from exc
    finally:
        os.close(directory_fd)
        if file_fd is not None:
            os.close(file_fd)


def _json_bytes(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise ValueError(f"{label} is not valid bounded, unambiguous JSON") from exc


def _expected_sources(measurement: Any) -> set[tuple[str, str]]:
    if not isinstance(measurement, dict):
        raise ValueError("measurement input must be a JSON object")
    expected: set[tuple[str, str]] = set()
    for group, ref_field, digest_field in (
        ("cost_records", "source_ref", "source_sha256"),
        ("receipts", "evidence_ref", "evidence_sha256"),
        ("cost_records", "allocation_basis_ref", "allocation_basis_sha256"),
        ("latency_records", "source_ref", "source_sha256"),
        ("latency_records", "freeze_ref", "freeze_sha256"),
        ("latency_records", "freeze_signature_ref", "freeze_signature_sha256"),
        ("latency_records", "freeze_policy_ref", "freeze_policy_sha256"),
        ("latency_records", "timestamp_token_ref", "timestamp_token_sha256"),
        ("latency_records", "tsa_certificate_ref", "tsa_certificate_sha256"),
        ("latency_records", "timestamp_request_ref", "timestamp_request_sha256"),
        ("latency_records", "tsa_crl_ref", "tsa_crl_sha256"),
        ("latency_records", "tsa_signer_certificate_ref", "tsa_signer_certificate_sha256"),
    ):
        rows = measurement.get(group, [])
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            ref, digest = row.get(ref_field), row.get(digest_field)
            if ref is None and digest is None:
                continue
            if (not isinstance(ref, str) or not ref.strip()
                    or not isinstance(digest, str) or not SHA256_RE.fullmatch(digest)):
                raise ValueError(f"{group}[{index}] source reference and lowercase SHA-256 must both be present")
            expected.add((ref, digest))
    return expected


def _reconciliation_report_bytes(
    measurement: Any, source_bytes_by_ref: dict[str, bytes], preparer_principal: str | None = None,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Bind deterministic cost and telemetry summaries into one review report."""
    base = reconcile.reconcile(measurement)
    latency_reports = []
    metadata = measurement.get("measurement") if isinstance(measurement, dict) else None
    metadata = metadata if isinstance(metadata, dict) else {}
    rows = measurement.get("latency_records", []) if isinstance(measurement, dict) else []
    if not isinstance(rows, list):
        raise ValueError("latency_records must be an array")
    seen_refs: set[str] = set()
    for index, row in enumerate(rows):
        expected_fields = {
            "source_ref", "source_sha256", "site", "task_family", "verified_setup_id",
            "targets_frozen_utc", "targets", "freeze_ref", "freeze_sha256",
            "freeze_signature_ref", "freeze_signature_sha256", "freeze_policy_ref",
            "freeze_policy_sha256", "freeze_principal",
        }
        timestamp_fields = {"timestamp_token_ref", "timestamp_token_sha256", "tsa_certificate_ref", "tsa_certificate_sha256"}
        request_fields = {"timestamp_request_ref", "timestamp_request_sha256"}
        crl_fields = {"tsa_crl_ref", "tsa_crl_sha256"}
        signer_certificate_fields = {"tsa_signer_certificate_ref", "tsa_signer_certificate_sha256"}
        allowed_row_fields = (expected_fields, expected_fields | timestamp_fields,
                              expected_fields | timestamp_fields | request_fields,
                              expected_fields | timestamp_fields | crl_fields | signer_certificate_fields,
                              expected_fields | timestamp_fields | request_fields | crl_fields | signer_certificate_fields)
        if not isinstance(row, dict) or set(row) not in allowed_row_fields:
            raise ValueError(f"latency_records[{index}] fields do not match the normalized latency reference schema")
        ref = row["source_ref"]
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError(f"latency_records[{index}].source_ref must be non-empty")
        if ref in seen_refs:
            raise ValueError(f"latency_records[{index}].source_ref is duplicated")
        seen_refs.add(ref)
        raw = source_bytes_by_ref.get(ref)
        if raw is None:
            raise ValueError(f"latency_records[{index}] source bytes are missing")
        report = reconcile_latency.reconcile_bytes(raw)
        if report.get("status") == "INVALID":
            raise ValueError(f"latency_records[{index}] source reconciliation failed: {report.get('errors')}")
        if report.get("source_sha256") != row["source_sha256"]:
            raise ValueError(f"latency_records[{index}] source digest does not match exact telemetry bytes")
        staged = {}
        for ref_field, digest_field, label in (
            ("freeze_ref", "freeze_sha256", "freeze record"),
            ("freeze_signature_ref", "freeze_signature_sha256", "freeze signature"),
            ("freeze_policy_ref", "freeze_policy_sha256", "freeze signer policy"),
        ):
            source_ref, declared = row.get(ref_field), row.get(digest_field)
            source_raw = source_bytes_by_ref.get(source_ref) if isinstance(source_ref, str) else None
            if source_raw is None or not isinstance(declared, str) or hashlib.sha256(source_raw).hexdigest() != declared:
                raise ValueError(f"latency_records[{index}] {label} bytes or digest are invalid")
            staged[label] = source_raw
        freeze_report = latency_freeze.verify_freeze_bytes(
            staged["freeze record"], staged["freeze signature"], staged["freeze signer policy"],
            row["freeze_policy_sha256"], row["freeze_principal"],
        )
        timestamp_report = {"decision": "NOT_PROVIDED", "timestamp_signature_verified": False,
                            "message_imprint_matches_freeze": False, "timestamp_precedes_measurement": False}
        if timestamp_fields <= set(row):
            timestamp_sources = {}
            for ref_field, digest_field, label in (
                ("timestamp_token_ref", "timestamp_token_sha256", "RFC 3161 timestamp token"),
                ("tsa_certificate_ref", "tsa_certificate_sha256", "TSA trust certificate"),
            ):
                source_ref, declared = row[ref_field], row[digest_field]
                source_raw = source_bytes_by_ref.get(source_ref) if isinstance(source_ref, str) else None
                if source_raw is None or not isinstance(declared, str) or hashlib.sha256(source_raw).hexdigest() != declared:
                    raise ValueError(f"latency_records[{index}] {label} bytes or digest are invalid")
                timestamp_sources[label] = source_raw
            if crl_fields | signer_certificate_fields <= set(row):
                crl_ref, crl_digest = row["tsa_crl_ref"], row["tsa_crl_sha256"]
                crl_bytes = source_bytes_by_ref.get(crl_ref) if isinstance(crl_ref, str) else None
                if crl_bytes is None or not isinstance(crl_digest, str) or hashlib.sha256(crl_bytes).hexdigest() != crl_digest:
                    raise ValueError(f"latency_records[{index}] TSA CRL bytes or digest are invalid")
                signer_ref, signer_digest = row["tsa_signer_certificate_ref"], row["tsa_signer_certificate_sha256"]
                signer_bytes = source_bytes_by_ref.get(signer_ref) if isinstance(signer_ref, str) else None
                if signer_bytes is None or not isinstance(signer_digest, str) or hashlib.sha256(signer_bytes).hexdigest() != signer_digest:
                    raise ValueError(f"latency_records[{index}] TSA signer certificate bytes or digest are invalid")
            else:
                crl_bytes = crl_digest = signer_bytes = signer_digest = None
            if request_fields <= set(row):
                request_ref, request_digest = row["timestamp_request_ref"], row["timestamp_request_sha256"]
                request_bytes = source_bytes_by_ref.get(request_ref) if isinstance(request_ref, str) else None
                if request_bytes is None or not isinstance(request_digest, str) or hashlib.sha256(request_bytes).hexdigest() != request_digest:
                    raise ValueError(f"latency_records[{index}] RFC 3161 request bytes or digest are invalid")
            else:
                request_bytes = request_digest = None
            timestamp_report = latency_timestamp.verify_timestamp_bytes(
                staged["freeze record"], timestamp_sources["RFC 3161 timestamp token"],
                timestamp_sources["TSA trust certificate"], row["tsa_certificate_sha256"],
                crl_bytes=crl_bytes, crl_sha256=crl_digest,
                tsa_signer_certificate_bytes=signer_bytes, tsa_signer_certificate_sha256=signer_digest,
                request_bytes=request_bytes, request_sha256=request_digest,
            )
        if preparer_principal is not None and row["freeze_principal"] == preparer_principal:
            raise ValueError(f"latency_records[{index}] freeze principal must differ from packet preparer")
        for field in ("measurement_id", "deployment_id", "source_commit", "policy_revision", "start_utc", "end_utc"):
            if freeze_report.get(field) != metadata.get(field):
                raise ValueError(f"latency_records[{index}] signed freeze {field} differs from the frozen measurement")
        for field in ("site", "task_family", "verified_setup_id"):
            if freeze_report.get(field) != row.get(field):
                raise ValueError(f"latency_records[{index}] signed freeze {field} differs from the telemetry scope")
        for field in ("measurement_id", "deployment_id", "source_commit", "policy_revision", "start_utc", "end_utc"):
            if report.get(field) != metadata.get(field):
                raise ValueError(f"latency_records[{index}] {field} differs from the frozen cost measurement")
        for field in ("site", "task_family", "verified_setup_id"):
            if report.get(field) != row.get(field):
                raise ValueError(f"latency_records[{index}] {field} differs from the normalized reference")
        frozen = row.get("targets_frozen_utc")
        start_value = metadata.get("start_utc")
        try:
            frozen_at = datetime.fromisoformat(frozen.replace("Z", "+00:00")) if isinstance(frozen, str) and frozen.endswith("Z") else None
            starts_at = datetime.fromisoformat(start_value.replace("Z", "+00:00")) if isinstance(start_value, str) else None
        except ValueError:
            frozen_at = starts_at = None
        if (frozen_at is None or starts_at is None or frozen_at.utcoffset() is None
                or frozen_at.utcoffset().total_seconds() != 0 or starts_at.utcoffset() is None
                or starts_at.utcoffset().total_seconds() != 0 or frozen_at >= starts_at):
            raise ValueError(f"latency_records[{index}] targets_frozen_utc must precede the measurement start")
        targets = row.get("targets")
        target_fields = {"end_to_end_p95_max_ms", "end_to_end_p99_max_ms", "queue_p95_max_ms"}
        if not isinstance(targets, dict) or set(targets) != target_fields:
            raise ValueError(f"latency_records[{index}].targets must declare p95, p99, and queue p95 limits")
        normalized_targets = {}
        for field in sorted(target_fields):
            try:
                value = Decimal(str(targets[field]))
                if not value.is_finite() or value < 0 or value > Decimal("1000000000"):
                    raise InvalidOperation
                normalized_targets[field] = value
            except (InvalidOperation, ValueError):
                raise ValueError(f"latency_records[{index}].targets.{field} must be a finite non-negative limit") from None
        if (freeze_report["freeze_sha256"] != row["freeze_sha256"]
                or freeze_report["frozen_utc"] != frozen
                or report.get("sample_plan_frozen_utc") != freeze_report["frozen_utc"]
                or freeze_report["target_sha256"] != hashlib.sha256(json.dumps(
                    {key: str(value) for key, value in sorted(normalized_targets.items())},
                    sort_keys=True, separators=(",", ":"),
                ).encode()).hexdigest()
                or freeze_report["planned_sample_ids_sha256"] != report.get("planned_sample_ids_sha256")):
            raise ValueError(f"latency_records[{index}] signed freeze does not match targets, sample plan, or freeze time")
        evaluation = "UNKNOWN"
        if report["status"] == "READY_FOR_REVIEW":
            checks = {
                "end_to_end_p95": Decimal(report["end_to_end_ms"]["p95"]) <= normalized_targets["end_to_end_p95_max_ms"],
                "end_to_end_p99": Decimal(report["end_to_end_ms"]["p99"]) <= normalized_targets["end_to_end_p99_max_ms"],
                "queue_p95": Decimal(report["queue_ms"]["p95"]) <= normalized_targets["queue_p95_max_ms"],
            }
            evaluation = "MEETS_PREDECLARED_TARGETS" if all(checks.values()) else "MISSES_PREDECLARED_TARGETS"
        report["targets_frozen_utc"] = frozen
        report["targets"] = {key: str(value) for key, value in normalized_targets.items()}
        report["target_evaluation"] = evaluation
        report["freeze_report"] = freeze_report
        report["timestamp_report"] = timestamp_report
        latency_reports.append({"source_ref": ref, **report})
    latency_status = (
        "READY_FOR_REVIEW" if latency_reports and all(r["status"] == "READY_FOR_REVIEW" for r in latency_reports)
        else "UNKNOWN"
    )
    decisions = {report["target_evaluation"] for report in latency_reports}
    latency_decision = (
        "NOT_DECLARED" if not latency_reports else
        "UNKNOWN" if latency_status != "READY_FOR_REVIEW" else
        "MISSES_PREDECLARED_TARGETS" if "MISSES_PREDECLARED_TARGETS" in decisions else
        "MEETS_PREDECLARED_TARGETS"
    )
    base["latency_status"] = latency_status
    base["latency_decision"] = latency_decision
    base["latency_measurements"] = latency_reports
    rendered = (json.dumps(base, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return rendered, latency_reports


def _reconcile_bytes(measurement_bytes: bytes) -> tuple[Any, bytes]:
    measurement = _json_bytes(measurement_bytes, "measurement input")
    result = reconcile.reconcile(measurement)
    rendered = (json.dumps(result, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return measurement, rendered


def build_packet(
    measurement_bytes: bytes,
    source_manifest_bytes: bytes,
    evidence_root: Path,
    preparer_principal: str,
) -> tuple[bytes, bytes, bytes]:
    """Build deterministic packet, report, and reviewer assertion template bytes."""
    measurement, _ = _reconcile_bytes(measurement_bytes)
    if len(source_manifest_bytes) > MAX_PACKET_BYTES:
        raise ValueError("source manifest exceeds the 5 MiB limit")
    manifest = _json_bytes(source_manifest_bytes, "source manifest")
    if not isinstance(manifest, dict) or set(manifest) != {"schema_version", "source_artifacts"}:
        raise ValueError("source manifest fields do not match schema version 1")
    if isinstance(manifest["schema_version"], bool) or manifest["schema_version"] != 1:
        raise ValueError("source manifest schema_version must equal integer 1")
    if not isinstance(preparer_principal, str) or not PRINCIPAL_RE.fullmatch(preparer_principal):
        raise ValueError("preparer principal must be a simple allowlist identity")
    items = manifest["source_artifacts"]
    if not isinstance(items, list):
        raise ValueError("source_artifacts must be a list")
    expected = _expected_sources(measurement)
    seen: set[tuple[str, str]] = set()
    source_bytes_by_ref: dict[str, bytes] = {}
    total_bytes = 0
    sources = []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or set(item) != {"source_ref", "path"}:
            raise ValueError(f"source_artifacts[{index}] fields do not match schema version 1")
        ref = item["source_ref"]
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError(f"source_artifacts[{index}].source_ref must be non-empty")
        raw = _read_rooted(evidence_root, item["path"])
        total_bytes += len(raw)
        if total_bytes > MAX_EVIDENCE_TOTAL_BYTES:
            raise ValueError("source artifacts exceed the 100 MiB combined limit")
        digest = hashlib.sha256(raw).hexdigest()
        binding = (ref, digest)
        if binding in seen:
            raise ValueError(f"source_artifacts[{index}] duplicates a source reference and digest")
        seen.add(binding)
        sources.append({"source_ref": ref, "path": item["path"], "sha256": digest})
        source_bytes_by_ref[ref] = raw
    if seen != expected:
        raise ValueError("source manifest must exactly cover cost, allocation, and receipt references and declared hashes")
    metadata = measurement.get("measurement")
    measurement_id = metadata.get("measurement_id") if isinstance(metadata, dict) else None
    for index, row in enumerate(measurement.get("cost_records", [])):
        try:
            allocation_ref = row.get("allocation_basis_ref")
            allocation_raw = source_bytes_by_ref.get(allocation_ref) if allocation_ref else None
            cost_source.verify_cost_source(
                row, source_bytes_by_ref[row["source_ref"]], allocation_raw=allocation_raw,
                measurement_id=measurement_id,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"cost_records[{index}] source reconciliation failed: {exc}") from exc
    report_bytes, _ = _reconciliation_report_bytes(measurement, source_bytes_by_ref, preparer_principal)
    packet = {
        "schema_version": 1,
        "measurement_input_sha256": hashlib.sha256(measurement_bytes).hexdigest(),
        "reconciliation_report_sha256": hashlib.sha256(report_bytes).hexdigest(),
        "source_artifacts": sources,
        "preparer_principal": preparer_principal,
    }
    packet_bytes = (json.dumps(packet, indent=2, sort_keys=True) + "\n").encode("utf-8")
    assertion_template = {
        "schema_version": 1,
        "packet_sha256": hashlib.sha256(packet_bytes).hexdigest(),
        "reviewer_principal": "REPLACE_WITH_REVIEWER_PRINCIPAL",
        "reviewed_utc": "REPLACE_WITH_UTC_TIMESTAMP",
        "outcome": "REPLACE_WITH_ACCEPT_REJECT_ACKNOWLEDGE_UNKNOWN_OR_ACKNOWLEDGE_SYNTHETIC",
        "review_note": "REPLACE_WITH_REPRODUCTION_NOTES_AND_DEVIATIONS",
    }
    assertion_bytes = (json.dumps(assertion_template, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return packet_bytes, report_bytes, assertion_bytes


def _verify_signature(
    signed_bytes: bytes,
    signature_path: Path,
    allowed_signers_path: Path,
    expected_signers_sha256: str,
    principal: str,
    namespace: str,
    ssh_keygen: str,
) -> dict[str, Any]:
    if not isinstance(principal, str) or not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("signer principal must be a simple allowlist identity")
    if not isinstance(expected_signers_sha256, str) or not SHA256_RE.fullmatch(expected_signers_sha256):
        raise ValueError("allowed-signers digest must be lowercase SHA-256")
    signers = _read_file(allowed_signers_path, "allowed-signers policy", MAX_REVIEW_BYTES)
    signature = _read_file(signature_path, "OpenSSH signature", MAX_SIGNATURE_BYTES)
    digest = hashlib.sha256(signers).hexdigest()
    if digest != expected_signers_sha256:
        raise ValueError("allowed-signers policy does not match the pinned SHA-256")
    try:
        with tempfile.TemporaryDirectory(prefix="worldos-economics-signature-") as directory:
            root = Path(directory)
            signers_snapshot = root / "allowed_signers"
            signature_snapshot = root / "signature.sig"
            signers_snapshot.write_bytes(signers)
            signature_snapshot.write_bytes(signature)
            signers_snapshot.chmod(0o600)
            signature_snapshot.chmod(0o600)
            verified = subprocess.run(
                [ssh_keygen, "-Y", "verify", "-f", str(signers_snapshot), "-I", principal,
                 "-n", namespace, "-s", str(signature_snapshot)],
                check=False, capture_output=True, timeout=60, input=signed_bytes,
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"OpenSSH signature verification could not complete: {type(exc).__name__}") from exc
    if verified.returncode != 0:
        raise ValueError(f"OpenSSH signature verification failed for {namespace}")
    fingerprint = KEY_FINGERPRINT_RE.search((verified.stdout + verified.stderr).decode("utf-8", "replace"))
    if fingerprint is None:
        raise ValueError("OpenSSH did not report the verified signer key fingerprint")
    return {"principal": principal, "allowed_signers_sha256": digest,
            "signature_sha256": hashlib.sha256(signature).hexdigest(),
            "key_fingerprint": fingerprint.group(0), "signature_verified": True}


def verify_packet(
    packet_bytes: bytes,
    measurement_bytes: bytes,
    evidence_root: Path,
    *,
    packet_signature: Path,
    preparer_allowed_signers: Path,
    preparer_allowed_signers_sha256: str,
    review_assertion_bytes: bytes,
    review_signature: Path,
    reviewer_allowed_signers: Path,
    reviewer_allowed_signers_sha256: str,
    ssh_keygen: str = "ssh-keygen",
) -> dict[str, Any]:
    if len(packet_bytes) > MAX_PACKET_BYTES:
        raise ValueError("economics packet exceeds the 5 MiB limit")
    packet = _json_bytes(packet_bytes, "economics packet")
    measurement, _ = _reconcile_bytes(measurement_bytes)
    if not isinstance(packet, dict) or set(packet) != {
        "schema_version", "measurement_input_sha256", "reconciliation_report_sha256",
        "source_artifacts", "preparer_principal",
    }:
        raise ValueError("economics packet fields do not match schema version 1")
    if isinstance(packet["schema_version"], bool) or packet["schema_version"] != 1:
        raise ValueError("economics packet schema_version must equal integer 1")
    measurement_sha256 = hashlib.sha256(measurement_bytes).hexdigest()
    if packet["measurement_input_sha256"] != measurement_sha256:
        raise ValueError("economics packet is not bound to these exact measurement input bytes")
    listed = packet["source_artifacts"]
    if not isinstance(listed, list):
        raise ValueError("source_artifacts must be a list")
    seen: set[tuple[str, str]] = set()
    source_bytes_by_ref: dict[str, bytes] = {}
    total_bytes = 0
    verified_sources = []
    for index, item in enumerate(listed):
        if not isinstance(item, dict) or set(item) != {"source_ref", "path", "sha256"}:
            raise ValueError(f"source_artifacts[{index}] fields do not match schema version 1")
        ref, digest = item["source_ref"], item["sha256"]
        if not isinstance(ref, str) or not ref.strip() or not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise ValueError(f"source_artifacts[{index}] requires a non-empty source_ref and lowercase SHA-256")
        binding = (ref, digest)
        if binding in seen:
            raise ValueError(f"source_artifacts[{index}] duplicates a source reference and digest")
        seen.add(binding)
        raw = _read_rooted(evidence_root, item["path"])
        total_bytes += len(raw)
        if total_bytes > MAX_EVIDENCE_TOTAL_BYTES:
            raise ValueError("source artifacts exceed the 100 MiB combined limit")
        actual = hashlib.sha256(raw).hexdigest()
        if actual != digest:
            raise ValueError(f"source_artifacts[{index}] bytes do not match the declared SHA-256")
        verified_sources.append({"source_ref": ref, "path": item["path"], "sha256": actual,
                                 "size_bytes": len(raw)})
        source_bytes_by_ref[ref] = raw
    expected = _expected_sources(measurement)
    if seen != expected:
        raise ValueError("source_artifacts must exactly cover all declared cost, allocation, and receipt references")
    metadata = measurement.get("measurement")
    measurement_id = metadata.get("measurement_id") if isinstance(metadata, dict) else None
    cost_source_reports = []
    for index, row in enumerate(measurement.get("cost_records", [])):
        try:
            allocation_ref = row.get("allocation_basis_ref")
            allocation_raw = source_bytes_by_ref.get(allocation_ref) if allocation_ref else None
            checked = cost_source.verify_cost_source(
                row, source_bytes_by_ref[row["source_ref"]], allocation_raw=allocation_raw,
                measurement_id=measurement_id,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"cost_records[{index}] source reconciliation failed: {exc}") from exc
        cost_source_reports.append({"source_ref": row["source_ref"], **checked})

    rendered, latency_reports = _reconciliation_report_bytes(
        measurement, source_bytes_by_ref, packet.get("preparer_principal"),
    )
    reconciled = _json_bytes(rendered, "reconciliation report")
    report_sha256 = hashlib.sha256(rendered).hexdigest()
    if packet["reconciliation_report_sha256"] != report_sha256:
        raise ValueError("economics packet is not bound to the deterministic reconciliation report")

    preparer = packet["preparer_principal"]
    prep_report = _verify_signature(packet_bytes, packet_signature, preparer_allowed_signers,
                                    preparer_allowed_signers_sha256, preparer,
                                    PACKET_NAMESPACE, ssh_keygen)
    assertion = _json_bytes(review_assertion_bytes, "review assertion")
    required_review = {
        "schema_version", "packet_sha256", "reviewer_principal", "reviewed_utc", "outcome", "review_note",
    }
    if not isinstance(assertion, dict) or set(assertion) != required_review:
        raise ValueError("review assertion fields do not match schema version 1")
    if isinstance(assertion["schema_version"], bool) or assertion["schema_version"] != 1:
        raise ValueError("review assertion schema_version must equal integer 1")
    packet_sha256 = hashlib.sha256(packet_bytes).hexdigest()
    if assertion["packet_sha256"] != packet_sha256:
        raise ValueError("review assertion is not bound to these exact packet bytes")
    reviewer = assertion["reviewer_principal"]
    if not isinstance(reviewer, str) or not PRINCIPAL_RE.fullmatch(reviewer):
        raise ValueError("reviewer_principal must be a simple allowlist identity")
    if reviewer == preparer:
        raise ValueError("reviewer_principal must differ from the packet preparer_principal")
    reviewed = assertion["reviewed_utc"]
    try:
        parsed_reviewed = datetime.fromisoformat(reviewed.replace("Z", "+00:00")) if isinstance(reviewed, str) else None
    except ValueError:
        parsed_reviewed = None
    if parsed_reviewed is None or parsed_reviewed.utcoffset() is None or not reviewed.endswith("Z"):
        raise ValueError("reviewed_utc must be a UTC timestamp ending in Z")
    outcome = assertion["outcome"]
    if not isinstance(outcome, str) or outcome not in {
        "ACCEPT", "REJECT", "ACKNOWLEDGE_UNKNOWN", "ACKNOWLEDGE_SYNTHETIC",
    }:
        raise ValueError("review outcome is invalid")
    note = assertion["review_note"]
    if not isinstance(note, str) or not note.strip() or len(note.encode("utf-8")) > 4096:
        raise ValueError("review_note must contain 1 to 4096 UTF-8 bytes")
    status = reconciled.get("status")
    allowed_outcomes = {
        "READY_FOR_REVIEW": {"ACCEPT", "REJECT"},
        "SYNTHETIC_EXAMPLE": {"ACKNOWLEDGE_SYNTHETIC", "REJECT"},
        "UNKNOWN": {"ACKNOWLEDGE_UNKNOWN", "REJECT"},
        "INVALID": {"REJECT"},
    }
    latency_status = reconciled.get("latency_status", "UNKNOWN")
    if latency_reports and latency_status != "READY_FOR_REVIEW":
        allowed_outcomes.setdefault(status, set()).add("ACKNOWLEDGE_UNKNOWN")
        allowed_outcomes.setdefault(status, set()).discard("ACCEPT")
    elif latency_reports and reconciled.get("latency_decision") != "MEETS_PREDECLARED_TARGETS":
        allowed_outcomes.setdefault(status, set()).discard("ACCEPT")
    if outcome not in allowed_outcomes.get(status, {"REJECT"}):
        raise ValueError(f"review outcome {outcome} is not permitted for measurement status {status}")
    review_report = _verify_signature(review_assertion_bytes, review_signature,
                                      reviewer_allowed_signers, reviewer_allowed_signers_sha256,
                                      reviewer, REVIEW_NAMESPACE, ssh_keygen)
    if prep_report["key_fingerprint"] == review_report["key_fingerprint"]:
        raise ValueError("preparer and reviewer signatures must use distinct public keys")
    return {
        "schema_version": 1,
        "decision": "SIGNED_ECONOMICS_REVIEW_PACKET_BOUND",
        "measurement_status": reconciled.get("status"),
        "latency_status": latency_status,
        "latency_decision": reconciled.get("latency_decision", "NOT_DECLARED"),
        "cost_per_1000_certified_decisions_usd": reconciled.get("cost_per_1000_certified_decisions_usd"),
        "measurement_input_sha256": measurement_sha256,
        "reconciliation_report_sha256": report_sha256,
        "packet_sha256": packet_sha256,
        "review_assertion_sha256": hashlib.sha256(review_assertion_bytes).hexdigest(),
        "preparer": prep_report,
        "reviewer": review_report,
        "reviewed_utc": reviewed,
        "review_outcome": outcome,
        "review_note_sha256": hashlib.sha256(note.encode("utf-8")).hexdigest(),
        "reviewer_differs_from_preparer_claim": True,
        "verified_source_artifacts": verified_sources,
        "source_artifact_count": len(verified_sources),
        "cost_source_reconciliation": cost_source_reports,
        "latency_source_reconciliation": latency_reports,
        "source_authenticity_verified": False,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "offhost_retention_verified": False,
        "economic_measurement_independently_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="bind measurement input and source bytes")
    build.add_argument("measurement", type=Path)
    build.add_argument("source_manifest", type=Path)
    build.add_argument("--evidence-root", type=Path, required=True)
    build.add_argument("--preparer-principal", required=True)
    build.add_argument("--packet-out", type=Path, required=True)
    build.add_argument("--report-out", type=Path, required=True)
    build.add_argument("--review-assertion-template-out", type=Path, required=True)
    verify = commands.add_parser("verify", help="verify packet and separate reviewer signatures")
    verify.add_argument("packet", type=Path)
    verify.add_argument("measurement", type=Path)
    verify.add_argument("--evidence-root", type=Path, required=True)
    verify.add_argument("--packet-signature", type=Path, required=True)
    verify.add_argument("--preparer-allowed-signers", type=Path, required=True)
    verify.add_argument("--preparer-allowed-signers-sha256", required=True)
    verify.add_argument("--review-assertion", type=Path, required=True)
    verify.add_argument("--review-signature", type=Path, required=True)
    verify.add_argument("--reviewer-allowed-signers", type=Path, required=True)
    verify.add_argument("--reviewer-allowed-signers-sha256", required=True)
    verify.add_argument("--report-out", type=Path)
    verify.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args()
    try:
        if args.command == "build":
            packet_bytes, report_bytes, assertion_bytes = build_packet(
                reconcile._read_bounded_regular_file(args.measurement, "measurement input"),
                _read_file(args.source_manifest, "source manifest", MAX_PACKET_BYTES),
                args.evidence_root,
                args.preparer_principal,
            )
            outputs = [args.packet_out, args.report_out, args.review_assertion_template_out]
            resolved = [path.resolve(strict=False) for path in outputs]
            if len(set(resolved)) != len(resolved):
                raise ValueError("packet, report, and review template outputs must be different paths")
            if any(os.path.lexists(path) for path in outputs):
                raise ValueError("an evidence packet output already exists; refusing partial overwrite")
            reconcile.write_report_exclusive(args.report_out, report_bytes)
            reconcile.write_report_exclusive(args.review_assertion_template_out, assertion_bytes)
            reconcile.write_report_exclusive(args.packet_out, packet_bytes)
        else:
            result = verify_packet(
                _read_file(args.packet, "economics packet", MAX_PACKET_BYTES),
                reconcile._read_bounded_regular_file(args.measurement, "measurement input"),
                args.evidence_root,
                packet_signature=args.packet_signature,
                preparer_allowed_signers=args.preparer_allowed_signers,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                review_assertion_bytes=_read_file(args.review_assertion, "review assertion", MAX_REVIEW_BYTES),
                review_signature=args.review_signature,
                reviewer_allowed_signers=args.reviewer_allowed_signers,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
                ssh_keygen=args.ssh_keygen,
            )
            rendered = (json.dumps(result, indent=2, sort_keys=True) + "\n").encode("utf-8")
            if args.report_out:
                reconcile.write_report_exclusive(args.report_out, rendered)
            else:
                sys.stdout.buffer.write(rendered)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"decision": "HOLD", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
