#!/usr/bin/env python3
"""Export and verify a deterministic field-sample ledger from a saved pilot receipt."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive

BACKEND_PATH = Path(__file__).resolve().parents[2] / "platform" / "backend"
sys.path.insert(0, str(BACKEND_PATH))
from app.engines.pilot_sampling import ALGORITHM as PILOT_SAMPLE_ALGORITHM, sample_indices
from pilot_frame_attestation import (verify_attestation as verify_pilot_frame_attestation,
                                     verify_timestamp_bytes as verify_pilot_frame_timestamp)


LEDGER_SCHEMA = "worldos-field-evidence-pilot-ledger/v2"
TIMESTAMP_LEDGER_SCHEMA = "worldos-field-evidence-pilot-ledger/v3"
LEGACY_LEDGER_SCHEMA = "worldos-field-evidence-pilot-ledger/v1"
MAX_INPUT_BYTES = 64 * 1024 * 1024
SHA256 = re.compile(r"^[0-9a-f]{64}$")
PILOT_FIELD_OBSERVATION_FIELDS = frozenset({
    "observation_id", "sha256", "pilot_id", "candidate", "physical_run_ref", "measured_at", "operator",
    "items_lifted", "cycle_seconds", "intervened", "pick_succeeded", "reset_seconds", "operator_seconds",
    "inference_usd", "episode_manifest_id", "failed", "basis", "episode_manifest_sha256",
    "source_episode_sha256", "study_ref", "trial_ref", "source_hash_status", "source_verification_receipt_ref",
    "source_verification_receipt_sha256", "source_verification_claimed_source_sha256",
    "source_verification_receipt_link_status", "source_verification_receipt_content_status", "consent_status",
    "privacy_review_status", "retention_status", "episode_manifest_binding_status", "field_validation_status",
    "review_status", "claims_allowed",
})
PILOT_FIELD_MEASUREMENT_FIELDS = frozenset({
    "reset_seconds", "operator_seconds", "inference_usd", "pick_succeeded", "physical_run_ref",
    "episode_manifest_id", "operator", "measured_at", "items_lifted", "cycle_seconds", "intervened",
})
PILOT_FIELD_AUDIT_FIELDS = frozenset({
    "observations", "failures", "received", "estimated_field_rate", "field_rate_bounds", "verdict",
})
PILOT_FIELD_JOB_FIELDS = frozenset({
    "job", "template_id", "arms", "suggested_arm_order", "sample", "sample_size", "site",
    "task_family", "frame_size", "results", "audit",
})
PILOT_FIELD_ARM_RESULT_FIELDS = frozenset({
    "study_id", "action", "pairs", "costs", "decision_delay_seconds", "observations", "time_overrun",
})
PILOT_FIELD_STATUS_VALUES = {
    "source_hash_status": frozenset({"OPERATOR_SUPPLIED_UNVERIFIED"}),
    "source_verification_receipt_link_status": frozenset({"REFERENCE_RECORDED_UNVERIFIED", "NOT_PROVIDED"}),
    "source_verification_receipt_content_status": frozenset({"NOT_FETCHED"}),
    "consent_status": frozenset({"OPERATOR_REPORTED_UNVERIFIED"}),
    "privacy_review_status": frozenset({"OPERATOR_REPORTED_UNVERIFIED"}),
    "retention_status": frozenset({"OPERATOR_REPORTED_UNVERIFIED"}),
    "episode_manifest_binding_status": frozenset({
        "UNLINKED_RUN_REFERENCE_ONLY", "REFERENCE_MATCHED_SOURCE_UNVERIFIED",
    }),
    "field_validation_status": frozenset({"NOT_ESTABLISHED", "NOT_ESTABLISHED_BY_MANIFEST"}),
}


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


def _ledger_matches(saved: dict[str, Any], expected: dict[str, Any], require_v2: bool = False) -> bool:
    if saved == expected:
        return True
    if require_v2 or saved.get("schema") not in {LEGACY_LEDGER_SCHEMA, LEDGER_SCHEMA}:
        return False
    # Version 1 files exist both before and after sampling replay was added.
    # Reconstruct both exact historic shapes so upgrades do not strand them.
    historic_shapes = [({"frame_attestation"}, LEGACY_LEDGER_SCHEMA),
                       ({"frame_attestation", "selection_replay"}, LEGACY_LEDGER_SCHEMA),
                       ({"frame_attestation_timestamp"}, LEDGER_SCHEMA)]
    for omitted, historic_schema in historic_shapes:
        core = {key: value for key, value in expected.items()
                if key not in omitted and key != "ledger_sha256"}
        core["schema"] = historic_schema
        legacy = {**core, "ledger_sha256": _digest(core)}
        if saved == legacy:
            return True
    return False


def _json_equal(left: Any, right: Any) -> bool:
    """Compare JSON values without Python's bool/int equality ambiguity."""
    return _digest(left) == _digest(right)


