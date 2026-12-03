"""Active data acquisition and split-lineage anti-leak API routes."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import db
from ..engines.acquisition import plan_acquisition, verify_split_lineage

router = APIRouter(prefix="/acquisition", tags=["acquisition"])


class EpisodeLineageInput(BaseModel):
    episode_id: str = Field(min_length=1)
    source_episode_hash: str | None = None
    source_id: str | None = None


class LineageVerifyRequest(BaseModel):
    train_episodes: list[EpisodeLineageInput]
    val_episodes: list[EpisodeLineageInput]
    planned_steps: int | None = Field(default=None, ge=0)
    target_steps_per_demo: int = Field(default=2400, ge=1)


class StratumInput(BaseModel):
    site: str = Field(min_length=1)
    task_family: str = Field(min_length=1)
    observed_pairs: int = Field(ge=0)
    failures: int = Field(default=0, ge=0)


class AcquisitionPlanRequest(BaseModel):
    strata: list[StratumInput]
    shield_interventions: dict[str, int] | None = None
    residual_faults: dict[str, str] | None = None
    budget_pairs: int = Field(default=24, ge=0)


@router.post("/verify-lineage")
def verify_lineage_endpoint(req: LineageVerifyRequest):
    inputs = req.model_dump()
    result = verify_split_lineage(
        train_episodes=inputs["train_episodes"],
        val_episodes=inputs["val_episodes"],
        planned_steps=req.planned_steps,
        target_steps_per_demo=req.target_steps_per_demo,
    )
    with db.engine.begin() as conn:
        return db.save(conn, "lineage", "lineage_id", inputs, result)


@router.get("/lineage/{lineage_id}")
def get_lineage_endpoint(lineage_id: str):
    with db.engine.connect() as conn:
        return db.get(conn, lineage_id, "lineage")


@router.post("/plan")
def plan_acquisition_endpoint(req: AcquisitionPlanRequest):
    inputs = req.model_dump()
    result = plan_acquisition(
        strata=inputs["strata"],
        shield_interventions=req.shield_interventions,
        residual_faults=req.residual_faults,
        budget_pairs=req.budget_pairs,
    )
    with db.engine.begin() as conn:
        return db.save(conn, "acquisition", "plan_id", inputs, result)


@router.get("/plans")
def list_plans_endpoint():
    with db.engine.connect() as conn:
        return db.recent(conn, "acquisition")


@router.get("/plans/{plan_id}")
def get_plan_endpoint(plan_id: str):
    with db.engine.connect() as conn:
        return db.get(conn, plan_id, "acquisition")
