#!/usr/bin/env python3
"""Reconcile normalized operational costs with eligible issued decision receipts.

This offline tool validates operator-supplied evidence metadata. It does not fetch
or authenticate bills, hashes, passport chains, or physical setup evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
STATUSES = {"ISSUED", "HOLD", "BLOCKED", "NOT_RUN", "FAILED"}


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_pairs,
                      parse_float=Decimal, parse_int=Decimal)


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
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        result = {"status": "INVALID", "errors": [str(exc)]}
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output: args.output.write_text(rendered, encoding="utf-8")
    else: sys.stdout.write(rendered)
    return 2 if result.get("status") == "INVALID" else 0


if __name__ == "__main__":
    raise SystemExit(main())
