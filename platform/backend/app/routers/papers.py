from .. import responses as out
import hashlib
import json
from fastapi import APIRouter, Query, HTTPException
from sqlalchemy import select
from .. import db
from ..config import LEDGER
from .sim import workers

router = APIRouter()
LIMITS = {
    "A": {"sample_support", "boundary_constraint"},
    "B": {"waiting_or_movement", "incentive_or_proxy_gap", "feedback_or_delay"},
    "C": {"information", "incentive_or_proxy_gap"},
    "D": {"incentive_or_proxy_gap"},
}


@router.get("/health")
def health() -> out.Health:
    with db.engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1")
    return {
        "status": "ok",
        "database": db.engine.dialect.name,
        "limits": {p: sorted(v) for p, v in LIMITS.items()},
        "adapter_registry": [
            {"name": n, "revision": a.revision, "operations": sorted(a.operations)}
            for n, a in workers.items()
        ],
    }


@router.get("/papers")
def papers(
    theme: str = "",
    fundamental_limit: str = "",
    institution_type: str = "",
    q: str = "",
    limit: int = Query(100, ge=1, le=200),
) -> out.Catalog:
    raw = LEDGER.read_bytes()
    ledger = json.loads(raw)
    rows = [
        p
        for p in ledger["papers"]
        if theme.casefold() in p["theme"].casefold()
        and (not fundamental_limit or p["fundamental_limit"] == fundamental_limit)
        and (not institution_type or institution_type == p["institution_type"])
        and q.casefold() in " ".join((p["title"], p["theme"], p["paper_id"])).casefold()
    ]
    return {
        **ledger,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "papers": rows[:limit],
        "total": len(rows),
    }


@router.get("/economics")
def economics(
    hourly: float = Query(3, ge=0, le=100),
    utilization: float = Query(0.7, gt=0, le=1),
    batch: int = Query(1, ge=1, le=32),
    bandwidth: float = Query(80, ge=1, le=500),
    candidates: int = Query(8, ge=1, le=100),
    horizon: int = Query(5, ge=1, le=50),
) -> out.Budget:
    profiles = [
        ("Video diffusion", 50, 16, 1000, 512),
        ("Flow Map", 2, 22, 1200, 384),
        ("Fast-WAM", 1, 178, 300, 128),
        ("Latent JEPA", candidates * horizon, 2, 100, 64),
    ]
    rows = []
    for name, nfe, compute, traffic, kv in profiles:
        service = 4 + nfe * max(compute, traffic * batch / bandwidth)
        rows.append(
            {
                "method": name,
                "nfe_steps": nfe,
                "kv_cache_mb": kv * batch,
                "service_ms": service,
                "cost_per_1000": 1000
                * service
                * hourly
                / (3600000 * utilization * batch),
                "compute_ms": compute,
                "traffic_mb": traffic,
            }
        )
    return {
        "basis": "Illustrative GPU budget per clip or decision",
        "unit": "USD",
        "rows": rows,
        "hourly": hourly,
        "utilization": utilization,
        "batch": batch,
        "bandwidth": bandwidth,
    }


@router.get("/artifacts/{artifact_id}")
def artifact(artifact_id: str):
    with db.engine.connect() as conn:
        row = (
            conn.execute(select(db.records).where(db.records.c.id == artifact_id))
            .mappings()
            .first()
        )
        if row is None:
            raise HTTPException(404, "Unknown artifact")
        return dict(row)
