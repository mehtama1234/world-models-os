from .. import responses as out
from fastapi import APIRouter, HTTPException
from .. import db
from ..schemas import Remediation, Sim, Wam, Plan
from ..engines.picking_cases import failed_cases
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
        motion = shadow_motion(conn, evidence, case["command"], severity)
        return db.save(conn, "flywheel", "chain_id", evidence,
                       {"source_run_id": req.run_id, "case": case, **motion})


def shadow_motion(conn, evidence, world_name, severity):
    seed = int(db.digest(evidence)[:8], 16)
    sim = simulate(
        conn,
        Sim(
            world_name=world_name,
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
    return {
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
    }


def job_regression(conn, case):
    observed = case["candidate_observation"]
    if case["metric"] == "archived_full_task_success":
        measured = {"success": bool(observed["success"])}
        nominal = {"success": True}
        rule = "state['success']"
    elif case["metric"] == "double_pick":
        measured = {k: observed[k] for k in ("items_lifted", "intervened")}
        nominal = {"items_lifted": 1, "intervened": False}
        rule = "state['items_lifted'] == 1 and not state['intervened']"
    else:
        measured = {k: observed[k] for k in ("pick_succeeded", "intervened")}
        nominal = {"pick_succeeded": True, "intervened": False}
        rule = "state['pick_succeeded'] and not state['intervened']"
    model = register(conn, {
        "name": "picking-outcome-regression", "initial_state": measured,
        "code": "def step(state, action):\n    return dict(state)\n", "invariants": [rule],
    })
    def check(state):
        return dry_run(conn, Plan(model_id=model["model_id"], initial_state=state, plan=[{}]))

    actual, control = check(measured), check(nominal)
    return {
        "model_id": model["model_id"], "invariant": rule, "measured": measured,
        "observed_run_id": actual["run_id"], "nominal_control_run_id": control["run_id"],
        "nominal_control": nominal, "failed_on_observation": not actual["safe_to_execute"],
        "passed_on_nominal_control": control["safe_to_execute"],
    }


@router.post("/picking/{trial}")
def replay_picking_failure(trial: str, receipt: str | None = None):
    with db.engine.begin() as conn:
        case = next((c for c in failed_cases(conn, receipt) if c["trial"] == trial), None)
        if case is None:
            raise HTTPException(404, "No completed failing pair in this evidence")
        truth = db.save(conn, "picking_case", "case_id", {"source": case["source"], "trial": trial}, case)
        evidence = {"case_id": truth["case_id"], "version": 1}
        # A labelled stress scenario for the approach. Camera noise, traction and
        # braking dynamics are simulated; the physical log supplies the job outcome.
        motion = shadow_motion(conn, evidence, f"pick-{truth['sha256'][:16]}", 1.0)
        motion["proposed_safe"] = db.get(conn, motion["unshielded_run_id"], "sandbox")["safe_to_execute"]
        motion["applied_safe"] = db.get(conn, motion["shielded_run_id"], "sandbox")["safe_to_execute"]
        regression = job_regression(conn, case)
        return db.save(conn, "picking_chain", "chain_id", evidence, {
            "case": truth, "motion": motion, "job_regression": regression,
            "motion_basis": "deterministic_reference_shadow",
            "hardware_repair_verified": False, "source_decision": case["verdict"],
        })


@router.get("/picking/chains/{chain_id}")
def picking_chain(chain_id: str):
    with db.engine.connect() as conn:
        return db.get(conn, chain_id, "picking_chain")
