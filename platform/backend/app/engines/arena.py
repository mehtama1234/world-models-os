"""Multi-Model Cost-Utility Pareto Arena engine for WorldOS v6.

Runs live TruthBench 4-axis probes across world-model adapters, pairs each
adapter with explicitly labeled scenario latency/GPU-second estimates, and
computes the 3-objective Pareto frontier:
  (maximize closed_loop_utility, minimize latency_ms, minimize cost_per_1000_decisions_usd).
"""

from __future__ import annotations

import math

from fastapi import HTTPException

from ..schemas import Bench
from .truthbench_runner import bench

DEFAULT_ARENA_ADAPTERS: tuple[str, ...] = (
    "Renderer_2D_Glossy",
    "World_On_Rails_Sim",
    "Latent_JEPA_Planner",
    "Cosmo_Small_WAM_NoDINO",
    "Cosmo_Small_WAM",
    "Hybrid_3D_WAM",
)

COST_BASIS = "SCENARIO_ESTIMATE_NOT_BILLED_COST"
EPISTEMIC_NOTE = (
    "Reference synthetic probes and scenario cost estimates only; "
    "not measured field utility or billed cloud spend."
)

# Modeled scenario latency (ms) and GPU-seconds per decision.
# Explicitly scenario estimates, NOT billed cloud spend or field measurements.
SCENARIO_COST_PROFILES: dict[str, tuple[float, float]] = {
    "Renderer_2D_Glossy": (810.0, 0.81),
    "World_On_Rails_Sim": (320.0, 0.32),
    "Latent_JEPA_Planner": (95.0, 0.095),
    "Cosmo_Small_WAM_NoDINO": (100.0, 0.10),
    "Cosmo_Small_WAM": (100.0, 0.10),
    "Hybrid_3D_WAM": (182.4, 0.1824),
}
_FALLBACK_COST_PROFILE: tuple[float, float] = (250.0, 0.25)


def _dominates(candidate: dict, target: dict) -> bool:
    """Return True iff `candidate` Pareto-dominates `target`."""
    ge_utility = candidate["closed_loop_utility"] >= target["closed_loop_utility"]
    le_latency = candidate["latency_ms"] <= target["latency_ms"]
    le_cost = (
        candidate["cost_per_1000_decisions_usd"]
        <= target["cost_per_1000_decisions_usd"]
    )
    if not (ge_utility and le_latency and le_cost):
        return False
    return (
        candidate["closed_loop_utility"] > target["closed_loop_utility"]
        or candidate["latency_ms"] < target["latency_ms"]
        or candidate["cost_per_1000_decisions_usd"]
        < target["cost_per_1000_decisions_usd"]
    )


def run_arena_comparison(
    reg: dict,
    *,
    adapters: list[str] | None = None,
    gpu_hourly_usd: float = 3.0,
) -> dict:
    """Run live TruthBench 4-axis probes and compute the Cost-Utility Pareto frontier."""
    if not math.isfinite(gpu_hourly_usd) or gpu_hourly_usd <= 0:
        raise HTTPException(422, "gpu_hourly_usd must be a positive finite number")

    selected = (
        list(adapters)
        if adapters is not None
        else [name for name in DEFAULT_ARENA_ADAPTERS if name in reg]
    )
    if not selected:
        raise HTTPException(422, "At least one adapter is required")

    bench_report = bench(Bench(adapters=selected), reg)

    rows: list[dict] = []
    for item in bench_report["results"]:
        name = item["adapter"]
        latency_ms, gpu_sec = SCENARIO_COST_PROFILES.get(name, _FALLBACK_COST_PROFILE)
        cost_per_1000 = round((gpu_sec * 1000.0 / 3600.0) * gpu_hourly_usd, 4)
        rows.append(
            {
                "adapter": name,
                "revision": item["revision"],
                "visual_proxy": item["visual_proxy"],
                "control_purity": item["control_purity"],
                "physics_conservation": item["physics_conservation"],
                "loop_closure_score": item["loop_closure_score"],
                "closed_loop_utility": item["closed_loop_utility"],
                "certified": item["certified"],
                "latency_ms": latency_ms,
                "gpu_sec_per_decision": gpu_sec,
                "cost_per_1000_decisions_usd": cost_per_1000,
                "cost_basis": COST_BASIS,
            }
        )

    for row in rows:
        dominated_by = [
            other["adapter"]
            for other in rows
            if other["adapter"] != row["adapter"] and _dominates(other, row)
        ]
        row["dominated_by"] = dominated_by
        row["pareto_optimal"] = len(dominated_by) == 0

    pareto_frontier_names = [
        row["adapter"] for row in rows if row["pareto_optimal"]
    ]

    return {
        "suite_id": bench_report["suite_id"],
        "adapters": rows,
        "pareto_frontier_names": pareto_frontier_names,
        "proxy_inversion_detected": bench_report["proxy_inversion_detected"],
        "proxy_selection_utility_loss_pts": bench_report[
            "proxy_selection_utility_loss_pts"
        ],
        "gpu_hourly_usd": float(gpu_hourly_usd),
        "cost_basis": COST_BASIS,
        "epistemic_note": EPISTEMIC_NOTE,
    }
