"""Resolve failed physical cases using the evidence available to a sealed decision."""
from .. import db
from .picking_replay import replay
from .release import candidate_failure
from .release_benchmark import benchmark


def receipt_cases(conn, receipt_id):
    receipt = db.get(conn, receipt_id, "decision")
    study = db.get(conn, receipt["study_id"], "picking")
    cases = []
    for index, condition in enumerate(study["conditions"]):
        ids = [db.digest([study["study_id"], index, role]) for role in ("incumbent", "candidate")]
        if any(key not in receipt["observations"] for key in ids):
            continue
        incumbent, candidate = [db.get(conn, receipt["observations"][key], "pick_obs") for key in ids]
        if candidate_failure(study["metric"], candidate):
            cases.append({
                "trial": ids[1], "basis": "operator_reported_physical", "source": receipt_id,
                "verdict": receipt["decision"]["state"], "cell": study["cell"],
                "setup": condition["setup"], "metric": study["metric"],
                "incumbent": study["incumbent"], "candidate": study["candidate"],
                "incumbent_observation": incumbent, "candidate_observation": candidate,
                "forecast": condition, "forecast_source": study["forecast_source"],
                "study_id": study["study_id"], "acceptance_rule": receipt["rule"],
                **({"paired_outcome": receipt["decision"]["paired"]["outcomes"][condition["setup"]]}
                   if "paired" in receipt["decision"] else {}),
            })
    return cases


def archived_cases():
    evidence = replay()
    report = benchmark()
    rows = {r["session"]: r for r in evidence["sessions"]}
    forecasts = {r["condition"]: r for r in evidence["forecast"]["predictions"]}
    incumbent, candidate = evidence["forecast"]["policies"]
    cases = []
    for panel in report["panels"]:
        for step in panel["runs"]["WorldOS"][:-1]:
            sid = step["next_session"]
            row = rows[sid]
            if row["attempts"][candidate]["success"] == 0:
                cases.append({
                    "trial": sid, "basis": "archived_hardware", "source": report["sha256"],
                    "verdict": panel["oracle"], "cell": "RoboArena Berkeley site",
                    "setup": row["instruction"], "metric": "archived_full_task_success",
                    "incumbent": incumbent, "candidate": candidate,
                    "incumbent_observation": row["attempts"][incumbent],
                    "candidate_observation": row["attempts"][candidate],
                    "forecast": forecasts[row["condition"]], "forecast_source": evidence["forecast_sha256"],
                    "acceptance_rule": report["protocol"], "panel_sessions": panel["sessions"],
                    "source_sha256": row["source_sha256"], "measured_at": row["end"],
                    "source_url": f"{evidence['dataset']}/blob/{evidence['revision']}/evaluation_sessions/{sid}/metadata.yaml",
                })
    return cases


def failed_cases(conn, receipt_id):
    return archived_cases() if receipt_id is None else receipt_cases(conn, receipt_id)
