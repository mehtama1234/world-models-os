"""Acceptance of a finite, frozen job checklist with binary paired measurements."""
from math import fsum

from .promotion import assess_promotion


def assess(cases, allowed):
    """Bounds use only completed pairs. Forecasts break equal-cost planning ties."""
    unresolved = [case for case in cases if case["failed"] is None]
    failures = sum(case["failed"] is True for case in cases)
    upper = failures + len(unresolved)
    result = {
        "allowed": allowed, "failures": failures, "upper": upper,
        "completed_pairs": len(cases) - len(unresolved), "total_pairs": len(cases),
        "state": "PENDING", "plan": None,
    }
    if failures > allowed:
        return {**result, "state": "HOLD"}
    if upper <= allowed:
        return {**result, "state": "RELEASE"}

    paths = []
    for target, needed in (("HOLD", allowed + 1 - failures), ("RELEASE", upper - allowed)):
        adverse = target == "HOLD"
        # A measured candidate can constrain a possible path before the pair is complete.
        eligible = [c for c in unresolved if c["candidate_failed"] in (None, adverse)]
        ranked = sorted(eligible, key=lambda c: (
            c["minutes"], -c["risk"] if adverse else c["risk"], c["id"],
        ))
        if len(ranked) >= needed:
            path = ranked[:needed]
            minutes = fsum(c["minutes"] for c in path)
            # Cheapest decisive path; prefer fewer pairs and the hold path on ties.
            paths.append((minutes, needed, not adverse, target, [c["id"] for c in path]))
    minutes, count, _, target, ids = min(paths)
    result["plan"] = {"target": target, "pairs": count, "minutes": minutes, "case_ids": ids}
    return result


def candidate_failure(metric, observation):
    if observation is None:
        return None
    bad = observation["items_lifted"] != 1 if metric == "double_pick" else not observation["pick_succeeded"]
    return bool(bad or observation["intervened"])


def study_release(study, trials):
    cases = []
    for index, condition in enumerate(study["conditions"]):
        incumbent, candidate = trials[2 * index : 2 * index + 2]
        remaining = sum(t["observation"] is None for t in (incumbent, candidate))
        failure = candidate_failure(study["metric"], candidate["observation"])
        probability = candidate["probability"]
        risk = probability if study["metric"] == "double_pick" else 1 - probability
        incumbent_pass = 1 - incumbent["probability"] if study["metric"] == "double_pick" else incumbent["probability"]
        cases.append({
            "id": condition["setup"], "failed": None if remaining else failure,
            "candidate_failed": failure, "minutes": remaining * condition["minutes_per_trial"],
            "incumbent_failed": candidate_failure(study["metric"], incumbent["observation"]),
            "risk": risk, "loss_risk": risk * incumbent_pass,
        })
    rule = study["release_rule"]
    if rule.get("allowed_regressed_pairs") is not None:
        return assess_promotion(cases, rule["allowed_failed_pairs"], rule["allowed_regressed_pairs"])
    return assess(cases, rule["allowed_failed_pairs"])
