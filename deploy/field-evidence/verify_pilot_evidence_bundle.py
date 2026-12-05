#!/usr/bin/env python3
"""Verify the saved pilot receipt, sample ledger, source-audit index, and local audit files."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from build_pilot_episode_audit_index import build_index
from export_pilot_field_ledger import _load as _load_receipt
from export_pilot_field_ledger import _serialize as _serialize_ledger
from export_pilot_field_ledger import export as export_ledger
from reconcile_trial_frame import _serialize as _serialize_index


def _load_object(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    try:
        with path.open("rb") as stream:
            raw = stream.read(64 * 1024 * 1024 + 1)
        if len(raw) > 64 * 1024 * 1024:
            raise ValueError(f"{label} exceeds 67108864 bytes")
        value = json.loads(raw, object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(f"invalid number: {item}")))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not readable unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return raw, value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def verify_bundle(receipt_path: Path, ledger_path: Path, index_path: Path, audit_root: Path) -> dict[str, Any]:
    receipt_bytes, receipt = _load_receipt(receipt_path)
    expected_ledger = export_ledger(receipt_bytes, receipt)
    ledger_bytes, ledger = _load_object(ledger_path, "pilot field ledger")
    if ledger_bytes != _serialize_ledger(expected_ledger) or ledger != expected_ledger:
        raise ValueError("pilot field ledger does not exactly match the saved receipt")

    expected_index = build_index(ledger_path, audit_root)
    index_bytes, index = _load_object(index_path, "pilot episode audit index")
    if index_bytes != _serialize_index(expected_index) or index != expected_index:
        raise ValueError("pilot episode audit index does not exactly match the ledger and local audit files")

    audits = index["audits"]
    unresolved = sum(row["audit_status"] != "MATCHED_LOCAL_SOURCE_AUDIT" for row in audits)
    decision = "PASS" if index["decision"] == "PASS" and unresolved == 0 else "INCOMPLETE"
    return {
        "schema": "worldos-pilot-evidence-bundle-verification/v1",
        "decision": decision,
        "pilot_ref": index["pilot_ref"],
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        "index_sha256": hashlib.sha256(index_bytes).hexdigest(),
        "sample_count": len(audits),
        "unresolved_count": unresolved,
        "scope": "PASS verifies exact internal consistency across the unsigned pilot receipt, derived ledger, index, and supplied local audit files. INCOMPLETE means at least one sampled outcome is missing or has no episode link. Neither result authenticates the API response, operators, source origin, physical outcomes, consent/privacy/retention, or sampling frame.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True, help="exact saved pilot receipt response")
    parser.add_argument("--ledger", type=Path, required=True, help="deterministic pilot field ledger")
    parser.add_argument("--index", type=Path, required=True, help="deterministic pilot episode-audit index")
    parser.add_argument("--audit-root", type=Path, required=True, help="trusted directory containing local source audit reports")
    parser.add_argument("--report", type=Path, help="optional new verification report path; existing files are never overwritten")
    args = parser.parse_args(argv)
    try:
        report = verify_bundle(args.receipt, args.ledger, args.index, args.audit_root)
        encoded = (json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
        if args.report:
            with args.report.open("xb") as stream:
                stream.write(encoded)
        sys.stdout.buffer.write(encoded)
        if report["decision"] == "INCOMPLETE":
            print("INCOMPLETE: pilot evidence bundle is internally consistent but has unresolved sample evidence", file=sys.stderr)
            return 2
        print("PASS: pilot evidence bundle is internally consistent", file=sys.stderr)
        return 0
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: pilot evidence bundle verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
