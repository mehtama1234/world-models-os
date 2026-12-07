"""Cryptographically sealed Decision Dossier engine (WorldOS v5).

Synthesizes live software readiness, verified kernel-cycle and fleet-rollout
technical evidence, read-only Meaning Review status, and explicit external
validation boundaries into a content-addressed decision dossier.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from .. import db
from ..config import LEDGER
from .adapters import registry
from .fleet import get_deployment, list_deployments
from .kernel import verify_kernel_chain

DOSSIER_SCHEMA_VERSION = "worldos-decision-dossier/v1"

CANONICAL_DOSSIER_KEYS = (
    "schema_version",
    "job_label",
    "policy_revision",
    "epistemic_boundaries",
    "software_readiness",
    "technical_evidence",
    "human_meaning_review",
    "external_validation_boundary",
)

EXTERNAL_VALIDATION_GATES: list[dict[str, str]] = [
    {
        "gate_id": "oidc_identity_gateway",
        "label": "OIDC Identity Gateway & Reviewer Authentication",
        "status": "NOT_RUN",
        "required_external_input": (
            "Production OIDC issuer, RFC 7662 introspection endpoint, audience, "
            "and role-bound reviewer credentials."
        ),
    },
    {
        "gate_id": "digest_pinned_host_deployment",
        "label": "Digest-Pinned Host Deployment",
        "status": "NOT_RUN",
        "required_external_input": (
            "Immutable container image digest deployed on target production host "
            "with verified backup and restore drill."
        ),
    },
    {
        "gate_id": "production_ops_telemetry_retention",
        "label": "Production Ops Telemetry & Retention",
        "status": "NOT_RUN",
        "required_external_input": (
            "Live Prometheus/OpenTelemetry scrape retention, alerting thresholds, "
            "and incident audit logs from production hosts."
        ),
    },
    {
        "gate_id": "independent_cross_host_workers",
        "label": "Independent Cross-Host Model Workers",
        "status": "NOT_RUN",
        "required_external_input": (
            "Separate inference hosts with mTLS certificates and measured "
            "cross-network round-trip latency."
        ),
    },
    {
        "gate_id": "partner_representative_physical_trials",
        "label": "Partner-Representative Physical Robot Trials",
        "status": "NOT_RUN",
        "required_external_input": (
            "Paired physical cell episodes recorded on partner hardware under "
            "registered site sampling frames and sealed release certificates."
        ),
    },
    {
        "gate_id": "qualified_independent_human_review",
        "label": "Qualified Independent Human Meaning Review",
        "status": "NOT_RUN",
        "required_external_input": (
            "Authenticated human Meaning Review receipts with verified "
            "qualification policy, eligibility evidence, and clear conflict checks."
        ),
    },
]


def canonical_dossier_sha256(body: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 over the canonical 8-key dossier subset."""
    subset = {key: body[key] for key in CANONICAL_DOSSIER_KEYS}
    payload = json.dumps(
        subset,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _load_findings_ledger_readonly() -> dict[str, Any]:
    """Read papers/findings-ledger.json without mutating or upgrading claims."""
    raw = LEDGER.read_bytes()
    ledger = json.loads(raw)
    return {
        "review_status": str(
            ledger.get("review_status") or "draft_awaiting_meaning_review"
        ),
        "claims_allowed": bool(ledger.get("claims_allowed", False)),
        "paper_count": len(ledger.get("papers") or []),
        "ledger_sha256": hashlib.sha256(raw).hexdigest(),
    }


def _count_recent_meaning_reviews(conn) -> int:
    """Count recent Meaning Review receipts, returning 0 if none exist."""
    try:
        return len(db.recent(conn, "meaning_review", limit=50))
    except Exception:
        return 0


def build_decision_dossier(
    conn,
    *,
    cycle_id: str | None = None,
    deployment_id: str | None = None,
    job_label: str = "bin-picking-cell-default",
    policy_revision: str = "unspecified",
) -> dict[str, Any]:
    """Assemble, cryptographically hash, and persist a WorldOS Decision Dossier."""
    ledger_snapshot = _load_findings_ledger_readonly()

    # Technical Evidence: Kernel Cycle
    target_cycle_id: str | None = cycle_id
    cycle: dict[str, Any] | None = None
    if target_cycle_id is not None:
        cycle = db.get(conn, target_cycle_id, "kernel_cycle")
    else:
        recent_cycles = db.recent(conn, "kernel_cycle", limit=1)
        if recent_cycles:
            cycle = recent_cycles[0]
            target_cycle_id = str(cycle["cycle_id"])

    if target_cycle_id is not None and cycle is not None:
        chain_check = verify_kernel_chain(conn, target_cycle_id)
        summary = cycle.get("summary") or {}
        passport = cycle.get("passport") or {}
        residual = cycle.get("residual") or {}
        chain_valid: bool | None = bool(chain_check["chain_valid"])
        chain_sha256: str | None = str(
            cycle.get("chain_sha256") or chain_check.get("expected_chain_sha256")
        )
        passport_status = str(
            summary.get("passport_status") or passport.get("status") or "UNKNOWN"
        )
        deployment_generalization = str(
            summary.get("deployment_generalization")
            or passport.get("deployment_generalization")
            or "UNKNOWN"
        )
        primary_fault = str(
            summary.get("primary_fault")
            or residual.get("primary_fault")
            or "UNKNOWN"
        )
    else:
        chain_valid = None
        chain_sha256 = None
        passport_status = "NONE"
        deployment_generalization = "UNKNOWN"
        primary_fault = "UNKNOWN"

    # Technical Evidence: Fleet Deployment
    target_deployment_id: str | None = deployment_id
    deployment_state: dict[str, Any] | None = None
    if target_deployment_id is not None:
        deployment_state = get_deployment(conn, target_deployment_id)
    else:
        recent_deployments = list_deployments(conn, limit=1)
        if recent_deployments:
            target_deployment_id = str(recent_deployments[0]["deployment_id"])
            deployment_state = get_deployment(conn, target_deployment_id)

    if target_deployment_id is not None and deployment_state is not None:
        fleet_status = str(deployment_state.get("fleet_status") or "UNKNOWN")
        current_stage = str(deployment_state.get("current_stage") or "NONE")
        site_count = len(deployment_state.get("sites") or {})
    else:
        fleet_status = "NONE"
        current_stage = "NONE"
        site_count = 0

    review_receipt_count = _count_recent_meaning_reviews(conn)

    software_readiness = {
        "database_dialect": getattr(getattr(conn, "dialect", None), "name", "unknown"),
        "adapter_count": len(registry()),
        "software_readiness_is_not_field_readiness": True,
    }

    technical_evidence = {
        "cycle_id": target_cycle_id,
        "chain_valid": chain_valid,
        "chain_sha256": chain_sha256,
        "passport_status": passport_status,
        "deployment_generalization": deployment_generalization,
        "primary_fault": primary_fault,
        "deployment_id": target_deployment_id,
        "fleet_deployment_id": target_deployment_id,
        "fleet_status": fleet_status,
        "current_stage": current_stage,
        "site_count": site_count,
    }

    human_meaning_review = {
        "review_status": ledger_snapshot["review_status"],
        "claims_allowed": ledger_snapshot["claims_allowed"],
        "paper_count": ledger_snapshot["paper_count"],
        "findings_ledger_review_status": ledger_snapshot["review_status"],
        "findings_ledger_claims_allowed": ledger_snapshot["claims_allowed"],
        "findings_ledger_paper_count": ledger_snapshot["paper_count"],
        "ledger_sha256": ledger_snapshot["ledger_sha256"],
        "meaning_review_receipt_count": review_receipt_count,
        "recent_review_count": review_receipt_count,
        "latest_review_decision": None,
    }

    external_validation_boundary = deepcopy(EXTERNAL_VALIDATION_GATES)

    epistemic_boundaries = {
        "synthetic_tests_are_not_physical_validation": True,
        "chain_integrity_is_not_meaning_approval": True,
        "software_readiness_is_not_field_readiness": True,
        "assertions_authenticated": False,
    }

    body: dict[str, Any] = {
        "schema_version": DOSSIER_SCHEMA_VERSION,
        "job_label": job_label,
        "policy_revision": policy_revision,
        "epistemic_boundaries": epistemic_boundaries,
        "software_readiness": software_readiness,
        "technical_evidence": technical_evidence,
        "human_meaning_review": human_meaning_review,
        "external_validation_boundary": external_validation_boundary,
    }

    dossier_sha256 = canonical_dossier_sha256(body)
    inputs = {
        "cycle_id": target_cycle_id,
        "deployment_id": target_deployment_id,
        "job_label": job_label,
        "policy_revision": policy_revision,
    }
    return db.save(
        conn,
        "decision_dossier",
        "dossier_id",
        inputs,
        {**body, "dossier_sha256": dossier_sha256},
    )
