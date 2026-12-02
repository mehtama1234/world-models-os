"""Retrospective finite-checklist benchmark. A strategy sees labels only after selection."""
from .picking_replay import digest, replay
from .release import assess

PROTOCOL = {
    "version": 1, "panel_size": 5, "allowed_failed_pairs": 1,
    "miss_cost": 10, "unnecessary_hold_cost": 1, "unresolved_action": "HOLD",
    "pair_cost_units": 1, "case_order": "session start time, then session ID",
    "outcome": "candidate binary_success equals zero",
    "scope": "Berkeley finite checklists; retrospective development evaluation",
}


def run_strategy(schedule, reveal, strategy, allowed):
    # The queue contains only identifiers, frozen model outputs, and known setup costs.
    cases = [{**case, "candidate_failed": None, "failed": None} for case in schedule]
    trace = []
    while True:
        decision = assess(cases, allowed)
        trace.append({"spent_pairs": len(trace), "state": decision["state"],
                      "failures": decision["failures"], "upper": decision["upper"]})
        if decision["state"] != "PENDING":
            return trace
        open_cases = [c for c in cases if c["failed"] is None]
        if strategy == "WorldOS":
            chosen = next(c for c in open_cases if c["id"] == decision["plan"]["case_ids"][0])
        elif strategy == "Frozen gap":
            chosen = max(open_cases, key=lambda c: c["gap"])
        elif strategy == "Checklist":
            chosen = open_cases[0]
        else:
            raise ValueError(strategy)
        trace[-1]["next_session"] = chosen["id"]
        chosen["failed"] = reveal(chosen["id"])


def benchmark():
    evidence = replay()
    forecast = evidence["forecast"]
    predictions = {p["condition"]: p["probabilities"] for p in forecast["predictions"]}
    rows = [r for r in evidence["sessions"] if r["start"] >= forecast["cutoff"]]
    candidate = forecast["policies"][1]
    size = PROTOCOL["panel_size"]
    allowed = PROTOCOL["allowed_failed_pairs"]
    strategies = ("WorldOS", "Frozen gap", "Checklist")
    panels = []
    for offset in range(0, len(rows) - size + 1, size):
        group = rows[offset:offset + size]
        schedule = []
        labels = {}
        for row in group:
            inc, cand = predictions[row["condition"]]
            schedule.append({"id": row["session"], "minutes": 1, "risk": 1 - cand,
                             "gap": abs(inc - cand)})
            labels[row["session"]] = row["attempts"][candidate]["success"] == 0
        runs = {s: run_strategy(schedule, labels.__getitem__, s, allowed) for s in strategies}
        truth = "HOLD" if sum(labels.values()) > allowed else "RELEASE"
        panels.append({"sessions": list(labels), "observed_failures": sum(labels.values()),
                       "oracle": truth, "runs": runs})
    scores = []
    for cap in range(size + 1):
        for strategy in strategies:
            complete = misses = unnecessary = spent = 0
            for panel in panels:
                trace = panel["runs"][strategy]
                step = trace[min(cap, len(trace) - 1)]
                state = step["state"]
                action = PROTOCOL["unresolved_action"] if state == "PENDING" else state
                complete += state != "PENDING"
                spent += step["spent_pairs"]
                misses += action == "RELEASE" and panel["oracle"] == "HOLD"
                unnecessary += action == "HOLD" and panel["oracle"] == "RELEASE"
            scores.append({"budget_pairs": cap, "strategy": strategy, "conclusive": complete,
                           "spent_pairs": spent, "misses": misses, "unnecessary_holds": unnecessary,
                           "loss": misses * PROTOCOL["miss_cost"] + unnecessary * PROTOCOL["unnecessary_hold_cost"]})
    report = {"protocol": PROTOCOL, "forecast_sha256": evidence["forecast_sha256"],
              "holdout_sha256": evidence["holdout_sha256"], "panels": panels, "scores": scores,
              "unused_sessions": len(rows) % size}
    return {**report, "sha256": digest(report)}
