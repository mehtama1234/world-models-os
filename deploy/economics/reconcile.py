#!/usr/bin/env python3
"""Reconcile normalized operational costs with eligible issued decision receipts.

This offline tool validates operator-supplied evidence metadata. It does not fetch
or authenticate bills, hashes, passport chains, or physical setup evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
STATUSES = {"ISSUED", "HOLD", "BLOCKED", "NOT_RUN", "FAILED"}
MAX_INPUT_BYTES = 5 * 1024 * 1024
MAX_REPORT_BYTES = 5 * 1024 * 1024


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _read_bounded_regular_file(path: Path, label: str, limit: int = MAX_INPUT_BYTES) -> bytes:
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
            chunks = []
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


def load_json(path: Path) -> Any:
    raw = _read_bounded_regular_file(path, "measurement input")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_float=Decimal, parse_int=Decimal,
                          parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("measurement input is not valid bounded JSON") from exc


def write_report_exclusive(path: Path, content: bytes) -> None:
    """Atomically create a private report without following or replacing a path."""
    if len(content) > MAX_REPORT_BYTES:
        raise ValueError(f"report exceeds the {MAX_REPORT_BYTES} byte limit")
    directory_flag = getattr(os, "O_DIRECTORY", None)
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if directory_flag is None or nofollow is None:
        raise ValueError("platform does not support race-safe report creation")
    parent_fd = os.open(path.parent, os.O_RDONLY | directory_flag)
    temp_name = f".worldos-economics-{secrets.token_hex(16)}.tmp"
    file_fd = None
    try:
        file_fd = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow,
                          stat.S_IRUSR | stat.S_IWUSR, dir_fd=parent_fd)
        with os.fdopen(file_fd, "wb") as stream:
            file_fd = None
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp_name, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                    follow_symlinks=False)
        except FileExistsError as exc:
            raise ValueError("report output already exists; refusing overwrite") from exc
        os.fsync(parent_fd)
    finally:
        if file_fd is not None:
            os.close(file_fd)
        try:
            os.unlink(temp_name, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        os.close(parent_fd)


def _utc(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.utcoffset() is not None and dt.utcoffset().total_seconds() == 0 else None


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def reconcile(record: Any) -> dict[str, Any]:
    errors: list[str] = []
    missing: list[str] = []
    if not isinstance(record, dict):
        return {"status": "INVALID", "errors": ["input must be a JSON object"]}
    if record.get("schema_version") != Decimal(1):
        errors.append("schema_version must equal 1")
    measurement = record.get("measurement")
    if not isinstance(measurement, dict):
        errors.append("measurement must be an object")
        measurement = {}
    start, end = _utc(measurement.get("start_utc")), _utc(measurement.get("end_utc"))
    if start is None or end is None or (start and end and end <= start):
        errors.append("measurement start_utc/end_utc must be ordered ISO-8601 UTC timestamps")
    for field in ("measurement_id", "deployment_id", "policy_revision"):
        if not _nonempty(measurement.get(field)):
            errors.append(f"measurement.{field} must be non-empty")
    if not isinstance(measurement.get("source_commit"), str) or not COMMIT.fullmatch(measurement["source_commit"]):
        errors.append("measurement.source_commit must be a full lowercase 40-character Git SHA")
    evidence_mode = record.get("evidence_mode")
    if not isinstance(evidence_mode, str) or evidence_mode not in {"SYNTHETIC_FIXTURE", "OPERATOR_EVIDENCE"}:
        errors.append("evidence_mode must be SYNTHETIC_FIXTURE or OPERATOR_EVIDENCE")
    costs = record.get("cost_records")
    if not isinstance(costs, list):
        errors.append("cost_records must be an array")
        costs = []
    total = Decimal(0)
    cost_refs: set[str] = set()
    for i, row in enumerate(costs):
        prefix = f"cost_records[{i}]"
        if not isinstance(row, dict):
            errors.append(f"{prefix} must be an object")
            continue
        ref, digest = row.get("source_ref"), row.get("source_sha256")
        if not _nonempty(ref): errors.append(f"{prefix}.source_ref must be non-empty")
        if not isinstance(digest, str) or not SHA256.fullmatch(digest): errors.append(f"{prefix}.source_sha256 must be lowercase SHA-256")
        if _nonempty(ref):
            if ref in cost_refs: errors.append(f"{prefix}.source_ref is duplicated")
            cost_refs.add(ref)
        allocation_mode = row.get("allocation_mode")
        if not isinstance(allocation_mode, str) or allocation_mode not in {"DIRECT", "SHARED"}:
            errors.append(f"{prefix}.allocation_mode must be DIRECT or SHARED")
        allocation_ref, allocation_digest = row.get("allocation_basis_ref"), row.get("allocation_basis_sha256")
        if allocation_mode == "DIRECT" and (allocation_ref is not None or allocation_digest is not None):
            errors.append(f"{prefix} DIRECT cost must not declare an allocation basis")
        if allocation_mode == "SHARED":
            if not _nonempty(allocation_ref):
                errors.append(f"{prefix}.allocation_basis_ref must be non-empty for SHARED cost")
            if not isinstance(allocation_digest, str) or not SHA256.fullmatch(allocation_digest):
                errors.append(f"{prefix}.allocation_basis_sha256 must be lowercase SHA-256 for SHARED cost")
        if row.get("currency") != "USD": errors.append(f"{prefix}.currency must be USD after documented conversion")
        if not _nonempty(row.get("source_currency")): errors.append(f"{prefix}.source_currency must identify the billed currency")
        if not _nonempty(row.get("tax_discount_treatment")): errors.append(f"{prefix}.tax_discount_treatment must be documented")
        try:
            fx_rate = Decimal(str(row.get("fx_rate_to_usd")))
            if not fx_rate.is_finite() or fx_rate <= 0: raise InvalidOperation
            if row.get("source_currency") == "USD" and fx_rate != Decimal(1):
                errors.append(f"{prefix}.fx_rate_to_usd must equal 1 for USD source currency")
            if row.get("source_currency") != "USD" and _utc(row.get("fx_rate_date_utc")) is None:
                errors.append(f"{prefix}.fx_rate_date_utc is required for non-USD source currency")
        except (InvalidOperation, ValueError):
            errors.append(f"{prefix}.fx_rate_to_usd must be a positive finite number")
        if not _nonempty(row.get("category")): errors.append(f"{prefix}.category must be non-empty")
        if not _nonempty(row.get("source_type")) or row.get("source_type") not in {"invoice", "provider_meter", "device_meter", "operator_billed"}:
            errors.append(f"{prefix}.source_type must identify an accepted actual-cost source")
        try:
            amount = Decimal(str(row.get("amount_usd")))
            if not amount.is_finite() or amount < 0: raise InvalidOperation
            total += amount
        except (InvalidOperation, ValueError):
            errors.append(f"{prefix}.amount_usd must be a non-negative finite amount")
        period_start, period_end = _utc(row.get("period_start_utc")), _utc(row.get("period_end_utc"))
        if period_start is None or period_end is None or (period_start and period_end and period_end <= period_start):
            errors.append(f"{prefix} must have an ordered UTC source period")
        elif start and end and (period_start < start or period_end > end):
            errors.append(f"{prefix} source period must be contained in the measurement window")
    if not costs: missing.append("actual cost records")
    if record.get("cost_sources_complete") is not True: missing.append("operator confirmation that all material cost sources are included")

    attempts = record.get("attempts")
    if not isinstance(attempts, list):
        errors.append("attempts must be an array")
        attempts = []
    attempt_ids: set[str] = set()
    outcomes: dict[str, int] = {}
    for i, item in enumerate(attempts):
        if not isinstance(item, dict):
            errors.append(f"attempts[{i}] must be an object")
            continue
        aid, outcome = item.get("attempt_id"), item.get("outcome")
        if not _nonempty(aid): errors.append(f"attempts[{i}].attempt_id must be non-empty")
        elif aid in attempt_ids: errors.append(f"attempts[{i}].attempt_id is duplicated")
        else: attempt_ids.add(aid)
        if not isinstance(outcome, str) or outcome not in STATUSES: errors.append(f"attempts[{i}].outcome must be one of {', '.join(sorted(STATUSES))}")
        else: outcomes[outcome] = outcomes.get(outcome, 0) + 1
    if record.get("attempts_complete") is not True: missing.append("complete attempt/retry/failure/hold/not-run inventory")

    receipts = record.get("receipts")
    if not isinstance(receipts, list):
        errors.append("receipts must be an array")
        receipts = []
    ids: set[str] = set()
    eligible: set[str] = set()
    excluded: list[dict[str, str]] = []
    for i, receipt in enumerate(receipts):
        p = f"receipts[{i}]"
        if not isinstance(receipt, dict):
            errors.append(f"{p} must be an object")
            continue
        rid, status = receipt.get("artifact_id"), receipt.get("status")
        if not _nonempty(rid): errors.append(f"{p}.artifact_id must be non-empty"); continue
        if rid in ids: errors.append(f"{p}.artifact_id is duplicated"); continue
        ids.add(rid)
        if not isinstance(status, str) or status not in STATUSES: errors.append(f"{p}.status is invalid"); continue
        reasons = []
        if status != "ISSUED": reasons.append(f"status is {status}")
        if receipt.get("eligible_scope_verified") is not True: reasons.append("site/task/policy/setup/evidence chain not independently verified")
        for field in ("site", "task_family", "policy_revision", "verified_setup_id", "evidence_ref"):
            if not _nonempty(receipt.get(field)): reasons.append(f"missing {field}")
        if receipt.get("policy_revision") != measurement.get("policy_revision"): reasons.append("policy revision differs from frozen measurement")
        if not isinstance(receipt.get("evidence_sha256"), str) or not SHA256.fullmatch(receipt["evidence_sha256"]): reasons.append("missing valid evidence SHA-256")
        if reasons: excluded.append({"artifact_id": rid, "reasons": reasons})
        else: eligible.add(rid)
    if record.get("receipts_complete") is not True: missing.append("complete passport candidate and issuance inventory")
    if not eligible: missing.append("at least one eligible issued passport artifact")
    if not _nonempty(measurement.get("allocation_rule")):
        missing.append("frozen shared-cost allocation rule")
    if errors:
        return {"status": "INVALID", "errors": errors, "missing_evidence": missing}
    complete = not missing
    result: dict[str, Any] = {
        "status": ("SYNTHETIC_EXAMPLE" if evidence_mode == "SYNTHETIC_FIXTURE" else "READY_FOR_REVIEW") if complete else "UNKNOWN",
        "evidence_mode": evidence_mode,
        "measurement_id": measurement["measurement_id"],
        "currency": "USD",
        "known_cost_total_usd": str(total.quantize(Decimal("0.000001"))),
        "cost_record_count": len(costs),
        "attempt_counts": {key: outcomes.get(key, 0) for key in sorted(STATUSES)},
        "receipt_count": len(receipts),
        "eligible_unique_issued_passport_count": len(eligible),
        "excluded_receipts": excluded,
        "missing_evidence": missing,
        "cost_per_1000_certified_decisions_usd": None,
        "claim_boundary": "Synthetic inputs are examples only. Operator inputs remain unauthenticated by this tool and are not physical evidence or a savings claim.",
    }
    if complete:
        result["cost_per_1000_certified_decisions_usd"] = str((total * Decimal(1000) / len(eligible)).quantize(Decimal("0.000001")))
    result["report_sha256"] = hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="normalized measurement JSON")
    parser.add_argument("--output", type=Path, help="write report JSON (default stdout)")
    args = parser.parse_args()
    try:
        result = reconcile(load_json(args.input))
    except (OSError, ValueError) as exc:
        result = {"status": "INVALID", "errors": [str(exc)]}
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        try:
            write_report_exclusive(args.output, rendered.encode("utf-8"))
        except (OSError, ValueError) as exc:
            print(json.dumps({"status": "INVALID", "errors": [str(exc)]}, sort_keys=True), file=sys.stderr)
            return 2
    else:
        sys.stdout.write(rendered)
    return 2 if result.get("status") == "INVALID" else 0


if __name__ == "__main__":
    raise SystemExit(main())
