#!/usr/bin/env python3
"""Link pilot field observations to local episode/source audits without contacting WorldOS."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any
from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive

from build_trial_episode_audit_index import _audit_files, _unique_object
from export_pilot_field_ledger import (
    LEDGER_SCHEMA as PILOT_LEDGER_SCHEMA,
    TIMESTAMP_LEDGER_SCHEMA as TIMESTAMP_PILOT_LEDGER_SCHEMA,
    LEGACY_LEDGER_SCHEMA as LEGACY_PILOT_LEDGER_SCHEMA,
)
from reconcile_trial_frame import _read_beneath, _serialize, validate_episode_audit_contract


INDEX_SCHEMA = "worldos-field-evidence-pilot-episode-audit-index/v1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_INPUT_BYTES = 64 * 1024 * 1024


def _load(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    raw = read_bounded_regular_file(path, MAX_INPUT_BYTES, label)
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(f"invalid number: {item}")))
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return raw, value


def _hash(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise ValueError(f"{label} must be a lowercase SHA-256 digest")
    return value


def build_index(
    ledger_path: Path, audit_root: Path, auditor_allowed_signers: Path | None = None,
    auditor_principal: str | None = None, auditor_allowed_signers_sha256: str | None = None,
) -> dict[str, Any]:
    if auditor_allowed_signers is None or auditor_principal is None or auditor_allowed_signers_sha256 is None:
        raise ValueError("pinned auditor verification policy is required to index signed episode audit reports")
    ledger_bytes, ledger = _load(ledger_path, "pilot field ledger")
    if ledger.get("schema") not in {PILOT_LEDGER_SCHEMA, TIMESTAMP_PILOT_LEDGER_SCHEMA, LEGACY_PILOT_LEDGER_SCHEMA}:
        raise ValueError("pilot ledger schema is unsupported")
    if ledger.get("decision") != "EXPORTED_UNVERIFIED":
        raise ValueError("pilot ledger must remain EXPORTED_UNVERIFIED")
    ledger_core = {key: value for key, value in ledger.items() if key != "ledger_sha256"}
    ledger_digest = hashlib.sha256(json.dumps(ledger_core, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
    if ledger.get("ledger_sha256") != ledger_digest:
        raise ValueError("pilot field ledger digest does not match its contents")
    pilot_ref = ledger.get("pilot_ref")
    if not isinstance(pilot_ref, str) or not pilot_ref.startswith("pilot_"):
        raise ValueError("pilot_ref must identify a saved pilot")
    jobs = ledger.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("pilot ledger jobs must be a nonempty array")

    required: dict[str, dict[str, Any]] = {}
    entries: list[dict[str, Any]] = []
    seen_jobs: set[str] = set()
    for job_position, job in enumerate(jobs):
        if not isinstance(job, dict) or not isinstance(job.get("job_ref"), str):
            raise ValueError(f"pilot jobs[{job_position}] must contain a job_ref")
        job_ref = job["job_ref"]
        if job_ref in seen_jobs:
            raise ValueError(f"duplicate pilot job reference: {job_ref}")
        seen_jobs.add(job_ref)
        opportunities = job.get("opportunities")
        if not isinstance(opportunities, list) or job.get("sample_size") != len(opportunities):
            raise ValueError(f"pilot job {job_ref} sample size does not match its opportunities")
        for position, row in enumerate(opportunities):
            label = f"pilot job {job_ref} opportunities[{position}]"
            if not isinstance(row, dict) or not isinstance(row.get("physical_run_ref"), str) or not row["physical_run_ref"]:
                raise ValueError(f"{label} must identify a physical run")
            run_ref = row["physical_run_ref"]
            if run_ref in required:
                raise ValueError(f"duplicate pilot sample reference: {run_ref}")
            status = row.get("status")
            if status == "MISSING":
                if any(row.get(field) is not None for field in (
                    "episode_manifest_id", "episode_manifest_sha256", "study_ref", "trial_ref",
                    "source_episode_sha256", "observation_sha256",
                )):
                    raise ValueError(f"{label} is missing but contains observation or episode evidence")
                entries.append({"job_ref": job_ref, "physical_run_ref": run_ref,
                                "status": "MISSING", "audit_status": "UNRESOLVED_MISSING_OUTCOME"})
            elif status == "COMPLETED":
                episode_id = row.get("episode_manifest_id")
                if episode_id is None:
                    if any(row.get(field) is not None for field in (
                        "episode_manifest_sha256", "study_ref", "trial_ref", "source_episode_sha256",
                    )):
                        raise ValueError(f"{label} has partial episode linkage without a manifest")
                    _hash(row.get("observation_sha256"), f"{label}.observation_sha256")
                    entries.append({"job_ref": job_ref, "physical_run_ref": run_ref,
                                    "status": "COMPLETED", "audit_status": "UNRESOLVED_UNLINKED"})
                else:
                    if not isinstance(episode_id, str) or not episode_id.startswith("episode_manifest_"):
                        raise ValueError(f"{label} has an invalid episode manifest ID")
                    _hash(row.get("observation_sha256"), f"{label}.observation_sha256")
                    if row.get("study_ref") != pilot_ref or row.get("trial_ref") != run_ref:
                        raise ValueError(f"{label} episode link does not match this pilot and physical run")
                    manifest_sha = _hash(row.get("episode_manifest_sha256"), f"{label}.episode_manifest_sha256")
                    source_sha = _hash(row.get("source_episode_sha256"), f"{label}.source_episode_sha256")
                    required[run_ref] = {"job_ref": job_ref, "episode_manifest_id": episode_id,
                                         "episode_manifest_sha256": manifest_sha,
                                         "source_episode_sha256": source_sha}
                    entries.append({"job_ref": job_ref, "physical_run_ref": run_ref,
                                    "status": "COMPLETED", "episode_manifest_id": episode_id,
                                    "audit_status": "PENDING_LOCAL_SOURCE_AUDIT"})
            else:
                raise ValueError(f"{label} status must be COMPLETED or MISSING")

    reports: dict[str, dict[str, str]] = {}
    for relative in _audit_files(audit_root):
        raw = _read_beneath(audit_root, relative, f"episode audit report {relative}")
        try:
            report = json.loads(raw, object_pairs_hook=_unique_object)
        except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"episode audit report {relative} is not valid unambiguous JSON: {exc}") from exc
        validate_episode_audit_contract(report, f"episode audit report {relative}", auditor_allowed_signers,
                                        auditor_principal, auditor_allowed_signers_sha256)
        if report.get("study_ref") != pilot_ref:
            continue
        run_ref = report.get("trial_ref")
        if not isinstance(run_ref, str) or run_ref not in required:
            raise ValueError(f"episode audit report {relative} references an unlinked, missing, or unknown pilot run")
        expected = required[run_ref]
        if run_ref in reports:
            raise ValueError(f"multiple episode audit reports reference pilot run: {run_ref}")
        if report.get("episode_manifest_id") != expected["episode_manifest_id"]:
            raise ValueError(f"episode audit report {relative} references a different manifest for run {run_ref}")
        if report.get("episode_manifest_sha256") != expected["episode_manifest_sha256"]:
            raise ValueError(f"episode audit report {relative} manifest digest does not match pilot run {run_ref}")
        if report.get("source_sha256") != expected["source_episode_sha256"]:
            raise ValueError(f"episode audit report {relative} source digest does not match pilot run {run_ref}")
        reports[run_ref] = {"path": relative, "sha256": hashlib.sha256(raw).hexdigest()}

    missing = sorted(set(required) - set(reports))
    if missing:
        raise ValueError("linked pilot observations are missing local source audits: " + ", ".join(missing))
    indexed = []
    for entry in entries:
        row = dict(entry)
        if row["physical_run_ref"] in reports:
            audit = reports[row["physical_run_ref"]]
            row.update({"audit_status": "MATCHED_LOCAL_SOURCE_AUDIT",
                        "audit_report_path": audit["path"], "audit_report_sha256": audit["sha256"]})
        indexed.append(row)
    decision = "PASS" if all(x["audit_status"] == "MATCHED_LOCAL_SOURCE_AUDIT" for x in indexed) else "INCOMPLETE"
    core = {"schema": INDEX_SCHEMA, "decision": decision, "pilot_ref": pilot_ref,
            "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(), "audits": indexed,
            "scope": "PASS means every sampled row has a source audit whose detached report attestation verifies against the configured auditor policy. INCOMPLETE preserves missing outcomes and completed observations without episode links. The attestation proves configured-key possession and exact report content only; it does not authenticate signer identity, the API response, source origin, receipt author, consent/privacy/retention, or sampling frame."}
    digest = hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
    return {**core, "index_sha256": digest}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True, help="exact pilot field ledger")
    parser.add_argument("--audit-root", type=Path, required=True, help="trusted directory containing local episode source audits")
    parser.add_argument("--output", type=Path, required=True, help="new index path; existing files are never overwritten")
    parser.add_argument("--auditor-allowed-signers", type=Path, required=True, help="pinned allowed-signers policy for audit reports")
    parser.add_argument("--auditor-principal", required=True, help="configured auditor principal")
    parser.add_argument("--auditor-allowed-signers-sha256", required=True, help="governed digest of the auditor policy")
    args = parser.parse_args(argv)
    try:
        encoded = _serialize(build_index(args.ledger, args.audit_root, args.auditor_allowed_signers,
                                         args.auditor_principal, args.auditor_allowed_signers_sha256))
        write_private_file_exclusive(args.output, encoded, "pilot audit index")
        print(f"OK: wrote deterministic pilot episode audit index to {args.output}")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: pilot episode audit index build failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
