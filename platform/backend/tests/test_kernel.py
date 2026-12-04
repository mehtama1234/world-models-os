"""End-to-end tests for the Autonomous 5-Stage World Kernel Orchestrator."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select

from app import db
from app.engines.kernel import compute_chain_sha256
from app.routers import kernel as kernel_router


@pytest.fixture
def kernel_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "kernel_test.db"))
    db.meta.create_all(engine)
    monkeypatch.setattr(db, "engine", engine)

    test_app = FastAPI()
    test_app.include_router(kernel_router.router, prefix="/api/v1")
    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client, engine
    engine.dispose()


CLEAN_TRAIN = [
    {"episode_id": "tr_1", "source_episode_hash": "src_a"},
    {"episode_id": "tr_2", "source_episode_hash": "src_b"},
]
CLEAN_VAL = [
    {"episode_id": "va_1", "source_episode_hash": "src_c"},
]
LEAKED_VAL = [
    {"episode_id": "va_leak", "source_episode_hash": "src_a"},
]
STRATA = [
    {
        "site": "bench_1",
        "task_family": "pick_cube",
        "observed_pairs": 10,
        "failures": 2,
    },
    {
        "site": "bench_2",
        "task_family": "shifted_grasp",
        "observed_pairs": 6,
        "failures": 3,
    },
]


def test_scenario_1_blocked_vae_and_leaked_split(kernel_api):
    client, _ = kernel_api
    resp = client.post(
        "kernel/cycle",
        json={
            "scenario": "vae_leaked_split_audit",
            "adapter": "Cosmo_Small_WAM_NoDINO",
            "horizon_steps": 40,
            "use_dino": False,
            "setup_shift": 0.4,
            "dynamics_shift": 0.1,
            "replan_stride": 4,
            "train_episodes": CLEAN_TRAIN,
            "val_episodes": LEAKED_VAL,
            "planned_steps": 4800,
            "strata": STRATA,
            "budget_pairs": 16,
            "physical_certificate_state": "RELEASE",
            "field_frame_registered": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    assert body["cycle_id"].startswith("kernel_cycle_")
    assert body["passport"]["status"] == "BLOCKED"
    assert body["passport"]["deployment_generalization"] == "UNKNOWN"
    assert body["residual"]["primary_fault"] == "perception_shift"
    assert body["lineage"]["passed"] is False
    assert body["lineage"]["leaked_source_hashes"] == ["src_a"]
    assert body["truthbench"]["results"][0]["certified"] is False
    assert body["acquisition"]["total_allocated_pairs"] == 16
    assert len(body["stage_artifacts"]) == 6

    verify = client.post(f"kernel/verify-chain/{body['cycle_id']}")
    assert verify.status_code == 200
    vbody = verify.json()
    assert vbody["chain_valid"] is True
    assert vbody["expected_chain_sha256"] == body["chain_sha256"]
    assert vbody["recomputed_chain_sha256"] == body["chain_sha256"]
    assert len(vbody["verified_stages"]) == 6
    assert all(s["exists"] and s["hash_matches"] for s in vbody["verified_stages"])


def test_scenario_2_hybrid_3d_wam_insufficient_field_support(kernel_api):
    client, _ = kernel_api
    resp = client.post(
        "kernel/cycle",
        json={
            "scenario": "hybrid_missing_field_frame",
            "adapter": "Hybrid_3D_WAM",
            "horizon_steps": 20,
            "use_dino": True,
            "setup_shift": 0.0,
            "dynamics_shift": 0.0,
            "replan_stride": 4,
            "train_episodes": CLEAN_TRAIN,
            "val_episodes": CLEAN_VAL,
            "planned_steps": 4800,
            "strata": STRATA,
            "budget_pairs": 12,
            "physical_certificate_state": "RELEASE",
            "field_frame_registered": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    assert body["passport"]["status"] == "INSUFFICIENT_FIELD_SUPPORT"
    assert body["passport"]["deployment_generalization"] == "UNKNOWN"
    assert body["passport"]["gates"]["lineage"]["passed"] is True
    assert body["passport"]["gates"]["truthbench"]["passed"] is True
    assert body["passport"]["gates"]["safety_shield"]["passed"] is True
    assert body["passport"]["gates"]["physical_certificate"]["passed"] is False
    assert body["wam_shield"]["shield_sla_ok"] is True

    verify = client.post(f"kernel/verify-chain/{body['cycle_id']}")
    assert verify.status_code == 200
    assert verify.json()["chain_valid"] is True


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_deployment_kernel_ignores_caller_asserted_physical_release(
    kernel_api, monkeypatch, environment
):
    client, engine = kernel_api
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", environment)
    response = client.post(
        "kernel/cycle",
        json={
            "scenario": "production_unverified_physical_evidence",
            "adapter": "Hybrid_3D_WAM",
            "train_episodes": CLEAN_TRAIN,
            "val_episodes": CLEAN_VAL,
            "planned_steps": 4800,
            "strata": STRATA,
            "budget_pairs": 12,
            "physical_certificate_state": "RELEASE",
            "field_frame_registered": True,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["passport"]["status"] == "INSUFFICIENT_FIELD_SUPPORT"
    assert body["passport"]["deployment_generalization"] == "UNKNOWN"
    assert body["passport"]["gates"]["physical_certificate"]["state"] == "UNVERIFIED"
    assert body["passport"]["gates"]["physical_certificate"]["field_frame_registered"] is False
    assert body["physical_evidence_gate"] == {
        "authority": "CALLER_ASSERTION_IGNORED",
        "requested_certificate_state": "RELEASE",
        "requested_field_frame_registered": True,
        "applied_certificate_state": "UNVERIFIED",
        "applied_field_frame_registered": False,
    }

    with engine.connect() as conn:
        cycle_inputs = conn.execute(
            select(db.records.c.inputs).where(db.records.c.id == body["cycle_id"])
        ).scalar_one()
    assert cycle_inputs["physical_certificate_state"] == "UNVERIFIED"
    assert cycle_inputs["field_frame_registered"] is False
    assert cycle_inputs["requested_physical_certificate_state"] == "RELEASE"
    assert cycle_inputs["requested_field_frame_registered"] is True

    chain = client.post(f"kernel/verify-chain/{body['cycle_id']}")
    assert chain.status_code == 200
    assert chain.json()["chain_valid"] is True


def test_scenario_3_hybrid_3d_wam_issued_and_verified(kernel_api):
    client, engine = kernel_api
    resp = client.post(
        "kernel/cycle",
        json={
            "scenario": "hybrid_certified_release",
            "adapter": "Hybrid_3D_WAM",
            "setup_ref": "fixture-setup-001",
            "horizon_steps": 20,
            "use_dino": True,
            "setup_shift": 0.0,
            "dynamics_shift": 0.0,
            "replan_stride": 4,
            "train_episodes": CLEAN_TRAIN,
            "val_episodes": CLEAN_VAL,
            "planned_steps": 4800,
            "strata": STRATA,
            "budget_pairs": 20,
            "physical_certificate_state": "RELEASE",
            "field_frame_registered": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    assert body["passport"]["status"] == "ISSUED"
    assert body["passport"]["deployment_generalization"] == "BOUNDED_TO_REGISTERED_FRAME"
    assert body["passport"]["blocking_reasons"] == []
    assert body["passport"]["evaluation_scope"]["setup_ref"] == "fixture-setup-001"
    assert body["passport"]["evaluation_scope"]["site_task_strata"] == sorted(
        [{"site": item["site"], "task_family": item["task_family"]} for item in STRATA],
        key=lambda item: (item["site"], item["task_family"]),
    )
    assert body["passport"]["scope_binding_status"] == "DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED"
    assert all(g["passed"] for g in body["passport"]["gates"].values())

    # List & get endpoints
    listed = client.get("kernel/cycles")
    assert listed.status_code == 200
    assert any(item["cycle_id"] == body["cycle_id"] for item in listed.json())

    fetched = client.get(f"kernel/cycles/{body['cycle_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["chain_sha256"] == body["chain_sha256"]

    # Verify chain passes
    verify = client.post(f"kernel/verify-chain/{body['cycle_id']}")
    assert verify.status_code == 200
    vbody = verify.json()
    assert vbody["chain_valid"] is True

    # Verify deterministic compute_chain_sha256
    expected = compute_chain_sha256(
        [(s["stage"], s["sha256"]) for s in body["stage_artifacts"]]
    )
    assert expected == body["chain_sha256"]

    # Tamper test: deleting a linked stage artifact invalidates chain
    passport_id = body["passport"]["passport_id"]
    with engine.begin() as conn:
        conn.execute(delete(db.records).where(db.records.c.id == passport_id))

    tampered = client.post(f"kernel/verify-chain/{body['cycle_id']}")
    assert tampered.status_code == 200
    assert tampered.json()["chain_valid"] is False

    # Unknown cycle returns 404
    missing = client.get("kernel/cycles/kernel_cycle_missing")
    assert missing.status_code == 404


def test_cosmo_small_wam_audits_proxy_inversion(kernel_api):
    client, _ = kernel_api
    resp = client.post(
        "kernel/cycle",
        json={
            "scenario": "cosmo_proxy_inversion_audit",
            "adapter": "Cosmo_Small_WAM",
            "horizon_steps": 50,
            "use_dino": True,
            "setup_shift": 0.0,
            "dynamics_shift": 0.0,
            "replan_stride": 4,
            "train_episodes": CLEAN_TRAIN,
            "val_episodes": CLEAN_VAL,
            "planned_steps": 4800,
            "strata": STRATA,
            "budget_pairs": 10,
            "physical_certificate_state": "RELEASE",
            "field_frame_registered": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    adapters_run = [r["adapter"] for r in body["truthbench"]["results"]]
    assert adapters_run == ["Cosmo_Small_WAM_NoDINO", "Cosmo_Small_WAM"]
    assert body["truthbench"]["proxy_inversion_detected"] is True
    assert body["passport"]["gates"]["truthbench"]["proxy_inversion_detected"] is True
    # Cosmo_Small_WAM loop_closure_score=74 < 80 -> not certified -> passport BLOCKED
    assert body["passport"]["gates"]["truthbench"]["passed"] is False
    assert body["passport"]["status"] == "BLOCKED"