def _verify_observation_artifact(observation: dict[str, Any], pilot_id: str, candidate: str) -> None:
    """Check a present API observation ID against its canonical saved inputs and outputs."""
    if (observation.get("pilot_id", pilot_id) != pilot_id
            or observation.get("candidate", candidate) != candidate
            or observation.get("basis", "operator_reported_random_field_sample")
            != "operator_reported_random_field_sample"):
        raise ValueError("saved field observation disagrees with its frozen pilot binding")
    has_id = "observation_id" in observation
    has_digest = "sha256" in observation
    if not has_id and not has_digest:
        return  # Older saved reports do not carry the nested artifact identity.
    if (not has_id or not has_digest or observation.get("pilot_id") != pilot_id
            or not isinstance(observation.get("observation_id"), str)
            or not isinstance(observation.get("sha256"), str)):
        raise ValueError("saved field observation artifact binding is invalid")
    payload = {key: observation[key] for key in PILOT_FIELD_MEASUREMENT_FIELDS
               if key in observation and observation[key] is not None}
    outputs = {key: value for key, value in observation.items()
               if key not in ("observation_id", "sha256", "review_status", "claims_allowed")}
    expected = _digest({"kind": "field_obs", "inputs": {"pilot_id": pilot_id, **payload}, "outputs": outputs})
    if observation["sha256"] != expected or observation["observation_id"] != "field_obs_" + expected:
        raise ValueError("saved field observation artifact digest disagrees with its content")


def _verify_observation_status_bindings(observation: dict[str, Any], pilot_id: str, run_ref: str) -> None:
    """Keep unverified status labels consistent with the references they describe."""
    manifest_id = observation.get("episode_manifest_id")
    manifest_sha = observation.get("episode_manifest_sha256")
    binding_status = observation.get("episode_manifest_binding_status")
    if binding_status == "UNLINKED_RUN_REFERENCE_ONLY":
        if manifest_id is not None or manifest_sha is not None:
            raise ValueError("saved unlinked observation carries an episode manifest")
    elif binding_status == "REFERENCE_MATCHED_SOURCE_UNVERIFIED":
        if (not isinstance(manifest_id, str) or not manifest_id.startswith("episode_manifest_")
                or not isinstance(manifest_sha, str) or not SHA256.fullmatch(manifest_sha)
                or observation.get("study_ref") != pilot_id or observation.get("trial_ref") != run_ref):
            raise ValueError("saved manifest-match status lacks its frozen episode binding")

    if "source_hash_status" in observation:
        source_sha = observation.get("source_episode_sha256")
        if (manifest_id is None or not isinstance(source_sha, str) or not SHA256.fullmatch(source_sha)):
            raise ValueError("saved source-hash status lacks its episode source reference")

    if "source_verification_receipt_link_status" in observation:
        receipt_fields = (
            observation.get("source_verification_receipt_ref"),
            observation.get("source_verification_receipt_sha256"),
            observation.get("source_verification_claimed_source_sha256"),
        )
        receipt_status = observation["source_verification_receipt_link_status"]
        if receipt_status == "REFERENCE_RECORDED_UNVERIFIED":
            source_sha = observation.get("source_episode_sha256")
            if (manifest_id is None or not isinstance(receipt_fields[0], str) or not receipt_fields[0]
                    or not isinstance(receipt_fields[1], str) or not SHA256.fullmatch(receipt_fields[1])
                    or not isinstance(receipt_fields[2], str) or not SHA256.fullmatch(receipt_fields[2])
                    or receipt_fields[2] != source_sha):
                raise ValueError("saved receipt-link status lacks its source verification references")
        elif receipt_status == "NOT_PROVIDED" and any(value is not None for value in receipt_fields):
            raise ValueError("saved missing-receipt status conflicts with source verification references")

    for field in ("consent_status", "privacy_review_status", "retention_status"):
        if field in observation and manifest_id is None:
            raise ValueError(f"saved {field} lacks its episode manifest")

    field_status = observation.get("field_validation_status")
    if field_status is not None and binding_status is not None:
        if ((field_status == "NOT_ESTABLISHED_BY_MANIFEST"
             and binding_status != "REFERENCE_MATCHED_SOURCE_UNVERIFIED")
                or (field_status == "NOT_ESTABLISHED"
                    and binding_status != "UNLINKED_RUN_REFERENCE_ONLY")):
            raise ValueError("saved field-validation status conflicts with manifest binding")


