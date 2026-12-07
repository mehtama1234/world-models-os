#!/usr/bin/env python3
"""Prepare and verify a signed, scope-bound latency premeasurement freeze.

OpenSSH signatures prove key possession over exact bytes. The declared freeze
time remains an assertion unless the signed bytes are retained in an external
trusted timestamp or append-only system before measurement starts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

MAX_BYTES = 1024 * 1024
MAX_SAMPLES = 100_000
NAMESPACE = "worldos-latency-freeze-v1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
PRINCIPAL = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
FIELDS = {
    "schema_version", "measurement_id", "deployment_id", "source_commit",
    "policy_revision", "site", "task_family", "verified_setup_id",
    "start_utc", "end_utc", "frozen_utc", "targets", "planned_sample_ids",
}
TARGETS = {"end_to_end_p95_max_ms", "end_to_end_p99_max_ms", "queue_p95_max_ms"}


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.endswith("Z"):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None and parsed.utcoffset().total_seconds() == 0 else None


def validate(record: Any) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(record, dict) or set(record) != FIELDS:
        return {"valid": False, "errors": ["freeze fields do not match worldos-latency-freeze-v1"]}
    if isinstance(record["schema_version"], bool) or record["schema_version"] != 1:
        errors.append("schema_version must equal integer 1")
    for field in ("measurement_id", "deployment_id", "policy_revision", "site", "task_family", "verified_setup_id"):
        if not isinstance(record[field], str) or not record[field].strip():
            errors.append(f"{field} must be a non-empty string")
    if not isinstance(record["source_commit"], str) or not COMMIT.fullmatch(record["source_commit"]):
        errors.append("source_commit must be a full lowercase Git SHA")
    start, end, frozen = (_utc(record[key]) for key in ("start_utc", "end_utc", "frozen_utc"))
    if start is None or end is None or end <= start:
        errors.append("start_utc and end_utc must be ordered ISO-8601 UTC timestamps ending in Z")
    if frozen is None or (start is not None and frozen >= start):
        errors.append("frozen_utc must precede measurement start")
    targets = record["targets"]
    if not isinstance(targets, dict) or set(targets) != TARGETS:
        errors.append("targets must contain exactly p95 end-to-end, p99 end-to-end, and p95 queue limits")
    else:
        for name, value in targets.items():
            try:
                number = Decimal(str(value))
                if not number.is_finite() or number < 0 or number > Decimal("1000000000"):
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                errors.append(f"targets.{name} must be a finite non-negative limit")
    samples = record["planned_sample_ids"]
    if not isinstance(samples, list) or not samples or len(samples) > MAX_SAMPLES:
        errors.append(f"planned_sample_ids must contain 1 to {MAX_SAMPLES} identifiers")
    else:
        seen: set[str] = set()
        for index, sample_id in enumerate(samples):
            if not isinstance(sample_id, str) or not sample_id.strip() or sample_id in seen:
                errors.append(f"planned_sample_ids[{index}] must be a non-empty unique non-PII identifier")
            else:
                seen.add(sample_id)
    return {"valid": not errors, "errors": errors}


def _read(path: Path, label: str) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise ValueError("platform does not support race-safe input verification")
    try:
        fd = os.open(path, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise ValueError(f"{label} must be a regular non-symlink file") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"{label} must be a regular non-symlink file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError(f"{label} exceeds the {MAX_BYTES} byte limit")
        return raw
    finally:
        if fd >= 0:
            os.close(fd)


def _parse(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {x}")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("freeze input is not valid bounded JSON") from exc


def prepare_bytes(raw: bytes) -> bytes:
    if len(raw) > MAX_BYTES:
        raise ValueError(f"freeze input exceeds the {MAX_BYTES} byte limit")
    record = _parse(raw)
    result = validate(record)
    if not result["valid"]:
        raise ValueError("; ".join(result["errors"]))
    prepared = {**record, "schema_version": 1}
    return (json.dumps(prepared, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def verify_freeze(
    freeze_bytes: bytes, signature_path: Path, allowed_signers_path: Path,
    allowed_signers_sha256: str, principal: str, ssh_keygen: str = "ssh-keygen",
) -> dict[str, Any]:
    record = _parse(freeze_bytes)
    result = validate(record)
    if not result["valid"]:
        raise ValueError("; ".join(result["errors"]))
    if not isinstance(allowed_signers_sha256, str) or not SHA256.fullmatch(allowed_signers_sha256):
        raise ValueError("allowed-signers SHA-256 must be lowercase SHA-256")
    if not isinstance(principal, str) or not PRINCIPAL.fullmatch(principal):
        raise ValueError("freeze principal must be a simple allowlist identity")
    import verify_packet
    signer = verify_packet._verify_signature(
        freeze_bytes, signature_path, allowed_signers_path, allowed_signers_sha256,
        principal, NAMESPACE, ssh_keygen,
    )
    return {
        "schema_version": 1,
        "decision": "SIGNED_LATENCY_FREEZE_BOUND",
        "freeze_sha256": hashlib.sha256(freeze_bytes).hexdigest(),
        "measurement_id": record["measurement_id"],
        "deployment_id": record["deployment_id"],
        "source_commit": record["source_commit"],
        "policy_revision": record["policy_revision"],
        "site": record["site"],
        "task_family": record["task_family"],
        "verified_setup_id": record["verified_setup_id"],
        "start_utc": record["start_utc"],
        "end_utc": record["end_utc"],
        "frozen_utc": record["frozen_utc"],
        "target_sha256": hashlib.sha256(json.dumps(
            {key: str(Decimal(str(value))) for key, value in record["targets"].items()},
            sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest(),
        "planned_sample_count": len(record["planned_sample_ids"]),
        "planned_sample_ids_sha256": hashlib.sha256(json.dumps(sorted(record["planned_sample_ids"]), separators=(",", ":")).encode()).hexdigest(),
        "signer": signer,
        "signer_identity_verified": False,
        "freeze_time_authenticated": False,
        "sample_representativeness_verified": False,
        "claim_boundary": "OpenSSH proves configured-key possession over these exact freeze bytes; the declared time is not independently timestamped and the plan's real-world authorization or representativeness is unverified.",
    }


def verify_freeze_bytes(
    freeze_bytes: bytes, signature_bytes: bytes, allowed_signers_bytes: bytes,
    allowed_signers_sha256: str, principal: str, ssh_keygen: str = "ssh-keygen",
) -> dict[str, Any]:
    """Verify a staged freeze packet without reopening caller-controlled paths."""
    if len(freeze_bytes) > MAX_BYTES or len(signature_bytes) > MAX_BYTES or len(allowed_signers_bytes) > MAX_BYTES:
        raise ValueError("freeze, signature, or signer policy exceeds the 1 MiB bound")
    with tempfile.TemporaryDirectory(prefix="worldos-latency-freeze-") as directory:
        root = Path(directory)
        signature_path, policy_path = root / "freeze.sig", root / "allowed_signers"
        signature_path.write_bytes(signature_bytes); signature_path.chmod(0o600)
        policy_path.write_bytes(allowed_signers_bytes); policy_path.chmod(0o600)
        digest = hashlib.sha256(allowed_signers_bytes).hexdigest()
        if digest != allowed_signers_sha256:
            raise ValueError("freeze allowed-signers bytes do not match their declared SHA-256")
        report = verify_freeze(freeze_bytes, signature_path, policy_path, digest, principal, ssh_keygen)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare", help="validate and canonicalize a premeasurement freeze record")
    prep.add_argument("input", type=Path)
    prep.add_argument("--freeze-out", type=Path, required=True)
    verify = commands.add_parser("verify", help="verify exact freeze bytes under a caller-pinned signer policy")
    verify.add_argument("freeze", type=Path)
    verify.add_argument("--signature", type=Path, required=True)
    verify.add_argument("--allowed-signers", type=Path, required=True)
    verify.add_argument("--allowed-signers-sha256", required=True)
    verify.add_argument("--principal", required=True)
    verify.add_argument("--report-out", type=Path, required=True)
    verify.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            content = prepare_bytes(_read(args.input, "freeze input"))
            from reconcile import write_report_exclusive
            write_report_exclusive(args.freeze_out, content)
        else:
            raw = _read(args.freeze, "freeze record")
            report = verify_freeze(raw, args.signature, args.allowed_signers,
                                   args.allowed_signers_sha256, args.principal, args.ssh_keygen)
            from reconcile import write_report_exclusive
            write_report_exclusive(args.report_out, (json.dumps(report, indent=2, sort_keys=True) + "\n").encode())
    except (OSError, ValueError) as exc:
        print(json.dumps({"decision": "INVALID", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
