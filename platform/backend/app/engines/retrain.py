"""Drift-to-Retraining Recipe Compiler with exp027 anti-leak guard.

Compiles deterministic, framework-tailored retraining recipes from residual fault
attributions without executing training or promoting model weights. Enforces:
1. `exp027` split-lineage isolation (`verify_split_lineage`) blocking any train/val
   `source_episode_hash` overlap with HTTP 409.
2. `exp037`/`exp042` proportional step budget (`2400 * unique_train_demos`).
3. Mandatory re-entry verification gates before any resulting checkpoint may resume
   on a fleet.
"""

from __future__ import annotations

import hashlib
import json

from fastapi import HTTPException

from .acquisition import verify_split_lineage

RETRAIN_SCHEMA_VERSION = "worldos-retrain-recipe/v1"

MANDATORY_REENTRY_GATES = [
    "truthbench_4axis",
    "kernel_chain_verify",
    "paired_promotion_release",
    "decision_dossier_offline_verify",
]

SUPPORTED_FRAMEWORKS = ("cosmo_small_wam", "isaac_lab")
SUPPORTED_FAULTS = ("perception_shift", "dynamics_shift", "horizon_drift", "nominal")

EPISTEMIC_NOTE = (
    "Compiled retraining recipe only; no model weights were trained or promoted. "
    "Resulting checkpoints must clear all mandatory re-entry gates before fleet resume."
)


def _canonical_sha256(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _build_config_patch(
    *,
    target_framework: str,
    primary_fault: str,
    recommended_steps: int,
) -> dict:
    if primary_fault == "perception_shift":
        patch: dict = {
            "dino_model": "facebook/dinov2-small",
            "keep_init_stats": True,
            "temporal_ensemble": False,
            "split_like_wam": True,
            "max_steps": recommended_steps,
        }
    elif primary_fault == "dynamics_shift":
        patch = {
            "domain_randomization": True,
            "friction_range": [0.4, 1.4],
            "mass_scale_range": [0.8, 1.25],
            "pd_control_hz": 500,
            "split_like_wam": True,
            "max_steps": recommended_steps,
        }
    elif primary_fault == "horizon_drift":
        patch = {
            "frame_chunk": 8,
            "history_dropout": 0.2,
            "replan_stride": 4,
            "ddim_steps": 10,
            "split_like_wam": True,
            "max_steps": recommended_steps,
        }
    elif primary_fault == "nominal":
        patch = {
            "split_like_wam": True,
            "max_steps": recommended_steps,
        }
    else:
        raise HTTPException(422, f"Unsupported primary_fault: {primary_fault}")

    if target_framework == "cosmo_small_wam":
        patch["framework_profile"] = "cosmo_small_wam_dit"
    elif target_framework == "isaac_lab":
        patch["framework_profile"] = "isaac_lab_physx"
    else:
        raise HTTPException(422, f"Unsupported target_framework: {target_framework}")

    return patch


def compile_retrain_recipe(
    *,
    target_framework: str,
    primary_fault: str,
    site: str,
    task_family: str,
    train_episodes: list[dict],
    val_episodes: list[dict],
    base_checkpoint_ref: str,
) -> dict:
    """Compile a deterministic retraining recipe after verifying split lineage.

    Raises:
        HTTPException(409): If any source episode hash appears in both train and val.
        HTTPException(422): If target_framework or primary_fault is unsupported.
    """
    lineage = verify_split_lineage(
        train_episodes=train_episodes,
        val_episodes=val_episodes,
    )
    if not lineage["passed"]:
        raise HTTPException(
            409,
            f"Split lineage leak detected ({', '.join(lineage['leaked_source_hashes'])}); "
            "retraining recipe blocked per exp027 anti-leak guard",
        )

    recommended_steps = int(lineage["recommended_steps"])
    config_patch = _build_config_patch(
        target_framework=target_framework,
        primary_fault=primary_fault,
        recommended_steps=recommended_steps,
    )

    recipe_body = {
        "schema_version": RETRAIN_SCHEMA_VERSION,
        "target_framework": target_framework,
        "primary_fault": primary_fault,
        "site": site,
        "task_family": task_family,
        "base_checkpoint_ref": base_checkpoint_ref,
        "unique_train_demos": int(lineage["unique_train_demos"]),
        "recommended_steps": recommended_steps,
        "lineage_passed": True,
        "config_patch": config_patch,
        "mandatory_reentry_gates": list(MANDATORY_REENTRY_GATES),
        "training_executed": False,
        "epistemic_note": EPISTEMIC_NOTE,
    }
    recipe_sha256 = _canonical_sha256(recipe_body)

    return {
        **recipe_body,
        "recipe_sha256": recipe_sha256,
    }
