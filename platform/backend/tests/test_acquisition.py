"""Tests for WorldOS v2 Milestone 5: Active Data Acquisition & Split-Lineage Anti-Leak."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app import db
from app.engines.acquisition import plan_acquisition, verify_split_lineage
from app.routers import acquisition as acquisition_router


@pytest.fixture
def acq_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "acq_test.db"))
    monkeypatch.setattr(db, "engine", engine)
    db.meta.create_all(engine)
    test_app = FastAPI()
    test_app.include_router(acquisition_router.router, prefix="/api/v1")
    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client
    engine.dispose()


def test_verify_split_lineage_clean_split_passes():
    train = [
        {"episode_id": "ep_001", "source_episode_hash": "sha_src_01"},
        {"episode_id": "ep_002", "source_episode_hash": "sha_src_02"},
        {"episode_id": "ep_003", "source_episode_hash": "sha_src_03"},
    ]
    val = [
        {"episode_id": "ep_004", "source_episode_hash": "sha_src_04"},
        {"episode_id": "ep_005", "source_id": "sha_src_05"},
    ]
    res = verify_split_lineage(train, val, planned_steps=7200, target_steps_per_demo=2400)
    assert res["passed"] is True
    assert res["leaked_source_hashes"] == []
    assert res["unique_train_demos"] == 3
    assert res["recommended_steps"] == 7200
    assert res["undertrained_risk"] is False
    assert res["warnings"] == []


def test_verify_split_lineage_detects_augmented_copy_leak():
    train = [
        {"episode_id": "demo_01_orig", "source_episode_hash": "hash_demo_01"},
        {"episode_id": "demo_01_recolor_a", "source_episode_hash": "hash_demo_01"},
        {"episode_id": "demo_02_orig", "source_episode_hash": "hash_demo_02"},
    ]
    val = [
        {"episode_id": "demo_01_recolor_b", "source_episode_hash": "hash_demo_01"},
        {"episode_id": "demo_03_orig", "source_episode_hash": "hash_demo_03"},
    ]
    res = verify_split_lineage(train, val, planned_steps=4800)
    assert res["passed"] is False
    assert res["leaked_source_hashes"] == ["hash_demo_01"]
    assert res["unique_train_demos"] == 2
    assert res["recommended_steps"] == 4800
    assert any("leak" in w.lower() for w in res["warnings"])


def test_verify_split_lineage_flags_undertrained_step_budget():
    train = [
        {"episode_id": f"ep_{i}", "source_id": f"src_{i}"}
        for i in range(10)
    ]
    val = [{"episode_id": "ep_val", "source_id": "src_val"}]
    # Recommended = 10 * 2400 = 24000; 80% threshold = 19200; 15000 triggers undertrained_risk.
    res = verify_split_lineage(train, val, planned_steps=15000, target_steps_per_demo=2400)
    assert res["passed"] is True
    assert res["unique_train_demos"] == 10
    assert res["recommended_steps"] == 24000
    assert res["undertrained_risk"] is True
    assert any("undertrained" in w.lower() for w in res["warnings"])


def test_plan_acquisition_ranks_underobserved_and_high_intervention_first():
    strata = [
        {
            "site": "lab_a",
            "task_family": "pick_clear",
            "observed_pairs": 48,
            "failures": 2,
        },
        {
            "site": "external_b",
            "task_family": "occluded_grasp",
            "observed_pairs": 3,
            "failures": 2,
        },
        {
            "site": "lab_c",
            "task_family": "stack_cube",
            "observed_pairs": 18,
            "failures": 3,
        },
    ]
    plan = plan_acquisition(
        strata=strata,
        shield_interventions={
            "external_b:occluded_grasp": 14,
            "lab_c:stack_cube": 2,
            "lab_a:pick_clear": 0,
        },
        residual_faults={
            "external_b:occluded_grasp": "dynamics_shift",
            "lab_c:stack_cube": "horizon_drift",
        },
        budget_pairs=24,
    )

    assert plan["budget_pairs"] == 24
    assert plan["total_allocated_pairs"] <= 24
    assert plan["total_allocated_pairs"] == 24
    assert len(plan["recipes"]) == 3

    top = plan["recipes"][0]
    assert top["rank"] == 1
    assert top["site"] == "external_b"
    assert top["task_family"] == "occluded_grasp"
    assert top["allocated_pairs"] > plan["recipes"][-1]["allocated_pairs"]

    for recipe in plan["recipes"]:
        if recipe["allocated_pairs"] > 0:
            assert recipe["expected_wilson_half_width"] < recipe["current_wilson_half_width"]
            assert recipe["expected_half_width_reduction"] > 0

    assert any("color-recolored" in g.lower() for g in plan["anti_trap_guardrails"])
    assert any("2,400" in g for g in plan["anti_trap_guardrails"])


def test_plan_acquisition_handles_zero_observations_and_small_budget():
    strata = [
        {"site": "site_new", "task_family": "unseen_bin", "observed_pairs": 0, "failures": 0},
        {"site": "site_old", "task_family": "known_bin", "observed_pairs": 40, "failures": 1},
    ]
    plan = plan_acquisition(strata=strata, budget_pairs=5)
    assert plan["total_allocated_pairs"] <= 5
    assert plan["recipes"][0]["site"] == "site_new"
    assert plan["recipes"][0]["current_wilson_half_width"] == 0.5
    assert plan["recipes"][0]["expected_wilson_half_width"] < 0.5


def test_acquisition_router_persists_content_addressed_artifacts(acq_api):
    lineage_payload = {
        "train_episodes": [
            {"episode_id": "t1", "source_episode_hash": "h1"},
            {"episode_id": "t2", "source_episode_hash": "h2"},
        ],
        "val_episodes": [
            {"episode_id": "v1", "source_episode_hash": "h2"},
        ],
        "planned_steps": 1000,
    }
    resp = acq_api.post("acquisition/verify-lineage", json=lineage_payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["lineage_id"].startswith("lineage_")
    assert len(body["sha256"]) == 64
    assert body["passed"] is False
    assert body["leaked_source_hashes"] == ["h2"]
    assert body["undertrained_risk"] is True
    assert body["review_status"] == "draft_awaiting_meaning_review"
    assert body["claims_allowed"] is False

    # Verify idempotent content-addressed retrieval
    fetched = acq_api.get(f"acquisition/lineage/{body['lineage_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["sha256"] == body["sha256"]

    plan_payload = {
        "strata": [
            {"site": "s1", "task_family": "grasp", "observed_pairs": 2, "failures": 1},
            {"site": "s2", "task_family": "place", "observed_pairs": 30, "failures": 1},
        ],
        "shield_interventions": {"s1:grasp": 9},
        "residual_faults": {"s1:grasp": "perception_shift"},
        "budget_pairs": 12,
    }
    plan_resp = acq_api.post("acquisition/plan", json=plan_payload)
    assert plan_resp.status_code == 200
    plan_body = plan_resp.json()
    assert plan_body["plan_id"].startswith("acquisition_")
    assert len(plan_body["sha256"]) == 64
    assert plan_body["total_allocated_pairs"] <= 12
    assert plan_body["recipes"][0]["site"] == "s1"

    fetched_plan = acq_api.get(f"acquisition/plans/{plan_body['plan_id']}")
    assert fetched_plan.status_code == 200
    assert fetched_plan.json()["plan_id"] == plan_body["plan_id"]
