"""Tests for DriveMoT WAM expert-pruning & corruption-robustness deployment gate."""

import math
import pytest

from app.engines.render_compare import evaluate_online_stream
from app.engines.wam_pruning_gate import (
    REVIEW_STATUS,
    SOURCE_CITATIONS,
    evaluate_wam_deployment_gate,
)


def _clean_passing_kwargs() -> dict:
    return {
        "model_id": "drivemot-wam-v1",
        "expert_pruned_at_export": True,
        "teacher_type": "dinov3_metric_depth_plugin",
        "backbone_latency_ms": 32.0,
        "expert_tax_ms": 0.0,
        "control_budget_ms": 50.0,
        "navhard_epdms_clean": 43.9,
        "navhard_epdms_corrupted": 40.5,
        "min_corrupted_retention_ratio": 0.85,
        "render_compare_verdict": "PASS_ONLINE_CONSISTENCY",
    }


def test_clean_pass_with_pruned_expert_and_navhard_retention():
    res = evaluate_wam_deployment_gate(**_clean_passing_kwargs())

    assert res["model_id"] == "drivemot-wam-v1"
    assert res["teacher_type"] == "dinov3_metric_depth_plugin"
    assert res["total_planning_latency_ms"] == 32.0
    assert res["corrupted_retention_ratio"] == round(40.5 / 43.9, 4)
    assert res["pruning_ok"] is True
    assert res["latency_ok"] is True
    assert res["corruption_ok"] is True
    assert res["runtime_geometry_ok"] is True
    assert res["verdict"] == "PASS_WAM_DEPLOYMENT_GATE"
    assert res["breached_checks"] == []
    assert "meaning review" in res["recommended_action"].lower()
    assert res["source_citations"] == SOURCE_CITATIONS
    assert len(res["gate_sha256"]) == 64
    assert res["hardware_validated"] is False
    assert res["claims_allowed"] is False
    assert res["review_status"] == REVIEW_STATUS


def test_unpruned_expert_blocks_even_when_within_latency_budget():
    kwargs = _clean_passing_kwargs()
    kwargs["expert_pruned_at_export"] = False
    kwargs["expert_tax_ms"] = 14.5  # 32.0 + 14.5 = 46.5 <= 50.0 budget
    res = evaluate_wam_deployment_gate(**kwargs)

    assert res["total_planning_latency_ms"] == 46.5
    assert res["pruning_ok"] is False
    assert res["latency_ok"] is True
    assert res["corruption_ok"] is True
    assert res["runtime_geometry_ok"] is True
    assert res["verdict"] == "BLOCK_UNPRUNED_EXPERT_TAX"
    assert res["breached_checks"] == ["expert_pruning"]
    assert "strip" in res["recommended_action"].lower()
    assert res["hardware_validated"] is False
    assert res["claims_allowed"] is False


def test_nonzero_expert_tax_blocks_even_if_pruned_flag_is_true():
    kwargs = _clean_passing_kwargs()
    kwargs["expert_pruned_at_export"] = True
    kwargs["expert_tax_ms"] = 2.5
    res = evaluate_wam_deployment_gate(**kwargs)

    assert res["pruning_ok"] is False
    assert res["verdict"] == "BLOCK_UNPRUNED_EXPERT_TAX"
    assert "expert_pruning" in res["breached_checks"]


def test_unpruned_expert_takes_priority_over_latency_and_drift():
    kwargs = _clean_passing_kwargs()
    kwargs["expert_pruned_at_export"] = False
    kwargs["expert_tax_ms"] = 25.0  # 57.0 > 50.0
    kwargs["navhard_epdms_corrupted"] = 20.0
    kwargs["render_compare_verdict"] = "DRIFT_HALT_ROLLOUT"
    res = evaluate_wam_deployment_gate(**kwargs)

    assert res["verdict"] == "BLOCK_UNPRUNED_EXPERT_TAX"
    assert set(res["breached_checks"]) == {
        "expert_pruning",
        "control_latency_budget",
        "visual_corruption_retention",
        "runtime_geometry_consistency",
    }


