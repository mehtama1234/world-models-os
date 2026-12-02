"""Chronological replay of matched, operator-scored RoboArena pick-and-place sessions."""
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
CUTOFF = "2025-04-24T00:00:00Z"
CONDITIONS = ("bowl", "drawer", "plate")


def gap_per_minute(incumbent, candidate, minutes):
    return abs(candidate - incumbent) / minutes


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def freeze(calibration, policies):
    """Use only sessions completed before cutoff, with a uniform Beta(1,1) prior."""
    if any(datetime.fromisoformat(row["end"]) >= datetime.fromisoformat(CUTOFF) for row in calibration):
        raise ValueError("Calibration contains an unfinished or later session")
    predictions = []
    for condition in CONDITIONS:
        group = [r for r in calibration if r["condition"] == condition]
        if not group:
            raise ValueError(f"No calibration pairs for {condition}")
        wins = [sum(r["attempts"][p]["success"] for r in group) for p in policies]
        predictions.append({"condition": condition, "pairs": len(group), "wins": wins,
                            "probabilities": [(w + 1) / (len(group) + 2) for w in wins]})
    choice = max(predictions, key=lambda r: gap_per_minute(*r["probabilities"], 1))
    return {"cutoff": CUTOFF, "policies": policies, "predictions": predictions,
            "training_sha256": digest(calibration), "selected": choice["condition"],
            "first_policy": policies[CONDITIONS.index(choice["condition"]) % 2]}


def evaluate(forecast, holdout):
    if any(datetime.fromisoformat(r["start"]) < datetime.fromisoformat(forecast["cutoff"]) for r in holdout):
        raise ValueError("Holdout contains an earlier session")
    policies = forecast["policies"]
    scores = {}
    results = []
    for pred in forecast["predictions"]:
        condition = pred["condition"]
        group = sorted((r for r in holdout if r["condition"] == condition),
                       key=lambda r: (r["start"], r["session"]))
        if not group:
            raise ValueError(f"No held-out pairs for {condition}")
        counts = [sum(r["attempts"][p]["success"] for r in group) for p in policies]
        gap = Fraction(counts[1] - counts[0], len(group))
        scores[condition] = abs(gap)
        results.append({**pred, "held_out_pairs": len(group), "held_out_wins": counts,
                        "observed_gap": float(gap)})
    winners = [c for c in scores if scores[c] == max(scores.values())]
    choice = forecast["selected"]
    next_pair = min((r for r in holdout if r["condition"] == choice),
                    key=lambda r: (r["start"], r["session"]))
    return {"selected": choice, "best_observed": winners, "hit": choice in winners,
            "chance_hit": len(winners) / len(scores), "rows": results,
            "next_pair": next_pair, "holdout_sha256": digest(holdout)}


def replay():
    cohort = json.loads((DATA / "roboarena_berkeley.json").read_bytes())
    rows = cohort["sessions"]
    forecast = json.loads((DATA / "roboarena_forecast.json").read_bytes())
    if freeze([r for r in rows if datetime.fromisoformat(r["end"]) < datetime.fromisoformat(CUTOFF)], cohort["policies"]) != forecast:
        raise ValueError("Frozen forecast differs from calibration evidence")
    holdout = [r for r in rows if datetime.fromisoformat(r["start"]) >= datetime.fromisoformat(CUTOFF)]
    return {**evaluate(forecast, holdout), "forecast": forecast,
            "forecast_sha256": digest(forecast), "dataset": cohort["dataset"],
            "revision": cohort["revision"], "sessions": rows}


if __name__ == "__main__":
    result = replay()
    print(json.dumps({k: v for k, v in result.items() if k != "sessions"}, indent=2))
