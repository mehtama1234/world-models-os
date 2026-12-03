"""Tests for Live Dream-vs-Real residual engine and FastAPI router."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app import db
from app.engines.cosmo_wam_adapter import (
    COSMO_DRIFT_HORIZON_STEPS,
    COSMO_LAYOUT_TRUST_STEPS,
)
from app.engines.residuals import ALERT_THRESHOLD, audit_residuals
from app.routers import residuals as residuals_router


@pytest.fixture
def residuals_client(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "residuals_test.db"))
    monkeypatch.setattr(db, "engine", engine)
    db.meta.create_all(engine)
    test_app = FastAPI()
    test_app.include_router(residuals_router.router, prefix="/api/v1")
    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client
    engine.dispose()


def test_audit_residuals_nominal_regime():
    result = audit_residuals(
        adapter="Cosmo_Small_WAM",
        horizon_steps=20,
        use_dino=True,
        setup_shift=0.0,
        dynamics_shift=0.0,
        replan_stride=4,
    )
    assert result["primary_fault"] == "nominal"
    assert result["reanchor_required"] is False
    assert result["layout_trust_steps"] == COSMO_LAYOUT_TRUST_STEPS
    assert result["drift_horizon_steps"] == COSMO_DRIFT_HORIZON_STEPS
    assert all(score < ALERT_THRESHOLD for score in result["fault_scores"].values())
    assert len(result["trace"]) == 20
    assert result["trace"][0]["trust_band"] == "high_trust"
    assert result["trace"][-1]["dream_vs_sim_state_err"] == result["final_dream_vs_sim_err"]


def test_audit_residuals_perception_shift_regime():
    vae_only = audit_residuals(
        adapter="Cosmo_Small_WAM_NoDINO",
        horizon_steps=25,
        use_dino=False,
        setup_shift=0.2,
        dynamics_shift=0.0,
        replan_stride=4,
    )
    assert vae_only["primary_fault"] == "perception_shift"
    assert vae_only["fault_scores"]["perception_shift"] >= ALERT_THRESHOLD
    assert vae_only["reanchor_required"] is True
    assert "DINOv2" in vae_only["recommendation"]

    shifted_setup = audit_residuals(
        adapter="Cosmo_Small_WAM",
        horizon_steps=25,
        use_dino=True,
        setup_shift=0.45,
        dynamics_shift=0.0,
        replan_stride=4,
    )
    assert shifted_setup["primary_fault"] == "perception_shift"
    assert shifted_setup["fault_scores"]["perception_shift"] >= ALERT_THRESHOLD
    assert shifted_setup["reanchor_required"] is True


def test_audit_residuals_dynamics_shift_regime():
    result = audit_residuals(
        adapter="Cosmo_Small_WAM",
        horizon_steps=30,
        use_dino=True,
        setup_shift=0.0,
        dynamics_shift=0.55,
        replan_stride=4,
    )
    assert result["primary_fault"] == "dynamics_shift"
    assert result["fault_scores"]["dynamics_shift"] >= ALERT_THRESHOLD
    assert (
        result["fault_scores"]["dynamics_shift"]
        > result["fault_scores"]["perception_shift"]
    )
    assert result["reanchor_required"] is True
    # Step-1 perception stays clean; post-contact divergence appears from step 2 onward.
    assert result["trace"][0]["dynamics_component"] == 0.0
    assert result["trace"][1]["dynamics_component"] > 0.0


def test_audit_residuals_horizon_drift_regime():
    long_horizon = audit_residuals(
        adapter="Cosmo_Small_WAM",
        horizon_steps=75,
        use_dino=True,
        setup_shift=0.0,
        dynamics_shift=0.0,
        replan_stride=4,
    )
    assert long_horizon["primary_fault"] == "horizon_drift"
    assert long_horizon["fault_scores"]["horizon_drift"] >= ALERT_THRESHOLD
    assert long_horizon["reanchor_required"] is True
    assert long_horizon["trace"][0]["trust_band"] == "high_trust"
    assert long_horizon["trace"][25]["trust_band"] == "degrading"
    assert long_horizon["trace"][-1]["trust_band"] == "reanchor_required"

    sparse_replan = audit_residuals(
        adapter="Cosmo_Small_WAM",
        horizon_steps=50,
        use_dino=True,
        setup_shift=0.0,
        dynamics_shift=0.0,
        replan_stride=8,
    )
    assert sparse_replan["primary_fault"] == "horizon_drift"
    assert sparse_replan["reanchor_required"] is True


def test_residuals_router_persistence_and_validation(residuals_client):
    payload = {
        "adapter": "Cosmo_Small_WAM_NoDINO",
        "horizon_steps": 60,
        "use_dino": False,
        "setup_shift": 0.4,
        "dynamics_shift": 0.1,
        "replan_stride": 4,
    }
    first = residuals_client.post("residuals/audit", json=payload)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["audit_id"].startswith("residual_")
    assert len(body["sha256"]) == 64
    assert body["primary_fault"] == "perception_shift"
    assert body["reanchor_required"] is True
    assert set(body["fault_scores"]) == {
        "perception_shift",
        "dynamics_shift",
        "horizon_drift",
    }
    assert body["review_status"] == "draft_awaiting_meaning_review"
    assert body["claims_allowed"] is False

    # Content-addressed idempotency: identical inputs yield identical audit_id & sha256.
    second = residuals_client.post("residuals/audit", json=payload)
    assert second.status_code == 200
    assert second.json()["audit_id"] == body["audit_id"]
    assert second.json()["sha256"] == body["sha256"]

    # Add a distinct second audit and verify GET /residuals/audits returns both.
    nominal_resp = residuals_client.post(
        "residuals/audit",
        json={
            "adapter": "Cosmo_Small_WAM",
            "horizon_steps": 20,
            "use_dino": True,
            "setup_shift": 0.0,
            "dynamics_shift": 0.0,
            "replan_stride": 4,
        },
    )
    assert nominal_resp.status_code == 200
    assert nominal_resp.json()["primary_fault"] == "nominal"

    recent = residuals_client.get("residuals/audits").raise_for_status().json()
    assert len(recent) == 2
    returned_ids = {item["audit_id"] for item in recent}
    assert returned_ids == {body["audit_id"], nominal_resp.json()["audit_id"]}

    # Validation checks: out-of-range setup_shift and unexpected extra field rejected.
    bad_range = residuals_client.post(
        "residuals/audit", json={"setup_shift": 1.5}
    )
    assert bad_range.status_code == 422
    bad_extra = residuals_client.post(
        "residuals/audit", json={"unknown_param": 123}
    )
    assert bad_extra.status_code == 422
