#!/usr/bin/env python3
"""Zero-GPU Lab 07: Exact-Likelihood Reversible Flow OOD Hallucination Rejection vs Multimodal Mean Averaging."""
from __future__ import annotations

import math


def simulate() -> dict:
    # Two valid physical branches at x = -2.0 and x = +2.0 (std=0.35 each)
    # A unimodal MSE predictor averages them to x = 0.0 (an impossible collision state!)
    # An exact-likelihood multimodal density scores x = +2.0 high, x = 0.0 near-zero, and teleport x = +6.0 near-zero.
    std = 0.35

    def log_prob_mixture(x: float) -> float:
        p1 = 0.5 * math.exp(-0.5 * ((x - 2.0) / std) ** 2) / (std * math.sqrt(2 * math.pi))
        p2 = 0.5 * math.exp(-0.5 * ((x + 2.0) / std) ** 2) / (std * math.sqrt(2 * math.pi))
        return math.log(max(p1 + p2, 1e-30))

    lp_valid_branch = log_prob_mixture(2.0)
    lp_blurred_mean = log_prob_mixture(0.0)
    lp_teleport_ood = log_prob_mixture(6.0)

    return {
        "lab_id": "lab07_normalizing_flow_ood_likelihood",
        "topic": "normalizing-flows-for-world-models",
        "fundamental_limit": "information",
        "metrics": {
            "valid_branch_log_likelihood": round(lp_valid_branch, 3),
            "blurred_mean_log_likelihood": round(lp_blurred_mean, 3),
            "ood_teleport_log_likelihood": round(lp_teleport_ood, 3),
            "likelihood_margin_valid_vs_blur": round(lp_valid_branch - lp_blurred_mean, 3),
        },
        "takeaway": "Exact log-likelihood separates valid multimodal branches (-0.563) from impossible mode-averaged middles (-16.889) and OOD teleports (-65.87), blocking planner hallucination exploits.",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(simulate(), indent=2))
