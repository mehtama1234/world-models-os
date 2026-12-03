"""Counterfactual-guided active data acquisition planner and split-lineage anti-leak guard.

Implements Milestone 5 of WorldOS v2 ("The World Kernel"):
1. `verify_split_lineage`: blocks `exp027`-style augmented-copy validation leaks by
   checking source-episode hash overlap across train/val splits, and enforces the
   proportional fine-tuning step budget (~2,400 steps/unique demo from `exp037`/`exp042`).
2. `plan_acquisition`: combines `field_support.wilson` 95% confidence interval half-widths,
   AA203 safety-shield intervention pressure, and residual fault attribution to rank the
   highest-leverage next physical demonstrations to collect under a finite pair budget.
"""

from __future__ import annotations

from .field_support import wilson

FAULT_SEVERITY = {
    "critical": 1.0,
    "dynamics_shift": 0.9,
    "high": 0.85,
    "perception_shift": 0.8,
    "horizon_drift": 0.6,
    "medium": 0.55,
    "low": 0.25,
    "none": 0.0,
}

ANTI_TRAP_GUARDRAILS = [
    (
        "Do NOT inflate training or validation sets with color-recolored copies across "
        "splits (exp027/exp029/exp032 trap); collect fresh physical trajectories and "
        "enforce source_episode_hash split isolation."
    ),
    (
        "Scale fine-tuning step budget proportionally to unique source demonstrations "
        "(~2,400 steps/demo rule from exp037/exp042) so added demonstrations are not "
        "silently under-trained."
    ),
    (
        "Do NOT gate policy release on offline MSE or visual sharpness alone "
        "(exp032/exp035/exp040 trap); evaluate closed-loop physical pairs and preserve "
        "UNKNOWN when deployment sampling frames are absent."
    ),
]


def _source_key(episode: dict) -> str:
    """Extract canonical source-episode identity for lineage deduplication."""
    for field in ("source_episode_hash", "source_id", "episode_id"):
        value = episode.get(field)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def verify_split_lineage(
    train_episodes: list[dict],
    val_episodes: list[dict],
    planned_steps: int | None = None,
    target_steps_per_demo: int = 2400,
) -> dict:
    """Verify zero source-episode leakage between train and val splits and check step budget.

    Args:
        train_episodes: List of episode dicts with `episode_id` and `source_episode_hash`
            (or `source_id`).
        val_episodes: List of validation episode dicts with the same lineage fields.
        planned_steps: Planned fine-tuning gradient steps, if known.
        target_steps_per_demo: Proportional step budget per unique training demo
            (default 2,400 steps/demo from Cosmo_Small_WAM exp037/exp042).

    Returns:
        Dict with `passed`, `leaked_source_hashes`, `unique_train_demos`,
        `recommended_steps`, `undertrained_risk`, `warnings`, and split counts.
    """
    train_hashes = {_source_key(ep) for ep in train_episodes if _source_key(ep)}
    val_hashes = {_source_key(ep) for ep in val_episodes if _source_key(ep)}
    leaked_source_hashes = sorted(train_hashes & val_hashes)

    unique_train_demos = len(train_hashes)
    unique_val_demos = len(val_hashes)
    recommended_steps = unique_train_demos * int(target_steps_per_demo)

    warnings: list[str] = []
    if leaked_source_hashes:
        warnings.append(
            f"Augmented-copy validation leak detected (exp027 trap): "
            f"{len(leaked_source_hashes)} source episode hash(es) appear in both "
            f"train and val splits."
        )

    if len(train_episodes) > unique_train_demos:
        duplicate_count = len(train_episodes) - unique_train_demos
        warnings.append(
            f"Training split contains {duplicate_count} repeated/augmented copy "
            f"episode(s); proportional step budget is anchored to "
            f"{unique_train_demos} unique source demonstrations."
        )

    undertrained_risk = False
    if planned_steps is not None and recommended_steps > 0:
        threshold_steps = 0.8 * recommended_steps
        if planned_steps < threshold_steps:
            undertrained_risk = True
            warnings.append(
                f"Undertrained risk (exp037/exp042 rule): planned_steps={planned_steps} "
                f"is below 80% of proportional budget ({recommended_steps} steps for "
                f"{unique_train_demos} unique demos at {target_steps_per_demo} steps/demo)."
            )

    return {
        "passed": len(leaked_source_hashes) == 0,
        "leaked_source_hashes": leaked_source_hashes,
        "unique_train_demos": unique_train_demos,
        "unique_val_demos": unique_val_demos,
        "train_episode_count": len(train_episodes),
        "val_episode_count": len(val_episodes),
        "planned_steps": planned_steps,
        "target_steps_per_demo": int(target_steps_per_demo),
        "recommended_steps": recommended_steps,
        "undertrained_risk": undertrained_risk,
        "warnings": warnings,
    }


