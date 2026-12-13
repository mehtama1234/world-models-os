"""DriveMoT WAM Expert-Pruning & Corruption-Robustness Deployment Gate.

Implements a deterministic pre-deployment safety gate inspired by DriveMoT
(arXiv:2612.12541, 2026) coupled with the ReCoSplat (arXiv:2603.09968, 2026)
online render-and-compare geometric verifier:

1. Verifies that training-only perception experts (e.g., DINOv3 / metric-depth
   plug-in teachers) were pruned at export with zero inference latency tax.
2. Verifies total planning latency fits inside the closed-loop control budget.
3. Verifies visual corruption retention on NavHard EPDMS meets the floor.
4. Couples directly to the ReCoSplat online render-and-compare verdict so
   runtime geometric drift blocks deployment promotion.

All outputs are deterministic, pure-Python, and explicitly marked as
non-hardware-validated drafts (`hardware_validated: False`,
`claims_allowed: False`, `review_status: "draft_awaiting_meaning_review"`).
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

SOURCE_CITATIONS = [
    "DriveMoT (arXiv:2612.12541, 2026)",
    "Cheng et al., ReCoSplat (arXiv:2603.09968, 2026)",
]
REVIEW_STATUS = "draft_awaiting_meaning_review"

DEFAULT_MIN_CORRUPTED_RETENTION_RATIO = 0.85
DEFAULT_RENDER_COMPARE_VERDICT = "PASS_ONLINE_CONSISTENCY"


def _finite_float(value: float, name: str, *, allow_zero: bool = True) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be a finite number")
    if allow_zero:
        if parsed < 0.0:
            raise ValueError(f"{name} must be non-negative")
    else:
        if parsed <= 0.0:
            raise ValueError(f"{name} must be positive")
    return parsed


def _non_empty_str(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _canonical_sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def evaluate_wam_deployment_gate(
    model_id: str,
    expert_pruned_at_export: bool,
    teacher_type: str,
    backbone_latency_ms: float,
    expert_tax_ms: float,
    control_budget_ms: float,
    navhard_epdms_clean: float,
    navhard_epdms_corrupted: float,
    min_corrupted_retention_ratio: float = DEFAULT_MIN_CORRUPTED_RETENTION_RATIO,
    render_compare_verdict: str = DEFAULT_RENDER_COMPARE_VERDICT,
) -> dict[str, Any]:
    """Evaluate the DriveMoT WAM expert-pruning and corruption-robustness gate."""
    clean_model_id = _non_empty_str(model_id, "model_id")
    if not isinstance(expert_pruned_at_export, bool):
        raise ValueError("expert_pruned_at_export must be a boolean")
    clean_teacher_type = _non_empty_str(teacher_type, "teacher_type")
    clean_rc_verdict = _non_empty_str(render_compare_verdict, "render_compare_verdict")

    backbone_ms = _finite_float(backbone_latency_ms, "backbone_latency_ms")
    tax_ms = _finite_float(expert_tax_ms, "expert_tax_ms")
    budget_ms = _finite_float(control_budget_ms, "control_budget_ms", allow_zero=False)
    epdms_clean = _finite_float(
        navhard_epdms_clean, "navhard_epdms_clean", allow_zero=False
    )
    epdms_corrupted = _finite_float(navhard_epdms_corrupted, "navhard_epdms_corrupted")
    min_retention = _finite_float(
        min_corrupted_retention_ratio,
        "min_corrupted_retention_ratio",
        allow_zero=False,
    )
    if min_retention > 1.0:
        raise ValueError("min_corrupted_retention_ratio must be <= 1.0")

    total_latency_ms = backbone_ms + tax_ms
    retention_ratio = epdms_corrupted / epdms_clean

    pruning_ok = expert_pruned_at_export is True and tax_ms == 0.0
    latency_ok = total_latency_ms <= budget_ms
    corruption_ok = retention_ratio >= min_retention
    runtime_geometry_ok = clean_rc_verdict == DEFAULT_RENDER_COMPARE_VERDICT

    breached_checks: list[str] = []
    if not pruning_ok:
        breached_checks.append("expert_pruning")
    if not latency_ok:
        breached_checks.append("control_latency_budget")
    if not corruption_ok:
        breached_checks.append("visual_corruption_retention")
    if not runtime_geometry_ok:
        breached_checks.append("runtime_geometry_consistency")

    if not pruning_ok:
        verdict = "BLOCK_UNPRUNED_EXPERT_TAX"
        fundamental_limit = "waiting_or_movement"
        recommended_action = (
            f"Block deployment of {clean_model_id}: strip the training-only "
            f"{clean_teacher_type} expert branch at export so expert_tax_ms is 0.0 "
            "before re-running the WAM deployment gate."
        )
    elif not latency_ok:
        verdict = "BLOCK_CONTROL_LATENCY_BREACH"
        fundamental_limit = "waiting_or_movement"
        recommended_action = (
            f"Block deployment of {clean_model_id}: reduce total planning latency "
            f"({round(total_latency_ms, 4)} ms) to fit within the "
            f"{round(budget_ms, 4)} ms control loop budget."
        )
    elif not corruption_ok or not runtime_geometry_ok:
        verdict = "BLOCK_CORRUPTION_OR_DRIFT"
        fundamental_limit = "feedback_or_delay"
        if not corruption_ok and not runtime_geometry_ok:
            recommended_action = (
                f"Block deployment of {clean_model_id}: NavHard corrupted retention "
                f"({round(retention_ratio, 4)}) is below {round(min_retention, 4)} "
                f"and ReCoSplat render-and-compare reported {clean_rc_verdict}; "
                "re-distill under visual corruptions and resolve online geometric drift."
            )
        elif not corruption_ok:
            recommended_action = (
                f"Block deployment of {clean_model_id}: NavHard corrupted retention "
                f"({round(retention_ratio, 4)}) is below the {round(min_retention, 4)} "
                "floor; strengthen corrupted-view distillation before export."
            )
        else:
            recommended_action = (
                f"Block deployment of {clean_model_id}: ReCoSplat render-and-compare "
                f"reported {clean_rc_verdict}; halt rollout promotion until online "
                "3D geometric consistency returns to PASS_ONLINE_CONSISTENCY."
            )
    else:
        verdict = "PASS_WAM_DEPLOYMENT_GATE"
        fundamental_limit = "none"
        recommended_action = (
            f"Candidate {clean_model_id} passed expert-pruning, control-latency, "
            "NavHard corruption-retention, and ReCoSplat runtime geometry checks; "
            "hold for human Meaning Review before promotion."
        )

    payload: dict[str, Any] = {
        "model_id": clean_model_id,
        "teacher_type": clean_teacher_type,
        "expert_pruned_at_export": expert_pruned_at_export,
        "render_compare_verdict": clean_rc_verdict,
        "total_planning_latency_ms": round(total_latency_ms, 4),
        "corrupted_retention_ratio": round(retention_ratio, 4),
        "pruning_ok": pruning_ok,
        "latency_ok": latency_ok,
        "corruption_ok": corruption_ok,
        "runtime_geometry_ok": runtime_geometry_ok,
        "verdict": verdict,
        "fundamental_limit": fundamental_limit,
        "breached_checks": breached_checks,
        "recommended_action": recommended_action,
        "metrics": {
            "backbone_latency_ms": round(backbone_ms, 4),
            "expert_tax_ms": round(tax_ms, 4),
            "control_budget_ms": round(budget_ms, 4),
            "navhard_epdms_clean": round(epdms_clean, 4),
            "navhard_epdms_corrupted": round(epdms_corrupted, 4),
            "min_corrupted_retention_ratio": round(min_retention, 4),
        },
        "source_citations": list(SOURCE_CITATIONS),
        "hardware_validated": False,
        "claims_allowed": False,
        "review_status": REVIEW_STATUS,
    }
    gate_sha256 = _canonical_sha256(payload)

    return {
        **payload,
        "gate_sha256": gate_sha256,
    }
