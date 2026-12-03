"""Descriptive uncertainty and representativeness checks for finite hardware archives."""
from collections import Counter
from math import sqrt


def wilson(successes, total, z=1.959963984540054):
    """95% Wilson interval for a descriptive binary rate.

    This interval describes the registered archive under an iid approximation.
    It is never a production-population guarantee.
    """
    if not total:
        return [None, None]
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    spread = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [max(0.0, centre - spread), min(1.0, centre + spread)]


def support_report(rows, calibration_ids, panels, policies):
    calibration = set(calibration_ids)
    holdout = [row for row in rows if row["session"] not in calibration]
    complete_ids = {session for panel in panels for session in panel["sessions"]}
    observed = [row for row in holdout if row["session"] in complete_ids]
    site_counts = Counter(row["site"] for row in observed)
    family_counts = Counter(row["condition"] for row in observed)
    strata_counts = Counter((row["site"], row["condition"]) for row in observed)
    total = len(observed)
    shares = [count / total for count in site_counts.values()] if total else []
    hhi = sum(share * share for share in shares)
    incumbent, candidate = policies
    outcomes = Counter()
    for row in observed:
        incumbent_pass = row["attempts"][incumbent]["success"] == 1
        candidate_pass = row["attempts"][candidate]["success"] == 1
        outcomes[("candidate_success", candidate_pass)] += 1
        outcomes[("incumbent_only_regression", incumbent_pass and not candidate_pass)] += 1
        outcomes[("shared_failure", not incumbent_pass and not candidate_pass)] += 1
        outcomes[("tie", incumbent_pass == candidate_pass)] += 1
    lowest = sorted(
        [{"site": site, "condition": family, "observations": count}
         for (site, family), count in strata_counts.items()],
        key=lambda item: (item["observations"], item["site"], item["condition"]),
    )
    unknown = []
    if not site_counts:
        unknown.append("no independent evaluation observations")
    if len(site_counts) < 3:
        unknown.append("fewer than three observed sites")
    if len(set(family_counts)) < 3:
        unknown.append("fewer than three task families")
    unknown.extend([
        "partner production sampling frame is absent",
        "sampling probabilities and site mix are absent",
        "cycle and reset hours are absent from the public archive",
    ])
    return {
        "scope": "registered public archive, descriptive only",
        "calibration_observations": len(calibration),
        "evaluation_observations": total,
        "evaluation_sites": sorted(site_counts),
        "site_counts": dict(sorted(site_counts.items())),
        "task_family_counts": dict(sorted(family_counts.items())),
        "site_family_counts": [
            {"site": site, "condition": family, "observations": count}
            for (site, family), count in sorted(strata_counts.items())
        ],
        "site_share": {
            "max": max(shares, default=None),
            "min": min(shares, default=None),
            "herfindahl": hhi if shares else None,
            "effective_sites": (1 / hhi) if hhi else None,
        },
        "outcomes": {
            "candidate_success": {
                "count": outcomes["candidate_success", True],
                "total": total,
                "interval_95": wilson(outcomes["candidate_success", True], total),
            },
            "incumbent_only_regression": {
                "count": outcomes["incumbent_only_regression", True],
                "total": total,
                "interval_95": wilson(outcomes["incumbent_only_regression", True], total),
            },
            "shared_failure": {
                "count": outcomes["shared_failure", True],
                "total": total,
                "interval_95": wilson(outcomes["shared_failure", True], total),
            },
            "tie": {
                "count": outcomes["tie", True],
                "total": total,
                "interval_95": wilson(outcomes["tie", True], total),
            },
        },
        "least_supported_strata": lowest[:5],
        "claim_unknown_reasons": unknown,
    }


def choose_next_experiments(panels, support, budget=2):
    """Choose a decision-resolving replay and a support-building physical trial."""
    pending = []
    for index, panel in enumerate(panels):
        trace = panel["runs"]["WorldOS"]
        step = trace[min(budget, len(trace) - 1)]
        if step["state"] == "PENDING" and step.get("next_session"):
            pending.append({
                "kind": "resolve_job_decision",
                "priority": "decision certainty",
                "panel_index": index,
                "session": step["next_session"],
                "estimated_pairs": 1,
                "reason": "This matched pair is on the shortest frozen path to a release or hold certificate.",
                "requires_hardware": True,
            })
    least = support["least_supported_strata"][0] if support["least_supported_strata"] else None
    support_trial = {
        "kind": "improve_field_support",
        "priority": "representative support",
        "site": least["site"] if least else None,
        "condition": least["condition"] if least else None,
        "estimated_pairs": 1,
        "reason": "Add a fresh matched pair in the least-observed site/task stratum.",
        "requires_hardware": True,
        "claim_effect": "may reduce support uncertainty, but cannot establish a population rate without a partner sampling frame",
    }
    return {"budget_pairs": budget, "decision_candidates": pending[:5],
            "support_candidate": support_trial,
            "selection_rule": "operator chooses one objective before revealing its outcome"}
