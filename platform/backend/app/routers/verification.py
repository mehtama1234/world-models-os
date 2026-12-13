"""REST endpoints for Online Render-and-Compare geometric residual verification."""

from fastapi import APIRouter
from pydantic import Field

from .. import db
from ..engines.render_compare import (
    DEFAULT_KV_BUDGET_GB,
    DEFAULT_MAX_POSE_CM,
    DEFAULT_MAX_POSE_DEG,
    DEFAULT_MIN_PSNR_DB,
    DEFAULT_MIN_SSIM,
    evaluate_online_stream,
)
from ..schemas import Contract

router = APIRouter(prefix="/verification", tags=["verification"])


class RenderCompareFrame(Contract):
    frame_index: int | None = Field(default=None, ge=0)
    rendered_psnr_db: float = Field(ge=-10.0, le=100.0)
    rendered_ssim: float = Field(ge=-1.0, le=1.0)
    pose_translation_err_cm: float = Field(ge=0.0, le=10000.0)
    pose_rotation_err_deg: float = Field(ge=0.0, le=360.0)
    kv_cache_gb: float = Field(ge=0.0, le=1024.0)


class RenderCompareStreamRequest(Contract):
    frames: list[RenderCompareFrame] = Field(min_length=1, max_length=256)
    kv_budget_gb: float = Field(DEFAULT_KV_BUDGET_GB, gt=0.0, le=1024.0)
    max_pose_cm: float = Field(DEFAULT_MAX_POSE_CM, gt=0.0, le=500.0)
    min_psnr_db: float = Field(DEFAULT_MIN_PSNR_DB, ge=0.0, le=100.0)
    min_ssim: float = Field(DEFAULT_MIN_SSIM, ge=0.0, le=1.0)
    max_pose_deg: float = Field(DEFAULT_MAX_POSE_DEG, gt=0.0, le=180.0)


@router.post("/render-compare")
def verify_render_compare(req: RenderCompareStreamRequest) -> dict:
    inputs = req.model_dump()
    frames = [
        {k: v for k, v in frame.items() if v is not None}
        for frame in inputs["frames"]
    ]
    result = evaluate_online_stream(
        frames=frames,
        kv_budget_gb=req.kv_budget_gb,
        max_pose_cm=req.max_pose_cm,
        min_psnr_db=req.min_psnr_db,
        min_ssim=req.min_ssim,
        max_pose_deg=req.max_pose_deg,
    )
    with db.engine.begin() as conn:
        return db.save(conn, "render_compare", "verification_id", inputs, result)


@router.get("/render-compare")
def list_render_compare_verifications(limit: int = 50) -> list[dict]:
    with db.engine.connect() as conn:
        return db.recent(conn, "render_compare", limit=max(1, min(200, limit)))
