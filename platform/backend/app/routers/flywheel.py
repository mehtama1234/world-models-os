from .. import responses as out
from fastapi import APIRouter, HTTPException
from .. import db
from ..schemas import Remediation, Sim, Wam, Plan
from .sim import simulate
from .wam import persist_tick
from .sandbox import register, dry_run

router = APIRouter(prefix="/flywheel")
RULE = (
    "abs(state['position']) <= state['p_max'] and abs(state['stop']) <= state['p_max']"
)
CODE = """def step(state, action):
    s = dict(state)
    p = state['position'] + state['velocity']
    v = state['drag'] * state['velocity'] + state['gain'] * action['u']
    s['position'] = p
    s['velocity'] = v
    s['stop'] = p + v * abs(v) / (2 * state['u_max'])
    return s
"""


@router.post("/remediate")
def remediate(req: Remediation) -> out.Chain:
    with db.engine.begin() as conn:
        report = db.get(conn, req.run_id, "truth")
        row = next((r for r in report["results"] if r["adapter"] == req.adapter), None)
        case = (
            next((t for t in row["traces"] if t["axis"] == req.axis), None)
            if row
            else None
        )
        if not case or case["score"] >= case["threshold"]:
            raise HTTPException(422, "Select a failed axis from this report")
        evidence = {**req.model_dump(), **case}
        severity = (case["threshold"] - case["score"]) / case["threshold"]
        seed = int(db.digest(evidence)[:8], 16)
        sim = simulate(
            conn,
            Sim(
                world_name=case["command"],
                seed=seed,
                stress=severity,
                noise_2d_px=1.4 + 3 * severity,
                friction=0.45 - 0.12 * severity,
            ),
        )
        stress = sim["stress_case"]
        tick = persist_tick(conn, Wam(session_id=f"case-{seed}", **stress))
        initial = {
            **stress["state"],
            "gain": stress["true_gain"],
            "drag": stress["true_drag"],
            "p_max": stress["p_max"],
            "u_max": stress["u_max"],
        }
        model = register(
            conn,
            {
                "name": "stopping-distance-regression",
                "initial_state": initial,
                "code": CODE,
                "invariants": [RULE],
            },
        )

        def replay(control):
            return dry_run(
                conn, Plan(model_id=model["model_id"], plan=[{"u": control}])
            )

        before = replay(tick["proposed_action"])
        after = replay(tick["applied_action"])
        passed = (
            not before["safe_to_execute"]
            and after["safe_to_execute"]
            and tick["shield_intervened"]
        )
        return db.save(
            conn,
            "flywheel",
            "chain_id",
            evidence,
            {
                "source_run_id": req.run_id,
                "case": case,
                "sim_job_id": sim["job_id"],
                "tick_id": tick["tick_id"],
                "model_id": model["model_id"],
                "unshielded_run_id": before["run_id"],
                "shielded_run_id": after["run_id"],
                "proposed_margin": tick["proposed_margin"],
                "applied_margin": tick["applied_margin"],
                "safety_state": tick["safety_state"],
                "seed": seed,
                "passed": passed,
            },
        )
