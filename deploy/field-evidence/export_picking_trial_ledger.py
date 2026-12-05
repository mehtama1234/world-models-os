#!/usr/bin/env python3
"""Export observed and explicitly dispositioned picking trials as a bound ledger."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


ASSIGNMENTS_SCHEMA = "worldos-field-evidence-trial-assignments/v1"
LEDGER_SCHEMA = "worldos-field-evidence-trial-ledger/v1"
STATUSES = {"COMPLETED", "FAILED", "ABORTED", "MISSING", "EXCLUDED"}
OPAQUE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,299}$")
MAX_INPUT_BYTES = 16 * 1024 * 1024


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError(f"{label} exceeds {MAX_INPUT_BYTES} bytes")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return raw, value


def _ref(value: Any, label: str) -> str:
    if not isinstance(value, str) or not OPAQUE_REF.fullmatch(value):
        raise ValueError(f"{label} must be a nonempty opaque identifier")
    return value


def export(board: dict[str, Any], assignments_bytes: bytes) -> bytes:
    if len(assignments_bytes) > MAX_INPUT_BYTES:
        raise ValueError(f"trial assignments exceed {MAX_INPUT_BYTES} bytes")
    try:
        assignments = json.loads(assignments_bytes, object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"trial assignments are not valid unambiguous JSON: {exc}") from exc
    if not isinstance(assignments, dict) or set(assignments) != {
        "schema", "study_ref", "protocol_sha256", "frame_sha256", "assignments"
    }:
        raise ValueError("trial assignments must match the frozen assignment schema")
    if assignments["schema"] != ASSIGNMENTS_SCHEMA:
        raise ValueError(f"trial assignment schema must be {ASSIGNMENTS_SCHEMA}")
    study_ref = _ref(assignments["study_ref"], "assignments.study_ref")
    protocol_sha256 = assignments["protocol_sha256"]
    if not isinstance(protocol_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", protocol_sha256):
        raise ValueError("assignments.protocol_sha256 must be a lowercase SHA-256 digest")
    if not isinstance(board, dict) or not isinstance(board.get("study"), dict):
        raise ValueError("saved picking response must contain a study object")
    if board["study"].get("study_id") != study_ref:
        raise ValueError("saved picking response study ID does not match the frozen assignments")

    frozen = assignments["assignments"]
    if not isinstance(frozen, list) or not frozen:
        raise ValueError("frozen assignments must be a nonempty array")
    assigned: set[str] = set()
    for position, item in enumerate(frozen):
        if not isinstance(item, dict) or set(item) != {"trial_ref", "stratum_ref"}:
            raise ValueError(f"assignments[{position}] must contain trial_ref and stratum_ref")
        trial_ref = _ref(item["trial_ref"], f"assignments[{position}].trial_ref")
        _ref(item["stratum_ref"], f"assignments[{position}].stratum_ref")
        if trial_ref in assigned:
            raise ValueError(f"duplicate frozen trial assignment: {trial_ref}")
        assigned.add(trial_ref)

    trials = board.get("trials")
    if not isinstance(trials, list) or len(trials) != len(assigned):
        raise ValueError("saved picking response must contain every frozen assigned trial exactly once")
    observed: dict[str, str] = {}
    seen: set[str] = set()
    for position, trial in enumerate(trials):
        if not isinstance(trial, dict):
            raise ValueError(f"trials[{position}] must be an object")
        trial_ref = _ref(trial.get("trial_id"), f"trials[{position}].trial_id")
        if trial_ref not in assigned:
            raise ValueError(f"saved response contains an unassigned trial: {trial_ref}")
        if trial_ref in seen:
            raise ValueError(f"duplicate saved trial: {trial_ref}")
        seen.add(trial_ref)
        observation = trial.get("observation")
        disposition = trial.get("disposition")
        if observation is not None and not isinstance(observation, dict):
            raise ValueError(f"trials[{position}].observation must be an object or null")
        if disposition is not None and not isinstance(disposition, dict):
            raise ValueError(f"trials[{position}].disposition must be an object or null")
        if observation is not None and disposition is not None:
            raise ValueError(f"trial {trial_ref} cannot have both an observation and a terminal disposition")
        if observation is not None:
            observed[trial_ref] = "COMPLETED"
        elif disposition is not None:
            status = disposition.get("status")
            if not isinstance(status, str) or status not in STATUSES - {"COMPLETED"}:
                raise ValueError(f"trial {trial_ref} has an unknown terminal disposition")
            if not isinstance(disposition.get("reason"), str) or not disposition["reason"].strip():
                raise ValueError(f"trial {trial_ref} disposition is missing its reason")
            if not isinstance(disposition.get("operator"), str) or not disposition["operator"].strip():
                raise ValueError(f"trial {trial_ref} disposition is missing its operator")
            if not isinstance(disposition.get("recorded_at"), str) or not disposition["recorded_at"].strip():
                raise ValueError(f"trial {trial_ref} disposition is missing its recorded time")
            if status == "FAILED" and not (
                disposition.get("physical_run_ref") and disposition.get("episode_manifest_id")
            ):
                raise ValueError(f"failed trial {trial_ref} is missing its physical run or episode manifest reference")
            observed[trial_ref] = status
    if seen != assigned:
        raise ValueError("saved picking response does not match every frozen assigned trial")

    ledger = {
        "schema": LEDGER_SCHEMA,
        "study_ref": study_ref,
        "protocol_sha256": protocol_sha256,
        "assignments_sha256": hashlib.sha256(assignments_bytes).hexdigest(),
        # Unresolved trials stay unaccounted so reconciliation exposes the gap.
        "trials": [{"trial_ref": ref, "status": observed[ref]} for ref in sorted(observed)],
    }
    return (json.dumps(ledger, sort_keys=True, indent=2) + "\n").encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study-response", type=Path, required=True, help="saved GET picking study response")
    parser.add_argument("--assignments", type=Path, required=True, help="exact frozen assignments JSON")
    parser.add_argument("--ledger", type=Path, required=True, help="new status ledger path; never overwritten")
    args = parser.parse_args(argv)
    try:
        _, board = _load(args.study_response, "saved picking response")
        assignments_bytes, _ = _load(args.assignments, "trial assignments")
        ledger_bytes = export(board, assignments_bytes)
        with args.ledger.open("xb") as stream:
            stream.write(ledger_bytes)
        print(f"OK: wrote picking trial status ledger to {args.ledger}")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: picking trial ledger export failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
