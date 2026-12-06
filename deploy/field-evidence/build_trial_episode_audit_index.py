#!/usr/bin/env python3
"""Build a deterministic trial-to-episode-audit index from local audit reports."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any
from secure_file_paths import write_private_file_exclusive

from reconcile_trial_frame import (
    EPISODE_AUDIT_INDEX_SCHEMA,
    LEDGER_SCHEMA,
    STATUSES,
    _load,
    _ref,
    _read_beneath,
    _serialize,
    validate_episode_audit_contract,
)


def _audit_files(root: Path) -> list[str]:
    try:
        info = root.lstat()
    except OSError as exc:
        raise ValueError(f"cannot inspect audit root: {exc}") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("audit root must be a real directory, not a symlink")

    found: list[str] = []

    def visit(directory: Path, prefix: str) -> None:
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except OSError as exc:
            raise ValueError(f"cannot inspect audit directory: {exc}") from exc
        for entry in entries:
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            if entry.is_symlink():
                raise ValueError(f"audit tree contains a symlink: {relative}")
            if entry.is_dir(follow_symlinks=False):
                visit(Path(entry.path), relative)
            elif entry.is_file(follow_symlinks=False) and entry.name.endswith(".json"):
                found.append(relative)

    visit(root, "")
    return found


def build_index(
    ledger_path: Path, audit_root: Path, auditor_allowed_signers: Path | None = None,
    auditor_principal: str | None = None, auditor_allowed_signers_sha256: str | None = None,
) -> dict[str, Any]:
    if auditor_allowed_signers is None or auditor_principal is None or auditor_allowed_signers_sha256 is None:
        raise ValueError("pinned auditor verification policy is required to index signed episode audit reports")
    ledger_bytes, ledger = _load(ledger_path, "trial ledger")
    if ledger.get("schema") != LEDGER_SCHEMA:
        raise ValueError(f"trial ledger schema must be {LEDGER_SCHEMA}")
    study_ref = _ref(ledger.get("study_ref"), "ledger.study_ref")
    trials = ledger.get("trials")
    if not isinstance(trials, list):
        raise ValueError("trial ledger trials must be an array")

    required: set[str] = set()
    seen: set[str] = set()
    for position, item in enumerate(trials):
        if not isinstance(item, dict):
            raise ValueError(f"trial ledger trials[{position}] must be an object")
        trial_ref = _ref(item.get("trial_ref"), f"trial ledger trials[{position}].trial_ref")
        if trial_ref in seen:
            raise ValueError(f"duplicate trial in ledger: {trial_ref}")
        seen.add(trial_ref)
        status = item.get("status")
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError(f"trial ledger trials[{position}].status is not a recognized status")
        if status in {"COMPLETED", "FAILED"}:
            required.add(trial_ref)

    matches: dict[str, dict[str, str]] = {}
    for relative in _audit_files(audit_root):
        raw = _read_beneath(audit_root, relative, f"episode audit report {relative}")
        try:
            report = json.loads(raw, object_pairs_hook=_unique_object)
        except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"episode audit report {relative} is not valid unambiguous JSON: {exc}") from exc
        if not isinstance(report, dict):
            raise ValueError(f"episode audit report {relative} must be a JSON object")
        validate_episode_audit_contract(report, f"episode audit report {relative}", auditor_allowed_signers,
                                        auditor_principal, auditor_allowed_signers_sha256)
        if report.get("study_ref") != study_ref:
            continue
        trial_ref = _ref(report.get("trial_ref"), f"episode audit report {relative}.trial_ref")
        if trial_ref not in required:
            raise ValueError(f"audit report references a non-evaluable or unknown trial: {trial_ref}")
        if trial_ref in matches:
            raise ValueError(f"multiple episode audit reports reference trial: {trial_ref}")
        episode_id = report.get("episode_manifest_id")
        if not isinstance(episode_id, str) or not episode_id.startswith("episode_manifest_"):
            raise ValueError(f"episode audit report {relative} has no valid episode manifest ID")
        matches[trial_ref] = {
            "trial_ref": trial_ref,
            "episode_manifest_id": episode_id,
            "audit_report_path": relative,
            "audit_report_sha256": hashlib.sha256(raw).hexdigest(),
        }

    missing = sorted(required - set(matches))
    if missing:
        raise ValueError(f"evaluable trials are missing episode audit reports: {', '.join(missing)}")
    return {
        "schema": EPISODE_AUDIT_INDEX_SCHEMA,
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        "audits": [matches[trial] for trial in sorted(matches)],
    }


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True, help="exact frozen trial-status ledger")
    parser.add_argument("--audit-root", type=Path, required=True, help="trusted directory containing local audit JSON reports")
    parser.add_argument("--output", type=Path, required=True, help="new index path; existing files are never overwritten")
    parser.add_argument("--auditor-allowed-signers", type=Path, required=True, help="pinned allowed-signers policy for audit reports")
    parser.add_argument("--auditor-principal", required=True, help="configured auditor principal")
    parser.add_argument("--auditor-allowed-signers-sha256", required=True, help="governed digest of the auditor policy")
    args = parser.parse_args(argv)
    try:
        encoded = _serialize(build_index(args.ledger, args.audit_root, args.auditor_allowed_signers,
                                         args.auditor_principal, args.auditor_allowed_signers_sha256))
        write_private_file_exclusive(args.output, encoded, "trial audit index")
        print(f"OK: wrote deterministic trial-to-episode audit index to {args.output}")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: episode audit index build failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
