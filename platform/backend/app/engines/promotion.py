"""Finite matched-checklist decisions. Forecasts rank equally costly certificates."""
from math import fsum


def _certificate(unresolved, needs, goal):
    """Minimum-cost cover of two integer deficits, optionally finishing an open pair."""
    def contribution(case):
        incumbent, candidate = case["incumbent_failed"], case["candidate_failed"]
        if goal == "candidate_floor":
            return (int(candidate is not False), 0), case["risk"]
        if goal == "paired_loss_limit":
            return (0, int(candidate is not False and incumbent is not True)), case["loss_risk"]
        # Candidate success simultaneously avoids a failed task and a paired loss.
        forced_loss = candidate is True and incumbent is False
        return (int(candidate is not True), int(not forced_loss)), 1 - case["risk"]

    # Partial pairs are mandatory. Process them first so they lead the physical plan.
    ranked = sorted(unresolved, key=lambda c: (
        not c["partial"], c["minutes"], -contribution(c)[1], c["id"],
    ))
    states = {(0, 0): ()}

    def rank(path):
        return (fsum(ranked[i]["minutes"] for i in path), len(path),
                -fsum(contribution(ranked[i])[1] for i in path),
                tuple(ranked[i]["id"] for i in path))

    for i, case in enumerate(ranked):
        gain, _ = contribution(case)
        following = {} if case["partial"] else states.copy()
        for (a, b), path in states.items():
            key = min(needs[0], a + gain[0]), min(needs[1], b + gain[1])
            proposal = path + (i,)
            if key not in following or rank(proposal) < rank(following[key]):
                following[key] = proposal
        states = following
    if needs not in states:
        return None
    path = states[needs]
    minutes, count, support, ids = rank(path)
    return (minutes, count, support, ids, goal == "both_limits", goal)


def assess_promotion(cases, allowed, loss_limit):
    counts = {"candidate_wins": 0, "candidate_losses": 0, "both_pass": 0, "both_fail": 0}
    unresolved = []
    outcomes = {}
    for case in cases:
        incumbent, candidate = case["incumbent_failed"], case["candidate_failed"]
        if incumbent is None or candidate is None:
            unresolved.append({**case, "partial": (incumbent is None) != (candidate is None)})
            outcomes[case["id"]] = "unresolved"
        else:
            outcome = {(True, False): "candidate_wins", (False, True): "candidate_losses",
                       (False, False): "both_pass", (True, True): "both_fail"}[incumbent, candidate]
            counts[outcome] += 1
            outcomes[case["id"]] = outcome
    losses = counts["candidate_losses"]
    failures = losses + counts["both_fail"]
    open_count = len(unresolved)
    upper, loss_upper = failures + open_count, losses + open_count
    board = {
        "state": "PENDING", "plan": None, "allowed": allowed, "failures": failures, "upper": upper,
        "total_pairs": len(cases), "completed_pairs": len(cases) - open_count,
        "paired": {"counts": counts, "outcomes": outcomes, "loss_limit": loss_limit, "loss_bounds": [losses, loss_upper],
                   "required_successes": len(cases) - allowed, "success_bounds": [len(cases) - upper, len(cases) - failures]},
    }
    if failures > allowed or losses > loss_limit:
        return {**board, "state": "HOLD"}
    if upper <= allowed and loss_upper <= loss_limit:
        return {**board, "state": "RELEASE"}
    goals = [("candidate_floor", (allowed + 1 - failures, 0)),
             ("paired_loss_limit", (0, loss_limit + 1 - losses)),
             ("both_limits", (max(0, upper - allowed), max(0, loss_upper - loss_limit)))]
    plans = [_certificate(unresolved, needs, goal) for goal, needs in goals]
    minutes, count, _, ids, release, reason = min(p for p in plans if p is not None)
    board["plan"] = {"target": "RELEASE" if release else "HOLD", "pairs": count,
                     "minutes": minutes, "case_ids": list(ids), "criterion": reason}
    return board
