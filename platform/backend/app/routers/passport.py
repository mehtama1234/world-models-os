"""Zero-Trust Physical Release Passport API router."""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import db
from ..engines.passport import evaluate_passport

router = APIRouter(prefix="/passport", tags=["passport"])


class PassportIssueRequest(BaseModel):
    policy_revision: str = Field(min_length=1, max_length=160)
    adapter: str = Field(default="Cosmo_Small_WAM", min_length=1, max_length=120)
    lineage_passed: bool = True
    truthbench_certified: bool = True
    proxy_inversion_detected: bool = False
    shield_sla_ok: bool = True
    shield_safe_stop_verified: bool = True
    physical_certificate_state: str = Field(default="RELEASE", min_length=1, max_length=40)
    field_frame_registered: bool = False


@router.post("/issue")
def issue_passport(req: PassportIssueRequest):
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
