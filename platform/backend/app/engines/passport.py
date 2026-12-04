"""Zero-trust Physical Release Passport gate evaluator."""

import hashlib
import json
from typing import Any


def _canonical_sha256(payload: dict[str, Any]) -> str:
    data = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def evaluate_passport(
    policy_revision: str,
    adapter: str,
    lineage_passed: bool,
    truthbench_certified: bool,
    proxy_inversion_detected: bool,
    shield_sla_ok: bool,
    shield_safe_stop_verified: bool,
    physical_certificate_state: str,
    field_frame_registered: bool,
    evaluation_scope: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate release gates and bind the result to its declared evaluation scope."""
    cert_state = physical_certificate_state.strip().upper()
    strata = evaluation_scope.get("site_task_strata") if isinstance(evaluation_scope, dict) else None
    if not isinstance(strata, list) or not strata or any(
        not isinstance(item, dict)
        or not isinstance(item.get("site"), str) or not item["site"].strip()
        or not isinstance(item.get("task_family"), str) or not item["task_family"].strip()
        for item in strata
    ):
        raise ValueError("evaluation_scope must include non-empty site/task strata")
    normalized_strata = sorted(
        ({**item, "site": item["site"].strip(), "task_family": item["task_family"].strip()}
         for item in strata),
        key=lambda item: (item["site"], item["task_family"]),
    )
    if len({(item["site"], item["task_family"]) for item in normalized_strata}) != len(normalized_strata):
        raise ValueError("evaluation_scope site/task strata must be distinct")
    evaluation_scope = {**evaluation_scope, "site_task_strata": normalized_strata}

    blocking_reasons: list[str] = []
    if not lineage_passed:
        blocking_reasons.append(
            "Lineage anti-leak gate failed: validation split shares source-episode lineage or manifest is unverified."
        )
    if not truthbench_certified:
        blocking_reasons.append("TruthBench 4-axis certification gate failed.")
    if not shield_sla_ok:
        blocking_reasons.append("AA203 safety shield latency SLA (<190ms p99) failed.")
    if not shield_safe_stop_verified:
        blocking_reasons.append(
            "AA203 SAFE_STOP_RECOVERY latch verification failed."
        )
    if cert_state == "HOLD":
        blocking_reasons.append("Finite physical release certificate is HOLD.")

    hard_gate_failed = bool(blocking_reasons)

    if hard_gate_failed:
        status = "BLOCKED"
        deployment_generalization = "UNKNOWN"
    elif (not field_frame_registered) or cert_state != "RELEASE":
        status = "INSUFFICIENT_FIELD_SUPPORT"
        deployment_generalization = "UNKNOWN"
        if not field_frame_registered:
            blocking_reasons.append(
                "Registered deployment field frame is absent; deployment generalization remains UNKNOWN."
            )
        if cert_state != "RELEASE":
            blocking_reasons.append(
                f"Finite physical release certificate state is {cert_state}, not RELEASE."
            )
    else:
        status = "ISSUED"
        deployment_generalization = "BOUNDED_TO_REGISTERED_FRAME"

    gates = {
        "lineage": {
            "passed": bool(lineage_passed),
            "detail": (
                "Anti-leak source-episode split and checkpoint lineage verified."
                if lineage_passed
                else "Source-episode copy leakage or unverified lineage detected."
            ),
        },
        "truthbench": {
            "passed": bool(truthbench_certified),
            "proxy_inversion_detected": bool(proxy_inversion_detected),
            "detail": (
                "4-axis TruthBench certification passed"
                + (
                    " (visual-proxy inversion flagged for audit)."
                    if proxy_inversion_detected
                    else "."
                )
                if truthbench_certified
                else "4-axis TruthBench certification not met."
            ),
        },
        "safety_shield": {
            "passed": bool(shield_sla_ok and shield_safe_stop_verified),
            "shield_sla_ok": bool(shield_sla_ok),
            "shield_safe_stop_verified": bool(shield_safe_stop_verified),
            "detail": (
                "AA203 <190ms p99 SLA and SAFE_STOP_RECOVERY latch verified."
                if (shield_sla_ok and shield_safe_stop_verified)
                else "AA203 latency SLA or SAFE_STOP_RECOVERY latch verification failed."
            ),
        },
        "physical_certificate": {
            "passed": bool(cert_state == "RELEASE" and field_frame_registered),
            "state": cert_state,
            "field_frame_registered": bool(field_frame_registered),
            "detail": (
                "Finite physical release certificate RELEASE with registered field frame."
                if (cert_state == "RELEASE" and field_frame_registered)
                else (
                    "Physical certificate HOLD blocks release."
                    if cert_state == "HOLD"
                    else "Insufficient field support: deployment sampling frame or RELEASE certificate missing (generalization UNKNOWN)."
                )
            ),
        },
    }

    canonical_summary = {
        "policy_revision": policy_revision,
        "adapter": adapter,
        "evaluation_scope": evaluation_scope,
        "scope_binding_status": "DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED",
        "status": status,
        "deployment_generalization": deployment_generalization,
        "gates": gates,
        "blocking_reasons": blocking_reasons,
    }
    passport_sha256 = _canonical_sha256(canonical_summary)

    return {
        **canonical_summary,
        "passport_sha256": passport_sha256,
    }