def _verify_comparison_summary(report: dict[str, Any]) -> None:
    """Recompute miss and eligibility fields from the saved job audit and arm actions."""
    has_comparisons = "baseline_comparisons" in report
    pilot = report.get("pilot")
    protocol = pilot.get("protocol") if isinstance(pilot, dict) else None
    jobs = report.get("jobs")
    scores = report.get("scores")
    comparisons = report.get("baseline_comparisons", {})
    if (not isinstance(protocol, dict) or not isinstance(jobs, list) or not isinstance(scores, dict)
            or not isinstance(comparisons, dict) or not isinstance(protocol.get("max_miss_rate"), (int, float))):
        raise ValueError("saved comparison summary lacks pilot evidence")
    tolerance = protocol["max_miss_rate"]
    if isinstance(tolerance, bool) or not 0 <= tolerance < 1:
        raise ValueError("saved comparison summary has an invalid miss tolerance")
    strategies = ("WorldOS", "Checklist", "Frozen gap")
    baselines = ("Checklist", "Frozen gap")
    score_fields = {"physical_hours", "cycle_seconds", "reset_seconds", "operator_seconds", "inference_usd",
                    "pairs", "misses", "miss_denominator", "unnecessary_holds", "hold_denominator",
                    "unnecessary_hold_rate", "miss_rate", "loss"}
    comparison_fields = {"hours_reduction", "worldos_within_miss_tolerance",
                         "baseline_within_miss_tolerance", "strata", "eligible"}
    if set(scores) != set(strategies):
        raise ValueError("saved score card has an unexpected strategy set")
    if has_comparisons and set(comparisons) != set(baselines):
        raise ValueError("saved comparison summary has an unexpected baseline set")

    def arm_misses(row: dict[str, Any], name: str) -> bool:
        audit = row.get("audit")
        results = row.get("results")
        action = results.get(name) if isinstance(results, dict) else None
        verdict = audit.get("verdict") if isinstance(audit, dict) else None
        if verdict not in ("HOLD", "RELEASE", "UNKNOWN") or not isinstance(action, dict):
            raise ValueError("saved comparison summary has invalid job evidence")
        if action.get("action") not in ("PENDING", "HOLD", "RELEASE"):
            raise ValueError("saved comparison summary has invalid arm action")
        return verdict == "HOLD" and action["action"] == "RELEASE"

    max_field_failure_rate = protocol.get("max_field_failure_rate")
    if (isinstance(max_field_failure_rate, bool)
            or not isinstance(max_field_failure_rate, (int, float))
            or not 0 <= max_field_failure_rate < 1):
        raise ValueError("saved pilot has an invalid field-failure threshold")
    metric = pilot.get("metric")
    if metric not in ("double_pick", "pick_success"):
        raise ValueError("saved pilot has an unsupported field metric")

    field_verdicts = []
    for row in jobs:
        if not isinstance(row, dict):
            raise ValueError("saved comparison summary has invalid job evidence")
        sample = row.get("sample")
        population = row.get("frame_size")
        audit = row.get("audit")
        observations = audit.get("observations") if isinstance(audit, dict) else None
        if (not isinstance(sample, list) or not sample
                or not all(isinstance(ref, str) and ref for ref in sample)
                or type(population) is not int or population < len(sample)
                or not isinstance(observations, dict)):
            raise ValueError("saved field audit does not match its frozen sample")
        if set(audit) != PILOT_FIELD_AUDIT_FIELDS:
            raise ValueError("saved field audit has unexpected fields")
        if not set(observations).issubset(sample):
            raise ValueError("saved observation is outside its frozen sample")
        failures = 0
        for run_ref, observation in observations.items():
            if (not isinstance(observation, dict) or observation.get("physical_run_ref") != run_ref
                    or not isinstance(observation.get("failed"), bool)
                    or not isinstance(observation.get("intervened"), bool)):
                raise ValueError("saved field audit has invalid observation evidence")
            if set(observation) - PILOT_FIELD_OBSERVATION_FIELDS:
                raise ValueError("saved field audit observation has unknown fields")
            for field, allowed in PILOT_FIELD_STATUS_VALUES.items():
                if field in observation and (not isinstance(observation[field], str)
                                             or observation[field] not in allowed):
                    raise ValueError(f"saved field observation has an unrecognized {field}")
            _verify_observation_artifact(observation, pilot["pilot_id"], pilot.get("candidate", ""))
            _verify_observation_status_bindings(observation, pilot["pilot_id"], run_ref)
            if metric == "double_pick":
                items_lifted = observation.get("items_lifted")
                if type(items_lifted) is not int:
                    raise ValueError("saved field audit has invalid observation evidence")
                derived_failure = items_lifted != 1
            else:
                pick_succeeded = observation.get("pick_succeeded")
                if not isinstance(pick_succeeded, bool):
                    raise ValueError("saved field audit has invalid observation evidence")
                derived_failure = not pick_succeeded
            derived_failure = bool(derived_failure or observation["intervened"])
            if observation["failed"] != derived_failure:
                raise ValueError("saved field failure disagrees with observation measurements")
            failures += derived_failure
        received = len(observations)
        lower = failures / population
        upper = (failures + population - received) / population
        complete = received == len(sample)
        verdict = "UNKNOWN"
        if complete:
            if lower > max_field_failure_rate:
                verdict = "HOLD"
            elif upper <= max_field_failure_rate:
                verdict = "RELEASE"
        expected_audit = {"failures": failures, "received": received,
                          "estimated_field_rate": failures / received if complete else None,
                          "field_rate_bounds": [lower, upper], "verdict": verdict}
        if any(not _json_equal(audit.get(key), value) for key, value in expected_audit.items()):
            raise ValueError("saved field audit verdict disagrees with observations")
        field_verdicts.append(verdict)

    def is_finished(row: Any) -> bool:
        results = row.get("results") if isinstance(row, dict) else None
        return isinstance(results, dict) and all(
            isinstance(results.get(name), dict) and results[name].get("action") != "PENDING"
            for name in strategies
        )

    finished = all(is_finished(row) for row in jobs)
    if not _json_equal(report.get("collection_complete"), finished):
        raise ValueError("saved collection-complete flag disagrees with arm actions")
    ready = sum(verdict == "RELEASE" for verdict in field_verdicts)
    bad = sum(verdict == "HOLD" for verdict in field_verdicts)
    adjudicated = finished and ready + bad == len(jobs)
    strata: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in jobs:
        if not isinstance(row, dict):
            raise ValueError("saved comparison summary has invalid job evidence")
        site = row.get("site") or protocol.get("site") or "UNKNOWN_SITE"
        task = row.get("task_family") or protocol.get("task_family") or "UNKNOWN_TASK_FAMILY"
        strata.setdefault((site, task), []).append(row)

    expected_scores: dict[str, tuple[int | None, int, float | None]] = {}
    for name in strategies:
        misses = sum(arm_misses(row, name) for row in jobs)
        rate = misses / bad if adjudicated and bad else None
        expected_scores[name] = (misses if adjudicated else None, bad, rate)
        score = scores.get(name)
        if not isinstance(score, dict) or set(score) != score_fields:
            raise ValueError("saved score card has unexpected score fields")
        if not isinstance(score, dict) or any(not _json_equal(score.get(key), value) for key, value in zip(
                ("misses", "miss_denominator", "miss_rate"), expected_scores[name], strict=True)):
            raise ValueError("saved score miss totals disagree with job evidence")

    derived_comparisons: dict[str, dict[str, Any]] = {}
    for name in baselines:
        world_misses, world_denominator, world_rate = expected_scores["WorldOS"]
        base_misses, base_denominator, base_rate = expected_scores[name]
        world_ok = world_rate <= tolerance if world_rate is not None else None
        base_ok = base_rate <= tolerance if base_rate is not None else None
        strata_rows = []
        strata_states = []
        for (site, task), rows in sorted(strata.items()):
            nbad = sum(row["audit"]["verdict"] == "HOLD" for row in rows)
            nready = sum(row["audit"]["verdict"] == "RELEASE" for row in rows)
            complete = finished and nbad + nready == len(rows)
            wm = sum(arm_misses(row, "WorldOS") for row in rows)
            bm = sum(arm_misses(row, name) for row in rows)
            wr = wm / nbad if complete and nbad else None
            br = bm / nbad if complete and nbad else None
            wok = wr <= tolerance if wr is not None else None
            bok = br <= tolerance if br is not None else None
            eligible = None if wok is None or bok is None else wok and bok
            strata_states.append(eligible)
            strata_rows.append({"site": site, "task_family": task, "jobs": len(rows), "bad_jobs": nbad,
                                "worldos_misses": wm if complete else None,
                                "worldos_miss_denominator": nbad, "worldos_miss_rate": wr,
                                "baseline_misses": bm if complete else None,
                                "baseline_miss_denominator": nbad, "baseline_miss_rate": br,
                                "eligible": eligible})
        strata_ok = False if False in strata_states else None if any(x is None for x in strata_states) else True
        pooled_ok = None if world_ok is None or base_ok is None else world_ok and base_ok
        eligible = False if pooled_ok is False or strata_ok is False else (
            None if pooled_ok is None or strata_ok is None else True)
        derived_comparisons[name] = {"worldos_within_miss_tolerance": world_ok,
                                     "baseline_within_miss_tolerance": base_ok,
                                     "strata": strata_rows, "eligible": eligible}
        if has_comparisons:
            actual = comparisons[name]
            if not isinstance(actual, dict) or set(actual) != comparison_fields:
                raise ValueError("saved baseline comparison has unexpected fields")
            if any(not _json_equal(actual.get(key), value) for key, value in (
                    ("worldos_within_miss_tolerance", world_ok), ("baseline_within_miss_tolerance", base_ok),
                    ("strata", strata_rows), ("eligible", eligible))):
                raise ValueError("saved baseline eligibility disagrees with job evidence")

    # Recompute the time evidence and resulting pilot-level target decision too;
    # the saved summary and its receipt hash are both operator-controlled bytes.
    expected_hours: dict[str, float | None] = {}
    totals: dict[str, dict[str, float | None]] = {}
    for name in strategies:
        totals[name] = {}
        pairs = 0
        held = 0
        for row in jobs:
            results = row.get("results")
            arm = results.get(name) if isinstance(results, dict) else None
            if not isinstance(arm, dict):
                raise ValueError("saved score card lacks arm result evidence")
            pair_count = arm.get("pairs")
            if type(pair_count) is not int or pair_count < 0:
                raise ValueError("saved score card has invalid pair counts")
            pairs += pair_count
            verdict = row["audit"]["verdict"]
            if verdict == "RELEASE" and arm.get("action") == "HOLD":
                held += 1
        for field in ("cycle_seconds", "reset_seconds", "operator_seconds", "inference_usd"):
            values = []
            for row in jobs:
                results = row.get("results")
                arm = results.get(name) if isinstance(results, dict) else None
                if not isinstance(arm, dict):
                    raise ValueError("saved score card lacks arm result evidence")
                costs = arm.get("costs") if isinstance(arm, dict) else None
                metric = costs.get(field) if isinstance(costs, dict) else None
                if not isinstance(metric, dict) or "total" not in metric:
                    raise ValueError("saved comparison summary lacks job cost evidence")
                value = metric["total"]
                if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                    raise ValueError("saved comparison summary has invalid job cost evidence")
                values.append(value)
            totals[name][field] = sum(values) if finished and None not in values else None
        cycle, reset = totals[name]["cycle_seconds"], totals[name]["reset_seconds"]
        expected_hours[name] = (cycle + reset) / 3600 if cycle is not None and reset is not None else None
        score = scores[name]
        if not _json_equal(score.get("physical_hours"), expected_hours[name]):
            raise ValueError("saved physical hours disagree with job cost evidence")
        if any(not _json_equal(score.get(field), value) for field, value in totals[name].items()):
            raise ValueError("saved score cost totals disagree with job cost evidence")
        if not _json_equal(score.get("pairs"), pairs):
            raise ValueError("saved score pair count disagrees with job result evidence")
        expected_held = held if adjudicated else None
        hold_rate = held / ready if adjudicated and ready else None
        if (not _json_equal(score.get("unnecessary_holds"), expected_held)
                or not _json_equal(score.get("hold_denominator"), ready)
                or not _json_equal(score.get("unnecessary_hold_rate"), hold_rate)):
            raise ValueError("saved unnecessary-hold score disagrees with job evidence")
        if adjudicated:
            miss_cost = pilot.get("miss_cost")
            unnecessary_hold_cost = pilot.get("unnecessary_hold_cost")
            if any(isinstance(value, bool) or not isinstance(value, (int, float))
                   for value in (miss_cost, unnecessary_hold_cost)):
                raise ValueError("saved pilot has invalid loss weights")
            expected_loss = expected_scores[name][0] * miss_cost + held * unnecessary_hold_cost
        else:
            expected_loss = None
        if not _json_equal(score.get("loss"), expected_loss):
            raise ValueError("saved score loss disagrees with job evidence")

    reductions: dict[str, float | None] = {}
    for name in baselines:
        baseline_hours, world_hours = expected_hours[name], expected_hours["WorldOS"]
        reduction = None
        if baseline_hours and world_hours is not None:
            reduction = 1 - world_hours / baseline_hours
        reductions[name] = reduction
        if has_comparisons and not _json_equal(comparisons[name].get("hours_reduction"), reduction):
            raise ValueError("saved hours reduction disagrees with job cost evidence")
    if not _json_equal(report.get("hours_reduction"), reductions["Checklist"]):
        raise ValueError("saved pilot hours reduction disagrees with job cost evidence")

    target_status = "INSUFFICIENT_EVIDENCE"
    comparisons_complete = (
        ready > 0
        and expected_scores["WorldOS"][2] is not None
        and all(reductions[name] is not None for name in baselines)
        and all(derived_comparisons[name]["baseline_within_miss_tolerance"] is not None for name in baselines)
        and all(derived_comparisons[name]["eligible"] is not None for name in baselines)
    )
    if comparisons_complete:
        within_budget = True
        for row in jobs:
            results = row["results"]
            for name in strategies:
                overrun = results[name].get("time_overrun")
                if not isinstance(overrun, bool):
                    raise ValueError("saved comparison summary has invalid time-budget evidence")
                within_budget = within_budget and not overrun
        target = pilot.get("hours_reduction_target")
        if isinstance(target, bool) or not isinstance(target, (int, float)):
            raise ValueError("saved pilot has an invalid hours-reduction target")
        meets_target = all(derived_comparisons[name]["eligible"] is True
                           and reductions[name] + 1e-12 >= target for name in baselines)
        target_status = "MET_IN_PILOT" if within_budget and meets_target else "NOT_MET_IN_PILOT"
    if report.get("target_status") != target_status:
        raise ValueError("saved pilot target status disagrees with job evidence")


