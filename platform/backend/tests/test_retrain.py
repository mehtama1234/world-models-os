"""Tests for WorldOS v7 Track 3: Drift-to-Retraining Recipe Compiler."""

from __future__ import annotations

import re

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

from app import db
from app.engines.retrain import (
    EPISTEMIC_NOTE,
    MANDATORY_REENTRY_GATES,
    RETRAIN_SCHEMA_VERSION,
    compile_retrain_recipe,
)
from app.routers import retrain as retrain_router

BASE_CHECKPOINT = (
    "ghcr.io/mehtama1234/cosmo-small-wam@sha256:"
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)


def _clean_train_episodes() -> list[dict]:
    return [
        {"episode_id": "train-001", "source_episode_hash": "ep-train-001"},
        {"episode_id": "train-002", "source_episode_hash": "ep-train-002"},
        {"episode_id": "train-003", "source_episode_hash": "ep-train-003"},
        {"episode_id": "train-004", "source_episode_hash": "ep-train-004"},
    ]


def _clean_val_episodes() -> list[dict]:
    return [
        {"episode_id": "val-001", "source_episode_hash": "ep-val-001"},
        {"episode_id": "val-002", "source_episode_hash": "ep-val-002"},
    ]


@pytest.fixture
def retrain_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "retrain.db"))
    monkeypatch.setattr(db, "engine", engine)
    db.meta.create_all(engine)

    test_app = FastAPI()
    test_app.include_router(retrain_router.router, prefix="/api/v1")

    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client
    engine.dispose()


