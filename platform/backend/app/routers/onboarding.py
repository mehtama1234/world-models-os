"""REST endpoints for WorldOS v6 Operator Production Onboarding Preflight."""

from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import Field

from .. import db
from ..engines.onboarding import evaluate_production_preflight
from ..schemas import Contract

router = APIRouter(prefix="/onboarding", tags=["onboarding"])


class OnboardingPreflightRequest(Contract):
    oidc_issuer_url: str = Field(default="", max_length=512)
    oidc_jwks_uri: str = Field(default="", max_length=512)
    oidc_audience: str = Field(default="", max_length=256)
    reviewer_role_claim: str = Field(default="", max_length=128)
    api_image_ref: str = Field(default="", max_length=512)
    frontend_image_ref: str = Field(default="", max_length=512)
    prometheus_retention_days: int = Field(default=0, ge=0, le=3650)
    alertmanager_route_ref: str = Field(default="", max_length=256)
    gateway_host: str = Field(default="", max_length=256)
    worker_host: str = Field(default="", max_length=256)
    partner_agreement_ref: str = Field(default="", max_length=256)
    sampling_frame_ref: str = Field(default="", max_length=256)


@router.post("/preflight")
def run_preflight(req: OnboardingPreflightRequest) -> dict:
    inputs = req.model_dump()
    result = evaluate_production_preflight(inputs)
    with db.engine.begin() as conn:
        return db.save(
            conn, "onboarding_preflight", "preflight_id", inputs, result
        )


@router.get("/preflights")
def list_preflights(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "onboarding_preflight", limit=limit)
