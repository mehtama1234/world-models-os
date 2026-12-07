"""Tests for WorldOS v6 Track 2: Cost-Utility Pareto Arena & Onboarding Preflight."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

from app import db
from app.engines.arena import (
    COST_BASIS,
    DEFAULT_ARENA_ADAPTERS,
    EPISTEMIC_NOTE,
    run_arena_comparison,
)
from app.engines.adapters import registry
from app.engines.onboarding import (
    BOUNDARY_NOTE,
    EXTERNAL_GATES_NOT_RUN,
    INCOMPLETE_INPUTS,
    MISSING_OR_INVALID,
    PREFLIGHT_VALIDATED,
    READY_FOR_OPERATOR_EXECUTION,
    evaluate_production_preflight,
)
from app.routers import arena as arena_router
from app.routers import onboarding as onboarding_router

VALID_DIGEST_A = "a" * 64
VALID_DIGEST_B = "0123456789abcdef" * 4


def _valid_onboarding_payload() -> dict:
    return {
        "oidc_issuer_url": "https://idp.example.com/realms/worldos",
        "oidc_jwks_uri": "https://idp.example.com/realms/worldos/protocol/openid-connect/certs",
        "oidc_audience": "worldos-api-prod",
        "reviewer_role_claim": "worldos_reviewer",
        "api_image_ref": f"ghcr.io/mehtama1234/worldos-api@sha256:{VALID_DIGEST_A}",
        "frontend_image_ref": f"ghcr.io/mehtama1234/worldos-web@sha256:{VALID_DIGEST_B}",
        "prometheus_retention_days": 30,
        "alertmanager_route_ref": "pagerduty://worldos-prod-oncall",
        "gateway_host": "gateway-01.prod.internal",
        "worker_host": "gpu-worker-01.prod.internal",
        "partner_agreement_ref": "MOU-2026-ACME-BINPICK-01",
        "sampling_frame_ref": "SF-2026-BINPICK-STRATIFIED-V1",
    }


@pytest.fixture
def v6_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "v6_arena_onboarding.db"))
    monkeypatch.setattr(db, "engine", engine)
    db.meta.create_all(engine)

    test_app = FastAPI()
    test_app.include_router(arena_router.router, prefix="/api/v1")
    test_app.include_router(onboarding_router.router, prefix="/api/v1")

    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client
    engine.dispose()


def test_arena_six_adapter_pareto_frontier_and_proxy_inversion() -> None:
    reg = registry()
    result = run_arena_comparison(reg, gpu_hourly_usd=3.0)

    assert result["cost_basis"] == COST_BASIS
    assert result["epistemic_note"] == EPISTEMIC_NOTE
    assert result["gpu_hourly_usd"] == 3.0
    assert [row["adapter"] for row in result["adapters"]] == list(
        DEFAULT_ARENA_ADAPTERS
    )

    by_name = {row["adapter"]: row for row in result["adapters"]}

    # Verify Renderer_2D_Glossy is dominated and causes proxy inversion
    assert by_name["Renderer_2D_Glossy"]["pareto_optimal"] is False
    assert "Hybrid_3D_WAM" in by_name["Renderer_2D_Glossy"]["dominated_by"]
    assert result["proxy_inversion_detected"] is True
    assert result["proxy_selection_utility_loss_pts"] == pytest.approx(61.0)

    # Under exact 3-objective Pareto (max utility, min latency, min cost):
    # Hybrid_3D_WAM (92 util, 182.4ms) and Latent_JEPA_Planner (84 util, 95.0ms)
    # form the 6-adapter frontier; Latent_JEPA_Planner strictly dominates Cosmo_Small_WAM
    # (84 > 81 utility, 95ms < 100ms latency, 0.095s < 0.10s GPU).
    assert by_name["Hybrid_3D_WAM"]["pareto_optimal"] is True
    assert by_name["Latent_JEPA_Planner"]["pareto_optimal"] is True
    assert set(result["pareto_frontier_names"]) == {
        "Latent_JEPA_Planner",
        "Hybrid_3D_WAM",
    }
    assert by_name["Cosmo_Small_WAM"]["pareto_optimal"] is False
    assert by_name["Cosmo_Small_WAM"]["dominated_by"] == ["Latent_JEPA_Planner"]
    assert by_name["World_On_Rails_Sim"]["pareto_optimal"] is False
    assert by_name["Cosmo_Small_WAM_NoDINO"]["pareto_optimal"] is False


def test_arena_visual_wam_subset_has_cosmo_and_hybrid_on_pareto_frontier() -> None:
    reg = registry()
    subset = [
        "Renderer_2D_Glossy",
        "World_On_Rails_Sim",
        "Cosmo_Small_WAM_NoDINO",
        "Cosmo_Small_WAM",
        "Hybrid_3D_WAM",
    ]
    result = run_arena_comparison(reg, adapters=subset, gpu_hourly_usd=3.0)
    by_name = {row["adapter"]: row for row in result["adapters"]}

    assert by_name["Cosmo_Small_WAM"]["pareto_optimal"] is True
    assert by_name["Hybrid_3D_WAM"]["pareto_optimal"] is True
    assert set(result["pareto_frontier_names"]) == {
        "Cosmo_Small_WAM",
        "Hybrid_3D_WAM",
    }
    assert by_name["Renderer_2D_Glossy"]["pareto_optimal"] is False
    assert result["proxy_inversion_detected"] is True


def test_arena_cost_scales_linearly_with_gpu_hourly_usd() -> None:
    reg = registry()
    base = run_arena_comparison(reg, gpu_hourly_usd=3.0)
    doubled = run_arena_comparison(reg, gpu_hourly_usd=6.0)
    tripled = run_arena_comparison(reg, gpu_hourly_usd=9.0)

    base_map = {r["adapter"]: r["cost_per_1000_decisions_usd"] for r in base["adapters"]}
    dbl_map = {
        r["adapter"]: r["cost_per_1000_decisions_usd"] for r in doubled["adapters"]
    }
    tpl_map = {
        r["adapter"]: r["cost_per_1000_decisions_usd"] for r in tripled["adapters"]
    }

    for name in DEFAULT_ARENA_ADAPTERS:
        assert dbl_map[name] == pytest.approx(base_map[name] * 2.0, abs=2e-4)
        assert tpl_map[name] == pytest.approx(base_map[name] * 3.0, abs=2e-4)


def test_arena_router_persists_and_lists_runs(v6_api: TestClient) -> None:
    resp = v6_api.post("arena/compare", json={"gpu_hourly_usd": 4.5})
    assert resp.status_code == 200, resp.text
    doc = resp.json()

    assert doc["arena_id"].startswith("arena_run_")
    assert len(doc["sha256"]) == 64
    assert doc["claims_allowed"] is False
    assert doc["review_status"] == "draft_awaiting_meaning_review"
    assert doc["cost_basis"] == COST_BASIS
    assert doc["gpu_hourly_usd"] == 4.5
    assert len(doc["adapters"]) == 6

    runs_resp = v6_api.get("arena/runs")
    assert runs_resp.status_code == 200, runs_resp.text
    runs = runs_resp.json()
    assert len(runs) == 1
    assert runs[0]["arena_id"] == doc["arena_id"]

    # Reject invalid hourly rate & unknown extra fields
    assert v6_api.post("arena/compare", json={"gpu_hourly_usd": 0}).status_code == 422
    assert (
        v6_api.post("arena/compare", json={"gpu_hourly_usd": 101}).status_code == 422
    )
    assert v6_api.post("arena/compare", json={"unexpected": True}).status_code == 422


def test_onboarding_preflight_rejects_mutable_tags_http_oidc_short_retention_and_same_host() -> None:
    bad_payload = _valid_onboarding_payload()
    bad_payload["oidc_issuer_url"] = "http://idp.example.com/realms/worldos"
    bad_payload["api_image_ref"] = "ghcr.io/mehtama1234/worldos-api:latest"
    bad_payload["frontend_image_ref"] = "ghcr.io/mehtama1234/worldos-web:v1.0.0"
    bad_payload["prometheus_retention_days"] = 14
    bad_payload["worker_host"] = "GATEWAY-01.PROD.INTERNAL"

    result = evaluate_production_preflight(bad_payload)

    assert result["status"] == INCOMPLETE_INPUTS
    assert result["live_deployment_verified"] is False
    assert result["external_gates_status"] == EXTERNAL_GATES_NOT_RUN
    assert result["claims_allowed"] is False
    assert result["boundary_note"] == BOUNDARY_NOTE

    checks = result["checks"]
    assert checks["oidc_identity"]["status"] == MISSING_OR_INVALID
    assert any("https://" in msg for msg in checks["oidc_identity"]["issues"])

    assert checks["digest_pinned_images"]["status"] == MISSING_OR_INVALID
    assert any(":latest" in msg for msg in checks["digest_pinned_images"]["issues"])
    assert any("@sha256:" in msg for msg in checks["digest_pinned_images"]["issues"])

    assert checks["telemetry_retention"]["status"] == MISSING_OR_INVALID
    assert any("15" in msg for msg in checks["telemetry_retention"]["issues"])

    assert checks["cross_host_workers"]["status"] == MISSING_OR_INVALID
    assert any("distinct" in msg for msg in checks["cross_host_workers"]["issues"])

    assert checks["partner_sampling_frame"]["status"] == PREFLIGHT_VALIDATED
    assert result["passed_checks"] == 1
    assert result["total_checks"] == 5


def test_onboarding_preflight_passes_valid_inputs_while_preserving_epistemic_invariants() -> None:
    result = evaluate_production_preflight(_valid_onboarding_payload())

    assert result["status"] == READY_FOR_OPERATOR_EXECUTION
    assert result["passed_checks"] == 5
    assert result["total_checks"] == 5
    for check in result["checks"].values():
        assert check["status"] == PREFLIGHT_VALIDATED
        assert check["issues"] == []

    # Critical epistemic invariants MUST hold even when all 5 checks pass
    assert result["live_deployment_verified"] is False
    assert result["external_gates_status"] == EXTERNAL_GATES_NOT_RUN
    assert result["claims_allowed"] is False
    assert result["boundary_note"] == BOUNDARY_NOTE


def test_onboarding_router_persists_and_lists_preflights(v6_api: TestClient) -> None:
    payload = _valid_onboarding_payload()
    resp = v6_api.post("onboarding/preflight", json=payload)
    assert resp.status_code == 200, resp.text
    doc = resp.json()

    assert doc["preflight_id"].startswith("onboarding_preflight_")
    assert len(doc["sha256"]) == 64
    assert doc["status"] == READY_FOR_OPERATOR_EXECUTION
    assert doc["live_deployment_verified"] is False
    assert doc["external_gates_status"] == EXTERNAL_GATES_NOT_RUN
    assert doc["claims_allowed"] is False
    assert doc["review_status"] == "draft_awaiting_meaning_review"

    list_resp = v6_api.get("onboarding/preflights")
    assert list_resp.status_code == 200, list_resp.text
    items = list_resp.json()
    assert len(items) == 1
    assert items[0]["preflight_id"] == doc["preflight_id"]

    # Reject unknown extra fields via Contract
    assert (
        v6_api.post("onboarding/preflight", json={"unknown_field": "x"}).status_code
        == 422
    )
