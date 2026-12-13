"""Tests for ReCoSplat Online Render-and-Compare verifier engine and API."""

import math
import pytest

from app.engines.render_compare import (
    REVIEW_STATUS,
    SOURCE_CITATION,
    evaluate_online_stream,
    evaluate_render_and_compare_step,
)


def _healthy_frame(frame_index: int, kv_cache_gb: float = 4.2) -> dict:
    return {
        "frame_index": frame_index,
        "rendered_psnr_db": 26.4,
        "rendered_ssim": 0.89,
        "pose_translation_err_cm": 1.1,
        "pose_rotation_err_deg": 0.6,
        "kv_cache_gb": kv_cache_gb,
    }


def test_single_step_healthy_consistency():
    res = evaluate_render_and_compare_step(
        frame_index=0,
        rendered_psnr_db=25.8,
        rendered_ssim=0.88,
        pose_translation_err_cm=1.2,
        pose_rotation_err_deg=0.7,
        kv_cache_gb=5.5,
        kv_budget_gb=12.0,
    )
    assert res["frame_index"] == 0
    assert res["photometric_ok"] is True
    assert res["pose_ok"] is True
    assert res["memory_ok"] is True
    assert 0.0 <= res["drift_score"] < 0.25
    assert res["verdict"] == "PASS_ONLINE_CONSISTENCY"
    assert res["breached_checks"] == []
    assert "continue" in res["recommended_action"].lower()
    assert res["source_citation"] == SOURCE_CITATION
    assert res["hardware_validated"] is False
    assert res["claims_allowed"] is False
    assert res["review_status"] == REVIEW_STATUS


def test_single_step_drift_halt_on_pose_and_psnr_mismatch():
    res = evaluate_render_and_compare_step(
        frame_index=4,
        rendered_psnr_db=16.2,
        rendered_ssim=0.61,
        pose_translation_err_cm=8.4,
        pose_rotation_err_deg=6.5,
        kv_cache_gb=6.0,
        kv_budget_gb=12.0,
        max_pose_cm=5.0,
        min_psnr_db=19.5,
    )
    assert res["photometric_ok"] is False
    assert res["pose_ok"] is False
    assert res["memory_ok"] is True
    assert res["verdict"] == "DRIFT_HALT_ROLLOUT"
    assert res["fundamental_limit"] == "feedback_or_delay"
    assert set(res["breached_checks"]) == {
        "photometric_psnr",
        "photometric_ssim",
        "pose_translation",
        "pose_rotation",
    }
    assert 0.4 < res["drift_score"] <= 1.0
    assert "relocalization" in res["recommended_action"].lower()
    assert res["hardware_validated"] is False
    assert res["claims_allowed"] is False


def test_single_step_vram_budget_breach():
    res = evaluate_render_and_compare_step(
        frame_index=7,
        rendered_psnr_db=24.5,
        rendered_ssim=0.86,
        pose_translation_err_cm=1.5,
        pose_rotation_err_deg=0.9,
        kv_cache_gb=13.4,
        kv_budget_gb=12.0,
    )
    assert res["photometric_ok"] is True
    assert res["pose_ok"] is True
    assert res["memory_ok"] is False
    assert res["verdict"] == "VRAM_BUDGET_BREACH"
    assert res["fundamental_limit"] == "boundary_constraint"
    assert res["breached_checks"] == ["kv_memory_budget"]
    assert "eviction" in res["recommended_action"].lower()
    assert res["hardware_validated"] is False
    assert res["claims_allowed"] is False


def test_single_step_combined_drift_and_vram_prioritizes_safety_halt():
    res = evaluate_render_and_compare_step(
        frame_index=9,
        rendered_psnr_db=17.0,
        rendered_ssim=0.82,
        pose_translation_err_cm=6.2,
        pose_rotation_err_deg=1.0,
        kv_cache_gb=14.0,
        kv_budget_gb=12.0,
    )
    assert res["verdict"] == "DRIFT_HALT_ROLLOUT"
    assert "photometric_psnr" in res["breached_checks"]
    assert "pose_translation" in res["breached_checks"]
    assert "kv_memory_budget" in res["breached_checks"]
    assert "evict" in res["recommended_action"].lower()


