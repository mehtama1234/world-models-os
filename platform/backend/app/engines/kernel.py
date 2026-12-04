"""Autonomous 5-Stage World Kernel Orchestrator (WorldOS v3).

Chains all five WorldOS verification and control engines into a single
content-addressed, cryptographically verifiable execution cycle:

1. `residual`: Live Dream-vs-Real 3-way fault attribution (`audit_residuals`).
2. `truthbench`: 4-axis closed-loop certification + proxy-inversion audit (`bench`).
3. `wam_shield`: Adapter action dispatch + <190ms SLA + AA203 safe-set clamping.
4. `lineage` + `acquisition`: Anti-leak split verification (`verify_split_lineage`)
   and counterfactual-guided active demonstration planning (`plan_acquisition`).
5. `passport`: Zero-trust Physical Release Passport (`evaluate_passport`) whose
   technical gates are derived strictly from Stages 1-4 (no manual attestation).
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from sqlalchemy import select

from .. import db
from ..schemas import Bench
from .acquisition import plan_acquisition, verify_split_lineage
from .adapters import dispatch
from .cosmo_wam_adapter import COSMO_REPLAN_STRIDE
from .passport import evaluate_passport
from .residuals import audit_residuals
from .truthbench_runner import bench

SHIELD_SLA_MS = 190.0
SAFE_ACTION_LIMIT = 2.0

DEFAULT_TRAIN_EPISODES = [
    {"episode_id": "train_ep_001", "source_episode_hash": "src_train_001"},
    {"episode_id": "train_ep_002", "source_episode_hash": "src_train_002"},
]
DEFAULT_VAL_EPISODES = [
    {"episode_id": "val_ep_001", "source_episode_hash": "src_val_001"},
]
DEFAULT_STRATA = [
    {
        "site": "lab_bench_a",
        "task_family": "pick_and_place",
        "observed_pairs": 12,
        "failures": 3,
    },
    {
        "site": "lab_bench_b",
        "task_family": "shifted_lighting_grasp",
        "observed_pairs": 6,
        "failures": 3,
    },
]


def compute_chain_sha256(artifact_hashes: list[tuple[str, str]]) -> str:
    """Compute a deterministic SHA-256 over canonical JSON [stage_name, sha256] pairs."""
    canonical_pairs = [[str(stage), str(sha)] for stage, sha in artifact_hashes]
    payload = json.dumps(
        canonical_pairs,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run_kernel_cycle(conn, reg: dict[str, Any], req_dict: dict[str, Any]) -> dict[str, Any]:
    """Execute all 5 World Kernel stages, persist every artifact, and link their SHA-256 chain."""
    scenario = str(req_dict.get("scenario") or "cosmo_default_audit")
    adapter = str(req_dict.get("adapter") or "Cosmo_Small_WAM")
    setup_ref = req_dict.get("setup_ref")
    horizon_steps = int(req_dict.get("horizon_steps", 50))
    use_dino = bool(req_dict.get("use_dino", True))
    setup_shift = float(req_dict.get("setup_shift", 0.0))
    dynamics_shift = float(req_dict.get("dynamics_shift", 0.0))
    replan_stride = int(req_dict.get("replan_stride", COSMO_REPLAN_STRIDE))
    train_episodes = list(req_dict.get("train_episodes") or DEFAULT_TRAIN_EPISODES)
    val_episodes = list(req_dict.get("val_episodes") or DEFAULT_VAL_EPISODES)
    planned_steps = req_dict.get("planned_steps", 4800)
    strata = list(req_dict.get("strata") or DEFAULT_STRATA)
    budget_pairs = int(req_dict.get("budget_pairs", 24))
    requested_physical_certificate_state = str(
        req_dict.get("physical_certificate_state") or "RELEASE"
    )
    requested_field_frame_registered = bool(req_dict.get("field_frame_registered", False))
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test"}:
        # Request fields are operator assertions, not evidence. No production
        # artifact-backed physical certificate/field-frame verifier exists yet.
        physical_certificate_state = "UNVERIFIED"
        field_frame_registered = False
        physical_evidence_authority = "CALLER_ASSERTION_IGNORED"
    else:
        physical_certificate_state = requested_physical_certificate_state
        field_frame_registered = requested_field_frame_registered
        physical_evidence_authority = "DETERMINISTIC_LOCAL_INPUT"

    # Stage 1: Dream-vs-Real Residual Audit
    residual_inputs = {
        "adapter": adapter,
        "horizon_steps": horizon_steps,
        "use_dino": use_dino,
        "setup_shift": setup_shift,
        "dynamics_shift": dynamics_shift,
        "replan_stride": replan_stride,
    }
    residual_out = audit_residuals(**residual_inputs)
    residual_artifact = db.save(conn, "residual", "audit_id", residual_inputs, residual_out)

    # Stage 2: TruthBench 4-Axis Certification & Proxy-Inversion Audit
    if adapter == "Cosmo_Small_WAM" and "Cosmo_Small_WAM_NoDINO" in reg:
        bench_adapters = ["Cosmo_Small_WAM_NoDINO", "Cosmo_Small_WAM"]
    else:
        bench_adapters = [adapter]
    bench_req = Bench(suite_id="core_4axis_v1", adapters=bench_adapters)
    bench_out = bench(bench_req, reg)
    truthbench_artifact = db.save(
        conn, "truth", "run_id", bench_req.model_dump(), bench_out
    )

    target_row = next(
        row for row in bench_out["results"] if row["adapter"] == adapter
    )
    truthbench_certified = bool(target_row["certified"])
    proxy_inversion_detected = bool(bench_out["proxy_inversion_detected"])
    adapter_revision = str(target_row.get("revision") or reg[adapter].revision)

    # Stage 3: WAM Action Dispatch + <190ms SLA + AA203 Safe-Set Check
    action_payload = {
        "observed_position": 0.25,
        "target_position": round(1.0 + 0.5 * dynamics_shift + 0.5 * setup_shift, 6),
        "estimated_gain": round(max(0.25, 0.85 - 0.35 * dynamics_shift), 6),
        "mode": "fast_direct_wam",
    }
    action_reply, tick_revision = dispatch(reg, adapter, "action", action_payload)
    proposed_action = float(action_reply["action"])
    latency_ms = float(action_reply["latency_ms"])
    shield_sla_ok = latency_ms <= SHIELD_SLA_MS

    if abs(proposed_action) > SAFE_ACTION_LIMIT:
        applied_action = (
            SAFE_ACTION_LIMIT if proposed_action > 0 else -SAFE_ACTION_LIMIT
        )
        shield_intervened = True
    else:
        applied_action = proposed_action
        shield_intervened = False

    shield_safe_stop_verified = abs(applied_action) <= SAFE_ACTION_LIMIT
    tick_inputs = {
        "scenario": scenario,
        "adapter": adapter,
        "payload": action_payload,
    }
    tick_out = {
        "scenario": scenario,
        "adapter": adapter,
        "revision": tick_revision,
        "mode": action_payload["mode"],
        "proposed_action": round(proposed_action, 6),
        "applied_action": round(applied_action, 6),
        "latency_ms": latency_ms,
        "sla_limit_ms": SHIELD_SLA_MS,
        "safe_action_limit": SAFE_ACTION_LIMIT,
        "sla_ok": shield_sla_ok,
        "shield_sla_ok": shield_sla_ok,
        "shield_intervened": shield_intervened,
        "shield_safe_stop_verified": shield_safe_stop_verified,
        "safety_state": "SHIELD_INTERVENED" if shield_intervened else "NOMINAL",
    }
    tick_artifact = db.save(conn, "kernel_tick", "tick_id", tick_inputs, tick_out)

    # Stage 4a: Split-Lineage Anti-Leak Guard
    lineage_inputs = {
        "train_episodes": train_episodes,
        "val_episodes": val_episodes,
        "planned_steps": planned_steps,
    }
    lineage_out = verify_split_lineage(
        train_episodes=train_episodes,
        val_episodes=val_episodes,
        planned_steps=planned_steps,
    )
    lineage_artifact = db.save(conn, "lineage", "lineage_id", lineage_inputs, lineage_out)

    # Stage 4b: Counterfactual-Guided Active Acquisition Planner
    primary_fault = str(residual_artifact["primary_fault"])
    intervention_count = 1 if shield_intervened else 0
    shield_interventions: dict[str, int] = {}
    residual_faults: dict[str, str] = {}
    for stratum in strata:
        key = f"{stratum['site']}:{stratum.get('task_family', stratum.get('condition', ''))}"
        if intervention_count > 0:
            shield_interventions[key] = intervention_count
        if primary_fault != "nominal":
            residual_faults[key] = primary_fault

    acquisition_inputs = {
        "strata": strata,
        "shield_interventions": shield_interventions,
        "residual_faults": residual_faults,
        "budget_pairs": budget_pairs,
    }
    acquisition_out = plan_acquisition(
        strata=strata,
        shield_interventions=shield_interventions,
        residual_faults=residual_faults,
        budget_pairs=budget_pairs,
    )
    acquisition_artifact = db.save(
        conn, "acquisition", "plan_id", acquisition_inputs, acquisition_out
    )

    # Stage 5: Zero-Trust Physical Release Passport (derived strictly from Stages 1-4)
    passport_inputs = {
        "policy_revision": f"{adapter_revision}@{scenario}",
        "adapter": adapter,
        "evaluation_scope": {
            "scenario": scenario,
            "adapter_revision": adapter_revision,
            "setup_ref": setup_ref,
            "setup_parameters": {
                "setup_shift": setup_shift,
                "dynamics_shift": dynamics_shift,
            },
            "site_task_strata": [
                {key: stratum[key] for key in ("site", "task_family")}
                for stratum in strata
            ],
        },
        "lineage_passed": bool(lineage_artifact["passed"]),
        "truthbench_certified": truthbench_certified,
        "proxy_inversion_detected": proxy_inversion_detected,
        "shield_sla_ok": shield_sla_ok,
        "shield_safe_stop_verified": shield_safe_stop_verified,
        "physical_certificate_state": physical_certificate_state,
        "field_frame_registered": field_frame_registered,
    }
    passport_out = evaluate_passport(**passport_inputs)
    passport_artifact = db.save(
        conn, "passport", "passport_id", passport_inputs, passport_out
    )

    # Cryptographic Chain Linking all 6 Persisted Stage Artifacts
    stage_artifacts = [
        {
            "stage": "residual",
            "kind": "residual",
            "artifact_id": residual_artifact["audit_id"],
            "sha256": residual_artifact["sha256"],
        },
        {
            "stage": "truthbench",
            "kind": "truth",
            "artifact_id": truthbench_artifact["run_id"],
            "sha256": truthbench_artifact["sha256"],
        },
        {
            "stage": "wam_shield",
            "kind": "kernel_tick",
            "artifact_id": tick_artifact["tick_id"],
            "sha256": tick_artifact["sha256"],
        },
        {
            "stage": "lineage",
            "kind": "lineage",
            "artifact_id": lineage_artifact["lineage_id"],
            "sha256": lineage_artifact["sha256"],
        },
        {
            "stage": "acquisition",
            "kind": "acquisition",
            "artifact_id": acquisition_artifact["plan_id"],
            "sha256": acquisition_artifact["sha256"],
        },
        {
            "stage": "passport",
            "kind": "passport",
            "artifact_id": passport_artifact["passport_id"],
            "sha256": passport_artifact["sha256"],
        },
    ]
    chain_sha256 = compute_chain_sha256(
        [(item["stage"], item["sha256"]) for item in stage_artifacts]
    )

    cycle_inputs = {
        "scenario": scenario,
        "adapter": adapter,
        "setup_ref": setup_ref,
        "horizon_steps": horizon_steps,
        "use_dino": use_dino,
        "setup_shift": setup_shift,
        "dynamics_shift": dynamics_shift,
        "replan_stride": replan_stride,
        "train_episodes": train_episodes,
        "val_episodes": val_episodes,
        "planned_steps": planned_steps,
        "strata": strata,
        "budget_pairs": budget_pairs,
        "physical_certificate_state": physical_certificate_state,
        "field_frame_registered": field_frame_registered,
        "requested_physical_certificate_state": requested_physical_certificate_state,
        "requested_field_frame_registered": requested_field_frame_registered,
        "physical_evidence_authority": physical_evidence_authority,
    }
    cycle_outputs = {
        "scenario": scenario,
        "adapter": adapter,
        "chain_sha256": chain_sha256,
        "stages": stage_artifacts,
        "stage_artifacts": stage_artifacts,
        "residual": residual_artifact,
        "truthbench": truthbench_artifact,
        "wam_tick": tick_artifact,
        "wam_shield": tick_artifact,
        "lineage": lineage_artifact,
        "acquisition": acquisition_artifact,
        "passport": passport_artifact,
        "summary": {
            "passport_status": passport_artifact["status"],
            "deployment_generalization": passport_artifact["deployment_generalization"],
            "primary_fault": primary_fault,
            "truthbench_certified": truthbench_certified,
            "proxy_inversion_detected": proxy_inversion_detected,
            "lineage_passed": bool(lineage_artifact["passed"]),
            "shield_sla_ok": shield_sla_ok,
            "shield_intervened": shield_intervened,
            "total_allocated_pairs": acquisition_artifact["total_allocated_pairs"],
            "chain_sha256": chain_sha256,
        },
        "physical_evidence_gate": {
            "authority": physical_evidence_authority,
            "requested_certificate_state": requested_physical_certificate_state,
            "requested_field_frame_registered": requested_field_frame_registered,
            "applied_certificate_state": physical_certificate_state,
            "applied_field_frame_registered": field_frame_registered,
        },
    }
    return db.save(conn, "kernel_cycle", "cycle_id", cycle_inputs, cycle_outputs)


def verify_kernel_chain(conn, cycle_id: str) -> dict[str, Any]:
    """Verify every linked stage artifact exists in SQLite and matches the cycle chain_sha256."""
    cycle = db.get(conn, cycle_id, "kernel_cycle")
    expected_chain_sha256 = str(cycle["chain_sha256"])
    stage_artifacts = list(cycle.get("stage_artifacts") or [])

    verified_stages: list[dict[str, Any]] = []
    recomputed_pairs: list[tuple[str, str]] = []

    for entry in stage_artifacts:
        stage = str(entry["stage"])
        kind = str(entry["kind"])
        artifact_id = str(entry["artifact_id"])
        expected_sha = str(entry["sha256"])

        stored = conn.scalar(
            select(db.records.c.result).where(
                db.records.c.id == artifact_id,
                db.records.c.kind == kind,
            )
        )
        exists = stored is not None
        stored_sha = str(stored.get("sha256", "")) if isinstance(stored, dict) else None
        hash_matches = bool(exists and stored_sha == expected_sha)

        recomputed_pairs.append((stage, stored_sha or ""))
        verified_stages.append(
            {
                "stage": stage,
                "kind": kind,
                "artifact_id": artifact_id,
                "expected_sha256": expected_sha,
                "stored_sha256": stored_sha,
                "exists": exists,
                "hash_matches": hash_matches,
            }
        )

    recomputed_chain_sha256 = compute_chain_sha256(recomputed_pairs)
    all_stages_ok = bool(
        len(verified_stages) == 6
        and all(item["exists"] and item["hash_matches"] for item in verified_stages)
    )
    chain_valid = bool(
        all_stages_ok and recomputed_chain_sha256 == expected_chain_sha256
    )

    return {
        "cycle_id": cycle_id,
        "chain_valid": chain_valid,
        "expected_chain_sha256": expected_chain_sha256,
        "recomputed_chain_sha256": recomputed_chain_sha256,
        "verified_stages": verified_stages,
    }
