#!/usr/bin/env python3
"""Zero-GPU Lab 08: Visual-Quality Proxy Score vs Counterfactual Closed-Loop Control Utility."""
from __future__ import annotations


def simulate() -> dict:
    # Compare 4 synthetic candidate world models across Aesthetic Visual Score (0-100) vs Physical Conservation & Control Utility (0-100)
    models = [
        {"name": "Renderer_2D_Glossy", "visual_score": 94.0, "physics_conservation": 38.0, "closed_loop_success": 31.0},
        {"name": "World_On_Rails_Sim", "visual_score": 89.0, "physics_conservation": 62.0, "closed_loop_success": 44.0},
        {"name": "Latent_JEPA_Planner", "visual_score": 45.0, "physics_conservation": 81.0, "closed_loop_success": 84.0},
        {"name": "Hybrid_3D_WAM", "visual_score": 82.0, "physics_conservation": 91.0, "closed_loop_success": 92.0},
    ]
    best_by_visual = max(models, key=lambda m: m["visual_score"])
    best_by_utility = max(models, key=lambda m: m["closed_loop_success"])
    utility_loss_from_visual_proxy = round(best_by_utility["closed_loop_success"] - best_by_visual["closed_loop_success"], 1)

    return {
        "lab_id": "lab08_visual_proxy_vs_physics_eval",
        "topic": "evaluating-world-models-and-systems-taxonomy",
        "fundamental_limit": "incentive_or_proxy_gap",
        "metrics": {
            "top_visual_model_closed_loop_success": best_by_visual["closed_loop_success"],
            "top_utility_model_closed_loop_success": best_by_utility["closed_loop_success"],
            "proxy_selection_utility_loss_pts": utility_loss_from_visual_proxy,
        },
        "takeaway": "Picking a world model by visual aesthetics selects a glossy 2D renderer (31% closed-loop success) instead of a physically grounded 3D WAM (92%), losing 61 percentage points to the visual-proxy gap.",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(simulate(), indent=2))
