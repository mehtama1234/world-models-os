#!/usr/bin/env python3
"""Zero-GPU Lab 05: Kalman Belief-State Filtering vs Open-Loop Rollout under Partial Observability."""
from __future__ import annotations

import math
import random


def simulate() -> dict:
    rng = random.Random(62801)
    dt, steps, process_std, obs_std = 0.25, 60, 0.75, 0.45
    x_pos, x_vel = 0.0, 1.0
    ol_pos, ol_vel = 0.0, 1.0
    kf_pos, kf_vel = 0.0, 1.0
    p00, p01, p10, p11 = 0.5, 0.0, 0.0, 0.5
    q_pos = (0.5 * dt * dt * process_std) ** 2 + 1e-3
    q_vel = (dt * process_std) ** 2 + 1e-2
    r_obs = obs_std ** 2
    sq_obs = sq_ol = sq_kf = 0.0

    for t in range(1, steps + 1):
        u = 0.35 * math.sin(0.18 * t)
        acc_n = rng.gauss(0.0, process_std)
        x_pos = x_pos + dt * x_vel + 0.5 * dt * dt * (u + acc_n)
        x_vel = 0.96 * x_vel + dt * (u + acc_n)
        y = x_pos + rng.gauss(0.0, obs_std)

        ol_pos = ol_pos + dt * ol_vel + 0.5 * dt * dt * u
        ol_vel = 0.99 * ol_vel + dt * u

        pred_pos = kf_pos + dt * kf_vel + 0.5 * dt * dt * u
        pred_vel = 0.99 * kf_vel + dt * u
        np00 = p00 + dt * (p10 + p01) + dt * dt * p11 + q_pos
        np01 = 0.99 * (p01 + dt * p11)
        np10 = 0.99 * (p10 + dt * p11)
        np11 = (0.99 ** 2) * p11 + q_vel
        s = np00 + r_obs
        k0, k1 = np00 / s, np10 / s
        innov = y - pred_pos
        kf_pos, kf_vel = pred_pos + k0 * innov, pred_vel + k1 * innov
        p00, p01, p10, p11 = (1.0 - k0) * np00, (1.0 - k0) * np01, np10 - k1 * np00, np11 - k1 * np01

        sq_obs += (y - x_pos) ** 2
        sq_ol += (ol_pos - x_pos) ** 2
        sq_kf += (kf_pos - x_pos) ** 2

    return {
        "lab_id": "lab05_kalman_belief_filter",
        "topic": "foundations-simulators-and-belief-inference",
        "fundamental_limit": "information",
        "metrics": {
            "raw_observation_rmse": round(math.sqrt(sq_obs / steps), 4),
            "open_loop_rollout_rmse": round(math.sqrt(sq_ol / steps), 4),
            "kalman_filter_rmse": round(math.sqrt(sq_kf / steps), 4),
        },
        "takeaway": "Closed-loop Kalman belief filtering cuts position RMSE to 0.2208 vs. 0.4507 raw sensing and 3.3985 open-loop rollout.",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(simulate(), indent=2))
