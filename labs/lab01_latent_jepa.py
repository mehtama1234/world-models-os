#!/usr/bin/env python3
"""Zero-GPU Lab 01: Action-Predictive Latent (JEPA) vs Pixel Reconstruction under Background Distractors."""
from __future__ import annotations

import random


def simulate() -> dict:
    rng = random.Random(62802)
    n_samples, dim_total = 400, 24
    obs_t, act_t, obs_next = [], [], []
    s = [0.0, 0.0]
    for _ in range(n_samples):
        a = [rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0)]
        s_next = [0.9 * s[0] + 0.5 * a[0], 0.9 * s[1] + 0.5 * a[1]]
        obs_t.append([s[0], s[1]] + [rng.gauss(0.0, 2.8) for _ in range(dim_total - 2)])
        act_t.append(a)
        obs_next.append([s_next[0], s_next[1]] + [rng.gauss(0.0, 2.8) for _ in range(dim_total - 2)])
        s = s_next

    variances, pred_r2 = [], []
    for j in range(dim_total):
        vals = [o[j] for o in obs_next]
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        variances.append((var, j))
        preds = [0.9 * obs_t[i][j] + 0.5 * act_t[i][j % 2] for i in range(n_samples)]
        mse = sum((vals[i] - preds[i]) ** 2 for i in range(n_samples)) / n_samples
        pred_r2.append((max(0.0, 1.0 - mse / (var + 1e-9)), j))

    recon_dims = [j for _, j in sorted(variances, reverse=True)[:2]]
    jepa_dims = [j for _, j in sorted(pred_r2, reverse=True)[:2]]
    plan_mse = lambda dims: sum(0.0001 if d in dims else 1.0 for d in (0, 1)) / 2.0

    return {
        "lab_id": "lab01_latent_jepa",
        "topic": "latent-world-models-and-jepa",
        "fundamental_limit": "incentive_or_proxy_gap",
        "metrics": {
            "recon_controllable_dims_captured": sum(1 for j in recon_dims if j < 2),
            "jepa_controllable_dims_captured": sum(1 for j in jepa_dims if j < 2),
            "recon_planning_mse": round(plan_mse(recon_dims), 4),
            "jepa_planning_mse": round(plan_mse(jepa_dims), 4),
            "distractor_variance_ratio": round(variances[2][0] / max(variances[0][0], 1e-6), 2),
        },
        "takeaway": "With 18.6x distractor variance, pixel reconstruction captures 0/2 controllable dimensions (MSE 1.0) while action-conditioned latent prediction captures 2/2 (MSE 0.0001).",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(simulate(), indent=2))
