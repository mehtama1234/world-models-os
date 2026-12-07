"""REST endpoints for WorldOS v7 Drift-to-Retraining Recipe Compiler."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field, JsonValue

from .. import db
from ..engines.retrain import compile_retrain_recipe
from ..schemas import Contract, Name

router = APIRouter(prefix="/retrain", tags=["retrain"])


class RetrainCompileRequest(Contract):
    target_framework: Literal["cosmo_small_wam", "isaac_lab"] = "cosmo_small_wam"
    primary_fault: Literal[
        "perception_shift", "dynamics_shift", "horizon_drift", "nominal"
    ] = "perception_shift"
    site: Name
    task_family: Name
    train_episodes: list[dict[str, JsonValue]] = Field(min_length=1, max_length=500)
    val_episodes: list[dict[str, JsonValue]] = Field(
        default_factory=list, max_length=500
    )
    base_checkpoint_ref: Annotated[str, Field(min_length=1, max_length=512)]


@router.post("/compile")
def compile_recipe(req: RetrainCompileRequest) -> dict:
    inputs = req.model_dump()
    result = compile_retrain_recipe(
        target_framework=req.target_framework,
        primary_fault=req.primary_fault,
        site=req.site,
        task_family=req.task_family,
        train_episodes=req.train_episodes,
        val_episodes=req.val_episodes,
        base_checkpoint_ref=req.base_checkpoint_ref,
    )
    with db.engine.begin() as conn:
        return db.save(conn, "retrain_recipe", "recipe_id", inputs, result)


@router.get("/recipes")
def list_recipes(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "retrain_recipe", limit=limit)
