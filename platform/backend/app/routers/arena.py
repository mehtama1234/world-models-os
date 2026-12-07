"""REST endpoints for WorldOS v6 Multi-Model Cost-Utility Pareto Arena."""

from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import Field

from .. import db
from ..engines.arena import run_arena_comparison
from ..schemas import Contract, Name
from . import sim

router = APIRouter(prefix="/arena", tags=["arena"])


class ArenaCompareRequest(Contract):
    adapters: list[Name] | None = Field(default=None, min_length=1, max_length=20)
    gpu_hourly_usd: float = Field(default=3.0, gt=0, le=100)


@router.post("/compare")
def compare_arena(req: ArenaCompareRequest) -> dict:
    inputs = req.model_dump()
    result = run_arena_comparison(
        sim.workers,
        adapters=req.adapters,
        gpu_hourly_usd=req.gpu_hourly_usd,
    )
    with db.engine.begin() as conn:
        return db.save(conn, "arena_run", "arena_id", inputs, result)


@router.get("/runs")
def list_arena_runs(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "arena_run", limit=limit)
