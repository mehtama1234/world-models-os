"""REST endpoints for Live Dream-vs-Real residual audits."""

from fastapi import APIRouter
from pydantic import Field

from .. import db
from ..engines.cosmo_wam_adapter import COSMO_REPLAN_STRIDE
from ..engines.residuals import audit_residuals
from ..schemas import Contract, Name

router = APIRouter(prefix="/residuals", tags=["residuals"])


class ResidualAuditRequest(Contract):
    adapter: Name = "Cosmo_Small_WAM"
    horizon_steps: int = Field(50, ge=1, le=200)
    use_dino: bool = True
    setup_shift: float = Field(0.0, ge=0.0, le=1.0)
    dynamics_shift: float = Field(0.0, ge=0.0, le=1.0)
    replan_stride: int = Field(COSMO_REPLAN_STRIDE, ge=1, le=32)


@router.post("/audit")
def create_audit(req: ResidualAuditRequest) -> dict:
    inputs = req.model_dump()
    result = audit_residuals(**inputs)
    with db.engine.begin() as conn:
        return db.save(conn, "residual", "audit_id", inputs, result)


@router.get("/audits")
def list_audits(limit: int = 50) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "residual", limit=max(1, min(200, limit)))
