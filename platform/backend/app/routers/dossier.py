"""REST endpoints for WorldOS Decision Dossiers."""

from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import Field

from .. import db
from ..engines.dossier import build_decision_dossier
from ..schemas import Contract

router = APIRouter(prefix="/dossier", tags=["dossier"])


class DossierBuildRequest(Contract):
    cycle_id: str | None = Field(default=None, min_length=1, max_length=160)
    deployment_id: str | None = Field(default=None, min_length=1, max_length=160)
    job_label: str = Field(
        default="bin-picking-cell-default", min_length=1, max_length=120
    )
    policy_revision: str = Field(default="unspecified", min_length=1, max_length=120)


@router.post("/build")
def build_dossier(req: DossierBuildRequest) -> dict:
    with db.engine.begin() as conn:
        return build_decision_dossier(
            conn,
            cycle_id=req.cycle_id,
            deployment_id=req.deployment_id,
            job_label=req.job_label,
            policy_revision=req.policy_revision,
        )


@router.get("/")
def list_dossiers(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "decision_dossier", limit=limit)


@router.get("/{dossier_id}")
def get_dossier(dossier_id: str) -> dict:
    with db.engine.connect() as conn:
        return db.get(conn, dossier_id, "decision_dossier")
