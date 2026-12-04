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
    verify_fleet_event_chain,
)

router = APIRouter(prefix="/fleet", tags=["fleet"])


class RecoveryEpisode(BaseModel):
    episode_id: str = Field(min_length=1, max_length=160)
    source_episode_hash: str = Field(min_length=1, max_length=160)
    physical_run_ref: str = Field(min_length=1, max_length=300)


class RecoveryRequest(BaseModel):
    site: str = Field(min_length=1, max_length=120)
    task_family: str = Field(min_length=1, max_length=120)
    train_episodes: list[RecoveryEpisode] = Field(min_length=1)
    val_episodes: list[RecoveryEpisode] = Field(min_length=1)
    planned_steps: int = Field(ge=0)
    physical_certificate_id: str = Field(min_length=1, max_length=160)
    target_steps_per_demo: int = Field(default=2400, ge=1)
    setup_shift: float = Field(default=0.0, ge=0.0, le=1.0)
    dynamics_shift: float = Field(default=0.0, ge=0.0, le=1.0)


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


@router.get("/deployments/{deployment_id}/verify-events")
def get_fleet_event_verification(deployment_id: str) -> dict:
    with db.engine.connect() as conn:
        return verify_fleet_event_chain(conn, deployment_id)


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


@router.post("/deployments/{deployment_id}/resume")
def resume_deployment(deployment_id: str, req: RecoveryRequest) -> dict:
    """Re-certify fresh physical episodes before unlocking the rolled-back site."""
    from ..engines.acquisition import verify_split_lineage
    from ..engines.fleet import resume_after_recertification
    from ..engines.kernel import run_kernel_cycle, verify_kernel_chain
    from .kernel import KernelCycleRequest
    from .sim import workers as adapter_registry

    with db.engine.begin() as conn:
        state = get_deployment(conn, deployment_id)
        if state["fleet_status"] != "HALTED_ROLLBACK":
            from fastapi import HTTPException
            raise HTTPException(409, "Only HALTED_ROLLBACK deployments can resume")
        site_state = state["sites"].get(req.site)
        if not site_state or site_state["status"] != "ROLLED_BACK":
            from fastapi import HTTPException
            raise HTTPException(409, "Recovery site is not in ROLLED_BACK state")
        if site_state["task_family"] != req.task_family:
            from fastapi import HTTPException
            raise HTTPException(409, "Recovery task family does not match rollback stratum")
        if any(not e.physical_run_ref.strip() for e in req.train_episodes + req.val_episodes):
            from fastapi import HTTPException
            raise HTTPException(422, "Every recovery episode needs a physical run reference")
        lineage = verify_split_lineage(
            [e.model_dump() for e in req.train_episodes],
            [e.model_dump() for e in req.val_episodes],
            planned_steps=req.planned_steps,
            target_steps_per_demo=req.target_steps_per_demo,
        )
        if not lineage["passed"]:
            from fastapi import HTTPException
            raise HTTPException(409, "Recovery lineage failed: train/validation source episodes overlap")
        if req.planned_steps < lineage["recommended_steps"]:
            from fastapi import HTTPException
            raise HTTPException(409, f"Recovery training budget must be at least {lineage['recommended_steps']} steps")

        # A caller-supplied RELEASE flag is not evidence. Bind recovery to a sealed
        # picking decision whose candidate, site, and physical observations match.
        certificate = db.get(conn, req.physical_certificate_id, "decision")
        decision = certificate.get("decision") or {}
        if (decision.get("state") != "RELEASE"
                or certificate.get("candidate") != state["candidate_revision"]
                or certificate.get("cell") != req.site):
            from fastapi import HTTPException
            raise HTTPException(409, "A sealed RELEASE certificate for this candidate and site is required")
        certified_observations = set((certificate.get("observations") or {}).values())
        submitted_refs = [e.physical_run_ref for e in req.train_episodes + req.val_episodes]
        if len(submitted_refs) != len(set(submitted_refs)):
            from fastapi import HTTPException
            raise HTTPException(409, "Recovery physical run references must be unique")
        persisted_refs = {}
        for row in conn.execute(db.records.select().where(db.records.c.kind == "pick_obs")):
            result = row.result
            if row.id in certified_observations:
                persisted_refs[result.get("physical_run_ref")] = row.id
        if any(ref not in persisted_refs for ref in submitted_refs):
            from fastapi import HTTPException
            raise HTTPException(409, "Every recovery episode must reference a persisted physical observation in the sealed certificate")
        previous_passport = db.get(conn, state["passport_id"], "passport")
        field_frame_registered = bool(previous_passport.get("gates", {}).get("physical_certificate", {}).get("field_frame_registered"))
        if not field_frame_registered:
            from fastapi import HTTPException
            raise HTTPException(409, "The deployment has no registered site sampling frame")

        cycle_req = KernelCycleRequest(
            scenario=f"fleet-recovery:{deployment_id}:{req.site}:{req.task_family}",
            adapter=state.get("adapter", "Cosmo_Small_WAM"),
            setup_shift=req.setup_shift,
            dynamics_shift=req.dynamics_shift,
            train_episodes=[e.model_dump() for e in req.train_episodes],
            val_episodes=[e.model_dump() for e in req.val_episodes],
            planned_steps=req.planned_steps,
            strata=[{"site": req.site, "task_family": req.task_family,
                     "observed_pairs": len(req.train_episodes) + len(req.val_episodes), "failures": 0}],
            physical_certificate_state=decision["state"],
            field_frame_registered=field_frame_registered,
        )
        cycle = run_kernel_cycle(conn, adapter_registry, cycle_req.model_dump())
        verification = verify_kernel_chain(conn, cycle["cycle_id"])
        passport = cycle["passport"]
        if not verification["chain_valid"] or passport.get("status") != "ISSUED":
            from fastapi import HTTPException
            raise HTTPException(409, "Recovery cycle did not produce a valid chain and ISSUED passport")
        return resume_after_recertification(conn, deployment_id, req.site,
                                            req.task_family, cycle, verification,
                                            {"train": [e.model_dump() for e in req.train_episodes],
                                             "validation": [e.model_dump() for e in req.val_episodes],
                                             "planned_steps": req.planned_steps,
                                             "target_steps_per_demo": req.target_steps_per_demo})