def test_control_latency_breach_blocks_when_pruned():
    kwargs = _clean_passing_kwargs()
    kwargs["backbone_latency_ms"] = 58.4
    kwargs["expert_tax_ms"] = 0.0
    kwargs["control_budget_ms"] = 50.0
    res = evaluate_wam_deployment_gate(**kwargs)

    assert res["pruning_ok"] is True
    assert res["latency_ok"] is False
    assert res["corruption_ok"] is True
    assert res["runtime_geometry_ok"] is True
    assert res["total_planning_latency_ms"] == 58.4
    assert res["verdict"] == "BLOCK_CONTROL_LATENCY_BREACH"
    assert res["breached_checks"] == ["control_latency_budget"]
    assert "50.0" in res["recommended_action"]


def test_latency_breach_takes_priority_over_corruption_and_drift():
    kwargs = _clean_passing_kwargs()
    kwargs["backbone_latency_ms"] = 62.0
    kwargs["navhard_epdms_corrupted"] = 30.0
    kwargs["render_compare_verdict"] = "DRIFT_HALT_ROLLOUT"
    res = evaluate_wam_deployment_gate(**kwargs)

    assert res["verdict"] == "BLOCK_CONTROL_LATENCY_BREACH"
    assert set(res["breached_checks"]) == {
        "control_latency_budget",
        "visual_corruption_retention",
        "runtime_geometry_consistency",
    }


def test_visual_corruption_drop_blocks_deployment():
    kwargs = _clean_passing_kwargs()
    kwargs["navhard_epdms_clean"] = 43.9
    kwargs["navhard_epdms_corrupted"] = 33.0  # 0.7517 < 0.85
    res = evaluate_wam_deployment_gate(**kwargs)

    assert res["pruning_ok"] is True
    assert res["latency_ok"] is True
    assert res["corruption_ok"] is False
    assert res["runtime_geometry_ok"] is True
    assert res["corrupted_retention_ratio"] == round(33.0 / 43.9, 4)
    assert res["verdict"] == "BLOCK_CORRUPTION_OR_DRIFT"
    assert res["breached_checks"] == ["visual_corruption_retention"]


def test_recosplat_drift_halt_rollout_couples_into_wam_gate_block():
    stream = evaluate_online_stream(
        frames=[
            {
                "frame_index": 0,
                "rendered_psnr_db": 26.0,
                "rendered_ssim": 0.88,
                "pose_translation_err_cm": 1.0,
                "pose_rotation_err_deg": 0.5,
                "kv_cache_gb": 4.0,
            },
            {
                "frame_index": 1,
                "rendered_psnr_db": 15.4,
                "rendered_ssim": 0.60,
                "pose_translation_err_cm": 8.2,
                "pose_rotation_err_deg": 5.8,
                "kv_cache_gb": 5.2,
            },
        ],
        kv_budget_gb=12.0,
    )
    assert stream["stream_verdict"] == "DRIFT_HALT_ROLLOUT"

    kwargs = _clean_passing_kwargs()
    kwargs["render_compare_verdict"] = stream["stream_verdict"]
    res = evaluate_wam_deployment_gate(**kwargs)

    assert res["pruning_ok"] is True
    assert res["latency_ok"] is True
    assert res["corruption_ok"] is True
    assert res["runtime_geometry_ok"] is False
    assert res["verdict"] == "BLOCK_CORRUPTION_OR_DRIFT"
    assert res["breached_checks"] == ["runtime_geometry_consistency"]
    assert "DRIFT_HALT_ROLLOUT" in res["recommended_action"]


def test_deterministic_gate_sha256_and_perturbation_sensitivity():
    first = evaluate_wam_deployment_gate(**_clean_passing_kwargs())
    second = evaluate_wam_deployment_gate(**_clean_passing_kwargs())
    assert first["gate_sha256"] == second["gate_sha256"]
    assert len(first["gate_sha256"]) == 64

    perturbed = _clean_passing_kwargs()
    perturbed["navhard_epdms_corrupted"] = 40.4
    third = evaluate_wam_deployment_gate(**perturbed)
    assert third["gate_sha256"] != first["gate_sha256"]