def test_compile_blocks_split_lineage_leak_with_409(retrain_api: TestClient) -> None:
    leaked_train = [
        {"episode_id": "train-001", "source_episode_hash": "ep-001"},
        {"episode_id": "train-002", "source_episode_hash": "ep-002"},
    ]
    leaked_val = [
        {"episode_id": "val-aug-001", "source_episode_hash": "ep-001"},
        {"episode_id": "val-003", "source_episode_hash": "ep-003"},
    ]

    with pytest.raises(HTTPException) as exc_info:
        compile_retrain_recipe(
            target_framework="cosmo_small_wam",
            primary_fault="perception_shift",
            site="cell-alpha",
            task_family="bin-picking",
            train_episodes=leaked_train,
            val_episodes=leaked_val,
            base_checkpoint_ref=BASE_CHECKPOINT,
        )
    assert exc_info.value.status_code == 409
    assert "ep-001" in exc_info.value.detail
    assert "exp027" in exc_info.value.detail

    resp = retrain_api.post(
        "/retrain/compile",
        json={
            "target_framework": "cosmo_small_wam",
            "primary_fault": "perception_shift",
            "site": "cell-alpha",
            "task_family": "bin-picking",
            "train_episodes": leaked_train,
            "val_episodes": leaked_val,
            "base_checkpoint_ref": BASE_CHECKPOINT,
        },
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert "ep-001" in detail
    assert "exp027" in detail

    # Blocked requests must not persist a recipe artifact
    assert retrain_api.get("/retrain/recipes").json() == []


def test_perception_shift_recipe_proportional_steps_and_determinism() -> None:
    # Include an augmented duplicate in train split to verify unique-demo counting
    train = [
        {"episode_id": "train-001", "source_episode_hash": "ep-a"},
        {"episode_id": "train-001-aug", "source_episode_hash": "ep-a"},
        {"episode_id": "train-002", "source_episode_hash": "ep-b"},
        {"episode_id": "train-003", "source_episode_hash": "ep-c"},
    ]
    val = _clean_val_episodes()

    recipe_1 = compile_retrain_recipe(
        target_framework="cosmo_small_wam",
        primary_fault="perception_shift",
        site="cell-alpha",
        task_family="bin-picking",
        train_episodes=train,
        val_episodes=val,
        base_checkpoint_ref=BASE_CHECKPOINT,
    )
    recipe_2 = compile_retrain_recipe(
        target_framework="cosmo_small_wam",
        primary_fault="perception_shift",
        site="cell-alpha",
        task_family="bin-picking",
        train_episodes=train,
        val_episodes=val,
        base_checkpoint_ref=BASE_CHECKPOINT,
    )

    assert recipe_1 == recipe_2
    assert recipe_1["schema_version"] == RETRAIN_SCHEMA_VERSION
    assert recipe_1["unique_train_demos"] == 3
    assert recipe_1["recommended_steps"] == 2400 * 3
    assert recipe_1["lineage_passed"] is True
    assert recipe_1["training_executed"] is False
    assert recipe_1["epistemic_note"] == EPISTEMIC_NOTE
    assert recipe_1["mandatory_reentry_gates"] == MANDATORY_REENTRY_GATES
    assert re.fullmatch(r"[0-9a-f]{64}", recipe_1["recipe_sha256"])

    patch = recipe_1["config_patch"]
    assert patch["dino_model"] == "facebook/dinov2-small"
    assert patch["keep_init_stats"] is True
    assert patch["temporal_ensemble"] is False
    assert patch["split_like_wam"] is True
    assert patch["max_steps"] == 7200


def test_dynamics_shift_recipe() -> None:
    recipe = compile_retrain_recipe(
        target_framework="isaac_lab",
        primary_fault="dynamics_shift",
        site="cell-beta",
        task_family="pallet-insertion",
        train_episodes=_clean_train_episodes(),
        val_episodes=_clean_val_episodes(),
        base_checkpoint_ref=BASE_CHECKPOINT,
    )

    assert recipe["target_framework"] == "isaac_lab"
    assert recipe["primary_fault"] == "dynamics_shift"
    assert recipe["unique_train_demos"] == 4
    assert recipe["recommended_steps"] == 9600
    assert recipe["training_executed"] is False
    patch = recipe["config_patch"]
    assert patch["domain_randomization"] is True
    assert patch["friction_range"] == [0.4, 1.4]
    assert patch["mass_scale_range"] == [0.8, 1.25]
    assert patch["pd_control_hz"] == 500
    assert patch["split_like_wam"] is True
    assert patch["max_steps"] == 9600


def test_horizon_drift_and_nominal_recipes() -> None:
    horizon_recipe = compile_retrain_recipe(
        target_framework="cosmo_small_wam",
        primary_fault="horizon_drift",
        site="cell-gamma",
        task_family="multi-step-assembly",
        train_episodes=_clean_train_episodes()[:2],
        val_episodes=_clean_val_episodes(),
        base_checkpoint_ref=BASE_CHECKPOINT,
    )
    h_patch = horizon_recipe["config_patch"]
    assert h_patch["frame_chunk"] == 8
    assert h_patch["history_dropout"] == 0.2
    assert h_patch["replan_stride"] == 4
    assert h_patch["ddim_steps"] == 10
    assert h_patch["split_like_wam"] is True
    assert h_patch["max_steps"] == 4800

    nominal_recipe = compile_retrain_recipe(
        target_framework="cosmo_small_wam",
        primary_fault="nominal",
        site="cell-gamma",
        task_family="multi-step-assembly",
        train_episodes=_clean_train_episodes()[:1],
        val_episodes=_clean_val_episodes(),
        base_checkpoint_ref=BASE_CHECKPOINT,
    )
    n_patch = nominal_recipe["config_patch"]
    assert n_patch["split_like_wam"] is True
    assert n_patch["max_steps"] == 2400
    assert "dino_model" not in n_patch
    assert "pd_control_hz" not in n_patch
    assert "frame_chunk" not in n_patch


def test_retrain_router_persistence_and_listing(retrain_api: TestClient) -> None:
    payload = {
        "target_framework": "cosmo_small_wam",
        "primary_fault": "perception_shift",
        "site": "cell-alpha",
        "task_family": "bin-picking",
        "train_episodes": _clean_train_episodes(),
        "val_episodes": _clean_val_episodes(),
        "base_checkpoint_ref": BASE_CHECKPOINT,
    }
    resp = retrain_api.post("/retrain/compile", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["recipe_id"].startswith("retrain_recipe_")
    assert body["schema_version"] == RETRAIN_SCHEMA_VERSION
    assert body["recommended_steps"] == 9600
    assert body["training_executed"] is False
    assert body["claims_allowed"] is False
    assert body["review_status"] == "draft_awaiting_meaning_review"
    assert body["config_patch"]["dino_model"] == "facebook/dinov2-small"
    assert re.fullmatch(r"[0-9a-f]{64}", body["recipe_sha256"])

    # Second recipe with dynamics_shift
    resp2 = retrain_api.post(
        "/retrain/compile",
        json={
            **payload,
            "target_framework": "isaac_lab",
            "primary_fault": "dynamics_shift",
        },
    )
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["recipe_id"] != body["recipe_id"]
    assert body2["config_patch"]["pd_control_hz"] == 500

    listed = retrain_api.get("/retrain/recipes?limit=10")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 2
    assert {r["recipe_id"] for r in rows} == {body["recipe_id"], body2["recipe_id"]}
