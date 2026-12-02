from .. import responses as out
from fastapi import APIRouter
from .. import db
from ..schemas import Bench
from ..engines.truthbench_runner import AXES, THRESHOLD, bench
from .sim import workers
from ..engines.picking_cases import failed_cases

router = APIRouter(prefix="/truthbench")


@router.get("/picking-cases")
def picking_cases(receipt: str | None = None):
    with db.engine.connect() as conn:
        return failed_cases(conn, receipt)


@router.get("/suites")
def suites():
    return [
        {
            "suite_id": "core_4axis_v1",
            "axes": AXES,
            "threshold": THRESHOLD,
            "adapters": [
                name for name, a in workers.items() if "probe" in a.operations
            ],
        }
    ]


@router.post("/runs")
def run(req: Bench) -> out.Report:
    with db.engine.begin() as conn:
        return db.save(conn, "truth", "run_id", req.model_dump(), bench(req, workers))


@router.get("/runs")
def runs() -> list[out.Report]:
    with db.engine.connect() as conn:
        return db.recent(conn, "truth")


@router.get("/runs/{run_id}")
def report(run_id: str) -> out.Report:
    with db.engine.connect() as conn:
        return db.get(conn, run_id, "truth")