def test_rejects_invalid_engine_inputs():
    with pytest.raises(ValueError):
        evaluate_wam_deployment_gate(**{**_clean_passing_kwargs(), "model_id": "   "})
    with pytest.raises(ValueError):
        evaluate_wam_deployment_gate(
            **{**_clean_passing_kwargs(), "expert_pruned_at_export": 1}  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        evaluate_wam_deployment_gate(
            **{**_clean_passing_kwargs(), "backbone_latency_ms": math.nan}
        )
    with pytest.raises(ValueError):
        evaluate_wam_deployment_gate(
            **{**_clean_passing_kwargs(), "control_budget_ms": 0.0}
        )
    with pytest.raises(ValueError):
        evaluate_wam_deployment_gate(
            **{**_clean_passing_kwargs(), "navhard_epdms_clean": 0.0}
        )
    with pytest.raises(ValueError):
        evaluate_wam_deployment_gate(
            **{**_clean_passing_kwargs(), "min_corrupted_retention_ratio": 1.2}
        )


def test_api_verification_wam_gate_endpoints(api):
    pass_payload = _clean_passing_kwargs()
    resp1 = api.post("verification/wam-gate", json=pass_payload)
    assert resp1.status_code == 200, resp1.text
    body1 = resp1.json()
    assert body1["gate_id"].startswith("wam_gate_")
    assert len(body1["sha256"]) == 64
    assert len(body1["gate_sha256"]) == 64
    assert body1["verdict"] == "PASS_WAM_DEPLOYMENT_GATE"
    assert body1["pruning_ok"] is True
    assert body1["latency_ok"] is True
    assert body1["corruption_ok"] is True
    assert body1["runtime_geometry_ok"] is True
    assert body1["source_citations"] == SOURCE_CITATIONS
    assert body1["hardware_validated"] is False
    assert body1["claims_allowed"] is False
    assert body1["review_status"] == REVIEW_STATUS

    # Idempotent content-addressed persistence.
    resp2 = api.post("verification/wam-gate", json=pass_payload)
    assert resp2.status_code == 200
    assert resp2.json()["gate_id"] == body1["gate_id"]
    assert resp2.json()["gate_sha256"] == body1["gate_sha256"]

    # Unpruned expert request persists with BLOCK_UNPRUNED_EXPERT_TAX.
    unpruned_payload = {
        **pass_payload,
        "expert_pruned_at_export": False,
        "expert_tax_ms": 11.2,
    }
    unpruned_resp = api.post("verification/wam-gate", json=unpruned_payload)
    assert unpruned_resp.status_code == 200, unpruned_resp.text
    unpruned_body = unpruned_resp.json()
    assert unpruned_body["verdict"] == "BLOCK_UNPRUNED_EXPERT_TAX"
    assert unpruned_body["total_planning_latency_ms"] == 43.2

    # ReCoSplat DRIFT_HALT_ROLLOUT request persists with BLOCK_CORRUPTION_OR_DRIFT.
    drift_payload = {
        **pass_payload,
        "render_compare_verdict": "DRIFT_HALT_ROLLOUT",
    }
    drift_resp = api.post("verification/wam-gate", json=drift_payload)
    assert drift_resp.status_code == 200, drift_resp.text
    drift_body = drift_resp.json()
    assert drift_body["verdict"] == "BLOCK_CORRUPTION_OR_DRIFT"
    assert drift_body["runtime_geometry_ok"] is False

    # GET lists all 3 distinct persisted gates.
    recent = api.get("verification/wam-gate").raise_for_status().json()
    assert len(recent) == 3
    ids = {item["gate_id"] for item in recent}
    assert ids == {
        body1["gate_id"],
        unpruned_body["gate_id"],
        drift_body["gate_id"],
    }

    # Strict Contract rejects extra fields and invalid values.
    assert (
        api.post(
            "verification/wam-gate",
            json={**pass_payload, "unexpected_field": True},
        ).status_code
        == 422
    )
    assert (
        api.post(
            "verification/wam-gate",
            json={**pass_payload, "navhard_epdms_clean": 0.0},
        ).status_code
        == 422
    )
