#!/usr/bin/env python3
"""Zero-GPU Lab 06: Finite-Horizon Myopia vs Dreamer Tail-Value Bootstrapping & CEM Compute Budget."""
from __future__ import annotations


def simulate() -> dict:
    # Exact Lecture 10 worked example: H=2, gamma=0.9
    gamma = 0.9
    plan_a_rewards, plan_a_tail = (5.0, 0.0), 0.0
    plan_b_rewards, plan_b_tail = (0.0, 0.0), 10.0

    myopic_a = plan_a_rewards[0] + gamma * plan_a_rewards[1]
    myopic_b = plan_b_rewards[0] + gamma * plan_b_rewards[1]
    bootstrapped_a = myopic_a + (gamma ** 2) * plan_a_tail
    bootstrapped_b = myopic_b + (gamma ** 2) * plan_b_tail

    # Online CEM rollout budget (Lecture 10 LeWM: I=30, N=300, M=1, H=5) vs amortized Dreamer policy (1 forward pass)
    cem_rollout_steps = 30 * 300 * 1 * 5
    dreamer_policy_steps = 1

    return {
        "lab_id": "lab06_horizon_myopia_dreamer",
        "topic": "latent-planning-vs-imagined-policy-learning",
        "fundamental_limit": "boundary_constraint",
        "metrics": {
            "myopic_plan_a_score": round(myopic_a, 2),
            "myopic_plan_b_score": round(myopic_b, 2),
            "bootstrapped_plan_a_score": round(bootstrapped_a, 2),
            "bootstrapped_plan_b_score": round(bootstrapped_b, 2),
            "cem_online_rollout_steps_per_tick": cem_rollout_steps,
            "dreamer_amortized_steps_per_tick": dreamer_policy_steps,
        },
        "takeaway": "Without terminal value bootstrapping, H=2 planning picks myopic Plan A (5.0 vs 0.0); adding V_psi(x_H) flips the decision to Plan B (8.1 vs 5.0) while amortized Dreamer cuts test-time search from 45,000 rollout steps to 1.",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(simulate(), indent=2))
