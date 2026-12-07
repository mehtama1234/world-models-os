#!/usr/bin/env python3
"""Reconcile frozen-window, single-scope latency samples from an operator export.

This tool computes descriptive statistics over supplied telemetry bytes. It does
not authenticate the source, certify sample representativeness, or verify field
outcomes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

MAX_INPUT_BYTES = 5 * 1024 * 1024
MAX_SAMPLES = 100_000
SHA256 = re.compile(r"^[0-9a-f]{64}$")
OUTCOMES = {"ISSUED", "HOLD", "BLOCKED", "NOT_RUN", "FAILED"}


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _read(path: Path) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise ValueError("platform does not support race-safe input file verification")
    try:
        fd = os.open(path, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise ValueError("telemetry input must be a regular non-symlink file") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("telemetry input must be a regular non-symlink file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError(f"telemetry input exceeds the {MAX_INPUT_BYTES} byte limit")
        return raw
    finally:
        if fd >= 0:
            os.close(fd)


def _utc(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        return None
    return parsed


def _percentile(values: list[Decimal], p: Decimal) -> str:
    ordered = sorted(values)
    rank = max(1, math.ceil(p * len(ordered)))
    return str(ordered[rank - 1].quantize(Decimal("0.001")))


def reconcile(document: Any, source_sha256: str) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(source_sha256, str) or not SHA256.fullmatch(source_sha256):
        errors.append("source_sha256 must be lowercase SHA-256")
    if not isinstance(document, dict) or set(document) != {
        "schema_version", "measurement_id", "deployment_id", "source_commit",
        "policy_revision", "site", "task_family", "verified_setup_id",
        "start_utc", "end_utc", "sample_plan_frozen_utc", "planned_sample_ids",
        "telemetry_complete", "samples",
    }:
        return {"status": "INVALID", "errors": ["input fields must match worldos-latency-samples-v1"]}
    if isinstance(document["schema_version"], bool) or document["schema_version"] != 1:
        errors.append("schema_version must equal integer 1")
    for field in ("measurement_id", "deployment_id", "policy_revision", "site", "task_family", "verified_setup_id"):
        if not isinstance(document[field], str) or not document[field].strip():
            errors.append(f"{field} must be a non-empty string")
    if not isinstance(document["source_commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", document["source_commit"]):
        errors.append("source_commit must be a full lowercase Git SHA")
    start, end = _utc(document["start_utc"]), _utc(document["end_utc"])
    if start is None or end is None or (start and end and end <= start):
        errors.append("start_utc/end_utc must be ordered ISO-8601 UTC timestamps")
    plan_frozen = _utc(document["sample_plan_frozen_utc"])
    if plan_frozen is None or (start and plan_frozen >= start):
        errors.append("sample_plan_frozen_utc must precede the measurement start")
    planned = document["planned_sample_ids"]
    planned_ids: set[str] = set()
    if not isinstance(planned, list) or not planned or len(planned) > MAX_SAMPLES:
        errors.append(f"planned_sample_ids must contain 1 to {MAX_SAMPLES} identifiers")
        planned = []
    for i, sample_id in enumerate(planned):
        if not isinstance(sample_id, str) or not sample_id.strip() or sample_id in planned_ids:
            errors.append(f"planned_sample_ids[{i}] must be non-empty and unique")
        else:
            planned_ids.add(sample_id)
    if not isinstance(document["telemetry_complete"], bool):
        errors.append("telemetry_complete must be a boolean operator assertion")
    samples = document["samples"]
    if not isinstance(samples, list) or not samples or len(samples) > MAX_SAMPLES:
        errors.append(f"samples must contain 1 to {MAX_SAMPLES} entries")
        samples = []
    ids: set[str] = set()
    e2e: list[Decimal] = []
    queue: list[Decimal] = []
    errors_count = interventions = 0
    outcomes = {key: 0 for key in sorted(OUTCOMES)}
    for i, sample in enumerate(samples):
        prefix = f"samples[{i}]"
        if not isinstance(sample, dict) or set(sample) != {
            "sample_id", "observed_utc", "end_to_end_ms", "queue_ms", "outcome", "safety_intervention",
        }:
            errors.append(f"{prefix} fields do not match the sample schema")
            continue
        sid = sample["sample_id"]
        if not isinstance(sid, str) or not sid.strip() or sid in ids:
            errors.append(f"{prefix}.sample_id must be non-empty and unique")
        else:
            ids.add(sid)
            if sid not in planned_ids:
                errors.append(f"{prefix}.sample_id is absent from the frozen sample plan")
        observed = _utc(sample["observed_utc"])
        if observed is None or (start and observed < start) or (end and observed > end):
            errors.append(f"{prefix}.observed_utc must be within the frozen UTC window")
        values: list[Decimal] = []
        for field in ("end_to_end_ms", "queue_ms"):
            try:
                value = Decimal(str(sample[field]))
                if (not value.is_finite() or value < 0 or value > Decimal("1000000000")
                        or len(value.as_tuple().digits) > 24 or value.as_tuple().exponent < -6):
                    raise InvalidOperation
                values.append(value)
            except (InvalidOperation, ValueError):
                errors.append(f"{prefix}.{field} must be a finite non-negative decimal")
                values.append(Decimal(0))
        e2e.append(values[0]); queue.append(values[1])
        if values[1] > values[0]:
            errors.append(f"{prefix}.queue_ms must not exceed end_to_end_ms")
        outcome = sample["outcome"]
        if not isinstance(outcome, str) or outcome not in OUTCOMES:
            errors.append(f"{prefix}.outcome is invalid")
        else:
            outcomes[outcome] += 1
            if outcome == "FAILED": errors_count += 1
        if not isinstance(sample["safety_intervention"], bool):
            errors.append(f"{prefix}.safety_intervention must be boolean")
        elif sample["safety_intervention"]:
            interventions += 1
    if errors:
        return {"status": "INVALID", "errors": errors}
    missing_ids = sorted(planned_ids - ids)
    sample_plan_complete = not missing_ids and ids == planned_ids
    complete = document["telemetry_complete"] is True and sample_plan_complete
    return {
        "status": "READY_FOR_REVIEW" if complete else "UNKNOWN",
        "evidence_mode": "OPERATOR_SUPPLIED_UNVERIFIED",
        "measurement_id": document["measurement_id"],
        "deployment_id": document["deployment_id"],
        "source_commit": document["source_commit"],
        "policy_revision": document["policy_revision"],
        "site": document["site"],
        "task_family": document["task_family"],
        "verified_setup_id": document["verified_setup_id"],
        "start_utc": document["start_utc"],
        "end_utc": document["end_utc"],
        "sample_plan_frozen_utc": document["sample_plan_frozen_utc"],
        "planned_sample_ids_sha256": hashlib.sha256(
            json.dumps(sorted(planned_ids), separators=(",", ":")).encode()
        ).hexdigest(),
        "planned_sample_count": len(planned_ids),
        "observed_planned_sample_count": len(ids),
        "missing_sample_count": len(missing_ids),
        "sample_inventory_complete": sample_plan_complete,
        "missing_sample_ids": missing_ids,
        "source_sha256": source_sha256,
        "sample_count": len(e2e),
        "end_to_end_ms": {f"p{int(p * 100)}": _percentile(e2e, p) for p in (Decimal("0.50"), Decimal("0.95"), Decimal("0.99"))},
        "queue_ms": {f"p{int(p * 100)}": _percentile(queue, p) for p in (Decimal("0.50"), Decimal("0.95"), Decimal("0.99"))},
        "outcome_counts": outcomes,
        "error_count": errors_count,
        "safety_intervention_count": interventions,
        "telemetry_complete_operator_assertion": complete,
        "source_authenticity_verified": False,
        "sample_representativeness_verified": False,
        "independent_review_verified": False,
        "claim_boundary": "Descriptive statistics over the exact supplied telemetry bytes; does not authenticate origin, completeness, representativeness, physical outcomes, or independent review.",
    }


def reconcile_bytes(raw: bytes) -> dict[str, Any]:
    """Parse and reconcile exact bounded telemetry bytes using their own digest."""
    if len(raw) > MAX_INPUT_BYTES:
        return {"status": "INVALID", "errors": [f"telemetry input exceeds the {MAX_INPUT_BYTES} byte limit"]}
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                              parse_float=Decimal, parse_int=Decimal, parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        return {"status": "INVALID", "errors": [str(exc)]}
    return reconcile(document, hashlib.sha256(raw).hexdigest())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="bounded worldos-latency-samples-v1 JSON")
    parser.add_argument("--output", type=Path, help="write deterministic private report; refuses overwrite")
    args = parser.parse_args()
    try:
        raw = _read(args.input)
        report = reconcile_bytes(raw)
    except (OSError, ValueError) as exc:
        report = {"status": "INVALID", "errors": [str(exc)]}
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        try:
            from reconcile import write_report_exclusive
            write_report_exclusive(args.output, rendered.encode("utf-8"))
        except (OSError, ValueError) as exc:
            print(json.dumps({"status": "INVALID", "errors": [str(exc)]}, sort_keys=True), file=sys.stderr)
            return 2
    else:
        sys.stdout.write(rendered)
    return 2 if report.get("status") == "INVALID" else 0


if __name__ == "__main__":
    raise SystemExit(main())
