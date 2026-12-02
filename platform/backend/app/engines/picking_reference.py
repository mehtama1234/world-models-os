"""Published aggregate rates from Li et al., SIMPLER, Table IV (page 19)."""

from ..db import digest

SOURCE = "https://simpler-env.github.io/simpler.pdf#page=19"
POSES = ("horizontal", "vertical", "standing")
# The source reports condition-level success fractions, without individual event records.
SIMULATION = {
    "RT-1 (Converged)": (0.960, 0.900, 0.710),
    "RT-1 (15%)": (0.860, 0.790, 0.480),
}
PHYSICAL = {
    "RT-1 (Converged)": (0.960, 0.880, 0.720),
    "RT-1 (15%)": (1.000, 0.960, 0.800),
}


def reference():
    forecast = {
        "cell": "SIMPLER Google Robot setup",
        "task": "Pick Coke Can",
        "metric": "pick success rate",
        "poses": POSES,
        "method": "SAPIEN visual matching",
        "simulation": SIMULATION,
    }
    frozen = digest(forecast)
    incumbent, candidate = SIMULATION
    rows = []
    for index, pose in enumerate(POSES):
        sim_delta = SIMULATION[candidate][index] - SIMULATION[incumbent][index]
        real_delta = PHYSICAL[candidate][index] - PHYSICAL[incumbent][index]
        rows.append(
            {
                "pose": pose,
                "incumbent_forecast": SIMULATION[incumbent][index],
                "candidate_forecast": SIMULATION[candidate][index],
                "incumbent_observed": PHYSICAL[incumbent][index],
                "candidate_observed": PHYSICAL[candidate][index],
                "delta_error": round(real_delta - sim_delta, 3),
            }
        )
    priority = max(rows, key=lambda row: abs(row["delta_error"]))
    return {
        **forecast,
        "basis": "Retrospective published aggregates",
        "source": SOURCE,
        "source_sha256": "7414c22de180c5c0a16a48f76e2b4b36d0c6377b4a7e5cccf3f2f3d9e9aa7c8b",
        "inspection_scope": "selected_sections_read",
        "forecast_sha256": frozen,
        "pair_sha256": digest([frozen, PHYSICAL, SOURCE]),
        "incumbent": incumbent,
        "candidate": candidate,
        "rows": rows,
        "next_pose": priority["pose"],
        "next_revision": incumbent,
        "reason": "Repeat the matched condition with the largest error in the predicted policy difference.",
    }