def _load(path: Path, label: str = "pilot receipt") -> tuple[bytes, dict[str, Any]]:
    raw = read_bounded_regular_file(path, MAX_INPUT_BYTES, label)
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(f"invalid number: {item}")))
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return raw, value


def export(receipt_bytes: bytes, receipt: dict[str, Any], frame_attestation: dict[str, Any] | None = None,
           frame_allowed_signers: Path | None = None, frame_principal: str | None = None,
           frame_allowed_signers_sha256: str | None = None, frame_attestation_bytes: bytes | None = None,
           timestamp_evidence: dict[str, Any] | None = None) -> dict[str, Any]:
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
    _verify_comparison_summary(report)

    pilot = report["pilot"]
    pilot_id = pilot.get("pilot_id") if isinstance(pilot, dict) else None
    if not isinstance(pilot_id, str) or not pilot_id.startswith("pilot_"):
        raise ValueError("saved report must identify a pilot")
    pilot_protocol = pilot.get("protocol")
    if not isinstance(pilot_protocol, dict):
        raise ValueError("saved pilot is missing its frozen protocol")
    frame_fields = (frame_attestation, frame_allowed_signers, frame_principal, frame_allowed_signers_sha256)
    if any(value is not None for value in frame_fields) and not all(value is not None for value in frame_fields):
        raise ValueError("pilot frame attestation, policy, principal, and policy pin must be provided together")
    if frame_attestation is None:
        frame_attestation_status = "NOT_PROVIDED_UNVERIFIED"
    else:
        verify_pilot_frame_attestation(frame_attestation, pilot_protocol, frame_allowed_signers,
                                       frame_principal, frame_allowed_signers_sha256)
        frame_attestation_status = "CONFIGURED_KEY_SIGNATURE_VERIFIED_SCOPE_MATCHED"
    if timestamp_evidence is not None and (frame_attestation is None or frame_attestation_bytes is None):
        raise ValueError("frame timestamp evidence requires the exact signed frame-attestation file")
    if timestamp_evidence is not None:
        timestamp_evidence = dict(timestamp_evidence)
        frozen_at = pilot.get("frozen_at")
        comparison = None
        if isinstance(frozen_at, str):
            try:
                reported_freeze = datetime.fromisoformat(frozen_at.replace("Z", "+00:00"))
                generated = datetime.fromisoformat(timestamp_evidence["generation_time_utc"].replace("Z", "+00:00"))
                if reported_freeze.tzinfo is not None and generated.tzinfo is not None:
                    comparison = generated < reported_freeze
            except (ValueError, KeyError, TypeError):
                pass
        timestamp_evidence["timestamp_precedes_reported_pilot_frozen_at"] = comparison
        timestamp_evidence["reported_pilot_frozen_at"] = frozen_at if isinstance(frozen_at, str) else None
    protocol_batches = pilot_protocol.get("batches")
    sample_size = pilot_protocol.get("sample_size")
    sampling_present = "sampling" in pilot
    sampling = pilot.get("sampling")
    pilot_version = pilot.get("version")
    if (type(pilot_version) is int and pilot_version not in {1, 2}
            or pilot_version == 2 and not sampling_present
            or sampling_present and not isinstance(sampling, dict)):
        raise ValueError("saved pilot version and sampling provenance disagree")
    replay_state = "NOT_AVAILABLE_LEGACY_REPORT"
    if sampling is not None:
        if (not isinstance(sampling, dict)
                or set(sampling) != {"algorithm", "seed_hex", "seed_sha256", "source",
                                     "randomness_source_independently_verified", "frame_completeness_verified",
                                     "draws", "claim_boundary"}
                or sampling.get("algorithm") != PILOT_SAMPLE_ALGORITHM
                or sampling.get("source") != "python-secrets-token-hex-32"
                or sampling.get("randomness_source_independently_verified") is not False
                or sampling.get("frame_completeness_verified") is not False
                or sampling.get("claim_boundary") != "The disclosed seed reproduces the saved draw; its origin and frame completeness or protection against selection manipulation are not independently verified."
                or not isinstance(sampling.get("seed_hex"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", sampling["seed_hex"])
                or sampling.get("seed_sha256") != hashlib.sha256(bytes.fromhex(sampling["seed_hex"])).hexdigest()
                or not isinstance(sampling.get("draws"), list)
                or len(sampling["draws"]) != len(protocol_batches)):
            raise ValueError("saved pilot has invalid sampling provenance")
        replay_state = "DETERMINISTIC_DRAW_REPRODUCED_RANDOMNESS_UNVERIFIED"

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
        if set(result_job) - PILOT_FIELD_JOB_FIELDS:
            raise ValueError(f"pilot job {position} has unexpected fields")
        results = result_job.get("results")
        if not isinstance(results, dict) or set(results) != {"WorldOS", "Checklist", "Frozen gap"}:
            raise ValueError(f"pilot job {position} has an unexpected result strategy set")
        if any(not isinstance(arm, dict) or set(arm) - PILOT_FIELD_ARM_RESULT_FIELDS
               for arm in results.values()):
            raise ValueError(f"pilot job {position} has an arm result with unexpected fields")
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
                or result_job.get("sample", sample) != sample
                or result_job.get("frame_size", len(frame) if isinstance(frame, list) else None)
                != (len(frame) if isinstance(frame, list) else None)
                or not isinstance(frame, list) or not all(isinstance(x, str) and x for x in frame)
                or len(frame) != len(set(frame)) or frozen_job.get("frame_size") != len(frame)
                or type(effective_sample_size) is not int or effective_sample_size < 1
                or frozen_job.get("sample_size", len(sample)) != effective_sample_size
                or frozen_job.get("site") != effective_site
                or frozen_job.get("task_family") != effective_task_family
                or len(sample) != effective_sample_size or not set(sample).issubset(frame)):
            raise ValueError(f"pilot job {job_ref} does not match its frozen field frame")
        if sampling is not None:
            draw = sampling["draws"][position]
            if (not isinstance(draw, dict)
                    or set(draw) != {"batch_index", "frame_sha256", "frame_size", "sample_size", "selected_indices"}
                    or type(draw.get("batch_index")) is not int or draw["batch_index"] != position
                    or draw.get("frame_sha256") != _digest(frame)
                    or draw.get("frame_size") != len(frame)
                    or draw.get("sample_size") != effective_sample_size):
                raise ValueError(f"pilot job {job_ref} sampling draw does not match its frozen frame")
            try:
                expected_indices = sample_indices(sampling["seed_hex"], _digest(pilot_protocol), position,
                                                  frame, effective_sample_size)
            except ValueError as exc:
                raise ValueError(f"pilot job {job_ref} has invalid sampling inputs") from exc
            if (draw["selected_indices"] != expected_indices
                    or sample != [frame[index] for index in expected_indices]):
                raise ValueError(f"pilot job {job_ref} sample does not replay from its disclosed seed")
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
        "schema": TIMESTAMP_LEDGER_SCHEMA if timestamp_evidence is not None else LEDGER_SCHEMA,
        "decision": "EXPORTED_UNVERIFIED",
        "pilot_ref": pilot_id,
        "receipt_ref": receipt_id,
        "receipt_file_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "pilot_report_sha256": report_sha,
        "protocol_sha256": _digest(pilot_protocol),
        "selection_replay": {
            "status": replay_state,
            "algorithm": PILOT_SAMPLE_ALGORITHM if sampling is not None else None,
            "randomness_source_independently_verified": False,
            "frame_completeness_verified": False,
        },
        "frame_attestation": {
            "status": frame_attestation_status,
            "attestation_sha256": _digest(frame_attestation) if frame_attestation is not None else None,
            "allowed_signers_sha256": frame_allowed_signers_sha256,
            "principal": frame_principal,
            "signed_scope_sha256": (frame_attestation.get("attestation", {}).get("report_sha256")
                                    if frame_attestation is not None else None),
            "signer_identity_verified": False,
            "freeze_time_authenticated": False,
            "frame_source_truth_verified": False,
            "frame_completeness_verified": False,
            "representativeness_verified": False,
        },
        **({"frame_attestation_timestamp": timestamp_evidence} if timestamp_evidence is not None else {}),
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
    parser.add_argument("--frame-attestation", type=Path, help="optional signed pilot frame-scope declaration")
    parser.add_argument("--frame-allowed-signers", type=Path, help="caller-pinned OpenSSH allowed-signers policy")
    parser.add_argument("--frame-principal", help="expected frame signer principal")
    parser.add_argument("--frame-allowed-signers-sha256", help="out-of-band SHA-256 pin for frame signer policy")
    parser.add_argument("--frame-timestamp-token", type=Path, help="optional RFC 3161 response over exact attestation bytes")
    parser.add_argument("--frame-timestamp-tsa-certificate", type=Path, help="caller-pinned TSA certificate")
    parser.add_argument("--frame-timestamp-tsa-certificate-sha256", help="out-of-band TSA certificate SHA-256")
    parser.add_argument("--frame-timestamp-request", type=Path, help="exact RFC 3161 request sent to the TSA")
    parser.add_argument("--frame-timestamp-request-sha256", help="out-of-band exact timestamp request SHA-256")
    args = parser.parse_args(argv)
    try:
        raw, receipt = _load(args.receipt)
        frame_args = (args.frame_attestation, args.frame_allowed_signers, args.frame_principal,
                      args.frame_allowed_signers_sha256)
        if any(value is not None for value in frame_args) and not all(value is not None for value in frame_args):
            raise ValueError("frame attestation verification requires all four --frame-* options")
        frame_raw, frame_attestation = _load(args.frame_attestation, "pilot frame attestation") if args.frame_attestation else (None, None)
        timestamp_args = (args.frame_timestamp_token, args.frame_timestamp_tsa_certificate,
                          args.frame_timestamp_tsa_certificate_sha256, args.frame_timestamp_request,
                          args.frame_timestamp_request_sha256)
        if any(value is not None for value in timestamp_args) and not all(value is not None for value in timestamp_args):
            raise ValueError("frame timestamp verification requires all five --frame-timestamp options")
        timestamp_evidence = None
        if all(value is not None for value in timestamp_args):
            if frame_raw is None:
                raise ValueError("frame timestamp verification requires --frame-attestation")
            token = read_bounded_regular_file(args.frame_timestamp_token, MAX_INPUT_BYTES, "RFC 3161 token")
            certificate = read_bounded_regular_file(args.frame_timestamp_tsa_certificate, MAX_INPUT_BYTES, "TSA certificate")
            request = read_bounded_regular_file(args.frame_timestamp_request, MAX_INPUT_BYTES, "RFC 3161 request")
            timestamp_evidence = verify_pilot_frame_timestamp(
                frame_raw, token, certificate, args.frame_timestamp_tsa_certificate_sha256,
                request, args.frame_timestamp_request_sha256,
            )
        expected = export(raw, receipt, frame_attestation, args.frame_allowed_signers,
                          args.frame_principal, args.frame_allowed_signers_sha256, frame_raw,
                          timestamp_evidence)
        if args.create:
            if args.output is None:
                raise ValueError("--output is required with --create")
            write_private_file_exclusive(args.output, _serialize(expected), "pilot ledger")
            print(f"OK: wrote pilot field ledger to {args.output}")
        else:
            if args.output is not None:
                raise ValueError("--output is not used with --verify")
            _, observed = _load(args.verify)
            if not _ledger_matches(observed, expected, require_v2=frame_attestation is not None):
                raise ValueError("saved pilot field ledger does not match the current receipt")
            print("OK: pilot receipt and frozen field sample reconcile")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: pilot field ledger export failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
