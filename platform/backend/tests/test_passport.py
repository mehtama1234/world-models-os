"""Tests for Zero-Trust Physical Release Passport engine and router."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app import db
from app.engines.passport import evaluate_passport
from app.routers import passport as passport_router


@pytest.fixture
def passport_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "passport_test.db"))
    db.meta.create_all(engine)
    monkeypatch.setattr(db, "engine", engine)

    test_app = FastAPI()
    test_app.include_router(passport_router.router, prefix="/api/v1")
    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client
    engine.dispose()


def _base_payload(**overrides):
    payload = {
        "policy_revision": "cosmo-wam-exp042-rev1",
        "adapter": "Cosmo_Small_WAM",
        "lineage_passed": True,
        "truthbench_certified": True,
        "proxy_inversion_detected": False,
        "shield_sla_ok": True,
        "shield_safe_stop_verified": True,
        "physical_certificate_state": "RELEASE",
        "field_frame_registered": True,
        "evaluation_scope": {
            "scenario": "passport_test",
            "adapter_revision": "test-revision",
            "setup_ref": "setup-ref-001",
            "setup_parameters": {"fixture": "deterministic"},
            "site_task_strata": [
                {"site": "site-a", "task_family": "pick-and-place"},
            ],
        },
    }
    payload.update(overrides)
    return payload


def test_evaluate_passport_issued_deterministic():
    first = evaluate_passport(**_base_payload())
    second = evaluate_passport(**_base_payload())

    assert first["status"] == "ISSUED"
    assert first["deployment_generalization"] == "BOUNDED_TO_REGISTERED_FRAME"
    assert first["blocking_reasons"] == []
    assert len(first["passport_sha256"]) == 64
    assert first["passport_sha256"] == second["passport_sha256"]
    assert first["scope_binding_status"] == "DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED"
    assert first["evaluation_scope"] == _base_payload()["evaluation_scope"]
    assert all(gate["passed"] for gate in first["gates"].values())


def test_passport_hash_binds_site_task_and_setup_scope():
    first = evaluate_passport(**_base_payload())
    changed_scope = _base_payload(evaluation_scope={
        **_base_payload()["evaluation_scope"],
        "setup_ref": "different-setup",
    })
    changed = evaluate_passport(**changed_scope)

    assert changed["evaluation_scope"]["setup_ref"] == "different-setup"
    assert changed["passport_sha256"] != first["passport_sha256"]
    assert changed["scope_binding_status"] == "DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED"


def test_evaluate_passport_blocked_on_lineage_leak():
    result = evaluate_passport(**_base_payload(lineage_passed=False))

    assert result["status"] == "BLOCKED"
    assert result["deployment_generalization"] == "UNKNOWN"
    assert result["gates"]["lineage"]["passed"] is False
    assert any("Lineage" in reason for reason in result["blocking_reasons"])


def test_evaluate_passport_blocked_on_uncertified_truthbench():
    result = evaluate_passport(
        **_base_payload(truthbench_certified=False, proxy_inversion_detected=True)
    )

    assert result["status"] == "BLOCKED"
    assert result["deployment_generalization"] == "UNKNOWN"
    assert result["gates"]["truthbench"]["passed"] is False
    assert result["gates"]["truthbench"]["proxy_inversion_detected"] is True
    assert any("TruthBench" in reason for reason in result["blocking_reasons"])


def test_evaluate_passport_blocked_on_shield_and_hold():
    shield_fail = evaluate_passport(**_base_payload(shield_sla_ok=False))
    assert shield_fail["status"] == "BLOCKED"
    assert shield_fail["gates"]["safety_shield"]["passed"] is False

    safe_stop_fail = evaluate_passport(**_base_payload(shield_safe_stop_verified=False))
    assert safe_stop_fail["status"] == "BLOCKED"
    assert safe_stop_fail["gates"]["safety_shield"]["passed"] is False

    hold_fail = evaluate_passport(**_base_payload(physical_certificate_state="HOLD"))
    assert hold_fail["status"] == "BLOCKED"
    assert hold_fail["gates"]["physical_certificate"]["passed"] is False


def test_evaluate_passport_insufficient_field_support_preserves_unknown():
    missing_frame = evaluate_passport(**_base_payload(field_frame_registered=False))
    assert missing_frame["status"] == "INSUFFICIENT_FIELD_SUPPORT"
    assert missing_frame["deployment_generalization"] == "UNKNOWN"
    assert missing_frame["gates"]["physical_certificate"]["passed"] is False
    assert any("UNKNOWN" in reason for reason in missing_frame["blocking_reasons"])

    unresolved_cert = evaluate_passport(
        **_base_payload(physical_certificate_state="UNRESOLVED")
    )
    assert unresolved_cert["status"] == "INSUFFICIENT_FIELD_SUPPORT"
    assert unresolved_cert["deployment_generalization"] == "UNKNOWN"


def test_passport_router_issue_get_and_list(passport_api):
    invalid_scope = passport_api.post("passport/issue", json=_base_payload(
        evaluation_scope={"scenario": "missing_site_task_scope"},
    ))
    assert invalid_scope.status_code == 422

    # 1. Insufficient field support
    res_insufficient = passport_api.post(
        "passport/issue", json=_base_payload(field_frame_registered=False)
    )
    assert res_insufficient.status_code == 200
    body_insuff = res_insufficient.json()
    assert body_insuff["status"] == "INSUFFICIENT_FIELD_SUPPORT"
    assert body_insuff["deployment_generalization"] == "UNKNOWN"
    assert body_insuff["passport_id"].startswith("passport_")
    assert len(body_insuff["sha256"]) == 64
    assert len(body_insuff["passport_sha256"]) == 64

    # 2. Issued passport + deterministic content-addressed persistence
    res_issued = passport_api.post("passport/issue", json=_base_payload())
    assert res_issued.status_code == 200
    body_issued = res_issued.json()
    assert body_issued["status"] == "ISSUED"
    assert body_issued["evaluation_scope"] == _base_payload()["evaluation_scope"]
    assert body_issued["scope_binding_status"] == "DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED"
    assert body_issued["deployment_generalization"] == "BOUNDED_TO_REGISTERED_FRAME"

    res_repeat = passport_api.post("passport/issue", json=_base_payload())
    assert res_repeat.status_code == 200
    assert res_repeat.json()["passport_id"] == body_issued["passport_id"]
    assert res_repeat.json()["passport_sha256"] == body_issued["passport_sha256"]

    # 3. Fetch by passport_id
    fetched = passport_api.get(f"passport/{body_issued['passport_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["passport_sha256"] == body_issued["passport_sha256"]

    # 4. List recent passports
    listed = passport_api.get("passport/")
    assert listed.status_code == 200
    ids = {item["passport_id"] for item in listed.json()}
    assert body_insuff["passport_id"] in ids
    assert body_issued["passport_id"] in ids

    # 5. Unknown ID returns 404
    missing = passport_api.get("passport/passport_does_not_exist")
    assert missing.status_code == 404


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_deployment_standalone_passport_refuses_caller_assertions(
    passport_api, monkeypatch, environment
):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", environment)
    response = passport_api.post("passport/issue", json=_base_payload())
    assert response.status_code == 409
    assert "caller assertions are not physical evidence" in response.json()["detail"]
