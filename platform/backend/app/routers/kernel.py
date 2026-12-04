"""REST endpoints for the Autonomous 5-Stage World Kernel Orchestrator."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import db
from ..engines.cosmo_wam_adapter import COSMO_REPLAN_STRIDE
from ..engines.kernel import (
    DEFAULT_STRATA,
    DEFAULT_TRAIN_EPISODES,
    DEFAULT_VAL_EPISODES,
    run_kernel_cycle,
    verify_kernel_chain,
)
from .acquisition import EpisodeLineageInput, StratumInput
from .sim import workers

router = APIRouter(prefix="/kernel", tags=["kernel"])


class KernelCycleRequest(BaseModel):
    scenario: str = Field(default="cosmo_default_audit", min_length=1, max_length=120)
    adapter: str = Field(default="Cosmo_Small_WAM", min_length=1, max_length=120)
    setup_ref: str | None = Field(default=None, min_length=1, max_length=300)
    horizon_steps: int = Field(default=50, ge=1, le=200)
    use_dino: bool = True
    setup_shift: float = Field(default=0.0, ge=0.0, le=1.0)
    dynamics_shift: float = Field(default=0.0, ge=0.0, le=1.0)
    replan_stride: int = Field(default=COSMO_REPLAN_STRIDE, ge=1, le=32)
    train_episodes: list[EpisodeLineageInput] = Field(
        default_factory=lambda: [
            EpisodeLineageInput(**ep) for ep in DEFAULT_TRAIN_EPISODES
        ]
    )
    val_episodes: list[EpisodeLineageInput] = Field(
        default_factory=lambda: [
            EpisodeLineageInput(**ep) for ep in DEFAULT_VAL_EPISODES
        ]
    )
    planned_steps: int | None = Field(default=4800, ge=0)
    strata: list[StratumInput] = Field(
        default_factory=lambda: [StratumInput(**s) for s in DEFAULT_STRATA]
    )
    budget_pairs: int = Field(default=24, ge=0)
    physical_certificate_state: str = Field(default="RELEASE", min_length=1, max_length=40)
    field_frame_registered: bool = False


@router.post("/cycle")
def create_kernel_cycle(req: KernelCycleRequest) -> dict:
    with db.engine.begin() as conn:
        return run_kernel_cycle(conn, workers, req.model_dump())


@router.get("/cycles")
def list_kernel_cycles(limit: int = 50) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "kernel_cycle", limit=max(1, min(200, limit)))


@router.get("/cycles/{cycle_id}")
def get_kernel_cycle(cycle_id: str) -> dict:
    with db.engine.connect() as conn:
        return db.get(conn, cycle_id, "kernel_cycle")


@router.post("/verify-chain/{cycle_id}")
def verify_cycle_chain(cycle_id: str) -> dict:
    with db.engine.connect() as conn:
        return verify_kernel_chain(conn, cycle_id)
