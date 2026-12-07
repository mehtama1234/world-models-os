"""REST endpoints for WorldOS v8 Closed-Loop Control-Plane Orchestrator."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field

from .. import db
from ..engines.loop import execute_closed_loop
from ..schemas import Contract, Name

router = APIRouter(prefix="/loop", tags=["loop"])

EpisodeHash = Annotated[str, Field(min_length=1, max_length=128)]


class ClosedLoopExecuteRequest(Contract):
    site: Name
    task_family: Name
    primary_fault: Literal[
        "perception_shift", "dynamics_shift", "horizon_drift", "nominal"
    ] = "perception_shift"
    target_framework: Literal["cosmo_small_wam", "isaac_lab"] = "cosmo_small_wam"
    base_checkpoint_ref: Annotated[str, Field(min_length=1, max_length=512)]
    train_episode_hashes: list[EpisodeHash] = Field(min_length=1, max_length=500)
    val_episode_hashes: list[EpisodeHash] = Field(
        default_factory=list, max_length=500
    )
    aa203_shield_triggered: bool = False


@router.post("/execute")
def execute_loop(req: ClosedLoopExecuteRequest) -> dict:
    inputs = req.model_dump()
    with db.engine.begin() as conn:
        result = execute_closed_loop(
            site=req.site,
            task_family=req.task_family,
            primary_fault=req.primary_fault,
            target_framework=req.target_framework,
            base_checkpoint_ref=req.base_checkpoint_ref,
            train_episode_hashes=req.train_episode_hashes,
            val_episode_hashes=req.val_episode_hashes,
            aa203_shield_triggered=req.aa203_shield_triggered,
            conn=conn,
        )
        return db.save(conn, "closed_loop_run", "run_id", inputs, result)


@router.get("/runs")
def list_loop_runs(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "closed_loop_run", limit=limit)
