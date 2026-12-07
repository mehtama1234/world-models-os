"""Tests for WorldOS v8 Track 1: Closed-Loop Control-Plane Orchestrator."""

from __future__ import annotations

import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

from app import db
from app.engines.loop import (
    EPISTEMIC_NOTE,
    LOOP_SCHEMA_VERSION,
    STAGE_ORDER,
    execute_closed_loop,
)
from app.routers import loop as loop_router

BASE_CHECKPOINT = (
    "ghcr.io/mehtama1234/cosmo-small-wam@sha256:"
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)

CLEAN_TRAIN_HASHES = [
    "ep-train-001",
    "ep-train-002",
    "ep-train-003",
    "ep-train-004",
]
CLEAN_VAL_HASHES = [
    "ep-val-001",
    "ep-val-002",
]


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "loop.db"))
    monkeypatch.setattr(db, "engine", engine)
    db.meta.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def loop_api(isolated_db):
    test_app = FastAPI()
    test_app.include_router(loop_router.router, prefix="/api/v1")

    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client


def test_clean_closed_loop_run_determinism_and_linked_hashes(isolated_db) -> None:
    kwargs = dict(
        site="cell-alpha",
        task_family="bin-picking",
        primary_fault="perception_shift",
        target_framework="cosmo_small_wam",
        base_checkpoint_ref=BASE_CHECKPOINT,
        train_episode_hashes=CLEAN_TRAIN_HASHES,
        val_episode_hashes=CLEAN_VAL_HASHES,
    )
    run_1 = execute_closed_loop(**kwargs)
    run_2 = execute_closed_loop(**kwargs)

    assert run_1 == run_2
    assert run_1["schema_version"] == LOOP_SCHEMA_VERSION
    assert re.fullmatch(r"[0-9a-f]{64}", run_1["run_sha256"])
    assert run_1["overall_status"] == "COMPLETED_DRAFT_ONLY"
    assert run_1["halted_at_stage"] is None
    assert run_1["claims_allowed"] is False
    assert run_1["field_ready"] is False
    assert run_1["training_executed"] is False
    assert run_1["epistemic_note"] == EPISTEMIC_NOTE

    stages = run_1["stages"]
    assert [s["stage"] for s in stages] == list(STAGE_ORDER)
    assert stages[0]["status"] == "PASSED"
    assert stages[0]["raw_video_uploaded"] is False
    assert stages[1]["status"] == "PASSED"
    assert stages[2]["status"] == "PASSED"
    assert stages[3]["status"] == "PASSED"
    assert stages[4]["status"] == "PASSED"
    assert stages[5]["status"] == "BOUNDARY_NOT_RUN"

    for stage in stages:
        assert re.fullmatch(r"[0-9a-f]{64}", stage["artifact_sha256"])

    linked = run_1["linked_hashes"]
    for key in (
        "edge_telemetry_sha256",
        "recipe_sha256",
        "aa203_shield_sha256",
        "arena_sha256",
        "dossier_sha256",
        "external_gates_sha256",
    ):
        assert key in linked
        assert re.fullmatch(r"[0-9a-f]{64}", linked[key])

    assert len(run_1["external_gates"]) == 6
    assert all(g["status"] == "NOT_RUN" for g in run_1["external_gates"])


def test_exp027_split_leak_halts_at_retrain_recipe_compile(isolated_db) -> None:
    result = execute_closed_loop(
        site="cell-alpha",
        task_family="bin-picking",
        primary_fault="perception_shift",
        target_framework="cosmo_small_wam",
        base_checkpoint_ref=BASE_CHECKPOINT,
        train_episode_hashes=["ep-001", "ep-002"],
        val_episode_hashes=["ep-001", "ep-003"],
    )

    assert result["overall_status"] == "HALTED_GOVERNANCE_GATE"
    assert result["halted_at_stage"] == "retrain_recipe_compile"
    assert result["claims_allowed"] is False
    assert result["field_ready"] is False
    assert result["training_executed"] is False
    assert re.fullmatch(r"[0-9a-f]{64}", result["run_sha256"])

    stages = result["stages"]
    assert [s["stage"] for s in stages] == list(STAGE_ORDER)
    assert stages[0]["status"] == "PASSED"
    assert stages[1]["status"] == "HALTED_GOVERNANCE_GATE"
    assert "exp027" in stages[1]["detail"]
    assert "ep-001" in stages[1]["detail"]
    for skipped in stages[2:]:
        assert skipped["status"] == "SKIPPED_UPSTREAM_HALT"
        assert skipped["artifact_sha256"] is None


