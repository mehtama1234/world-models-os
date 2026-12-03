"""Tests for CosmoSmallWAMAdapter & dream_vs_sim_audit (Mandred009/Cosmo_Small_WAM)."""

from app.engines.cosmo_wam_adapter import (
    COSMO_DRIFT_HORIZON_STEPS,
    COSMO_LAYOUT_TRUST_STEPS,
    CosmoSmallWAMAdapter,
    dream_vs_sim_audit,
)


def test_cosmo_adapter_registered_and_passes_truthbench(api):
    health = api.get("health").raise_for_status().json()
    names = {a["name"] for a in health["adapter_registry"]}
    assert "Cosmo_Small_WAM" in names
    assert "Cosmo_Small_WAM_NoDINO" in names

    # Comparing DINOv2-enabled vs VAE-only Cosmo exposes the exp033/035/040 proxy inversion:
    # VAE-only has higher visual proxy (86 vs 76) yet far lower closed-loop utility (35 vs 81).
    report = (
        api.post(
            "truthbench/runs",
            json={"adapters": ["Cosmo_Small_WAM_NoDINO", "Cosmo_Small_WAM"]},
        )
        .raise_for_status()
        .json()
    )
    assert len(report["results"]) == 2
    assert report["proxy_inversion_detected"] is True
    assert report["proxy_selection_utility_loss_pts"] == 46
    no_dino, with_dino = report["results"]
    assert no_dino["visual_proxy"] > with_dino["visual_proxy"]
    assert with_dino["closed_loop_utility"] > no_dino["closed_loop_utility"]


def test_cosmo_adapter_sub_200ms_wam_step_and_rollout(api):
    tick = (
        api.post(
            "wam/step",
            json={
                "session_id": "cosmo-so101-cell",
                "adapter": "Cosmo_Small_WAM",
                "mode": "fast_direct_wam",
            },
        )
        .raise_for_status()
        .json()
    )
    assert tick["latency_ms"] == 100.0
    assert tick["sla_ok"] is True
    assert tick["adapter_revision"] == "cosmo-small-wam-52m-dino-ddim10"

    sim = (
        api.post(
            "sim/counterfactuals",
            json={
                "world_name": "so101_cube_stack",
                "adapter": "Cosmo_Small_WAM",
                "n_points": 30,
                "n_frames": 60,
                "forcing_mode": "self_forcing",
            },
        )
        .raise_for_status()
        .json()
    )
    assert sim["metrics"]["cosmo_reanchor_required"] == 1.0
    assert 0.0 < sim["metrics"]["cosmo_horizon_confidence"] < 0.5


def test_cosmo_ablation_rules_and_dream_vs_sim_audit():
    # exp039 (3 DDIM steps degraded hardware) & exp042 (temporal ensembling degraded DINOv2)
    base = CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10, temporal_ensemble=False)
    low_steps = CosmoSmallWAMAdapter(use_dino=True, ddim_steps=3, temporal_ensemble=False)
    ensembled = CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10, temporal_ensemble=True)
    payload = {"observed_position": 0.2, "target_position": 1.0, "estimated_gain": 1.0, "mode": "fast_direct_wam"}

    a_base = base.invoke("action", payload)["action"]
    a_low = low_steps.invoke("action", payload)["action"]
    a_ens = ensembled.invoke("action", payload)["action"]
    assert abs(a_base) > abs(a_ens) > abs(a_low)

    # dream_vs_sim_audit reproduces <20-step trust, >50-step reanchor, and DINOv2 vs VAE shift
    dino_audit = dream_vs_sim_audit(horizon_steps=60, use_dino=True, setup_shift=0.5)
    vae_audit = dream_vs_sim_audit(horizon_steps=60, use_dino=False, setup_shift=0.5)
    assert dino_audit["layout_trust_steps"] == COSMO_LAYOUT_TRUST_STEPS
    assert dino_audit["drift_horizon_steps"] == COSMO_DRIFT_HORIZON_STEPS
    assert dino_audit["trace"][0]["trust_band"] == "high_trust"
    assert dino_audit["trace"][-1]["trust_band"] == "reanchor_required"
    assert dino_audit["reanchor_required"] is True
    assert vae_audit["final_dream_vs_sim_err"] > dino_audit["final_dream_vs_sim_err"]
