#!/usr/bin/env python3
"""Export deterministic reconciliation inputs from a saved picking study response."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any


FRAME_SCHEMA = "worldos-field-evidence-trial-frame/v1"
ASSIGNMENTS_SCHEMA = "worldos-field-evidence-trial-assignments/v1"
MAX_INPUT_BYTES = 16 * 1024 * 1024
OPAQUE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,299}$")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _opaque(value: Any, label: str) -> str:
    if not isinstance(value, str) or not OPAQUE_REF.fullmatch(value):
        raise ValueError(f"{label} must be an opaque identifier")
    return value


def export(board: dict[str, Any]) -> tuple[bytes, bytes]:
    if not isinstance(board, dict) or not isinstance(board.get("study"), dict):
        raise ValueError("saved picking response must contain a study object")
    study = board["study"]
    study_ref = _opaque(study.get("study_id"), "study.study_id")
    incumbent = _opaque(study.get("incumbent"), "study.incumbent")
    candidate = _opaque(study.get("candidate"), "study.candidate")
    conditions = study.get("conditions")
    trials = board.get("trials")
    if not isinstance(conditions, list) or not conditions or not isinstance(trials, list) or not trials:
        raise ValueError("saved picking response must contain nonempty conditions and trials")

    expected: dict[str, tuple[str, set[str]]] = {}
    expected_trials: dict[str, tuple[str, str, str]] = {}
    for index, condition in enumerate(conditions):
        if not isinstance(condition, dict):
            raise ValueError(f"study.conditions[{index}] must be an object")
        setup = _opaque(condition.get("setup"), f"study.conditions[{index}].setup")
        if setup in expected:
            raise ValueError(f"duplicate setup in frozen study: {setup}")
        expected[setup] = (setup, {incumbent, candidate})
        for role, revision in (("incumbent", incumbent), ("candidate", candidate)):
            expected_trial_ref = hashlib.sha256(_canonical([study_ref, index, role])).hexdigest()
            expected_trials[expected_trial_ref] = (setup, revision, role)

    seen_trial_ids: set[str] = set()
    roles_by_setup: dict[str, set[str]] = {setup: set() for setup in expected}
    assignment_rows = []
    for index, trial in enumerate(trials):
        if not isinstance(trial, dict):
            raise ValueError(f"trials[{index}] must be an object")
        trial_ref = _opaque(trial.get("trial_id"), f"trials[{index}].trial_id")
        setup = _opaque(trial.get("setup"), f"trials[{index}].setup")
        revision = _opaque(trial.get("revision"), f"trials[{index}].revision")
        role = trial.get("role")
        if trial_ref in seen_trial_ids:
            raise ValueError(f"duplicate frozen trial ID: {trial_ref}")
        if trial_ref not in expected_trials:
            raise ValueError(f"trial {trial_ref} does not match a deterministic frozen trial ID")
        if (setup, revision, role) != expected_trials[trial_ref]:
            raise ValueError(f"trial {trial_ref} does not match a frozen setup and revision")
        if setup not in expected:
            raise ValueError(f"trial {trial_ref} references an unknown frozen setup")
        if role in roles_by_setup[setup]:
            raise ValueError(f"duplicate {role} assignment for setup: {setup}")
        seen_trial_ids.add(trial_ref)
        roles_by_setup[setup].add(role)
        assignment_rows.append({"trial_ref": trial_ref, "stratum_ref": setup})
    if any(roles != {"incumbent", "candidate"} for roles in roles_by_setup.values()):
        raise ValueError("each frozen setup must have exactly one incumbent and one candidate trial")
    if len(trials) != 2 * len(conditions):
        raise ValueError("frozen trial count does not match the paired condition checklist")

    protocol_sha256 = hashlib.sha256(_canonical(study)).hexdigest()
    frame = {
        "schema": FRAME_SCHEMA,
        "study_ref": study_ref,
        "protocol_sha256": protocol_sha256,
        "strata": [
            {"stratum_ref": setup, "target_evaluable_trials": 2}
            for setup in sorted(expected)
        ],
    }
    frame_bytes = (json.dumps(frame, sort_keys=True, indent=2) + "\n").encode("utf-8")
    assignments = {
        "schema": ASSIGNMENTS_SCHEMA,
        "study_ref": study_ref,
        "protocol_sha256": protocol_sha256,
        "frame_sha256": hashlib.sha256(frame_bytes).hexdigest(),
        "assignments": sorted(assignment_rows, key=lambda row: row["trial_ref"]),
    }
    assignments_bytes = (json.dumps(assignments, sort_keys=True, indent=2) + "\n").encode("utf-8")
    return frame_bytes, assignments_bytes


def _write_new(path: Path, content: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study-response", required=True, type=Path, help="saved GET /api/v1/picking/studies/{study_id} JSON response")
    parser.add_argument("--frame", required=True, type=Path, help="new frame JSON output path")
    parser.add_argument("--assignments", required=True, type=Path, help="new assignments JSON output path")
    args = parser.parse_args()
    try:
        raw = args.study_response.read_bytes()
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError(f"study response exceeds {MAX_INPUT_BYTES} bytes")
        board = json.loads(raw, object_pairs_hook=_unique_object)
        frame, assignments = export(board)
        if args.frame == args.assignments:
            raise ValueError("frame and assignments must use different output paths")
        _write_new(args.frame, frame)
        try:
            _write_new(args.assignments, assignments)
        except BaseException:
            args.frame.unlink(missing_ok=True)
            raise
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "decision": "EXPORTED_UNSIGNED_LOCAL_INPUTS",
        "frame_sha256": hashlib.sha256(frame).hexdigest(),
        "assignments_sha256": hashlib.sha256(assignments).hexdigest(),
        "trial_count": len(json.loads(assignments)["assignments"]),
        "trust_limit": "Saved API response and operator-supplied study bytes are not authenticated by this exporter.",
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
