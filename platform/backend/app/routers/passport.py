"""Zero-Trust Physical Release Passport API router."""

import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import db
from ..engines.passport import evaluate_passport

router = APIRouter(prefix="/passport", tags=["passport"])


class SiteTaskScope(BaseModel):
    site: str = Field(min_length=1, max_length=120)
    task_family: str = Field(min_length=1, max_length=120)


class EvaluationScope(BaseModel):
    scenario: str = Field(min_length=1, max_length=120)
    adapter_revision: str = Field(min_length=1, max_length=180)
    setup_ref: str | None = Field(default=None, min_length=1, max_length=300)
    setup_parameters: dict = Field(default_factory=dict)
    site_task_strata: list[SiteTaskScope] = Field(min_length=1, max_length=100)


class PassportIssueRequest(BaseModel):
    policy_revision: str = Field(min_length=1, max_length=160)
    adapter: str = Field(default="Cosmo_Small_WAM", min_length=1, max_length=120)
    evaluation_scope: EvaluationScope
    lineage_passed: bool = True
    truthbench_certified: bool = True
    proxy_inversion_detected: bool = False
    shield_sla_ok: bool = True
    shield_safe_stop_verified: bool = True
    physical_certificate_state: str = Field(default="RELEASE", min_length=1, max_length=40)
    field_frame_registered: bool = False


@router.post("/issue")
def issue_passport(req: PassportIssueRequest):
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test"}:
        raise HTTPException(
            409,
            "Standalone passport issuance is disabled outside development/test; caller assertions are not physical evidence.",
        )
    inputs = req.model_dump()
    result = evaluate_passport(**inputs)
    with db.engine.begin() as conn:
        return db.save(conn, "passport", "passport_id", inputs, result)


@router.get("/")
def list_passports():
    with db.engine.connect() as conn:
        return db.recent(conn, "passport")


@router.get("/{passport_id}")
def get_passport(passport_id: str):
    with db.engine.connect() as conn:
        return db.get(conn, passport_id, "passport")
