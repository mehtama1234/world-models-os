"""Replay a registered promotion decision with only the selected pair's labels revealed."""
import hashlib
import json
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from itertools import combinations

from .picking_replay import DATA, digest
from .promotion import assess_promotion
from .release_benchmark import STRATEGIES
from .field_support import choose_next_experiments, support_report

SIZE, ALLOWED, LOSS_LIMIT = 5, 2, 1
FAMILIES = ("bowl", "drawer", "plate", "bin", "box", "cup", "other")


def freeze_forecasts(calibration, policies):
    predictions = {}
    for family in FAMILIES:
        rows = [r for r in calibration if r["condition"] == family]
        predictions[family] = {
            policy: (1 + sum(r["attempts"][policy]["success"] for r in rows)) / (len(rows) + 2)
            for policy in policies
        }
    return {"predictions": predictions, "policies": policies,
            "calibration": [r["session"] for r in calibration],
            "source_hashes": [r["source_sha256"] for r in calibration]}


def simulate_order(schedule, reveal, name):
    cases = [{**case, "incumbent_failed": None, "candidate_failed": None} for case in schedule]
    trace = []
    while True:
        decision = assess_promotion(cases, ALLOWED, LOSS_LIMIT)
        step = {"state": decision["state"], "spent_pairs": decision["completed_pairs"],
                "success_bounds": decision["paired"]["success_bounds"],
                "loss_bounds": decision["paired"]["loss_bounds"]}
        trace.append(step)
        if decision["state"] != "PENDING":
            return trace
        remaining = [c for c in cases if c["candidate_failed"] is None]
        if name == "WorldOS":
            plan = decision["plan"]
            chosen = next(c for c in remaining if c["id"] == plan["case_ids"][0])
            step.update(criterion=plan["criterion"], possible_decision=plan["target"],
                        planned_pairs=plan["pairs"])
        elif name == "Checklist":
            chosen = remaining[0]
        elif name == "Frozen gap":
            chosen = max(remaining, key=lambda c: c["gap"])
        else:
            raise ValueError(name)
        step["next_session"] = chosen["id"]
        chosen["incumbent_failed"], chosen["candidate_failed"] = reveal(chosen["id"])


def hindsight_proof(labels):
    """Score first picks against the fastest actual certificates after selections are frozen."""
    for n in range(1, len(labels) + 1):
        first = set()
        for subset in combinations(labels, n):
            failures = sum(labels[key][1] for key in subset)
            losses = sum(not labels[key][0] and labels[key][1] for key in subset)
            unknown = len(labels) - n
            if (failures > ALLOWED or losses > LOSS_LIMIT or
                    (failures + unknown <= ALLOWED and losses + unknown <= LOSS_LIMIT)):
                first.update(subset)
        if first:
            return {"pairs": n, "eligible_first_sessions": sorted(first)}
    raise ValueError("A complete checklist must have a verdict")


def panel(rows, forecast):
    incumbent, candidate = forecast["policies"]
    schedule, labels = [], {}
    for r in rows:
        p = forecast["predictions"][r["condition"]]
        schedule.append({"id": r["session"], "minutes": 1, "risk": 1 - p[candidate],
                         "loss_risk": p[incumbent] * (1 - p[candidate]), "gap": abs(p[candidate] - p[incumbent])})
        labels[r["session"]] = tuple(not r["attempts"][policy]["success"] for policy in (incumbent, candidate))
    runs = {name: simulate_order(schedule, labels.__getitem__, name) for name in STRATEGIES}
    full = assess_promotion([{**case, "incumbent_failed": labels[case["id"]][0],
                              "candidate_failed": labels[case["id"]][1]} for case in schedule], ALLOWED, LOSS_LIMIT)
    return {"site": rows[0]["site"], "sessions": list(labels), "reference": full["state"],
            "absolute_only": "HOLD" if full["failures"] > ALLOWED else "RELEASE",
            "counts": full["paired"]["counts"], "runs": runs, "hindsight": hindsight_proof(labels)}


def score(panels, cap, name):
    good = sum(p["reference"] == "RELEASE" for p in panels)
    missed = held = spent = conclusive = 0
    for p in panels:
        trace = p["runs"][name]
        step = trace[min(cap, len(trace) - 1)]
        spent += step["spent_pairs"]
        conclusive += step["state"] != "PENDING"
        action = "HOLD" if step["state"] == "PENDING" else step["state"]
        missed += p["reference"] == "HOLD" and action == "RELEASE"
        held += p["reference"] == "RELEASE" and action == "HOLD"
    return {"budget": cap, "strategy": name, "spent_pairs": spent, "conclusive": conclusive,
            "missed": missed, "unnecessary_holds": held, "hold_jobs": len(panels) - good,
            "release_jobs": good, "loss": 10 * missed + held}


def evaluate(cohort):
    rows = sorted(cohort["sessions"], key=lambda r: (datetime.fromisoformat(r["start"]), r["session"]))
    split = len(rows) // 3
    calibration = rows[:split]
    last = max((datetime.fromisoformat(r["end"]) for r in calibration), default=None)
    forecast = freeze_forecasts(calibration, cohort["policies"])
    embargo, tails, sites = [], [], defaultdict(list)
    for r in rows[split:]:
        if last and datetime.fromisoformat(r["start"]) < last:
            embargo.append(r["session"])
        else:
            sites[r["site"]].append(r)
    panels = []
    for site in sorted(sites):
        group = sites[site]
        used = len(group) // SIZE * SIZE
        panels.extend(panel(group[i:i + SIZE], forecast) for i in range(0, used, SIZE))
        tails.extend(r["session"] for r in group[used:])
    joint = {outcome: sum(p["counts"][outcome] for p in panels)
             for outcome in ("candidate_wins", "candidate_losses", "both_pass", "both_fail")}
    first_hits = {name: sum(p["runs"][name][0]["next_session"] in p["hindsight"]["eligible_first_sessions"]
                            for p in panels) for name in STRATEGIES}
    support = support_report(rows, forecast["calibration"], panels, forecast["policies"])
    return {"forecast": forecast, "forecast_sha256": digest(forecast),
            "calibration_end": last.isoformat() if last else None, "embargo": embargo, "tails": tails,
            "panels": panels, "guard_changed": sum(p["reference"] != p["absolute_only"] for p in panels),
            "joint_outcomes": joint, "hindsight_pairs": sum(p["hindsight"]["pairs"] for p in panels),
            "first_hits": first_hits,
            "field_support": support,
            "next_experiments": choose_next_experiments(panels, support),
            "scores": [score(panels, cap, name) for cap in range(SIZE + 1) for name in STRATEGIES]}


@lru_cache(maxsize=1)
def promotion_replay():
    # Match the LF bytes written by the importer on checkouts with Git autocrlf.
    raw = (DATA / "roboarena_promotion.json").read_bytes().replace(b"\r\n", b"\n")
    cohort = json.loads(raw)
    result = {**cohort, **evaluate(cohort), "source_extract_sha256": hashlib.sha256(raw).hexdigest(),
              "protocol": {"pairs": SIZE, "required_successes": SIZE - ALLOWED, "loss_limit": LOSS_LIMIT,
                           "miss_cost": 10, "unnecessary_hold_cost": 1, "physical_hours": None,
                           "outcome": "operator-scored binary full-task completion"}}
    return {**result, "sha256": digest(result)}
