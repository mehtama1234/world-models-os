"""REST endpoints for the Multi-Site Progressive Fleet Rollout & Auto-Rollback Control Plane."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import db
from ..engines.fleet import (
    create_deployment,
    get_deployment,
    ingest_site_telemetry,
    list_deployments,
    promote_deployment,
)

router = APIRouter(prefix="/fleet", tags=["fleet"])


class CreateDeploymentRequest(BaseModel):
    cycle_id: str = Field(..., min_length=1, max_length=120)
    candidate_revision: str = Field(..., min_length=1, max_length=120)
    incumbent_revision: str = Field(..., min_length=1, max_length=120)
    sites: list[str] = Field(..., min_length=1)
    allow_shadow_if_unissued: bool = False


class SiteTelemetryRequest(BaseModel):
    site: str = Field(..., min_length=1, max_length=120)
    latency_ms: float = Field(..., ge=0.0)
    shield_intervened_count: int = Field(default=0, ge=0)
    total_ticks: int = Field(default=100, ge=1)
    setup_shift: float = Field(default=0.0, ge=0.0, le=1.0)
    dynamics_shift: float = Field(default=0.0, ge=0.0, le=1.0)
    horizon_steps: int = Field(default=50, ge=1, le=200)
    observed_pairs: int = Field(default=20, ge=0)
    failures: int = Field(default=0, ge=0)
    task_family: str = Field(default="bin_picking", min_length=1, max_length=120)


@router.post("/deployments")
def create_fleet_deployment(req: CreateDeploymentRequest) -> dict:
    with db.engine.begin() as conn:
        return create_deployment(
            conn,
            cycle_id=req.cycle_id,
            candidate_revision=req.candidate_revision,
            incumbent_revision=req.incumbent_revision,
            sites=req.sites,
            allow_shadow_if_unissued=req.allow_shadow_if_unissued,
        )


@router.get("/deployments")
def list_fleet_deployments(limit: int = 20) -> list[dict]:
    with db.engine.connect() as conn:
        return list_deployments(conn, limit=limit)


@router.get("/deployments/{deployment_id}")
def get_fleet_deployment(deployment_id: str) -> dict:
    with db.engine.connect() as conn:
        return get_deployment(conn, deployment_id)


@router.post("/deployments/{deployment_id}/telemetry")
def post_site_telemetry(deployment_id: str, req: SiteTelemetryRequest) -> dict:
    with db.engine.begin() as conn:
        return ingest_site_telemetry(
            conn,
            deployment_id=deployment_id,
            site=req.site,
            latency_ms=req.latency_ms,
            shield_intervened_count=req.shield_intervened_count,
            total_ticks=req.total_ticks,
            setup_shift=req.setup_shift,
            dynamics_shift=req.dynamics_shift,
            horizon_steps=req.horizon_steps,
            observed_pairs=req.observed_pairs,
            failures=req.failures,
            task_family=req.task_family,
        )


@router.post("/deployments/{deployment_id}/promote")
def post_promote_deployment(deployment_id: str) -> dict:
    with db.engine.begin() as conn:
        return promote_deployment(conn, deployment_id)
