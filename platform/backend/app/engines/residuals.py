"""Live Dream-vs-Real residual engine with deterministic 3-way fault attribution.

Builds on `dream_vs_sim_audit` from `cosmo_wam_adapter.py` to separate:
1. `perception_shift` (`information` limit): step-1 residual spike under
   missing semantic invariance (`!use_dino`) and/or visual setup shift.
2. `dynamics_shift` (`boundary_constraint` limit): clean step-1 perception
   followed by post-contact divergence from unmodeled mass/friction shift.
3. `horizon_drift` (`feedback_or_delay` limit): compounding autoregressive
   drift past the 50-step Cosmo drift boundary or under sparse replanning.
4. `nominal`: all three fault scores remain below the alert threshold.
"""

from __future__ import annotations

from .cosmo_wam_adapter import (
    COSMO_DRIFT_HORIZON_STEPS,
    COSMO_LAYOUT_TRUST_STEPS,
    COSMO_REPLAN_STRIDE,
    dream_vs_sim_audit,
)

ALERT_THRESHOLD = 0.35

FUNDAMENTAL_LIMITS = {
    "perception_shift": "information",
    "dynamics_shift": "boundary_constraint",
    "horizon_drift": "feedback_or_delay",
    "nominal": "none",
}


def audit_residuals(
    adapter: str = "Cosmo_Small_WAM",
    horizon_steps: int = 50,
    use_dino: bool = True,
    setup_shift: float = 0.0,
    dynamics_shift: float = 0.0,
    replan_stride: int = COSMO_REPLAN_STRIDE,
) -> dict:
    """Run a deterministic dream-vs-reality residual audit with 3-way attribution."""
    horizon_steps = max(1, min(200, int(horizon_steps)))
    setup_shift = max(0.0, min(1.0, float(setup_shift)))
    dynamics_shift = max(0.0, min(1.0, float(dynamics_shift)))
    replan_stride = max(1, int(replan_stride))

    base = dream_vs_sim_audit(
        horizon_steps=horizon_steps,
        use_dino=use_dino,
        setup_shift=setup_shift,
        replan_stride=replan_stride,
    )

    replan_bonus = 0.85 if replan_stride <= 4 else 1.0
    dynamics_replan_factor = 0.90 if replan_stride <= 4 else 1.0
    perception_err = (0.04 if use_dino else 0.28) * (1.0 + 2.5 * setup_shift)
    drift_rate = 0.012 if use_dino else 0.022

    trace = []
    for base_step in base["trace"]:
        t = base_step["step"]
        excess = max(0, t - COSMO_LAYOUT_TRUST_STEPS)
        perception_component = round(perception_err * replan_bonus, 5)
        horizon_component = round(
            (drift_rate * t + 0.00045 * (excess**1.6)) * replan_bonus, 5
        )
        # Dynamics/contact shift manifests after initial step-1 perception (t >= 2).
        dynamics_component = (
            0.0
            if t == 1
            else round(
                dynamics_shift * (0.18 + 0.012 * (t - 1)) * dynamics_replan_factor, 5
            )
        )
        total_err = round(
            base_step["dream_vs_sim_state_err"] + dynamics_component, 5
        )
        trace.append(
            {
                "step": t,
                "dream_vs_sim_state_err": total_err,
                "perception_component": perception_component,
                "dynamics_component": dynamics_component,
                "horizon_component": horizon_component,
                "trust_band": base_step["trust_band"],
            }
        )

    step1_err = base["trace"][0]["dream_vs_sim_state_err"]
    perception_score = round(
        min(
            1.0,
            (0.0 if use_dino else 0.50) + setup_shift + 0.05 * step1_err,
        ),
        4,
    )

    dynamics_score = round(
        min(1.0, dynamics_shift * (1.0 if replan_stride <= 4 else 1.1)),
        4,
    )

    excess_steps = max(0, horizon_steps - COSMO_LAYOUT_TRUST_STEPS)
    excess_span = float(COSMO_DRIFT_HORIZON_STEPS - COSMO_LAYOUT_TRUST_STEPS)
    excess_norm = excess_steps / excess_span
    stride_factor = 1.0 if replan_stride <= 4 else 1.25
    over_drift_bonus = 0.12 if horizon_steps > COSMO_DRIFT_HORIZON_STEPS else 0.0
    horizon_score = round(
        min(1.0, 0.30 * (excess_norm**1.35) * stride_factor + over_drift_bonus),
        4,
    )

    fault_scores = {
        "perception_shift": perception_score,
        "dynamics_shift": dynamics_score,
        "horizon_drift": horizon_score,
    }

    # Deterministic priority tie-break: perception_shift -> dynamics_shift -> horizon_drift
    ranked = [
        ("perception_shift", perception_score),
        ("dynamics_shift", dynamics_score),
        ("horizon_drift", horizon_score),
    ]
    top_fault, top_score = max(ranked, key=lambda item: item[1])
    primary_fault = top_fault if top_score >= ALERT_THRESHOLD else "nominal"

    final_err = trace[-1]["dream_vs_sim_state_err"]
    reanchor_required = bool(
        base["reanchor_required"]
        or horizon_steps > COSMO_DRIFT_HORIZON_STEPS
        or final_err > 0.65
        or primary_fault != "nominal"
    )

    if primary_fault == "perception_shift":
        if not use_dino:
            recommendation = (
                "Attach frozen DINOv2-small current-frame features (exp041/exp042) "
                "and re-anchor to real camera frames before scaling demonstrations."
            )
        else:
            recommendation = (
                "Re-anchor to real camera/proprioception under setup shift and "
                "schedule active teleop collection for the shifted visual environment."
            )
    elif primary_fault == "dynamics_shift":
        recommendation = (
            "Trigger AA203 gain adaptation and Product A counterfactual "
            "mass/friction stress tests; keep safety shield active without blind "
            "temporal ensembling."
        )
    elif primary_fault == "horizon_drift":
        recommendation = (
            "Enforce hard re-anchoring to real sensors before step 50 and cap "
            "open-loop dream horizon at 20 high-trust steps with replan_stride <= 4."
        )
    else:
        recommendation = (
            "Dream-vs-reality residuals remain within nominal bounds; continue "
            "closed-loop operation with AA203 shield monitoring."
        )

    return {
        "adapter": adapter,
        "use_dino": use_dino,
        "setup_shift": setup_shift,
        "dynamics_shift": dynamics_shift,
        "horizon_steps": horizon_steps,
        "replan_stride": replan_stride,
        "primary_fault": primary_fault,
        "fundamental_limit": FUNDAMENTAL_LIMITS[primary_fault],
        "fault_scores": fault_scores,
        "reanchor_required": reanchor_required,
        "layout_trust_steps": COSMO_LAYOUT_TRUST_STEPS,
        "drift_horizon_steps": COSMO_DRIFT_HORIZON_STEPS,
        "final_dream_vs_sim_err": final_err,
        "recommendation": recommendation,
        "trace": trace,
    }
