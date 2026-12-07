"""Closed-Loop Control-Plane Orchestrator for WorldOS v8.

Orchestrates six deterministic, auditable governance stages in sequence without
executing model training, uploading raw video, or claiming field readiness:
1. `edge_telemetry_intake` — hashes sanitized split metadata (`raw_video_uploaded=False`).
2. `retrain_recipe_compile` — runs the `exp027` anti-leak guard and recipe compiler.
3. `aa203_safety_shield` — checks runtime safety shield intervention state.
4. `pareto_arena_check` — runs TruthBench 4-axis Cost-Utility Pareto frontier check.
5. `decision_dossier_seal` — seals a linked content-addressed Decision Dossier.
6. `external_gates_boundary` — records all 6 external validation gates as `NOT_RUN`.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from fastapi import HTTPException

from .. import db
from .adapters import registry
from .arena import run_arena_comparison
from .dossier import EXTERNAL_VALIDATION_GATES, build_decision_dossier
from .retrain import compile_retrain_recipe

LOOP_SCHEMA_VERSION = "worldos-closed-loop-run/v1"

STAGE_ORDER: tuple[str, ...] = (
    "edge_telemetry_intake",
    "retrain_recipe_compile",
    "aa203_safety_shield",
    "pareto_arena_check",
    "decision_dossier_seal",
    "external_gates_boundary",
)

EPISTEMIC_NOTE = (
    "Closed-loop control-plane draft run only; no model weights were trained or "
    "promoted, no raw video was uploaded, and all six external validation gates "
    "remain NOT_RUN (claims_allowed=False, field_ready=False, training_executed=False)."
)


def _canonical_sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _skipped_stages(from_index: int, halted_stage: str) -> list[dict[str, Any]]:
    return [
        {
            "stage": stage_name,
            "status": "SKIPPED_UPSTREAM_HALT",
            "artifact_sha256": None,
            "summary": (
                f"Skipped due to upstream governance gate halt at {halted_stage}."
            ),
        }
        for stage_name in STAGE_ORDER[from_index:]
    ]


def _finalize_run(
    *,
    site: str,
    task_family: str,
    primary_fault: str,
    target_framework: str,
    base_checkpoint_ref: str,
    overall_status: str,
    halted_at_stage: str | None,
    halt_detail: str | None,
    stages: list[dict[str, Any]],
    linked_hashes: dict[str, str],
) -> dict[str, Any]:
    run_body: dict[str, Any] = {
        "schema_version": LOOP_SCHEMA_VERSION,
        "site": site,
        "task_family": task_family,
        "primary_fault": primary_fault,
        "target_framework": target_framework,
        "base_checkpoint_ref": base_checkpoint_ref,
        "overall_status": overall_status,
        "halted_at_stage": halted_at_stage,
        "halt_detail": halt_detail,
        "stages": stages,
        "linked_hashes": linked_hashes,
        "external_gates": deepcopy(EXTERNAL_VALIDATION_GATES),
        "claims_allowed": False,
        "field_ready": False,
        "training_executed": False,
        "epistemic_note": EPISTEMIC_NOTE,
    }
    run_sha256 = _canonical_sha256(run_body)
    return {
        **run_body,
        "run_sha256": run_sha256,
    }


def execute_closed_loop(
    *,
    site: str,
    task_family: str,
    primary_fault: str,
    target_framework: str,
    base_checkpoint_ref: str,
    train_episode_hashes: list[str],
    val_episode_hashes: list[str],
    aa203_shield_triggered: bool = False,
    conn=None,
) -> dict[str, Any]:
    """Execute the 6-stage deterministic WorldOS closed-loop control plane."""
    stages: list[dict[str, Any]] = []
    linked_hashes: dict[str, str] = {}

    # Stage 1: edge_telemetry_intake
    intake_payload = {
        "site": site,
        "task_family": task_family,
        "primary_fault": primary_fault,
        "target_framework": target_framework,
        "base_checkpoint_ref": base_checkpoint_ref,
        "train_episode_hashes": list(train_episode_hashes),
        "val_episode_hashes": list(val_episode_hashes),
        "raw_video_uploaded": False,
    }
    intake_sha256 = _canonical_sha256(intake_payload)
    linked_hashes["edge_telemetry_sha256"] = intake_sha256
    stages.append(
        {
            "stage": "edge_telemetry_intake",
            "status": "PASSED",
            "artifact_sha256": intake_sha256,
            "summary": (
                f"Sanitized split intake hashed ({len(train_episode_hashes)} train, "
                f"{len(val_episode_hashes)} val); raw_video_uploaded=False."
            ),
            "raw_video_uploaded": False,
        }
    )

    # Stage 2: retrain_recipe_compile
    train_episodes = [
        {"episode_id": f"train-{idx + 1:03d}", "source_episode_hash": ep_hash}
        for idx, ep_hash in enumerate(train_episode_hashes)
    ]
    val_episodes = [
        {"episode_id": f"val-{idx + 1:03d}", "source_episode_hash": ep_hash}
        for idx, ep_hash in enumerate(val_episode_hashes)
    ]
    try:
        recipe = compile_retrain_recipe(
            target_framework=target_framework,
            primary_fault=primary_fault,
            site=site,
            task_family=task_family,
            train_episodes=train_episodes,
            val_episodes=val_episodes,
            base_checkpoint_ref=base_checkpoint_ref,
        )
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        halt_detail = str(exc.detail)
        halt_sha256 = _canonical_sha256(
            {
                "stage": "retrain_recipe_compile",
                "status": "HALTED_GOVERNANCE_GATE",
                "detail": halt_detail,
            }
        )
        linked_hashes["retrain_halt_sha256"] = halt_sha256
        stages.append(
            {
                "stage": "retrain_recipe_compile",
                "status": "HALTED_GOVERNANCE_GATE",
                "artifact_sha256": halt_sha256,
                "summary": halt_detail,
                "detail": halt_detail,
            }
        )
        stages.extend(_skipped_stages(2, "retrain_recipe_compile"))
        return _finalize_run(
            site=site,
            task_family=task_family,
            primary_fault=primary_fault,
            target_framework=target_framework,
            base_checkpoint_ref=base_checkpoint_ref,
            overall_status="HALTED_GOVERNANCE_GATE",
            halted_at_stage="retrain_recipe_compile",
            halt_detail=halt_detail,
            stages=stages,
            linked_hashes=linked_hashes,
        )

    recipe_sha256 = str(recipe["recipe_sha256"])
    linked_hashes["recipe_sha256"] = recipe_sha256
    stages.append(
        {
            "stage": "retrain_recipe_compile",
            "status": "PASSED",
            "artifact_sha256": recipe_sha256,
            "summary": (
                f"Compiled {target_framework} recipe for {primary_fault} "
                f"({recipe['recommended_steps']} steps across "
                f"{recipe['unique_train_demos']} unique demos; training_executed=False)."
            ),
        }
    )

    # Stage 3: aa203_safety_shield
    if aa203_shield_triggered:
        halt_detail = (
            "AA203 safety shield triggered; closed-loop promotion halted pending "
            "safety envelope investigation."
        )
        shield_sha256 = _canonical_sha256(
            {
                "stage": "aa203_safety_shield",
                "status": "HALTED_GOVERNANCE_GATE",
                "aa203_shield_triggered": True,
                "site": site,
                "task_family": task_family,
                "detail": halt_detail,
            }
        )
        linked_hashes["aa203_shield_sha256"] = shield_sha256
        stages.append(
            {
                "stage": "aa203_safety_shield",
                "status": "HALTED_GOVERNANCE_GATE",
                "artifact_sha256": shield_sha256,
                "summary": halt_detail,
                "detail": halt_detail,
            }
        )
        stages.extend(_skipped_stages(3, "aa203_safety_shield"))
        return _finalize_run(
            site=site,
            task_family=task_family,
            primary_fault=primary_fault,
            target_framework=target_framework,
            base_checkpoint_ref=base_checkpoint_ref,
            overall_status="HALTED_GOVERNANCE_GATE",
            halted_at_stage="aa203_safety_shield",
            halt_detail=halt_detail,
            stages=stages,
            linked_hashes=linked_hashes,
        )

    shield_sha256 = _canonical_sha256(
        {
            "stage": "aa203_safety_shield",
            "status": "PASSED",
            "aa203_shield_triggered": False,
            "site": site,
            "task_family": task_family,
        }
    )
    linked_hashes["aa203_shield_sha256"] = shield_sha256
    stages.append(
        {
            "stage": "aa203_safety_shield",
            "status": "PASSED",
            "artifact_sha256": shield_sha256,
            "summary": (
                "AA203 safety shield nominal (aa203_shield_triggered=False); "
                "no safety envelope breach."
            ),
        }
    )

    # Stage 4: pareto_arena_check
    arena_result = run_arena_comparison(registry())
    arena_sha256 = _canonical_sha256(arena_result)
    linked_hashes["arena_sha256"] = arena_sha256
    frontier = ", ".join(arena_result["pareto_frontier_names"])
    stages.append(
        {
            "stage": "pareto_arena_check",
            "status": "PASSED",
            "artifact_sha256": arena_sha256,
            "summary": (
                f"Pareto frontier ({len(arena_result['pareto_frontier_names'])} adapters: "
                f"{frontier}); proxy_inversion_detected="
                f"{arena_result['proxy_inversion_detected']}."
            ),
        }
    )

    # Stage 5: decision_dossier_seal
    job_label = f"{site}:{task_family}"
    if conn is not None:
        dossier_result = build_decision_dossier(
            conn,
            job_label=job_label,
            policy_revision=base_checkpoint_ref,
        )
    else:
        db.meta.create_all(db.engine)
        with db.engine.begin() as local_conn:
            dossier_result = build_decision_dossier(
                local_conn,
                job_label=job_label,
                policy_revision=base_checkpoint_ref,
            )

    dossier_sha256 = str(dossier_result["dossier_sha256"])
    linked_hashes["dossier_sha256"] = dossier_sha256
    stages.append(
        {
            "stage": "decision_dossier_seal",
            "status": "PASSED",
            "artifact_sha256": dossier_sha256,
            "summary": (
                f"Sealed Decision Dossier ({dossier_result['dossier_id']}) "
                f"with claims_allowed={dossier_result['claims_allowed']}."
            ),
        }
    )

    # Stage 6: external_gates_boundary
    external_gates_payload = {
        "gates": deepcopy(EXTERNAL_VALIDATION_GATES),
        "claims_allowed": False,
        "field_ready": False,
        "training_executed": False,
    }
    external_gates_sha256 = _canonical_sha256(external_gates_payload)
    linked_hashes["external_gates_sha256"] = external_gates_sha256
    stages.append(
        {
            "stage": "external_gates_boundary",
            "status": "BOUNDARY_NOT_RUN",
            "artifact_sha256": external_gates_sha256,
            "summary": (
                f"All {len(EXTERNAL_VALIDATION_GATES)} external validation gates "
                "remain NOT_RUN; claims_allowed=False, field_ready=False, "
                "training_executed=False."
            ),
        }
    )

    return _finalize_run(
        site=site,
        task_family=task_family,
        primary_fault=primary_fault,
        target_framework=target_framework,
        base_checkpoint_ref=base_checkpoint_ref,
        overall_status="COMPLETED_DRAFT_ONLY",
        halted_at_stage=None,
        halt_detail=None,
        stages=stages,
        linked_hashes=linked_hashes,
    )
