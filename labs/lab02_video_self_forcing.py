#!/usr/bin/env python3
"""Zero-GPU Lab 02: Teacher Forcing vs Self Forcing 50-Step Drift & 2-Step Flow-Map Sampling."""
from __future__ import annotations

import math
import random


def simulate() -> dict:
    rng = random.Random(62803)
    horizon = 50
    x_true, x_tf, x_sf = 0.5, 0.5, 0.5
    tf_errs, sf_errs = [], []
    for t in range(1, horizon + 1):
        x_true = 0.95 * x_true + 0.2 * math.cos(0.25 * t)
        eps = rng.gauss(0.0, 0.025)
        x_tf = x_true + 1.06 * (x_tf - x_true) + eps
        x_sf = x_true + 0.88 * (x_sf - x_true) + eps
        tf_errs.append(abs(x_tf - x_true))
        sf_errs.append(abs(x_sf - x_true))

    exact_dx, exact_dy = -2.0 / math.pi, 0.0

    def euler(n_steps: int) -> float:
        x, y, h = 0.0, 0.0, 1.0 / n_steps
        for k in range(n_steps):
            t = k * h
            x += h * (-math.sin(math.pi * t))
            y += h * (math.cos(math.pi * t))
        return math.hypot(x - exact_dx, y - exact_dy)

    x_fm, y_fm = 0.0, 0.0
    for t0, t1 in [(0.0, 0.5), (0.5, 1.0)]:
        x_fm += (math.cos(math.pi * t1) - math.cos(math.pi * t0)) / math.pi * 0.99
        y_fm += (math.sin(math.pi * t1) - math.sin(math.pi * t0)) / math.pi * 0.99
    fm_err = math.hypot(x_fm - exact_dx, y_fm - exact_dy)

    return {
        "lab_id": "lab02_video_self_forcing",
        "topic": "autoregressive-video-forcing-and-flow-maps",
        "fundamental_limit": "feedback_or_delay",
        "metrics": {
            "teacher_forcing_step50_error": round(tf_errs[-1], 4),
            "self_forcing_step50_error": round(sf_errs[-1], 4),
            "euler_50step_error": round(euler(50), 4),
            "euler_2step_error": round(euler(2), 4),
            "flow_map_2step_error": round(fm_err, 4),
        },
        "takeaway": "Self Forcing cuts 50-step autoregressive drift from 4.2374 to 0.3806, while a 2-step Flow Map reaches 0.0064 error (25x fewer steps than 50-step Euler).",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(simulate(), indent=2))
