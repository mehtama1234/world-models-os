from .. import responses as out
from fastapi import APIRouter
from .. import db
from ..schemas import Sim, World
from ..engines.adapters import dispatch, registry

router = APIRouter()
workers = registry()


def simulate(conn, req):
    inputs = req.model_dump()
    if req.world_id:
        inputs["points"] = db.get(conn, req.world_id, "world")["points"]
    result, revision = dispatch(workers, req.adapter, "rollout", inputs)
    return db.save(
        conn, "sim", "job_id", inputs, {**result, "adapter_revision": revision}
    )


@router.post("/worlds")
def create_world(req: World) -> out.WorldResult:
    with db.engine.begin() as conn:
        return db.save(conn, "world", "world_id", req.model_dump(), req.model_dump())


@router.get("/worlds")
def worlds() -> list[out.WorldResult]:
    with db.engine.connect() as conn:
        return db.recent(conn, "world")


@router.post("/sim/counterfactuals")
def run(req: Sim) -> out.Simulation:
    with db.engine.begin() as conn:
        return simulate(conn, req)


@router.get("/sim/counterfactuals/{job_id}")
def retrieve(job_id: str) -> out.Simulation:
    with db.engine.connect() as conn:
        return db.get(conn, job_id, "sim")