def test_online_stream_healthy_consistency_and_deterministic_digest():
    frames = [
        _healthy_frame(0, kv_cache_gb=3.2),
        _healthy_frame(1, kv_cache_gb=4.8),
        _healthy_frame(2, kv_cache_gb=6.1),
        _healthy_frame(3, kv_cache_gb=7.5),
    ]
    first = evaluate_online_stream(frames, kv_budget_gb=12.0)
    second = evaluate_online_stream(frames, kv_budget_gb=12.0)

    assert first["stream_verdict"] == "PASS_ONLINE_CONSISTENCY"
    assert first["anytime_renderable_steps"] == 4
    assert first["first_drift_frame"] is None
    assert first["first_vram_breach_frame"] is None
    assert first["peak_kv_gb"] == 7.5
    assert len(first["summary_sha256"]) == 64
    assert first["summary_sha256"] == second["summary_sha256"]
    assert first["source_citation"] == SOURCE_CITATION
    assert first["hardware_validated"] is False
    assert first["claims_allowed"] is False
    assert first["review_status"] == REVIEW_STATUS

    # Perturbing one telemetry value changes the deterministic digest.
    perturbed = [dict(f) for f in frames]
    perturbed[2]["kv_cache_gb"] = 6.2
    third = evaluate_online_stream(perturbed, kv_budget_gb=12.0)
    assert third["summary_sha256"] != first["summary_sha256"]


def test_online_stream_detects_exact_first_drift_frame():
    frames = [
        _healthy_frame(0, kv_cache_gb=3.0),
        _healthy_frame(1, kv_cache_gb=4.5),
        {
            "frame_index": 2,
            "rendered_psnr_db": 15.8,
            "rendered_ssim": 0.62,
            "pose_translation_err_cm": 7.4,
            "pose_rotation_err_deg": 4.2,
            "kv_cache_gb": 5.9,
        },
        {
            "frame_index": 3,
            "rendered_psnr_db": 14.1,
            "rendered_ssim": 0.55,
            "pose_translation_err_cm": 9.8,
            "pose_rotation_err_deg": 6.1,
            "kv_cache_gb": 6.8,
        },
    ]
    result = evaluate_online_stream(frames, kv_budget_gb=12.0)

    assert result["stream_verdict"] == "DRIFT_HALT_ROLLOUT"
    assert result["first_drift_frame"] == 2
    assert result["anytime_renderable_steps"] == 2
    assert result["peak_kv_gb"] == 6.8
    assert result["steps"][2]["verdict"] == "DRIFT_HALT_ROLLOUT"
    assert "photometric_psnr" in result["steps"][2]["breached_checks"]
    assert "pose_translation" in result["steps"][2]["breached_checks"]
    assert result["hardware_validated"] is False
    assert result["claims_allowed"] is False


def test_online_stream_vram_budget_breach():
    frames = [
        _healthy_frame(0, kv_cache_gb=6.0),
        _healthy_frame(1, kv_cache_gb=10.5),
        _healthy_frame(2, kv_cache_gb=13.2),
    ]
    result = evaluate_online_stream(frames, kv_budget_gb=12.0)

    assert result["stream_verdict"] == "VRAM_BUDGET_BREACH"
    assert result["first_drift_frame"] is None
    assert result["first_vram_breach_frame"] == 2
    assert result["anytime_renderable_steps"] == 2
    assert result["peak_kv_gb"] == 13.2
    assert result["steps"][2]["verdict"] == "VRAM_BUDGET_BREACH"
    assert result["steps"][2]["breached_checks"] == ["kv_memory_budget"]


