"""Tests for the WorldOS Decision Dossier engine and REST router."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

from app import db
from app.engines.dossier import (
    DOSSIER_SCHEMA_VERSION,
    EXTERNAL_VALIDATION_GATES,
    canonical_dossier_sha256,
)
from app.routers import dossier as dossier_router
from app.routers import fleet as fleet_router
from app.routers import kernel as kernel_router

EXPECTED_GATE_IDS = [
    "oidc_identity_gateway",
    "digest_pinned_host_deployment",
    "production_ops_telemetry_retention",
    "independent_cross_host_workers",
    "partner_representative_physical_trials",
    "qualified_independent_human_review",
]


@pytest.fixture
def dossier_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "dossier_test.db"))
    monkeypatch.setattr(db, "engine", engine)
    db.meta.create_all(engine)

    test_app = FastAPI()
    test_app.include_router(kernel_router.router, prefix="/api/v1")
    test_app.include_router(fleet_router.router, prefix="/api/v1")
    test_app.include_router(dossier_router.router, prefix="/api/v1")

    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client
    engine.dispose()


def _assert_epistemic_and_external_boundaries(doc: dict) -> None:
    assert doc["schema_version"] == DOSSIER_SCHEMA_VERSION
    assert doc["claims_allowed"] is False
    assert doc["review_status"] == "draft_awaiting_meaning_review"

    hmr = doc["human_meaning_review"]
    assert hmr["claims_allowed"] is False
    assert hmr["review_status"] == "draft_awaiting_meaning_review"
    assert hmr["paper_count"] > 0
    assert len(hmr["ledger_sha256"]) == 64

    eb = doc["epistemic_boundaries"]
    assert eb == {
        "synthetic_tests_are_not_physical_validation": True,
        "chain_integrity_is_not_meaning_approval": True,
        "software_readiness_is_not_field_readiness": True,
        "assertions_authenticated": False,
    }

    sr = doc["software_readiness"]
    assert sr["database_dialect"] == "sqlite"
    assert sr["adapter_count"] >= 1
    assert sr["software_readiness_is_not_field_readiness"] is True

    gates = doc["external_validation_boundary"]
    assert len(gates) == 6
    assert [g["gate_id"] for g in gates] == EXPECTED_GATE_IDS
    assert [g["gate_id"] for g in EXTERNAL_VALIDATION_GATES] == EXPECTED_GATE_IDS
    for gate in gates:
        assert gate["status"] == "NOT_RUN"
        assert gate["label"]
        assert gate["required_external_input"]

    assert doc["dossier_sha256"] == canonical_dossier_sha256(doc)


def test_empty_baseline_dossier(dossier_api: TestClient) -> None:
    resp = dossier_api.post("dossier/build", json={})
    assert resp.status_code == 200, resp.text
    doc = resp.json()

    _assert_epistemic_and_external_boundaries(doc)
    assert doc["job_label"] == "bin-picking-cell-default"
    assert doc["policy_revision"] == "unspecified"
    assert doc["dossier_id"].startswith("decision_dossier_")

    te = doc["technical_evidence"]
    assert te["cycle_id"] is None
    assert te["chain_valid"] is None
    assert te["chain_sha256"] is None
    assert te["passport_status"] == "NONE"
    assert te["deployment_generalization"] == "UNKNOWN"
    assert te["primary_fault"] == "UNKNOWN"
    assert te["deployment_id"] is None
    assert te["fleet_status"] == "NONE"
    assert te["current_stage"] == "NONE"
    assert te["site_count"] == 0
    assert doc["human_meaning_review"]["meaning_review_receipt_count"] == 0

    listed = dossier_api.get("dossier/")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    assert rows[0]["dossier_id"] == doc["dossier_id"]

    fetched = dossier_api.get(f"dossier/{doc['dossier_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["dossier_sha256"] == doc["dossier_sha256"]


def test_dossier_linked_to_kernel_cycle_and_fleet_deployment(
    dossier_api: TestClient,
) -> None:
    cycle_resp = dossier_api.post(
        "kernel/cycle",
        json={
            "scenario": "dossier_e2e_audit",
            "adapter": "Cosmo_Small_WAM",
            "physical_certificate_state": "RELEASE",
            "field_frame_registered": True,
        },
    )
    assert cycle_resp.status_code == 200, cycle_resp.text
    cycle = cycle_resp.json()

    dep_resp = dossier_api.post(
        "fleet/deployments",
        json={
            "cycle_id": cycle["cycle_id"],
            "candidate_revision": "cosmo-v2.1-cand",
            "incumbent_revision": "cosmo-v2.0-prod",
            "sites": ["cell_alpha", "cell_beta"],
            "allow_shadow_if_unissued": True,
        },
    )
    assert dep_resp.status_code == 200, dep_resp.text
    dep = dep_resp.json()

    build_payload = {
        "cycle_id": cycle["cycle_id"],
        "deployment_id": dep["deployment_id"],
        "job_label": "bin-picking-cell-alpha-beta",
        "policy_revision": "cosmo-v2.1-cand",
    }
    first_resp = dossier_api.post("dossier/build", json=build_payload)
    assert first_resp.status_code == 200, first_resp.text
    first = first_resp.json()

    _assert_epistemic_and_external_boundaries(first)
    assert first["job_label"] == "bin-picking-cell-alpha-beta"
    assert first["policy_revision"] == "cosmo-v2.1-cand"

    te = first["technical_evidence"]
    assert te["cycle_id"] == cycle["cycle_id"]
    assert te["chain_valid"] is True
    assert te["chain_sha256"] == cycle["chain_sha256"]
    assert te["passport_status"] == cycle["summary"]["passport_status"]
    assert (
        te["deployment_generalization"]
        == cycle["summary"]["deployment_generalization"]
    )
    assert te["primary_fault"] == cycle["summary"]["primary_fault"]
    assert te["deployment_id"] == dep["deployment_id"]
    assert te["fleet_status"] == dep["fleet_status"]
    assert te["current_stage"] == dep["current_stage"]
    assert te["site_count"] == 2

    # Deterministic repeatability with identical inputs
    second_resp = dossier_api.post("dossier/build", json=build_payload)
    assert second_resp.status_code == 200
    second = second_resp.json()
    assert second["dossier_sha256"] == first["dossier_sha256"]
    assert second["dossier_id"] == first["dossier_id"]

    # Auto-discovery when cycle_id and deployment_id are omitted
    auto_resp = dossier_api.post(
        "dossier/build",
        json={
            "job_label": "bin-picking-cell-alpha-beta",
            "policy_revision": "cosmo-v2.1-cand",
        },
    )
    assert auto_resp.status_code == 200
    auto_doc = auto_resp.json()
    assert auto_doc["dossier_sha256"] == first["dossier_sha256"]
    assert auto_doc["technical_evidence"]["cycle_id"] == cycle["cycle_id"]
    assert auto_doc["technical_evidence"]["deployment_id"] == dep["deployment_id"]


def test_dossier_errors_and_strict_contract(dossier_api: TestClient) -> None:
    assert dossier_api.get("dossier/decision_dossier_missing").status_code == 404
    assert (
        dossier_api.post("dossier/build", json={"cycle_id": "kernel_cycle_missing"}).status_code
        == 404
    )
    assert (
        dossier_api.post("dossier/build", json={"unexpected_field": True}).status_code
        == 422
    )
