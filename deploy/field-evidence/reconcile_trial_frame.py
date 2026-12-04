#!/usr/bin/env python3
"""Reconcile a frozen field-trial frame, assignment list, and outcome ledger offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


FRAME_SCHEMA = "worldos-field-evidence-trial-frame/v1"
ASSIGNMENTS_SCHEMA = "worldos-field-evidence-trial-assignments/v1"
LEDGER_SCHEMA = "worldos-field-evidence-trial-ledger/v1"
REPORT_SCHEMA = "worldos-field-evidence-trial-reconciliation/v1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
OPAQUE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,299}$")
STATUSES = {"COMPLETED", "FAILED", "ABORTED", "MISSING", "EXCLUDED"}
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_REPORT_BYTES = 4 * 1024 * 1024


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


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


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise ValueError(f"{label} must be a lowercase SHA-256 digest")
    return value


def _exact_keys(value: dict[str, Any], keys: set[str], label: str) -> None:
    if set(value) != keys:
        raise ValueError(f"{label} must contain exactly {', '.join(sorted(keys))}")


def _serialize(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def reconcile(frame_path: Path, assignments_path: Path, ledger_path: Path) -> dict[str, Any]:
    frame_bytes, frame = _load(frame_path, "trial frame")
    assignments_bytes, assignments = _load(assignments_path, "trial assignments")
    ledger_bytes, ledger = _load(ledger_path, "trial ledger")
    _exact_keys(frame, {"schema", "study_ref", "protocol_sha256", "strata"}, "trial frame")
    _exact_keys(assignments, {"schema", "study_ref", "protocol_sha256", "frame_sha256", "assignments"}, "trial assignments")
    _exact_keys(ledger, {"schema", "study_ref", "protocol_sha256", "assignments_sha256", "trials"}, "trial ledger")
    if frame["schema"] != FRAME_SCHEMA or assignments["schema"] != ASSIGNMENTS_SCHEMA or ledger["schema"] != LEDGER_SCHEMA:
        raise ValueError("input schema does not match the frozen field-trial reconciliation schemas")

    study_ref = _ref(frame["study_ref"], "study_ref")
    protocol_sha256 = _digest(frame["protocol_sha256"], "protocol_sha256")
    for label, document in (("assignments", assignments), ("ledger", ledger)):
        if _ref(document["study_ref"], f"{label}.study_ref") != study_ref:
            raise ValueError(f"{label} study_ref does not match the frozen frame")
        if _digest(document["protocol_sha256"], f"{label}.protocol_sha256") != protocol_sha256:
            raise ValueError(f"{label} protocol digest does not match the frozen frame")
    if _digest(assignments["frame_sha256"], "assignments.frame_sha256") != hashlib.sha256(frame_bytes).hexdigest():
        raise ValueError("assignments do not bind to the exact frozen frame bytes")
    if _digest(ledger["assignments_sha256"], "ledger.assignments_sha256") != hashlib.sha256(assignments_bytes).hexdigest():
        raise ValueError("trial ledger does not bind to the exact frozen assignment bytes")

    strata = frame["strata"]
    if not isinstance(strata, list) or not strata:
        raise ValueError("trial frame strata must be a nonempty array")
    targets: dict[str, int] = {}
    for index, item in enumerate(strata):
        if not isinstance(item, dict):
            raise ValueError(f"strata[{index}] must be an object")
        _exact_keys(item, {"stratum_ref", "target_evaluable_trials"}, f"strata[{index}]")
        ref = _ref(item["stratum_ref"], f"strata[{index}].stratum_ref")
        target = item["target_evaluable_trials"]
        if isinstance(target, bool) or not isinstance(target, int) or target < 1:
            raise ValueError(f"strata[{index}].target_evaluable_trials must be a positive integer")
        if ref in targets:
            raise ValueError(f"duplicate frame stratum: {ref}")
        targets[ref] = target

    assignment_list = assignments["assignments"]
    if not isinstance(assignment_list, list) or not assignment_list:
        raise ValueError("assignments must be a nonempty array")
    assigned: dict[str, str] = {}
    for index, item in enumerate(assignment_list):
        if not isinstance(item, dict):
            raise ValueError(f"assignments[{index}] must be an object")
        _exact_keys(item, {"trial_ref", "stratum_ref"}, f"assignments[{index}]")
        trial = _ref(item["trial_ref"], f"assignments[{index}].trial_ref")
        stratum = _ref(item["stratum_ref"], f"assignments[{index}].stratum_ref")
        if trial in assigned:
            raise ValueError(f"duplicate assigned trial: {trial}")
        if stratum not in targets:
            raise ValueError(f"assignment references an unknown stratum: {stratum}")
        assigned[trial] = stratum
    assigned_by_stratum = {ref: 0 for ref in targets}
    for stratum in assigned.values():
        assigned_by_stratum[stratum] += 1
    undersampled = [ref for ref, target in targets.items() if assigned_by_stratum[ref] < target]
    if undersampled:
        raise ValueError(f"frozen assignments are below target for strata: {', '.join(sorted(undersampled))}")

    trial_list = ledger["trials"]
    if not isinstance(trial_list, list):
        raise ValueError("trial ledger trials must be an array")
    observed: dict[str, str] = {}
    for index, item in enumerate(trial_list):
        if not isinstance(item, dict):
            raise ValueError(f"trials[{index}] must be an object")
        _exact_keys(item, {"trial_ref", "status"}, f"trials[{index}]")
        trial = _ref(item["trial_ref"], f"trials[{index}].trial_ref")
        status = item["status"]
        if trial not in assigned:
            raise ValueError(f"ledger contains an unassigned trial: {trial}")
        if trial in observed:
            raise ValueError(f"duplicate ledger trial: {trial}")
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError(f"trials[{index}].status must be one of {', '.join(sorted(STATUSES))}")
        observed[trial] = status

    by_stratum = {ref: {status: 0 for status in sorted(STATUSES)} for ref in targets}
    unaccounted = []
    for trial, stratum in assigned.items():
        status = observed.get(trial)
        if status is None:
            unaccounted.append(trial)
        else:
            by_stratum[stratum][status] += 1
    summaries = []
    all_targets_met = True
    for ref in sorted(targets):
        counts = by_stratum[ref]
        evaluable = counts["COMPLETED"] + counts["FAILED"]
        target_met = evaluable >= targets[ref]
        all_targets_met = all_targets_met and target_met
        summaries.append({
            "stratum_ref": ref,
            "target_evaluable_trials": targets[ref],
            "assigned_trials": assigned_by_stratum[ref],
            "ledger_status_counts": counts,
            "evaluable_trials": evaluable,
            "target_status": "TARGET_MET" if target_met else "TARGET_GAP",
        })
    return {
        "schema": REPORT_SCHEMA,
        "decision": ("INCOMPLETE_LEDGER" if unaccounted else "TARGET_COUNT_MET" if all_targets_met else "TARGET_COUNT_GAP"),
        "study_ref": study_ref,
        "protocol_sha256": protocol_sha256,
        "frame_sha256": hashlib.sha256(frame_bytes).hexdigest(),
        "assignments_sha256": hashlib.sha256(assignments_bytes).hexdigest(),
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        "assigned_trial_count": len(assigned),
        "ledger_trial_count": len(observed),
        "unaccounted_trial_count": len(unaccounted),
        "unaccounted_trial_refs": sorted(unaccounted),
        "strata": summaries,
        "all_stratum_targets_met": all_targets_met,
        "scope": "This reconciles supplied frozen frame, assignments, and status ledger only. COMPLETED and FAILED count as evaluable; ABORTED, MISSING, EXCLUDED, and unaccounted assignments remain visible. It does not establish sampling representativeness, consent, privacy, safety approval, outcome validity, or physical evidence authenticity.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", type=Path, help="write a deterministic local reconciliation report")
    mode.add_argument("--verify", type=Path, help="compare a saved report against current inputs")
    parser.add_argument("--frame", type=Path, required=True, help="frozen metadata-only stratum frame")
    parser.add_argument("--assignments", type=Path, required=True, help="frozen trial-to-stratum assignments")
    parser.add_argument("--ledger", type=Path, required=True, help="status ledger with one row per accounted trial")
    args = parser.parse_args(argv)
    try:
        expected = _serialize(reconcile(args.frame, args.assignments, args.ledger))
        if args.create:
            if args.create.exists():
                raise ValueError("refusing to overwrite an existing reconciliation report")
            args.create.write_bytes(expected)
            print(f"OK: wrote reconciliation report to {args.create}")
        else:
            report_bytes, report = _load(args.verify, "saved reconciliation report")
            if len(report_bytes) > MAX_REPORT_BYTES or _serialize(report) != expected:
                raise ValueError("saved report does not match the current frame, assignments, and trial ledger")
            print("OK: frozen frame and trial ledger reconcile with saved report")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: trial-frame reconciliation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
