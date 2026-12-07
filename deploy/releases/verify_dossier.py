#!/usr/bin/env python3
"""Offline verifier for WorldOS Decision Dossiers (worldos-decision-dossier/v1).

Checks file safety, strict JSON syntax without duplicate keys, canonical SHA-256
integrity, and epistemic guardrails. Byte integrity does NOT prove caller
identity, production operation, independent review authenticity, or physical
field truth.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "worldos-decision-dossier/v1"
MAX_DOSSIER_BYTES = 2 * 1024 * 1024  # 2 MiB
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

CANONICAL_KEYS: tuple[str, ...] = (
    "schema_version",
    "job_label",
    "policy_revision",
    "epistemic_boundaries",
    "software_readiness",
    "technical_evidence",
    "human_meaning_review",
    "external_validation_boundary",
)

REQUIRED_EXTERNAL_GATE_IDS: tuple[str, ...] = (
    "oidc_identity_gateway",
    "digest_pinned_host_deployment",
    "production_ops_telemetry_retention",
    "independent_cross_host_workers",
    "partner_representative_physical_trials",
    "qualified_independent_human_review",
)

VERDICT = "INTEGRITY_VERIFIED_DRAFT_ONLY"
BOUNDARY_NOTE = (
    "Byte integrity verified only. This offline check does NOT prove "
    "identity, production operation, or physical field truth."
)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"invalid JSON constant: {token}")


def _read_regular_file_bytes(path: Path) -> bytes:
    """Safely read a regular, non-symlink file bounded by MAX_DOSSIER_BYTES."""
    try:
        lstat_info = os.lstat(path)
    except OSError as exc:
        raise ValueError(f"cannot stat dossier path: {exc}") from exc

    if stat.S_ISLNK(lstat_info.st_mode):
        raise ValueError("refusing to read symlink dossier path")
    if not stat.S_ISREG(lstat_info.st_mode):
        raise ValueError("dossier path must be a regular file")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ValueError(f"cannot open dossier file safely: {exc}") from exc

    try:
        fstat_info = os.fstat(fd)
        if not stat.S_ISREG(fstat_info.st_mode):
            raise ValueError("opened dossier descriptor is not a regular file")
        if fstat_info.st_size > MAX_DOSSIER_BYTES:
            raise ValueError(
                f"dossier file exceeds maximum size of {MAX_DOSSIER_BYTES} bytes"
            )
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            raw = handle.read(MAX_DOSSIER_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)

    if len(raw) > MAX_DOSSIER_BYTES:
        raise ValueError(
            f"dossier file exceeds maximum size of {MAX_DOSSIER_BYTES} bytes"
        )
    return raw


def load_dossier_json(path: Path) -> dict[str, Any]:
    raw = _read_regular_file_bytes(path)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"dossier file is not valid UTF-8: {exc}") from exc

    data = json.loads(
        text,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_json_constant,
    )
    if not isinstance(data, dict):
        raise ValueError("dossier root must be a JSON object")
    return data


def compute_dossier_sha256(data: dict[str, Any]) -> str:
    canonical_payload = {k: data[k] for k in CANONICAL_KEYS}
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _extract_external_gates(boundary: Any) -> dict[str, dict[str, Any]]:
    """Extract gate_id -> gate_object mapping from external_validation_boundary."""
    raw_gates: Any
    if isinstance(boundary, dict) and "gates" in boundary:
        raw_gates = boundary["gates"]
    elif isinstance(boundary, list):
        raw_gates = boundary
    elif isinstance(boundary, dict):
        raw_gates = boundary
    else:
        raise ValueError("external_validation_boundary must be a JSON object or array")

    gates: dict[str, dict[str, Any]] = {}
    if isinstance(raw_gates, list):
        for idx, item in enumerate(raw_gates):
            if not isinstance(item, dict):
                raise ValueError(f"external gate at index {idx} must be a JSON object")
            gate_id = item.get("gate_id") if "gate_id" in item else item.get("id")
            if not isinstance(gate_id, str) or not gate_id.strip():
                raise ValueError(
                    f"external gate at index {idx} must declare a non-empty string id or gate_id"
                )
            if gate_id in gates:
                raise ValueError(f"duplicate external validation gate id: {gate_id}")
            gates[gate_id] = item
    elif isinstance(raw_gates, dict):
        for gate_id, item in raw_gates.items():
            if not isinstance(gate_id, str) or not gate_id.strip():
                raise ValueError("external validation gate id must be a non-empty string")
            if isinstance(item, dict):
                gates[gate_id] = item
            elif gate_id in REQUIRED_EXTERNAL_GATE_IDS:
                raise ValueError(f"external gate {gate_id!r} must be a JSON object")
    else:
        raise ValueError("external_validation_boundary gates must be a JSON array or object")

    return gates


def verify_dossier_data(data: dict[str, Any]) -> dict[str, Any]:
    """Validate dossier structure, canonical digest, and epistemic guardrails."""
    if not isinstance(data, dict):
        raise ValueError("dossier must be a JSON object")

    missing_sections = [k for k in CANONICAL_KEYS if k not in data]
    if missing_sections:
        raise ValueError(
            f"missing required canonical section(s): {', '.join(missing_sections)}"
        )

    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"schema_version must be {SCHEMA_VERSION!r}, got {data.get('schema_version')!r}"
        )

    expected_sha256 = data.get("dossier_sha256")
    if not isinstance(expected_sha256, str) or not SHA256_RE.fullmatch(expected_sha256):
        raise ValueError("dossier_sha256 must be a 64-character lowercase hex digest")

    actual_sha256 = compute_dossier_sha256(data)
    if not hmac.compare_digest(actual_sha256, expected_sha256):
        raise ValueError(
            f"dossier_sha256 mismatch: expected {expected_sha256}, computed {actual_sha256}"
        )

    # Epistemic guardrail 1: human_meaning_review claims gate
    human_review = data["human_meaning_review"]
    if not isinstance(human_review, dict):
        raise ValueError("human_meaning_review must be a JSON object")
    claims_allowed = human_review.get("findings_ledger_claims_allowed")
    if not isinstance(claims_allowed, bool):
        raise ValueError(
            "human_meaning_review.findings_ledger_claims_allowed must be a boolean"
        )
    if claims_allowed:
        receipt_sha256 = human_review.get("governed_review_receipt_sha256")
        if not isinstance(receipt_sha256, str) or not SHA256_RE.fullmatch(receipt_sha256):
            raise ValueError(
                "human_meaning_review.findings_ledger_claims_allowed is true "
                "without a valid 64-character governed_review_receipt_sha256"
            )

    # Epistemic guardrail 2: external_validation_boundary gates
    gates = _extract_external_gates(data["external_validation_boundary"])
    missing_gates = [g for g in REQUIRED_EXTERNAL_GATE_IDS if g not in gates]
    if missing_gates:
        raise ValueError(
            f"missing required external validation gate(s): {', '.join(missing_gates)}"
        )

    external_gates_not_run: list[str] = []
    for gate_id in sorted(gates):
        gate = gates[gate_id]
        status = gate.get("status")
        if not isinstance(status, str) or not status.strip():
            raise ValueError(f"external gate {gate_id!r} must have a non-empty string status")
        normalized_status = status.strip().upper()
        if normalized_status in {"PASS", "PASSED"}:
            evidence_ref = gate.get("governed_evidence_ref")
            evidence_sha256 = gate.get("evidence_sha256")
            if not isinstance(evidence_ref, str) or not evidence_ref.strip():
                raise ValueError(
                    f"external gate {gate_id!r} claims PASS without a non-empty governed_evidence_ref"
                )
            if not isinstance(evidence_sha256, str) or not SHA256_RE.fullmatch(evidence_sha256):
                raise ValueError(
                    f"external gate {gate_id!r} claims PASS without a 64-character lowercase evidence_sha256"
                )
        elif normalized_status == "NOT_RUN":
            external_gates_not_run.append(gate_id)

    return {
        "verdict": VERDICT,
        "assertions_authenticated": False,
        "dossier_sha256": actual_sha256,
        "external_gates_not_run": external_gates_not_run,
        "boundary_note": BOUNDARY_NOTE,
    }


def verify_dossier_file(path: Path) -> dict[str, Any]:
    data = load_dossier_json(path)
    return verify_dossier_data(data)


def format_report_text(report: dict[str, Any]) -> str:
    not_run = report["external_gates_not_run"]
    not_run_text = ", ".join(not_run) if not_run else "none"
    return "\n".join(
        [
            f"verdict: {report['verdict']}",
            f"assertions_authenticated: {str(report['assertions_authenticated']).lower()}",
            f"dossier_sha256: {report['dossier_sha256']}",
            f"external_gates_not_run ({len(not_run)}): {not_run_text}",
            f"boundary_note: {report['boundary_note']}",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier_path", type=Path, help="path to a WorldOS decision dossier JSON file")
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="emit verification report as deterministic JSON",
    )
    args = parser.parse_args(argv)

    try:
        report = verify_dossier_file(args.dossier_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: dossier verification failed: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        print(format_report_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
