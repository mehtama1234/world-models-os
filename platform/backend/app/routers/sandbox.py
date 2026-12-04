import ast
from sqlalchemy import select
from .. import responses as out
from fastapi import APIRouter, HTTPException
from .. import db
from ..config import FIXTURES
from ..schemas import Model, Plan, Observation
from ..engines.code_sandbox import IsolationUnavailable, parse, execute, diff, Invalid

router = APIRouter(prefix="/sandbox")
TEMPLATES = FIXTURES["product_c_executable_sandbox"]["starter_templates"]
PLANS = [
    FIXTURES["product_c_executable_sandbox"]["request"]["plan"],
    [{"from": "customer", "to": "treasury", "amount": 250}],
    [
        {"op": "set_error", "value": 0.04},
        {"op": "promote", "pct": 100},
        {"op": "rollback"},
    ],
]


def register(conn, model):
    try:
        parse(model)
    except (Invalid, SyntaxError, RecursionError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return db.save(conn, "model", "model_id", model, model)


def dry_run(conn, req):
    template = next((t for t in TEMPLATES if t["name"] == req.model_id), None)
    if template:
        model = register(conn, {k: template[k] for k in Model.model_fields})
    else:
        model = db.get(conn, req.model_id, "model")
    initial = model["initial_state"] if req.initial_state is None else req.initial_state
    try:
        result = execute(model, req.plan, initial)
    except IsolationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except (Invalid, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return db.save(
        conn,
        "sandbox",
        "run_id",
        {**req.model_dump(), "model_id": model["model_id"]},
        {**result, "model_id": model["model_id"], "initial_state": initial},
    )


@router.get("/templates")
def templates() -> list[out.Template]:
    return [{**t, "plan": p} for t, p in zip(TEMPLATES, PLANS)]


@router.post("/compile")
def compile_model(req: Model) -> out.SavedModel:
    with db.engine.begin() as conn:
        return register(conn, req.model_dump())


@router.post("/dry-run")
def run(req: Plan) -> out.SandboxRun:
    with db.engine.begin() as conn:
        return dry_run(conn, req)


@router.post("/counterexample")
def counterexample(req: Observation) -> out.Counterexample:
    with db.engine.begin() as conn:
        run = db.get(conn, req.run_id, "sandbox")
        if req.step > len(run["trace"]):
            raise HTTPException(422, "Step exceeds trace length")
        predicted = run["trace"][req.step - 1]["state"]
        delta = diff(predicted, req.observed_state)
        if not delta:
            raise HTTPException(422, "Observed state matches prediction")
        regression = {
            "before": run["initial_state"]
            if req.step == 1
            else run["trace"][req.step - 2]["state"],
            "initial_state": run["initial_state"],
            "plan": [s["action"] for s in run["trace"][: req.step]],
            "expected_state": req.observed_state,
        }
        return db.save(
            conn,
            "counterexample",
            "case_id",
            req.model_dump(),
            {"model_id": run["model_id"], "diff": delta, "regression": regression},
        )


@router.post("/counterexample/{case_id}/repair")
def repair(case_id: str):
    """Synthesize a narrow observed transition, then check all known cases for the original model."""
    with db.engine.begin() as conn:
        case = db.get(conn, case_id, "counterexample")
        original = db.get(conn, case["model_id"], "model")
        candidates = conn.scalars(
            select(db.records.c.result)
            .where(
                db.records.c.kind == "counterexample",
                db.records.c.result["model_id"].as_string() == case["model_id"],
            )
            .order_by(db.records.c.id)
        ).all()
        tree = ast.parse(original["code"])
        guards = []
        for saved in candidates:
            regression = saved["regression"]
            state, action = regression["before"], regression["plan"][-1]
            clause = f"if state == {state!r} and action == {action!r}:\n    return {regression['expected_state']!r}"
            guards.append(ast.parse(clause).body[0])
        tree.body[0].body[:0] = guards
        revised = {k: original[k] for k in Model.model_fields}
        revised["code"] = ast.unparse(tree)
        if len(revised["code"]) > 8000:
            raise HTTPException(422, "Repair exceeds the model source budget")
        candidate = register(conn, revised)
        checks = []
        for saved in candidates:
            regression = saved["regression"]
            result = dry_run(
                conn,
                Plan(
                    model_id=candidate["model_id"],
                    initial_state=regression["initial_state"],
                    plan=regression["plan"],
                ),
            )
            passed = result["safe_to_execute"] and not diff(
                regression["expected_state"], result["trace"][-1]["state"]
            )
            checks.append(
                {
                    "case_id": saved["case_id"],
                    "run_id": result["run_id"],
                    "passed": passed,
                }
            )
        return db.save(
            conn,
            "repair",
            "repair_id",
            {"source_model_id": original["model_id"], "case_id": case_id},
            {
                "candidate_model_id": candidate["model_id"],
                "checks": checks,
                "passed": all(c["passed"] for c in checks),
            },
        )


@router.post("/counterexample/{case_id}/replay/{model_id}")
def replay(case_id: str, model_id: str):
    with db.engine.begin() as conn:
        case = db.get(conn, case_id, "counterexample")["regression"]
        result = dry_run(
            conn,
            Plan(
                model_id=model_id,
                plan=case["plan"],
                initial_state=case["initial_state"],
            ),
        )
        delta = diff(case["expected_state"], result["trace"][-1]["state"])
        return db.save(
            conn,
            "replay",
            "replay_id",
            {"case_id": case_id, "run_id": result["run_id"]},
            {"passed": not delta and result["safe_to_execute"], "diff": delta},
        )
