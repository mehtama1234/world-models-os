"""Online Render-and-Compare Geometric Residual Verifier (ReCoSplat).

Implements the closed-loop render-and-compare safety check inspired by
Cheng et al., ReCoSplat (arXiv:2603.09968, 2026): instead of trusting
open-loop predicted camera poses, compare the rendered explicit 3D Gaussian
scene expectation against the incoming physical camera frame and enforce
causal KV-cache VRAM budgets at every step.

All outputs are deterministic, pure-Python, and explicitly marked as
non-hardware-validated drafts (`hardware_validated: False`,
`claims_allowed: False`, `review_status: "draft_awaiting_meaning_review"`).
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

SOURCE_CITATION = "Cheng et al., ReCoSplat (arXiv:2603.09968, 2026)"
REVIEW_STATUS = "draft_awaiting_meaning_review"

DEFAULT_MAX_POSE_CM = 5.0
DEFAULT_MAX_POSE_DEG = 5.0
DEFAULT_MIN_PSNR_DB = 19.5
DEFAULT_MIN_SSIM = 0.70
DEFAULT_KV_BUDGET_GB = 12.0


def _finite_float(value: float, name: str, *, allow_negative: bool = False) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be a finite number")
    if not allow_negative and parsed < 0.0:
        raise ValueError(f"{name} must be non-negative")
    return parsed


def _canonical_sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def evaluate_render_and_compare_step(
    frame_index: int,
    rendered_psnr_db: float,
    rendered_ssim: float,
    pose_translation_err_cm: float,
    pose_rotation_err_deg: float,
    kv_cache_gb: float,
    kv_budget_gb: float,
    max_pose_cm: float = DEFAULT_MAX_POSE_CM,
    min_psnr_db: float = DEFAULT_MIN_PSNR_DB,
    *,
    min_ssim: float = DEFAULT_MIN_SSIM,
    max_pose_deg: float = DEFAULT_MAX_POSE_DEG,
) -> dict[str, Any]:
    """Evaluate a single causal online render-and-compare step.

    Compares rendered 3D Gaussian photometric fidelity (PSNR, SSIM), camera
    pose residuals (translation in cm, rotation in deg), and active KV-cache
    VRAM usage against deployment safety bounds.
    """
    frame_idx = int(frame_index)
    if frame_idx < 0:
        raise ValueError("frame_index must be non-negative")

    psnr = _finite_float(rendered_psnr_db, "rendered_psnr_db", allow_negative=True)
    ssim = _finite_float(rendered_ssim, "rendered_ssim", allow_negative=True)
    trans_cm = _finite_float(pose_translation_err_cm, "pose_translation_err_cm")
    rot_deg = _finite_float(pose_rotation_err_deg, "pose_rotation_err_deg")
    kv_gb = _finite_float(kv_cache_gb, "kv_cache_gb")
    budget_gb = _finite_float(kv_budget_gb, "kv_budget_gb")
    pose_cm_limit = _finite_float(max_pose_cm, "max_pose_cm")
    pose_deg_limit = _finite_float(max_pose_deg, "max_pose_deg")
    psnr_limit = _finite_float(min_psnr_db, "min_psnr_db")
    ssim_limit = _finite_float(min_ssim, "min_ssim")

    if budget_gb <= 0.0:
        raise ValueError("kv_budget_gb must be positive")
    if pose_cm_limit <= 0.0:
        raise ValueError("max_pose_cm must be positive")
    if pose_deg_limit <= 0.0:
        raise ValueError("max_pose_deg must be positive")

    psnr_ok = psnr >= psnr_limit
    ssim_ok = ssim >= ssim_limit
    photometric_ok = psnr_ok and ssim_ok

    translation_ok = trans_cm <= pose_cm_limit
    rotation_ok = rot_deg <= pose_deg_limit
    pose_ok = translation_ok and rotation_ok

    memory_ok = kv_gb <= budget_gb

    breached_checks: list[str] = []
    if not psnr_ok:
        breached_checks.append("photometric_psnr")
    if not ssim_ok:
        breached_checks.append("photometric_ssim")
    if not translation_ok:
        breached_checks.append("pose_translation")
    if not rotation_ok:
        breached_checks.append("pose_rotation")
    if not memory_ok:
        breached_checks.append("kv_memory_budget")

    # Normalized deterministic drift score in [0.0, 1.0].
    psnr_deficit = min(1.0, max(0.0, (psnr_limit - psnr) / 10.0))
    ssim_deficit = min(1.0, max(0.0, (ssim_limit - ssim) / max(ssim_limit, 0.1)))
    trans_ratio = min(1.0, trans_cm / (2.0 * pose_cm_limit))
    rot_ratio = min(1.0, rot_deg / (2.0 * pose_deg_limit))
    drift_score = round(
        min(
            1.0,
            max(
                0.0,
                0.35 * psnr_deficit
                + 0.15 * ssim_deficit
                + 0.35 * trans_ratio
                + 0.15 * rot_ratio,
            ),
        ),
        4,
    )

    if not (photometric_ok and pose_ok):
        verdict = "DRIFT_HALT_ROLLOUT"
        fundamental_limit = "feedback_or_delay"
        if not memory_ok:
            recommended_action = (
                "Halt open-loop rollout, trigger render-and-compare relocalization "
                "against the incoming physical camera frame, and evict stale KV-cache "
                "chunks to restore VRAM within budget."
            )
        else:
            recommended_action = (
                "Halt open-loop rollout and trigger render-and-compare relocalization "
                "against the incoming physical camera frame to re-anchor the explicit "
                "3D Gaussian scene."
            )
    elif not memory_ok:
        verdict = "VRAM_BUDGET_BREACH"
        fundamental_limit = "boundary_constraint"
        recommended_action = (
            "Trigger causal KV-cache chunk eviction and sliding-window compaction "
            "to keep online 3D Gaussian reconstruction within the VRAM budget."
        )
    else:
        verdict = "PASS_ONLINE_CONSISTENCY"
        fundamental_limit = "none"
        recommended_action = (
            "Continue closed-loop online rollout with anytime 3D Gaussian "
            "render-and-compare monitoring."
        )

    return {
        "frame_index": frame_idx,
        "photometric_ok": photometric_ok,
        "pose_ok": pose_ok,
        "memory_ok": memory_ok,
        "drift_score": drift_score,
        "verdict": verdict,
        "fundamental_limit": fundamental_limit,
        "breached_checks": breached_checks,
        "recommended_action": recommended_action,
        "metrics": {
            "rendered_psnr_db": round(psnr, 4),
            "rendered_ssim": round(ssim, 4),
            "pose_translation_err_cm": round(trans_cm, 4),
            "pose_rotation_err_deg": round(rot_deg, 4),
            "kv_cache_gb": round(kv_gb, 4),
            "kv_budget_gb": round(budget_gb, 4),
        },
        "thresholds": {
            "max_pose_cm": round(pose_cm_limit, 4),
            "max_pose_deg": round(pose_deg_limit, 4),
            "min_psnr_db": round(psnr_limit, 4),
            "min_ssim": round(ssim_limit, 4),
            "kv_budget_gb": round(budget_gb, 4),
        },
        "source_citation": SOURCE_CITATION,
        "hardware_validated": False,
        "claims_allowed": False,
        "review_status": REVIEW_STATUS,
    }


def evaluate_online_stream(
    frames: list[dict[str, Any]],
    kv_budget_gb: float = DEFAULT_KV_BUDGET_GB,
    *,
    max_pose_cm: float = DEFAULT_MAX_POSE_CM,
    min_psnr_db: float = DEFAULT_MIN_PSNR_DB,
    min_ssim: float = DEFAULT_MIN_SSIM,
    max_pose_deg: float = DEFAULT_MAX_POSE_DEG,
) -> dict[str, Any]:
    """Run causal step-by-step render-and-compare verification across a frame stream."""
    budget_gb = _finite_float(kv_budget_gb, "kv_budget_gb")
    if budget_gb <= 0.0:
        raise ValueError("kv_budget_gb must be positive")

    steps: list[dict[str, Any]] = []
    anytime_renderable_steps = 0
    stream_halted = False
    first_drift_frame: int | None = None
    first_vram_breach_frame: int | None = None
    peak_kv_gb = 0.0
    max_drift_score = 0.0

    for idx, frame in enumerate(frames):
        frame_index = int(frame.get("frame_index", idx))
        step_result = evaluate_render_and_compare_step(
            frame_index=frame_index,
            rendered_psnr_db=frame["rendered_psnr_db"],
            rendered_ssim=frame["rendered_ssim"],
            pose_translation_err_cm=frame["pose_translation_err_cm"],
            pose_rotation_err_deg=frame["pose_rotation_err_deg"],
            kv_cache_gb=frame["kv_cache_gb"],
            kv_budget_gb=budget_gb,
            max_pose_cm=max_pose_cm,
            min_psnr_db=min_psnr_db,
            min_ssim=min_ssim,
            max_pose_deg=max_pose_deg,
        )
        steps.append(step_result)

        peak_kv_gb = max(peak_kv_gb, step_result["metrics"]["kv_cache_gb"])
        max_drift_score = max(max_drift_score, step_result["drift_score"])

        if step_result["verdict"] == "PASS_ONLINE_CONSISTENCY" and not stream_halted:
            anytime_renderable_steps += 1
        else:
            stream_halted = True

        if step_result["verdict"] == "DRIFT_HALT_ROLLOUT" and first_drift_frame is None:
            first_drift_frame = frame_index
        if (
            step_result["verdict"] == "VRAM_BUDGET_BREACH"
            and first_vram_breach_frame is None
        ):
            first_vram_breach_frame = frame_index

    if first_drift_frame is not None:
        stream_verdict = "DRIFT_HALT_ROLLOUT"
    elif first_vram_breach_frame is not None:
        stream_verdict = "VRAM_BUDGET_BREACH"
    else:
        stream_verdict = "PASS_ONLINE_CONSISTENCY"

    summary_payload = {
        "total_frames": len(steps),
        "anytime_renderable_steps": anytime_renderable_steps,
        "first_drift_frame": first_drift_frame,
        "first_vram_breach_frame": first_vram_breach_frame,
        "peak_kv_gb": round(peak_kv_gb, 4),
        "max_drift_score": round(max_drift_score, 4),
        "kv_budget_gb": round(budget_gb, 4),
        "stream_verdict": stream_verdict,
        "steps": steps,
        "source_citation": SOURCE_CITATION,
        "hardware_validated": False,
        "claims_allowed": False,
        "review_status": REVIEW_STATUS,
    }
    summary_sha256 = _canonical_sha256(summary_payload)

    return {
        **summary_payload,
        "summary_sha256": summary_sha256,
    }
