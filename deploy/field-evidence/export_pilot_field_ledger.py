#!/usr/bin/env python3
"""Export and verify a deterministic field-sample ledger from a saved pilot receipt."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive


LEDGER_SCHEMA = "worldos-field-evidence-pilot-ledger/v1"
MAX_INPUT_BYTES = 64 * 1024 * 1024
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _serialize(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def _load(path: Path) -> tuple[bytes, dict[str, Any]]:
    raw = read_bounded_regular_file(path, MAX_INPUT_BYTES, "pilot receipt")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(f"invalid number: {item}")))
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"pilot receipt is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("pilot receipt must be a JSON object")
    return raw, value


def export(receipt_bytes: bytes, receipt: dict[str, Any]) -> dict[str, Any]:
    report_keys = ("pilot", "jobs", "collection_complete", "scores", "hours_reduction")
    if "baseline_comparisons" in receipt:
        report_keys += ("baseline_comparisons",)
    report_keys += ("target_status",)
    if not all(key in receipt for key in (*report_keys, "sha256", "receipt_id")):
        raise ValueError("saved pilot receipt is missing report or receipt identity fields")
    report_core = {key: receipt[key] for key in report_keys}
    report_sha = _digest(report_core)
    report = {**report_core, "sha256": report_sha}
    receipt_id = receipt.get("receipt_id")
    artifact_sha = _digest({"kind": "pilot_report", "inputs": {"report": report_sha}, "outputs": report})
    if receipt_id != f"pilot_report_{artifact_sha}" or receipt.get("sha256") != artifact_sha:
        raise ValueError("pilot receipt ID or digest does not match its sealed report")

    pilot = report["pilot"]
    pilot_id = pilot.get("pilot_id") if isinstance(pilot, dict) else None
    if not isinstance(pilot_id, str) or not pilot_id.startswith("pilot_"):
        raise ValueError("saved report must identify a pilot")
    pilot_protocol = pilot.get("protocol")
    if not isinstance(pilot_protocol, dict):
        raise ValueError("saved pilot is missing its frozen protocol")
    protocol_batches = pilot_protocol.get("batches")
    sample_size = pilot_protocol.get("sample_size")

    pilot_jobs = report["jobs"]
    frozen_jobs = pilot.get("jobs")
    if (not isinstance(protocol_batches, list) or type(sample_size) is not int or sample_size < 1
            or not isinstance(pilot_jobs, list) or not isinstance(frozen_jobs, list)
            or len(pilot_jobs) != len(frozen_jobs) or len(frozen_jobs) != len(protocol_batches)):
        raise ValueError("saved report does not match the frozen pilot jobs")
    rows = []
    seen_jobs: set[str] = set()
    for position, (result_job, frozen_job, batch) in enumerate(zip(pilot_jobs, frozen_jobs, protocol_batches, strict=True)):
        if not isinstance(result_job, dict) or not isinstance(frozen_job, dict) or not isinstance(batch, dict):
            raise ValueError(f"pilot job {position} must be an object")
        job_ref = result_job.get("job")
        if not isinstance(job_ref, str) or job_ref != frozen_job.get("job") or job_ref in seen_jobs:
            raise ValueError(f"pilot job {position} has an invalid or duplicate job reference")
        seen_jobs.add(job_ref)
        sample = frozen_job.get("sample")
        if not isinstance(sample, list) or not sample or not all(isinstance(x, str) and x for x in sample):
            raise ValueError(f"pilot job {job_ref} has an invalid frozen sample")
        if len(sample) != len(set(sample)):
            raise ValueError(f"pilot job {job_ref} has an invalid frozen sample")
        frame = batch.get("field_frame")
        effective_sample_size = batch.get("sample_size") or sample_size
        effective_site = batch.get("site") or pilot_protocol.get("site")
        effective_task_family = batch.get("task_family") or pilot_protocol.get("task_family")
        if (frozen_job.get("template_id") != batch.get("template_id")
                or not isinstance(frame, list) or not all(isinstance(x, str) and x for x in frame)
                or len(frame) != len(set(frame)) or frozen_job.get("frame_size") != len(frame)
                or type(effective_sample_size) is not int or effective_sample_size < 1
                or frozen_job.get("sample_size", len(sample)) != effective_sample_size
                or frozen_job.get("site") != effective_site
                or frozen_job.get("task_family") != effective_task_family
                or len(sample) != effective_sample_size or not set(sample).issubset(frame)):
            raise ValueError(f"pilot job {job_ref} does not match its frozen field frame")
        audit = result_job.get("audit")
        observations = audit.get("observations") if isinstance(audit, dict) else None
        if not isinstance(observations, dict) or not set(observations).issubset(sample):
            raise ValueError(f"pilot job {job_ref} has observations outside its frozen sample")
        if audit.get("received") != len(observations):
            raise ValueError(f"pilot job {job_ref} received count does not match saved observations")
        opportunities = []
        for run_ref in sorted(sample):
            observation = observations.get(run_ref)
            if observation is None:
                opportunities.append({"physical_run_ref": run_ref, "status": "MISSING"})
                continue
            if not isinstance(observation, dict) or observation.get("physical_run_ref") != run_ref:
                raise ValueError(f"pilot job {job_ref} observation does not match its frozen run reference")
            if observation.get("pilot_id") != pilot_id:
                raise ValueError(f"pilot job {job_ref} observation belongs to a different pilot")
            episode_id = observation.get("episode_manifest_id")
            if episode_id is not None and (not isinstance(episode_id, str) or not episode_id.startswith("episode_manifest_")):
                raise ValueError(f"pilot job {job_ref} observation has an invalid episode manifest reference")
            if episode_id is not None and (observation.get("study_ref") != pilot_id or observation.get("trial_ref") != run_ref):
                raise ValueError(f"pilot job {job_ref} episode manifest binding does not match its sampled run")
            opportunities.append({
                "physical_run_ref": run_ref,
                "status": "COMPLETED",
                "observation_sha256": _digest(observation),
                "episode_manifest_id": episode_id,
                "episode_manifest_sha256": observation.get("episode_manifest_sha256"),
                "study_ref": observation.get("study_ref"),
                "trial_ref": observation.get("trial_ref"),
                "source_episode_sha256": observation.get("source_episode_sha256"),
                "source_hash_status": observation.get("source_hash_status"),
                "source_verification_receipt_link_status": observation.get("source_verification_receipt_link_status"),
                "source_verification_receipt_content_status": observation.get("source_verification_receipt_content_status"),
                "episode_manifest_binding_status": observation.get("episode_manifest_binding_status"),
                "field_validation_status": observation.get("field_validation_status"),
            })
        rows.append({"job_ref": job_ref, "site": effective_site, "task_family": effective_task_family,
                     "sample_size": len(sample), "opportunities": opportunities})

    core = {
        "schema": LEDGER_SCHEMA,
        "decision": "EXPORTED_UNVERIFIED",
        "pilot_ref": pilot_id,
        "receipt_ref": receipt_id,
        "receipt_file_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "pilot_report_sha256": report_sha,
        "protocol_sha256": _digest(pilot_protocol),
        "jobs": rows,
        "scope": "This ledger binds a saved unsigned pilot receipt to its frozen sampled run references and locally recorded observation payloads. It does not authenticate the API response, operators, source bytes, physical outcomes, consent/privacy/retention, or sampling frame.",
    }
    return {**core, "ledger_sha256": _digest(core)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", action="store_true", help="create a deterministic ledger")
    mode.add_argument("--verify", type=Path, help="verify a saved ledger against the same receipt")
    parser.add_argument("--receipt", type=Path, required=True, help="saved pilot receipt response")
    parser.add_argument("--output", type=Path, help="new ledger path; existing files are never overwritten")
    args = parser.parse_args(argv)
    try:
        raw, receipt = _load(args.receipt)
        expected = export(raw, receipt)
        if args.create:
            if args.output is None:
                raise ValueError("--output is required with --create")
            write_private_file_exclusive(args.output, _serialize(expected), "pilot ledger")
            print(f"OK: wrote pilot field ledger to {args.output}")
        else:
            if args.output is not None:
                raise ValueError("--output is not used with --verify")
            _, observed = _load(args.verify)
            if observed != expected:
                raise ValueError("saved pilot field ledger does not match the current receipt")
            print("OK: pilot receipt and frozen field sample reconcile")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: pilot field ledger export failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