def test_step_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        evaluate_render_and_compare_step(
            frame_index=-1,
            rendered_psnr_db=25.0,
            rendered_ssim=0.85,
            pose_translation_err_cm=1.0,
            pose_rotation_err_deg=0.5,
            kv_cache_gb=4.0,
            kv_budget_gb=12.0,
        )
    with pytest.raises(ValueError):
        evaluate_render_and_compare_step(
            frame_index=0,
            rendered_psnr_db=math.nan,
            rendered_ssim=0.85,
            pose_translation_err_cm=1.0,
            pose_rotation_err_deg=0.5,
            kv_cache_gb=4.0,
            kv_budget_gb=12.0,
        )
    with pytest.raises(ValueError):
        evaluate_render_and_compare_step(
            frame_index=0,
            rendered_psnr_db=25.0,
            rendered_ssim=0.85,
            pose_translation_err_cm=1.0,
            pose_rotation_err_deg=0.5,
            kv_cache_gb=4.0,
            kv_budget_gb=0.0,
        )


def test_api_verification_render_compare_endpoints(api):
    healthy_payload = {
        "kv_budget_gb": 12.0,
        "frames": [
            _healthy_frame(0, kv_cache_gb=3.5),
            _healthy_frame(1, kv_cache_gb=5.0),
        ],
    }
    resp1 = api.post("verification/render-compare", json=healthy_payload)
    assert resp1.status_code == 200, resp1.text
    body1 = resp1.json()
    assert body1["verification_id"].startswith("render_compare_")
    assert len(body1["sha256"]) == 64
    assert len(body1["summary_sha256"]) == 64
    assert body1["stream_verdict"] == "PASS_ONLINE_CONSISTENCY"
    assert body1["anytime_renderable_steps"] == 2
    assert body1["first_drift_frame"] is None
    assert body1["peak_kv_gb"] == 5.0
    assert body1["hardware_validated"] is False
    assert body1["claims_allowed"] is False
    assert body1["review_status"] == REVIEW_STATUS

    # Idempotent content-addressed persistence.
    resp2 = api.post("verification/render-compare", json=healthy_payload)
    assert resp2.status_code == 200
    assert resp2.json()["verification_id"] == body1["verification_id"]
    assert resp2.json()["summary_sha256"] == body1["summary_sha256"]

    # Drift stream returns DRIFT_HALT_ROLLOUT at exact first_drift_frame.
    drift_payload = {
        "kv_budget_gb": 12.0,
        "frames": [
            _healthy_frame(0, kv_cache_gb=4.0),
            {
                "frame_index": 1,
                "rendered_psnr_db": 16.0,
                "rendered_ssim": 0.64,
                "pose_translation_err_cm": 7.1,
                "pose_rotation_err_deg": 3.2,
                "kv_cache_gb": 5.5,
            },
        ],
    }
    drift_resp = api.post("verification/render-compare", json=drift_payload)
    assert drift_resp.status_code == 200, drift_resp.text
    drift_body = drift_resp.json()
    assert drift_body["stream_verdict"] == "DRIFT_HALT_ROLLOUT"
    assert drift_body["first_drift_frame"] == 1
    assert drift_body["anytime_renderable_steps"] == 1

    # VRAM breach stream returns VRAM_BUDGET_BREACH.
    vram_payload = {
        "kv_budget_gb": 8.0,
        "frames": [
            _healthy_frame(0, kv_cache_gb=6.5),
            _healthy_frame(1, kv_cache_gb=9.4),
        ],
    }
    vram_resp = api.post("verification/render-compare", json=vram_payload)
    assert vram_resp.status_code == 200, vram_resp.text
    vram_body = vram_resp.json()
    assert vram_body["stream_verdict"] == "VRAM_BUDGET_BREACH"
    assert vram_body["peak_kv_gb"] == 9.4

    # GET lists all 3 distinct persisted runs.
    recent = api.get("verification/render-compare").raise_for_status().json()
    assert len(recent) == 3
    ids = {item["verification_id"] for item in recent}
    assert ids == {
        body1["verification_id"],
        drift_body["verification_id"],
        vram_body["verification_id"],
    }

    # Contract validation rejects empty frames and extra fields.
    assert (
        api.post("verification/render-compare", json={"frames": []}).status_code == 422
    )
    assert (
        api.post(
            "verification/render-compare",
            json={**healthy_payload, "unexpected_field": True},
        ).status_code
        == 422
    )