def _wilson_half_width(successes: float, total: int) -> tuple[list[float | None], float]:
    """Return (wilson_95_interval, half_width). Uses 0.5 half-width when total == 0."""
    if total <= 0:
        return [None, None], 0.5
    lo, hi = wilson(successes, total)
    return [round(lo, 6), round(hi, 6)], round((hi - lo) / 2.0, 6)


def _lookup_signal(mapping: dict | None, site: str, task_family: str, default):
    """Look up a stratum-level signal by composite key or site/task fallback."""
    if not mapping:
        return default
    for key in (
        f"{site}:{task_family}",
        f"{site}/{task_family}",
        f"{site}__{task_family}",
        site,
        task_family,
    ):
        if key in mapping:
            return mapping[key]
    return default


def _fault_severity(fault_label: str | None) -> float:
    if not fault_label:
        return 0.0
    normalized = str(fault_label).strip().lower()
    if normalized in FAULT_SEVERITY:
        return FAULT_SEVERITY[normalized]
    return 0.5


def _allocate_budget(scored: list[dict], budget_pairs: int) -> list[int]:
    """Deterministically allocate integer pairs <= budget_pairs proportional to priority."""
    n = len(scored)
    if n == 0 or budget_pairs <= 0:
        return [0] * n

    weights = [max(item["priority_score"], 1e-6) for item in scored]
    total_weight = sum(weights)
    raw = [(w / total_weight) * budget_pairs for w in weights]
    alloc = [int(x) for x in raw]
    remainder = budget_pairs - sum(alloc)

    # Distribute remaining pairs by largest fractional remainder, breaking ties by priority rank.
    order = sorted(
        range(n),
        key=lambda i: (-(raw[i] - alloc[i]), i),
    )
    for idx in order[:remainder]:
        alloc[idx] += 1

    # Guarantee the #1 ranked stratum receives at least 1 pair whenever budget_pairs >= 1.
    if alloc[0] == 0 and budget_pairs >= 1:
        donor = max(range(1, n), key=lambda i: alloc[i])
        alloc[donor] -= 1
        alloc[0] += 1

    return alloc


