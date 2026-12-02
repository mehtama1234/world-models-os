"""Lab 03's persistent orbit and lab 02's autoregressive recurrence."""

import math
import random


def project(point, yaw):
    x, y, z = point
    c, s = math.cos(yaw), math.sin(yaw)
    depth = -s * x + c * (z - 4.5) + 4.5
    if depth < 0.1:
        raise ValueError("Orbit crosses the camera near plane")
    return (400 * (c * x + s * (z - 4.5)) / depth, 400 * y / depth)


def drift(horizon, seed):
    rng = random.Random(seed)
    truth = teacher = self_forced = 0.5
    curve = []
    for t in range(1, horizon + 1):
        truth = 0.95 * truth + 0.2 * math.cos(0.25 * t)
        noise = rng.gauss(0, 0.025)
        teacher = truth + 1.06 * (teacher - truth) + noise
        self_forced = truth + 0.88 * (self_forced - truth) + noise
        curve.append(
            {
                "step": t,
                "teacher_forcing": abs(teacher - truth),
                "self_forcing": abs(self_forced - truth),
            }
        )
    return curve


def rollout(req):
    rng = random.Random(req["seed"])
    points = req.get("points") or [
        (rng.uniform(-1.5, 1.5), rng.uniform(-1, 1), rng.uniform(3, 6))
        for _ in range(req["n_points"])
    ]
    last = [project(p, 0) for p in points]
    tracks = [last]
    poses = [last]
    angles = [
        math.radians(req["yaw_deg"]) * i / req["n_frames"]
        for i in range(req["n_frames"] + 1)
    ]
    for yaw in angles[1:]:
        pose = [project(p, yaw) for p in points]
        last = [
            tuple(
                a + b - c + rng.gauss(0, req["noise_2d_px"])
                for a, b, c in zip(old, new, prev)
            )
            for old, new, prev in zip(last, pose, poses[-1])
        ]
        poses.append(pose)
        tracks.append(last)
    anchors = [tuple(v + rng.gauss(0, req["noise_3d_m"]) for v in p) for p in points]
    frames = [
        {
            "frame_idx": i,
            "yaw_deg": math.degrees(yaw),
            "points_2d_unanchored": tracks[i],
            "points_3d_projected": [project(p, yaw) for p in anchors],
        }
        for i, yaw in enumerate(angles)
    ]

    def endpoint_error(observed):
        return sum(math.dist(p, q) for p, q in zip(observed, poses[-1])) / len(points)

    e2, e3 = endpoint_error(last), endpoint_error(frames[-1]["points_3d_projected"])
    curve = drift(max(50, req["horizon_steps"]), (req["seed"] - 1) % 2**32)
    stress = req["stress"]
    # Convert reprojection uncertainty into a plant clearance at mean scene depth.
    clearance = e3 * (sum(p[2] for p in points) / len(points)) / 400

    return {
        "status": "completed",
        "frames": frames,
        "points": points,
        "drift_curve": curve[: req["horizon_steps"]],
        "forcing_mode": req["forcing_mode"],
        "stress_case": {
            "state": {
                "position": 3.05 + 0.15 * stress,
                "velocity": 0.65 + 0.05 * stress,
            },
            "target_position": 5,
            "true_gain": req["friction"],
            "true_drag": 0.9,
            "p_max": max(0.1, 4 - clearance),
            "u_max": 0.5,
        },
        "metrics": {
            "geometry_clearance_m": clearance,
            "2d_rollout_loop_closure_px": round(e2, 2),
            "3d_persistent_loop_closure_px": round(e3, 2),
            "error_reduction_factor": round(e2 / max(e3, 1e-9), 2),
            "teacher_forcing_step50_drift": round(curve[49]["teacher_forcing"], 4),
            "self_forcing_step50_drift": round(curve[49]["self_forcing"], 4),
            "selected_horizon_drift": curve[req["horizon_steps"] - 1][
                req["forcing_mode"]
            ],
        },
    }