def test_aa203_safety_shield_triggered_halts_cleanly(isolated_db) -> None:
    result = execute_closed_loop(
        site="cell-beta",
        task_family="pallet-insertion",
        primary_fault="dynamics_shift",
        target_framework="isaac_lab",
        base_checkpoint_ref=BASE_CHECKPOINT,
        train_episode_hashes=CLEAN_TRAIN_HASHES,
        val_episode_hashes=CLEAN_VAL_HASHES,
        aa203_shield_triggered=True,
    )

    assert result["overall_status"] == "HALTED_GOVERNANCE_GATE"
    assert result["halted_at_stage"] == "aa203_safety_shield"
    assert result["claims_allowed"] is False
    assert result["field_ready"] is False
    assert result["training_executed"] is False
    assert re.fullmatch(r"[0-9a-f]{64}", result["run_sha256"])

    stages = result["stages"]
    assert [s["stage"] for s in stages] == list(STAGE_ORDER)
    assert stages[0]["status"] == "PASSED"
    assert stages[1]["status"] == "PASSED"
    assert stages[2]["status"] == "HALTED_GOVERNANCE_GATE"
    for skipped in stages[3:]:
        assert skipped["status"] == "SKIPPED_UPSTREAM_HALT"
        assert skipped["artifact_sha256"] is None


def test_loop_router_execute_and_runs_persistence(loop_api: TestClient) -> None:
    clean_payload = {
        "site": "cell-alpha",
        "task_family": "bin-picking",
        "primary_fault": "perception_shift",
        "target_framework": "cosmo_small_wam",
        "base_checkpoint_ref": BASE_CHECKPOINT,
        "train_episode_hashes": CLEAN_TRAIN_HASHES,
        "val_episode_hashes": CLEAN_VAL_HASHES,
    }
    resp = loop_api.post("/loop/execute", json=clean_payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["run_id"].startswith("closed_loop_run_")
    assert body["schema_version"] == LOOP_SCHEMA_VERSION
    assert body["overall_status"] == "COMPLETED_DRAFT_ONLY"
    assert body["halted_at_stage"] is None
    assert body["claims_allowed"] is False
    assert body["field_ready"] is False
    assert body["training_executed"] is False
    assert body["review_status"] == "draft_awaiting_meaning_review"
    assert re.fullmatch(r"[0-9a-f]{64}", body["run_sha256"])
    assert "recipe_sha256" in body["linked_hashes"]
    assert "dossier_sha256" in body["linked_hashes"]

    # Governance halt run should return HTTP 200 with HALTED_GOVERNANCE_GATE and persist
    leaked_payload = {
        **clean_payload,
        "train_episode_hashes": ["ep-001", "ep-002"],
        "val_episode_hashes": ["ep-001", "ep-003"],
    }
    resp_halt = loop_api.post("/loop/execute", json=leaked_payload)
    assert resp_halt.status_code == 200, resp_halt.text
    halt_body = resp_halt.json()
    assert halt_body["overall_status"] == "HALTED_GOVERNANCE_GATE"
    assert halt_body["halted_at_stage"] == "retrain_recipe_compile"
    assert halt_body["run_id"] != body["run_id"]

    listed = loop_api.get("/loop/runs?limit=10")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 2
    assert {r["run_id"] for r in rows} == {body["run_id"], halt_body["run_id"]}
