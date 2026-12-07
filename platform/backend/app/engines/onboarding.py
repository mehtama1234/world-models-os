"""Operator Production Onboarding Preflight engine for WorldOS v6.

Performs structural validation of operator-supplied production inputs across
5 preflight checks without claiming live deployment or physical verification.
"""

from __future__ import annotations

import re

PREFLIGHT_VALIDATED = "PREFLIGHT_VALIDATED_UNDEPLOYED"
MISSING_OR_INVALID = "MISSING_OR_INVALID"
READY_FOR_OPERATOR_EXECUTION = "READY_FOR_OPERATOR_EXECUTION"
INCOMPLETE_INPUTS = "INCOMPLETE_INPUTS"
EXTERNAL_GATES_NOT_RUN = "NOT_RUN"
BOUNDARY_NOTE = (
    "Structural preflight of operator-supplied configuration only; "
    "does NOT verify live OIDC, deployed containers, cross-host workers, "
    "or physical trials."
)

_DIGEST_PINNED_RE = re.compile(r"^[^@\s]+@sha256:[0-9a-f]{64}$")


def _non_empty_str(payload: dict, key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        return ""
    return value.strip()


def _is_https_url(value: str) -> bool:
    return value.startswith("https://") and len(value) > len("https://")


def _validate_digest_pinned_image(ref: str, field_name: str) -> list[str]:
    if not ref:
        return [f"{field_name} is required."]
    issues: list[str] = []
    pre_digest = ref.split("@", 1)[0]
    if ":latest" in pre_digest.lower():
        issues.append(f"{field_name} must not use mutable ':latest' tag.")
    if not _DIGEST_PINNED_RE.fullmatch(ref):
        issues.append(
            f"{field_name} must be pinned with '@sha256:' followed by 64 lowercase hex characters."
        )
    return issues


def _check_result(check_id: str, issues: list[str]) -> dict:
    return {
        "check_id": check_id,
        "status": PREFLIGHT_VALIDATED if not issues else MISSING_OR_INVALID,
        "issues": issues,
    }


def evaluate_production_preflight(payload: dict) -> dict:
    """Validate operator-supplied production preflight configuration structurally."""
    data = payload if isinstance(payload, dict) else {}

    # 1. OIDC identity
    oidc_issues: list[str] = []
    issuer = _non_empty_str(data, "oidc_issuer_url")
    jwks = _non_empty_str(data, "oidc_jwks_uri")
    audience = _non_empty_str(data, "oidc_audience")
    role_claim = _non_empty_str(data, "reviewer_role_claim")
    if not _is_https_url(issuer):
        oidc_issues.append("oidc_issuer_url must start with 'https://'.")
    if not _is_https_url(jwks):
        oidc_issues.append("oidc_jwks_uri must start with 'https://'.")
    if not audience:
        oidc_issues.append("oidc_audience must be non-empty.")
    if not role_claim:
        oidc_issues.append("reviewer_role_claim must be non-empty.")

    # 2. Digest-pinned container images
    image_issues: list[str] = []
    image_issues.extend(
        _validate_digest_pinned_image(
            _non_empty_str(data, "api_image_ref"), "api_image_ref"
        )
    )
    image_issues.extend(
        _validate_digest_pinned_image(
            _non_empty_str(data, "frontend_image_ref"), "frontend_image_ref"
        )
    )

    # 3. Telemetry retention
    telemetry_issues: list[str] = []
    retention_raw = data.get("prometheus_retention_days")
    if (
        isinstance(retention_raw, bool)
        or not isinstance(retention_raw, (int, float))
        or retention_raw < 15
    ):
        telemetry_issues.append(
            "prometheus_retention_days must be at least 15 days."
        )
    if not _non_empty_str(data, "alertmanager_route_ref"):
        telemetry_issues.append("alertmanager_route_ref must be non-empty.")

    # 4. Cross-host workers
    worker_issues: list[str] = []
    gateway_host = _non_empty_str(data, "gateway_host")
    worker_host = _non_empty_str(data, "worker_host")
    if not gateway_host:
        worker_issues.append("gateway_host must be non-empty.")
    if not worker_host:
        worker_issues.append("worker_host must be non-empty.")
    if gateway_host and worker_host and gateway_host.lower() == worker_host.lower():
        worker_issues.append(
            "gateway_host and worker_host must be distinct hosts for cross-host isolation."
        )

    # 5. Partner sampling frame
    partner_issues: list[str] = []
    if not _non_empty_str(data, "partner_agreement_ref"):
        partner_issues.append("partner_agreement_ref must be non-empty.")
    if not _non_empty_str(data, "sampling_frame_ref"):
        partner_issues.append("sampling_frame_ref must be non-empty.")

    checks = {
        "oidc_identity": _check_result("oidc_identity", oidc_issues),
        "digest_pinned_images": _check_result("digest_pinned_images", image_issues),
        "telemetry_retention": _check_result("telemetry_retention", telemetry_issues),
        "cross_host_workers": _check_result("cross_host_workers", worker_issues),
        "partner_sampling_frame": _check_result(
            "partner_sampling_frame", partner_issues
        ),
    }

    passed_count = sum(
        1 for item in checks.values() if item["status"] == PREFLIGHT_VALIDATED
    )
    all_passed = passed_count == len(checks)

    return {
        "status": READY_FOR_OPERATOR_EXECUTION if all_passed else INCOMPLETE_INPUTS,
        "checks": checks,
        "passed_checks": passed_count,
        "total_checks": len(checks),
        "live_deployment_verified": False,
        "external_gates_status": EXTERNAL_GATES_NOT_RUN,
        "claims_allowed": False,
        "boundary_note": BOUNDARY_NOTE,
    }