def plan_acquisition(
    strata: list[dict],
    shield_interventions: dict[str, int] | None = None,
    residual_faults: dict[str, str] | None = None,
    budget_pairs: int = 24,
) -> dict:
    """Rank physical demonstration strata and allocate a finite collection budget.

    Args:
        strata: List of stratum dicts with `site`, `task_family`, `observed_pairs`,
            and `failures`.
        shield_interventions: Optional map from stratum key (`site:task_family`,
            `site/task_family`, `site`, or `task_family`) to AA203 shield intervention count.
        residual_faults: Optional map from stratum key to residual fault label
            (e.g. `perception_shift`, `dynamics_shift`, `horizon_drift`).
        budget_pairs: Maximum total matched physical pairs to allocate.

    Returns:
        Dict with `budget_pairs`, `total_allocated_pairs`, ranked `recipes`,
        `anti_trap_guardrails`, and `scope_note`.
    """
    budget = max(0, int(budget_pairs))
    scored: list[dict] = []

    for stratum in strata:
        site = str(stratum["site"])
        task_family = str(stratum.get("task_family", stratum.get("condition", "")))
        observed = max(0, int(stratum.get("observed_pairs", stratum.get("observations", 0))))
        failures = max(0, min(observed, int(stratum.get("failures", 0))))
        successes = observed - failures
        stratum_key = f"{site}:{task_family}"

        interval, current_hw = _wilson_half_width(successes, observed)
        interventions = max(
            0, int(_lookup_signal(shield_interventions, site, task_family, 0) or 0)
        )
        fault = _lookup_signal(residual_faults, site, task_family, None)
        fault_sev = _fault_severity(fault)

        # Combine finite-sample uncertainty (Wilson half-width), AA203 shield pressure,
        # residual fault severity, and observed failure rate.
        uncertainty_term = 2.0 * current_hw  # in [0, 1]
        shield_term = (interventions / (interventions + 3.0)) if interventions > 0 else 0.0
        failure_term = (failures / observed) if observed > 0 else 0.5
        priority_score = round(
            0.45 * uncertainty_term
            + 0.30 * shield_term
            + 0.15 * fault_sev
            + 0.10 * failure_term,
            6,
        )

        scored.append(
            {
                "site": site,
                "task_family": task_family,
                "stratum_key": stratum_key,
                "observed_pairs": observed,
                "failures": failures,
                "successes": successes,
                "shield_interventions": interventions,
                "residual_fault": fault,
                "priority_score": priority_score,
                "current_wilson_interval": interval,
                "current_wilson_half_width": current_hw,
            }
        )

    scored.sort(
        key=lambda item: (
            -item["priority_score"],
            item["observed_pairs"],
            -item["shield_interventions"],
            item["site"],
            item["task_family"],
        )
    )

    allocations = _allocate_budget(scored, budget)
    recipes: list[dict] = []

    for rank, (item, alloc) in enumerate(zip(scored, allocations), start=1):
        observed = item["observed_pairs"]
        successes = item["successes"]
        p_est = (successes / observed) if observed > 0 else 0.5
        projected_total = observed + alloc
        projected_successes = successes + p_est * alloc
        _, expected_hw = _wilson_half_width(projected_successes, projected_total)
        reduction = round(max(0.0, item["current_wilson_half_width"] - expected_hw), 6)

        fault_note = f", residual_fault={item['residual_fault']}" if item["residual_fault"] else ""
        instruction = (
            f"Collect {alloc} fresh physical matched pair(s) in site={item['site']}, "
            f"task_family={item['task_family']} "
            f"(shield_interventions={item['shield_interventions']}{fault_note}; "
            f"expected Wilson half-width reduction -{reduction:.3f})."
        )

        recipes.append(
            {
                "rank": rank,
                "site": item["site"],
                "task_family": item["task_family"],
                "stratum_key": item["stratum_key"],
                "observed_pairs": observed,
                "failures": item["failures"],
                "shield_interventions": item["shield_interventions"],
                "residual_fault": item["residual_fault"],
                "priority_score": item["priority_score"],
                "allocated_pairs": alloc,
                "current_wilson_interval": item["current_wilson_interval"],
                "current_wilson_half_width": item["current_wilson_half_width"],
                "expected_wilson_half_width": expected_hw,
                "expected_half_width_reduction": reduction,
                "instruction": instruction,
                "requires_hardware": True,
            }
        )

    return {
        "budget_pairs": budget,
        "total_allocated_pairs": sum(allocations),
        "recipes": recipes,
        "guardrails": list(ANTI_TRAP_GUARDRAILS),
        "anti_trap_guardrails": list(ANTI_TRAP_GUARDRAILS),
        "scope_note": (
            "Descriptive finite-sample support planner; reduces archive uncertainty "
            "but cannot establish a production population rate without a partner "
            "sampling frame."
        ),
    }
