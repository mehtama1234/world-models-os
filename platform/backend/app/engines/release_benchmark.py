"""Retrospective finite-checklist benchmark. A strategy sees labels only after selection."""
import json

from .picking_replay import DATA, digest, replay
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


STRATEGIES = ("WorldOS", "Frozen gap", "Checklist")


def make_panels(rows, forecast):
    predictions = {p["condition"]: p["probabilities"] for p in forecast["predictions"]}
    candidate = forecast["policies"][1]
    size = PROTOCOL["panel_size"]
    allowed = PROTOCOL["allowed_failed_pairs"]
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
        runs = {s: run_strategy(schedule, labels.__getitem__, s, allowed) for s in STRATEGIES}
        truth = "HOLD" if sum(labels.values()) > allowed else "RELEASE"
        panels.append({"sessions": list(labels), "observed_failures": sum(labels.values()),
                       "oracle": truth, "runs": runs})
    return panels


def score_panels(panels):
    scores = []
    for cap in range(PROTOCOL["panel_size"] + 1):
        for strategy in STRATEGIES:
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
    return scores


def benchmark():
    evidence = replay()
    forecast = evidence["forecast"]
    rows = [r for r in evidence["sessions"] if r["start"] >= forecast["cutoff"]]
    panels = make_panels(rows, forecast)
    scores = score_panels(panels)
    size = PROTOCOL["panel_size"]
    report = {"protocol": PROTOCOL, "forecast_sha256": evidence["forecast_sha256"],
              "holdout_sha256": evidence["holdout_sha256"], "panels": panels, "scores": scores,
              "unused_sessions": len(rows) % size}
    return {**report, "sha256": digest(report)}

def site_transfer():
    evidence = replay()
    cohort = json.loads((DATA / "roboarena_external.json").read_bytes())
    sites = []
    all_panels = []
    for site in cohort["sites"]:
        rows = [r for r in cohort["sessions"] if r["site"] == site]
        panels = make_panels(rows, evidence["forecast"])
        all_panels.extend(panels)
        used = len(panels) * PROTOCOL["panel_size"]
        sites.append({"site": site, "eligible": len(rows),
                      "unused_sessions": [r["session"] for r in rows[used:]],
                      "panels": panels, "scores": score_panels(panels)})
    report = {
        "protocol": {**PROTOCOL, "scope": "non-Berkeley site transfer", "protocol_commit": "7e60dec"},
        "forecast_sha256": evidence["forecast_sha256"], "dataset": cohort["dataset"],
        "revision": cohort["revision"], "holdout_sha256": digest(cohort),
        "sites": sites, "scores": score_panels(all_panels),
        "release_count": sum(p["oracle"] == "RELEASE" for p in all_panels),
        "hold_count": sum(p["oracle"] == "HOLD" for p in all_panels),
        "sessions": cohort["sessions"],
    }
    return {**report, "sha256": digest(report)}
