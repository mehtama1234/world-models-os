"""REST endpoints for the Multi-Site Progressive Fleet Rollout & Auto-Rollback Control Plane."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone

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


def _utc_timestamp(value):
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _is_after_utc(value, threshold: datetime) -> bool:
    parsed = _utc_timestamp(value)
    return parsed is not None and parsed > threshold


def _artifact_is_valid(row, id_key: str) -> bool:
    result = row.result
    if not isinstance(result, dict) or not isinstance(row.inputs, dict):
        return False
    outputs = {
        key: value for key, value in result.items()
        if key not in {id_key, "sha256", *db.REVIEW}
    }
    sha = db.digest({"kind": row.kind, "inputs": row.inputs, "outputs": outputs})
    return (
        result.get(id_key) == row.id
        and result.get("sha256") == sha
        and row.id == f"{row.kind}_{sha}"
    )


class RecoveryEpisode(BaseModel):
    episode_id: str = Field(min_length=1, max_length=160)
    source_episode_hash: str = Field(min_length=1, max_length=160)
    physical_run_ref: str = Field(min_length=1, max_length=300)
    episode_manifest_id: str | None = Field(default=None, min_length=1, max_length=100)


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
        fleet_chain = verify_fleet_event_chain(conn, deployment_id)
        if not fleet_chain.get("chain_valid"):
            from fastapi import HTTPException
            raise HTTPException(409, "Fleet rollback history is not verifiable")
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
        rollback_event = next((event for event in reversed(state.get("events", []))
                               if event.get("type") == "ROLLBACK"
                               and event.get("site") == req.site), None)
        if not rollback_event or rollback_event.get("task_family") != req.task_family:
            from fastapi import HTTPException
            raise HTTPException(409, "A verified rollback event for this site and task is required")
        try:
            rollback_at = _utc_timestamp(rollback_event["timestamp"])
        except (KeyError, TypeError, ValueError) as exc:
            from fastapi import HTTPException
            raise HTTPException(409, "Rollback event timestamp is invalid") from exc
        if rollback_at is None:
            from fastapi import HTTPException
            raise HTTPException(409, "Rollback event timestamp is invalid")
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
        certificate_row = conn.execute(
            db.records.select().where(
                db.records.c.id == req.physical_certificate_id,
                db.records.c.kind == "decision",
            )
        ).first()
        if not certificate_row or not _artifact_is_valid(certificate_row, "decision_id"):
            from fastapi import HTTPException
            raise HTTPException(409, "Physical release certificate integrity verification failed")
        if not _is_after_utc(certificate_row.created_at, rollback_at):
            from fastapi import HTTPException
            raise HTTPException(409, "Recovery certificate must be sealed after the rollback")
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
                if not _artifact_is_valid(row, "observation_id"):
                    from fastapi import HTTPException
                    raise HTTPException(409, "Certified physical observation integrity verification failed")
                persisted_refs[result.get("physical_run_ref")] = row
        if any(ref not in persisted_refs for ref in submitted_refs):
            from fastapi import HTTPException
            raise HTTPException(409, "Every recovery episode must reference a persisted physical observation in the sealed certificate")
        if any(not _is_after_utc(persisted_refs[ref].created_at, rollback_at) for ref in submitted_refs):
            from fastapi import HTTPException
            raise HTTPException(409, "Every recovery observation must be recorded after the rollback")
        production = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower() == "production"
        from .episodes import manifest_binding
        from .picking import read_board
        for episode in req.train_episodes + req.val_episodes:
            observation_row = persisted_refs[episode.physical_run_ref]
            observation = observation_row.result
            sealed_trials = [
                trial_id for trial_id, observation_id
                in (certificate.get("observations") or {}).items()
                if observation_id == observation_row.id
            ]
            if len(sealed_trials) != 1 or sealed_trials[0] != observation.get("trial_id"):
                from fastapi import HTTPException
                raise HTTPException(409, "Recovery observation is not bound to one trial in the release certificate")
            study_id = observation.get("study_id")
            study_row = conn.execute(
                db.records.select().where(
                    db.records.c.id == study_id,
                    db.records.c.kind == "picking",
                )
            ).first()
            if not study_row or not _artifact_is_valid(study_row, "study_id"):
                from fastapi import HTTPException
                raise HTTPException(409, "Recovery picking-study integrity verification failed")
            board = read_board(conn, study_id)
            candidate_trial = next(
                (trial for trial in board["trials"]
                 if trial["trial_id"] == observation.get("trial_id")),
                None,
            )
            if (
                candidate_trial is None
                or candidate_trial.get("revision") != state["candidate_revision"]
                or board["study"].get("candidate") != state["candidate_revision"]
                or board["study"].get("site") != req.site
                or board["study"].get("task_family") != req.task_family
            ):
                from fastapi import HTTPException
                raise HTTPException(409, "Recovery observations must come from the candidate revision and rolled-back stratum")
            if not episode.episode_manifest_id:
                if production:
                    from fastapi import HTTPException
                    raise HTTPException(422, "Production recovery episodes require a linked episode manifest")
                continue
            binding = manifest_binding(
                conn,
                manifest_id=episode.episode_manifest_id,
                physical_run_ref=episode.physical_run_ref,
                site=req.site,
                task_family=req.task_family,
                policy_revision=state["candidate_revision"],
                study_ref=observation.get("study_id"),
                trial_ref=observation.get("trial_id"),
            )
            manifest_row = conn.execute(
                db.records.select().where(
                    db.records.c.id == episode.episode_manifest_id,
                    db.records.c.kind == "episode_manifest",
                )
            ).first()
            manifest_recorded_at = (
                manifest_row.inputs.get("recorded_at")
                if manifest_row and isinstance(manifest_row.inputs, dict)
                else None
            )
            if (
                not manifest_row
                or not _artifact_is_valid(manifest_row, "episode_manifest_id")
                or not _is_after_utc(manifest_row.created_at, rollback_at)
                or not _is_after_utc(manifest_recorded_at, rollback_at)
                or manifest_row.inputs.get("episode_id") != episode.episode_id
                or binding.get("source_episode_sha256") != episode.source_episode_hash
                or observation.get("episode_manifest_id") != episode.episode_manifest_id
            ):
                from fastapi import HTTPException
                raise HTTPException(409, "Recovery episode lineage does not match its fresh persisted manifest")
        previous_passport = db.get(conn, state["passport_id"], "passport")
        field_frame_registered = bool(previous_passport.get("gates", {}).get("physical_certificate", {}).get("field_frame_registered"))
        if not field_frame_registered:
            from fastapi import HTTPException
            raise HTTPException(409, "The deployment has no registered site sampling frame")

        recovery_scope = hashlib.sha256(
            f"{deployment_id}\0{req.site}\0{req.task_family}\0{req.physical_certificate_id}".encode("utf-8")
        ).hexdigest()
        cycle_req = KernelCycleRequest(
            # Hash the complete recovery scope into a bounded, repeat-safe
            # identifier, even for long operator-owned site labels.
            scenario=f"fleet-recovery:{recovery_scope}",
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
