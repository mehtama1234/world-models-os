#!/usr/bin/env python3
"""Reconcile a frozen field-trial frame, assignment list, and outcome ledger offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any

from episode_audit_attestation import verify_report


FRAME_SCHEMA = "worldos-field-evidence-trial-frame/v1"
ASSIGNMENTS_SCHEMA = "worldos-field-evidence-trial-assignments/v1"
LEDGER_SCHEMA = "worldos-field-evidence-trial-ledger/v1"
REPORT_SCHEMA = "worldos-field-evidence-trial-reconciliation/v1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
OPAQUE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,299}$")
STATUSES = {"COMPLETED", "FAILED", "ABORTED", "MISSING", "EXCLUDED"}
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_REPORT_BYTES = 4 * 1024 * 1024
EPISODE_AUDIT_INDEX_SCHEMA = "worldos-field-evidence-trial-episode-audit-index/v1"
EPISODE_AUDIT_SCHEMA = "worldos-episode-source-receipt-audit/v2"


def validate_episode_audit_contract(
    audit: Any, label: str, auditor_allowed_signers: Path,
    auditor_principal: str, auditor_allowed_signers_sha256: str,
) -> None:
    """Require the exact evidence scope promised by the v2 local audit report."""
    if (
        not isinstance(audit, dict)
        or audit.get("schema") != EPISODE_AUDIT_SCHEMA
        or audit.get("decision") != "PASS"
    ):
        raise ValueError(f"{label} is not a passing local source-receipt audit")
    if audit.get("source_hash_status") != "OPERATOR_SUPPLIED_UNVERIFIED":
        raise ValueError(f"{label} source trust status is unexpected")
    if audit.get("receipt_content_status") != "LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY":
        raise ValueError(f"{label} lacks verified source-receipt signature status")
    if (
        audit.get("receipt_signature_verified") is not True
        or audit.get("receipt_signer_identity_verified") is not False
    ):
        raise ValueError(f"{label} signature scope is invalid")
    if audit.get("source_manifest_binding_verified") is not True:
        raise ValueError(f"{label} lacks verified source-manifest binding")
    principal = audit.get("receipt_signer_principal")
    if not isinstance(principal, str) or not principal.strip():
        raise ValueError(f"{label} signer principal is missing")
    for field in (
        "episode_manifest_sha256",
        "receipt_sha256",
        "receipt_signature_sha256",
        "receipt_allowed_signers_sha256",
        "source_sha256",
    ):
        _digest(audit.get(field), f"{label}.{field}")
    verify_report(audit, auditor_allowed_signers, auditor_principal, auditor_allowed_signers_sha256)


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


def _read_beneath(root: Path, relative: str, label: str) -> bytes:
    if (
        not isinstance(relative, str)
        or not relative
        or "\\" in relative
        or relative.startswith("/")
        or any(part in {"", ".", ".."} for part in relative.split("/"))
    ):
        raise ValueError(f"{label} path must be a relative POSIX path below the audit root")
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise ValueError("platform must support no-follow audit file access")
    try:
        root_info = root.lstat()
        if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode):
            raise ValueError("episode audit root must be a real directory, not a symlink")
        directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ValueError(f"cannot safely open episode audit root: {exc}") from exc
    try:
        parts = relative.split("/")
        for part in parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory_fd)
    except OSError as exc:
        raise ValueError(f"cannot safely open {label}") from exc
    finally:
        os.close(directory_fd)
    try:
        before = os.fstat(file_fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"{label} must be a regular file")
        raw = bytearray()
        while chunk := os.read(file_fd, min(1024 * 1024, MAX_REPORT_BYTES + 1 - len(raw))):
            raw.extend(chunk)
            if len(raw) > MAX_REPORT_BYTES:
                raise ValueError(f"{label} exceeds {MAX_REPORT_BYTES} bytes")
        after = os.fstat(file_fd)
        identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if identity_before != identity_after or len(raw) != before.st_size:
            raise ValueError(f"{label} changed while being read")
        return bytes(raw)
    finally:
        os.close(file_fd)


def _parse_object(raw: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _audit_trial_links(
    study_ref: str,
    ledger_bytes: bytes,
    observed: dict[str, str],
    index_path: Path,
    audit_root: Path,
    auditor_allowed_signers: Path,
    auditor_principal: str,
    auditor_allowed_signers_sha256: str,
) -> dict[str, Any]:
    index_bytes, index = _load(index_path, "episode audit index")
    _exact_keys(index, {"schema", "ledger_sha256", "audits"}, "episode audit index")
    if index["schema"] != EPISODE_AUDIT_INDEX_SCHEMA:
        raise ValueError(f"episode audit index schema must be {EPISODE_AUDIT_INDEX_SCHEMA}")
    if _digest(index["ledger_sha256"], "episode audit index.ledger_sha256") != hashlib.sha256(ledger_bytes).hexdigest():
        raise ValueError("episode audit index does not bind to the exact trial ledger bytes")
    entries = index["audits"]
    if not isinstance(entries, list):
        raise ValueError("episode audit index audits must be an array")
    required_trials = {trial for trial, status in observed.items() if status in {"COMPLETED", "FAILED"}}
    linked: dict[str, dict[str, str]] = {}
    seen_episode_ids: set[str] = set()
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"episode audit index audits[{position}] must be an object")
        _exact_keys(entry, {"trial_ref", "episode_manifest_id", "audit_report_path", "audit_report_sha256"}, f"episode audit index audits[{position}]")
        trial = _ref(entry["trial_ref"], f"episode audit index audits[{position}].trial_ref")
        if trial not in required_trials:
            raise ValueError(f"episode audit index includes a non-evaluable or unknown trial: {trial}")
        if trial in linked:
            raise ValueError(f"duplicate episode audit binding for trial: {trial}")
        episode_id = _ref(entry["episode_manifest_id"], f"episode audit index audits[{position}].episode_manifest_id")
        if not episode_id.startswith("episode_manifest_"):
            raise ValueError(f"episode audit index audits[{position}].episode_manifest_id has an unexpected prefix")
        if episode_id in seen_episode_ids:
            raise ValueError(f"episode manifest is linked to more than one trial: {episode_id}")
        report_path = entry["audit_report_path"]
        report_sha256 = _digest(entry["audit_report_sha256"], f"episode audit index audits[{position}].audit_report_sha256")
        report_bytes = _read_beneath(audit_root, report_path, f"episode audit report for {trial}")
        if hashlib.sha256(report_bytes).hexdigest() != report_sha256:
            raise ValueError(f"episode audit report bytes do not match the indexed digest for {trial}")
        audit = _parse_object(report_bytes, f"episode audit report for {trial}")
        validate_episode_audit_contract(audit, f"episode audit report for {trial}", auditor_allowed_signers,
                                        auditor_principal, auditor_allowed_signers_sha256)
        if audit.get("episode_manifest_id") != episode_id:
            raise ValueError(f"episode audit report manifest ID does not match the index for {trial}")
        if audit.get("study_ref") != study_ref:
            raise ValueError(f"episode audit report study reference does not match the frozen frame for {trial}")
        if audit.get("trial_ref") != trial:
            raise ValueError(f"episode audit report trial reference does not match the frozen assignment for {trial}")
        seen_episode_ids.add(episode_id)
        linked[trial] = {"episode_manifest_id": episode_id, "audit_report_sha256": report_sha256}
    missing = sorted(required_trials - set(linked))
    if missing:
        raise ValueError(f"evaluable trials are missing episode audit bindings: {', '.join(missing)}")
    bindings = [
        {"trial_ref": trial, **linked[trial]}
        for trial in sorted(linked)
    ]
    return {
        "schema": EPISODE_AUDIT_INDEX_SCHEMA,
        "study_ref": study_ref,
        "index_sha256": hashlib.sha256(index_bytes).hexdigest(),
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        "evaluable_trial_count": len(required_trials),
        "linked_evaluable_trial_count": len(linked),
        "status": "ALL_EVALUABLE_TRIALS_LINKED_TO_SIGNED_LOCAL_AUDITS",
        "bindings": bindings,
    }


def reconcile(
    frame_path: Path,
    assignments_path: Path,
    ledger_path: Path,
    episode_audit_index_path: Path | None = None,
    audit_root: Path | None = None,
    auditor_allowed_signers: Path | None = None,
    auditor_principal: str | None = None,
    auditor_allowed_signers_sha256: str | None = None,
) -> dict[str, Any]:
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
    report = {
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
        "scope": "This reconciles the supplied frozen frame, assignments, status ledger, and any configured episode-audit reports. COMPLETED and FAILED count as evaluable; ABORTED, MISSING, EXCLUDED, and unaccounted assignments remain visible. Audit attestations verify possession of a configured key and exact report content only; they do not establish signer identity, API-response authenticity, sampling representativeness, consent, privacy, safety approval, outcome validity, or physical evidence authenticity.",
    }
    if episode_audit_index_path is not None:
        if audit_root is None or auditor_allowed_signers is None or auditor_principal is None or auditor_allowed_signers_sha256 is None:
            raise ValueError("episode audit index, audit root, and pinned auditor verification policy are required together")
    elif any(value is not None for value in (audit_root, auditor_allowed_signers, auditor_principal, auditor_allowed_signers_sha256)):
        raise ValueError("audit root and auditor verification policy require an episode audit index")
    if episode_audit_index_path is not None and audit_root is not None:
        report["episode_audit_links"] = _audit_trial_links(
            study_ref, ledger_bytes, observed, episode_audit_index_path, audit_root,
            auditor_allowed_signers, auditor_principal, auditor_allowed_signers_sha256,
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", type=Path, help="write a deterministic local reconciliation report")
    mode.add_argument("--verify", type=Path, help="compare a saved report against current inputs")
    parser.add_argument("--frame", type=Path, required=True, help="frozen metadata-only stratum frame")
    parser.add_argument("--assignments", type=Path, required=True, help="frozen trial-to-stratum assignments")
    parser.add_argument("--ledger", type=Path, required=True, help="status ledger with one row per accounted trial")
    parser.add_argument("--episode-audit-index", type=Path, help="optional index binding every evaluable trial to a saved episode audit report")
    parser.add_argument("--audit-root", type=Path, help="trusted local directory containing the indexed episode audit reports")
    parser.add_argument("--auditor-allowed-signers", type=Path, help="auditor allowed-signers policy for signed audit reports")
    parser.add_argument("--auditor-principal", help="expected principal in each audit report attestation")
    parser.add_argument("--auditor-allowed-signers-sha256", help="pinned digest of the auditor allowed-signers policy")
    args = parser.parse_args(argv)
    try:
        expected = _serialize(reconcile(args.frame, args.assignments, args.ledger, args.episode_audit_index, args.audit_root,
                                        args.auditor_allowed_signers, args.auditor_principal,
                                        args.auditor_allowed_signers_sha256))
        if args.create:
            if args.create.exists():
                raise ValueError("refusing to overwrite an existing reconciliation report")
            args.create.write_bytes(expected)
            print(f"OK: wrote reconciliation report to {args.create}")
        else:
            report_bytes, report = _load(args.verify, "saved reconciliation report")
            if len(report_bytes) > MAX_REPORT_BYTES or _serialize(report) != expected:
                raise ValueError("saved report does not match the current frame, assignments, trial ledger, or configured episode-audit reports")
            print("OK: frozen frame, trial ledger, and configured episode-audit links match the saved report")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: trial-frame reconciliation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
