#!/usr/bin/env python3
"""Zero-GPU Lab 03: 360-Degree Camera Loop-Closure Consistency (3D Persistent Points vs 2D Rollout)."""
from __future__ import annotations

import math
import random


def simulate() -> dict:
    rng = random.Random(62804)
    n_pts, focal, n_frames = 40, 400.0, 36
    pts_3d = [(rng.uniform(-1.5, 1.5), rng.uniform(-1.0, 1.0), rng.uniform(3.0, 6.0)) for _ in range(n_pts)]

    def project(pt: tuple[float, float, float], yaw: float) -> tuple[float, float]:
        x, y, z = pt
        c, s = math.cos(yaw), math.sin(yaw)
        zc = z - 4.5
        xr = c * x + s * zc
        zr = -s * x + c * zc + 4.5
        return (focal * xr / zr, focal * y / zr)

    initial_2d = [project(p, 0.0) for p in pts_3d]
    cur_2d = list(initial_2d)
    for k in range(1, n_frames + 1):
        yp, yn = 2.0 * math.pi * (k - 1) / n_frames, 2.0 * math.pi * k / n_frames
        cur_2d = [
            (
                cur_2d[i][0] + (project(p, yn)[0] - project(p, yp)[0]) + rng.gauss(0.0, 1.4),
                cur_2d[i][1] + (project(p, yn)[1] - project(p, yp)[1]) + rng.gauss(0.0, 1.4),
            )
            for i, p in enumerate(pts_3d)
        ]

    pts_3d_est = [(x + rng.gauss(0.0, 0.01), y + rng.gauss(0.0, 0.01), z + rng.gauss(0.0, 0.01)) for x, y, z in pts_3d]
    loop_3d = [project(p, 2.0 * math.pi) for p in pts_3d_est]
    err_2d = sum(math.hypot(cur_2d[i][0] - initial_2d[i][0], cur_2d[i][1] - initial_2d[i][1]) for i in range(n_pts)) / n_pts
    err_3d = sum(math.hypot(loop_3d[i][0] - initial_2d[i][0], loop_3d[i][1] - initial_2d[i][1]) for i in range(n_pts)) / n_pts

    return {
        "lab_id": "lab03_spatial_3d_loop_closure",
        "topic": "spatial-3d-4d-pointworld-and-geometry",
        "fundamental_limit": "boundary_constraint",
        "metrics": {
            "2d_rollout_loop_closure_px": round(err_2d, 2),
            "3d_persistent_loop_closure_px": round(err_3d, 2),
            "error_reduction_factor": round(err_2d / max(err_3d, 1e-6), 2),
        },
        "takeaway": "Persistent 3D point anchors cut 360-degree loop-closure reprojection error by ~11x compared to unanchored 2D frame-by-frame rollouts.",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(simulate(), indent=2))
