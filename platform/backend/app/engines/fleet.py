"""Multi-Site Progressive Fleet Rollout & Auto-Rollback Control Plane (WorldOS v4).

Enforces zero-trust cryptographic kernel-cycle verification before rollout,
progressive staged promotion (`SHADOW -> CANARY_10 -> CANARY_50 -> FLEET_100`),
live site telemetry ingestion with automatic Dream-vs-Real residual auditing,
instant per-site rollback to `incumbent_revision` + fleet halt on trigger breach,
and closed-loop auto-acquisition planning prioritizing the failing site.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import JSON, Column, Integer, String, Table, select, update
from sqlalchemy.dialects import postgresql, sqlite

from .. import db
from .acquisition import plan_acquisition
from .kernel import verify_kernel_chain
from .residuals import audit_residuals

STAGES = ("SHADOW", "CANARY_10", "CANARY_50", "FLEET_100")
MAX_LATENCY_MS = 190.0
MAX_FAILURE_RATE = 0.20
MAX_SHIELD_RATE = 0.15

DEFAULT_BASELINE_OBSERVED_PAIRS = 24
DEFAULT_ACQUISITION_BUDGET = 24

fleet_states = Table(
    "fleet_states",
    db.meta,
    Column("deployment_id", String(db.ARTIFACT_ID_CAPACITY), primary_key=True),
    Column("state_json", JSON, nullable=False),
    Column("updated_at", String(64), nullable=False),
    extend_existing=True,
)

fleet_event_index = Table(
    "fleet_event_index",
    db.meta,
    Column("deployment_id", String(db.ARTIFACT_ID_CAPACITY), primary_key=True),
    Column("sequence", Integer, primary_key=True),
    Column("event_id", String(80), nullable=False, unique=True),
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_table(conn) -> None:
    fleet_states.create(bind=conn, checkfirst=True)
    fleet_event_index.create(bind=conn, checkfirst=True)


def _upsert_state(conn, deployment_id: str, state: dict[str, Any], insert_only: bool = False) -> dict[str, Any]:
    _ensure_table(conn)
    now = _now_iso()
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    if insert_only:
        conn.execute(
            dialect.insert(fleet_states)
            .values(
                deployment_id=deployment_id,
                state_json=state,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["deployment_id"])
        )
        return get_deployment(conn, deployment_id)

    res = conn.execute(
        update(fleet_states)
        .where(fleet_states.c.deployment_id == deployment_id)
        .values(state_json=state, updated_at=now)
    )
    if res.rowcount == 0:
        conn.execute(
            dialect.insert(fleet_states).values(
                deployment_id=deployment_id,
                state_json=state,
                updated_at=now,
            )
        )
    return state


def _append_event(conn, state: dict[str, Any], event_type: str, payload: dict[str, Any]) -> None:
    """Persist an immutable event artifact and link it into the deployment projection."""
    if state.get("event_chain_version") != 1:
        legacy_events = state.get("events", [])
        state["legacy_events_unverified"] = legacy_events
        state["events"] = []
        state["event_chain_version"] = 1
        state["latest_event_id"] = None

    deployment_id = state["deployment_id"]
    event_inputs = {
        "deployment_id": deployment_id,
        "sequence": len(state["events"]) + 1,
        "previous_event_id": state.get("latest_event_id"),
    }
    event_outputs = {"type": event_type, "timestamp": _now_iso(), **payload}
    artifact = db.save(conn, "fleet_event", "event_id", event_inputs, event_outputs)
    event = {
        **event_inputs,
        **event_outputs,
        "event_id": artifact["event_id"],
        "event_sha256": artifact["sha256"],
    }
    conn.execute(
        fleet_event_index.insert().values(
            deployment_id=deployment_id,
            sequence=event_inputs["sequence"],
            event_id=artifact["event_id"],
        )
    )
    state["events"].append(event)
    state["latest_event_id"] = artifact["event_id"]


def verify_fleet_event_chain(conn, deployment_id: str) -> dict[str, Any]:
    """Verify immutable event artifacts, their sequence links, and the state projection."""
    _ensure_table(conn)
    state = get_deployment(conn, deployment_id)
    if state.get("event_chain_version") != 1:
        return {
            "deployment_id": deployment_id,
            "chain_valid": False,
            "status": "LEGACY_UNVERIFIED",
            "verified_events": 0,
            "error": "Deployment predates immutable fleet event records.",
        }

    indexed = conn.execute(
        select(fleet_event_index.c.sequence, fleet_event_index.c.event_id)
        .where(fleet_event_index.c.deployment_id == deployment_id)
        .order_by(fleet_event_index.c.sequence)
    ).all()
    projection = state.get("events", [])
    if len(indexed) != len(projection):
        return {
            "deployment_id": deployment_id,
            "chain_valid": False,
            "status": "INVALID",
            "verified_events": 0,
            "error": "Event index and mutable state projection have different lengths.",
        }

    previous_event_id = None
    for expected_sequence, (sequence, event_id) in enumerate(indexed, start=1):
        event = projection[expected_sequence - 1]
        artifact_row = conn.execute(
            select(db.records.c.inputs, db.records.c.result).where(
                db.records.c.id == event_id,
                db.records.c.kind == "fleet_event",
            )
        ).mappings().one_or_none()
        if artifact_row is None:
            return {
                "deployment_id": deployment_id,
                "chain_valid": False,
                "status": "INVALID",
                "verified_events": expected_sequence - 1,
                "error": "An indexed fleet event artifact is missing.",
            }
        inputs = artifact_row["inputs"]
        result = artifact_row["result"]
        if (
            sequence != expected_sequence
            or event_id != event.get("event_id")
            or inputs.get("deployment_id") != deployment_id
            or inputs.get("sequence") != expected_sequence
            or inputs.get("previous_event_id") != previous_event_id
            or event.get("previous_event_id") != previous_event_id
        ):
            return {
                "deployment_id": deployment_id,
                "chain_valid": False,
                "status": "INVALID",
                "verified_events": expected_sequence - 1,
                "error": "Fleet event sequence or previous-event link is invalid.",
            }

        outputs = {
            key: value
            for key, value in event.items()
            if key not in {
                "deployment_id", "sequence", "previous_event_id",
                "event_id", "event_sha256",
            }
        }
        expected_sha = db.digest({"kind": "fleet_event", "inputs": inputs, "outputs": outputs})
        expected_event = {
            "deployment_id": deployment_id,
            "sequence": expected_sequence,
            "previous_event_id": previous_event_id,
            **outputs,
            "event_id": event_id,
            "event_sha256": expected_sha,
        }
        expected_result = {**outputs, **db.REVIEW, "event_id": event_id, "sha256": expected_sha}
        if (
            event != expected_event
            or result != expected_result
            or event.get("event_sha256") != expected_sha
        ):
            return {
                "deployment_id": deployment_id,
                "chain_valid": False,
                "status": "INVALID",
                "verified_events": expected_sequence - 1,
                "error": "Fleet event content does not match its immutable artifact.",
            }
        previous_event_id = event_id

    if state.get("latest_event_id") != previous_event_id:
        return {
            "deployment_id": deployment_id,
            "chain_valid": False,
            "status": "INVALID",
            "verified_events": len(indexed),
            "error": "Latest event reference does not match the verified chain.",
        }
    legacy_event_count = len(state.get("legacy_events_unverified", []))
    return {
        "deployment_id": deployment_id,
        "chain_valid": True,
        "status": "VERIFIED_WITH_LEGACY_HISTORY" if legacy_event_count else "VERIFIED",
        "verified_events": len(indexed),
        "legacy_events_unverified": legacy_event_count,
        "latest_event_id": previous_event_id,
        "error": None,
    }


def create_deployment(
    conn,
    cycle_id: str,
    candidate_revision: str,
    incumbent_revision: str,
    sites: list[str],
    allow_shadow_if_unissued: bool = False,
) -> dict[str, Any]:
    """Create a zero-trust progressive fleet rollout anchored to a verified kernel cycle."""
    chain_check = verify_kernel_chain(conn, cycle_id)
    cycle = db.get(conn, cycle_id, "kernel_cycle")

    if not chain_check["chain_valid"]:
        raise HTTPException(
            409, "Kernel evidence chain invalid; deployment rejected"
        )

    cleaned_sites: list[str] = []
    seen: set[str] = set()
    for raw_site in sites:
        name = str(raw_site).strip()
        if name and name not in seen:
            seen.add(name)
            cleaned_sites.append(name)
    if not cleaned_sites:
        raise HTTPException(422, "At least one deployment site is required")

    passport = cycle["passport"]
    passport_status = str(passport["status"])

    if passport_status != "ISSUED":
        if not allow_shadow_if_unissued:
            raise HTTPException(
                409,
                f"Passport status is {passport_status}; only ISSUED passports may start a fleet rollout",
            )
        fleet_status = "SHADOW_LOCKED"
        actuators_locked = True
    else:
        fleet_status = "ACTIVE"
        actuators_locked = False

    site_states: dict[str, dict[str, Any]] = {}
    for site_name in cleaned_sites:
        site_states[site_name] = {
            "site": site_name,
            "stage": "SHADOW",
            "active_revision": candidate_revision,
            "status": "HEALTHY",
            "task_family": "bin_picking",
            "observed_pairs": 0,
            "failures": 0,
            "shield_intervened_count": 0,
            "total_ticks": 0,
            "primary_fault": "nominal",
            "rollback_triggers": [],
            "last_telemetry": None,
        }

    inputs = {
        "cycle_id": cycle_id,
        "candidate_revision": candidate_revision,
        "incumbent_revision": incumbent_revision,
        "sites": cleaned_sites,
        "allow_shadow_if_unissued": bool(allow_shadow_if_unissued),
    }
    initial_state: dict[str, Any] = {
        "cycle_id": cycle_id,
        "adapter": str(cycle.get("adapter") or "Cosmo_Small_WAM"),
        "chain_sha256": str(cycle["chain_sha256"]),
        "passport_id": passport.get("passport_id"),
        "passport_status": passport_status,
        "candidate_revision": candidate_revision,
        "incumbent_revision": incumbent_revision,
        "current_stage": "SHADOW",
        "fleet_status": fleet_status,
        "actuators_locked": actuators_locked,
        "sites": site_states,
        "events": [],
        "event_chain_version": 1,
        "latest_event_id": None,
        "auto_acquisition_plan": None,
    }

    saved = db.save(conn, "fleet_deployment", "deployment_id", inputs, initial_state)
    _append_event(conn, saved, "CREATE", {
        "cycle_id": cycle_id,
        "candidate_revision": candidate_revision,
        "incumbent_revision": incumbent_revision,
        "sites": cleaned_sites,
        "passport_status": passport_status,
        "fleet_status": fleet_status,
    })
    return _upsert_state(conn, saved["deployment_id"], saved, insert_only=True)


def get_deployment(conn, deployment_id: str) -> dict[str, Any]:
    """Fetch the live mutable state for a fleet deployment."""
    _ensure_table(conn)
    row = conn.scalar(
        select(fleet_states.c.state_json).where(
            fleet_states.c.deployment_id == deployment_id
        )
    )
    if row is None:
        raise HTTPException(404, f"Unknown fleet_deployment: {deployment_id}")
    return deepcopy(row)


def list_deployments(conn, limit: int = 20) -> list[dict[str, Any]]:
    """List recent fleet deployments ordered by most recently updated."""
    _ensure_table(conn)
    bounded = max(1, min(200, int(limit)))
    rows = conn.scalars(
        select(fleet_states.c.state_json)
        .order_by(fleet_states.c.updated_at.desc(), fleet_states.c.deployment_id.asc())
        .limit(bounded)
    )
    return [deepcopy(row) for row in rows]


def ingest_site_telemetry(
    conn,
    deployment_id: str,
    site: str,
    latency_ms: float,
    shield_intervened_count: int,
    total_ticks: int,
    setup_shift: float,
    dynamics_shift: float,
    horizon_steps: int,
    observed_pairs: int,
    failures: int,
    task_family: str = "bin_picking",
) -> dict[str, Any]:
    """Ingest live site telemetry, audit residuals, and auto-rollback + plan acquisition on breach."""
    state = get_deployment(conn, deployment_id)
    if site not in state["sites"]:
        raise HTTPException(
            422, f"Unknown site '{site}' for deployment {deployment_id}"
        )

    adapter = str(state.get("adapter") or "Cosmo_Small_WAM")
    audit = audit_residuals(
        adapter=adapter,
        horizon_steps=horizon_steps,
        use_dino=True,
        setup_shift=setup_shift,
        dynamics_shift=dynamics_shift,
        replan_stride=4,
    )

    shield_rate = float(shield_intervened_count) / float(max(1, total_ticks))
    failure_rate = float(failures) / float(max(1, observed_pairs))
    primary_fault = str(audit["primary_fault"])

    triggers: list[str] = []
    if float(latency_ms) > MAX_LATENCY_MS:
        triggers.append(f"latency_ms={latency_ms:.2f}>{MAX_LATENCY_MS:.2f}")
    if primary_fault != "nominal":
        triggers.append(f"primary_fault={primary_fault}")
    if shield_rate > MAX_SHIELD_RATE:
        triggers.append(f"shield_rate={shield_rate:.4f}>{MAX_SHIELD_RATE:.4f}")
    if failure_rate > MAX_FAILURE_RATE:
        triggers.append(f"failure_rate={failure_rate:.4f}>{MAX_FAILURE_RATE:.4f}")

    telemetry_snapshot = {
        "latency_ms": round(float(latency_ms), 4),
        "shield_intervened_count": int(shield_intervened_count),
        "total_ticks": int(total_ticks),
        "shield_rate": round(shield_rate, 6),
        "setup_shift": float(setup_shift),
        "dynamics_shift": float(dynamics_shift),
        "horizon_steps": int(horizon_steps),
        "observed_pairs": int(observed_pairs),
        "failures": int(failures),
        "failure_rate": round(failure_rate, 6),
        "task_family": str(task_family),
        "primary_fault": primary_fault,
        "fundamental_limit": str(audit["fundamental_limit"]),
        "fault_scores": audit["fault_scores"],
        "final_dream_vs_sim_err": audit["final_dream_vs_sim_err"],
    }

    site_state = state["sites"][site]
    site_state["task_family"] = str(task_family)
    site_state["observed_pairs"] = int(observed_pairs)
    site_state["failures"] = int(failures)
    site_state["shield_intervened_count"] = int(shield_intervened_count)
    site_state["total_ticks"] = int(total_ticks)
    site_state["primary_fault"] = primary_fault
    site_state["last_telemetry"] = telemetry_snapshot

    if triggers:
        site_state["stage"] = "ROLLED_BACK"
        site_state["active_revision"] = state["incumbent_revision"]
        site_state["status"] = "ROLLED_BACK"
        site_state["rollback_triggers"] = triggers
        state["fleet_status"] = "HALTED_ROLLBACK"

        strata: list[dict[str, Any]] = []
        shield_interventions: dict[str, int] = {}
        residual_faults: dict[str, str] = {}

        for s_name, s_data in state["sites"].items():
            s_task = str(s_data.get("task_family") or task_family)
            s_key = f"{s_name}:{s_task}"
            if s_name == site:
                s_obs = max(0, int(observed_pairs))
                s_fail = max(0, min(s_obs, int(failures)))
                if int(shield_intervened_count) > 0:
                    shield_interventions[s_key] = int(shield_intervened_count)
                if primary_fault != "nominal":
                    residual_faults[s_key] = primary_fault
                else:
                    residual_faults[s_key] = "high"
            else:
                s_obs = (
                    int(s_data["observed_pairs"])
                    if int(s_data.get("observed_pairs", 0)) > 0
                    else DEFAULT_BASELINE_OBSERVED_PAIRS
                )
                s_fail = max(0, min(s_obs, int(s_data.get("failures", 0))))
                if int(s_data.get("shield_intervened_count", 0)) > 0:
                    shield_interventions[s_key] = int(s_data["shield_intervened_count"])
                if str(s_data.get("primary_fault") or "nominal") != "nominal":
                    residual_faults[s_key] = str(s_data["primary_fault"])

            strata.append(
                {
                    "site": s_name,
                    "task_family": s_task,
                    "observed_pairs": s_obs,
                    "failures": s_fail,
                }
            )

        acquisition_inputs = {
            "deployment_id": deployment_id,
            "trigger_site": site,
            "strata": strata,
            "shield_interventions": shield_interventions,
            "residual_faults": residual_faults,
            "budget_pairs": DEFAULT_ACQUISITION_BUDGET,
        }
        acquisition_out = plan_acquisition(
            strata=strata,
            shield_interventions=shield_interventions,
            residual_faults=residual_faults,
            budget_pairs=DEFAULT_ACQUISITION_BUDGET,
        )
        acquisition_artifact = db.save(
            conn, "acquisition", "plan_id", acquisition_inputs, acquisition_out
        )
        state["auto_acquisition_plan"] = acquisition_artifact

    _append_event(
        conn,
        state,
        "ROLLBACK" if triggers else "TELEMETRY",
        {
            "site": site,
            "task_family": str(task_family),
            "stage": site_state["stage"],
            "active_revision": site_state["active_revision"],
            "latency_ms": round(float(latency_ms), 4),
            "shield_rate": round(shield_rate, 6),
            "failure_rate": round(failure_rate, 6),
            "primary_fault": primary_fault,
            "triggers": triggers,
            "fleet_status": state["fleet_status"],
            "auto_acquisition_plan_id": (
                state["auto_acquisition_plan"]["plan_id"]
                if state["auto_acquisition_plan"]
                else None
            ),
        },
    )

    return _upsert_state(conn, deployment_id, state)


def promote_deployment(conn, deployment_id: str) -> dict[str, Any]:
    """Advance all sites to the next progressive rollout stage."""
    state = get_deployment(conn, deployment_id)

    if state["actuators_locked"]:
        raise HTTPException(
            409,
            "Deployment is SHADOW_LOCKED (actuators_locked=True); cannot promote past SHADOW",
        )
    if state["fleet_status"] != "ACTIVE":
        raise HTTPException(
            409,
            f"Cannot promote deployment while fleet_status is {state['fleet_status']}",
        )
    if any(
        s["status"] == "ROLLED_BACK" or s["stage"] == "ROLLED_BACK"
        for s in state["sites"].values()
    ):
        raise HTTPException(
            409,
            "Cannot promote deployment while one or more sites are ROLLED_BACK",
        )

    previous_stage = str(state["current_stage"])
    if previous_stage == "FLEET_100":
        next_stage = "FLEET_100"
        state["fleet_status"] = "COMPLETED"
    else:
        idx = STAGES.index(previous_stage)
        next_stage = STAGES[idx + 1]
        state["current_stage"] = next_stage
        for site_state in state["sites"].values():
            site_state["stage"] = next_stage

    _append_event(
        conn,
        state,
        "PROMOTE",
        {
            "from_stage": previous_stage,
            "to_stage": next_stage,
            "fleet_status": state["fleet_status"],
        },
    )

    return _upsert_state(conn, deployment_id, state)


def resume_after_recertification(conn, deployment_id: str, site: str,
                                 task_family: str, cycle: dict[str, Any],
                                 verification: dict[str, Any],
                                 physical_episodes: dict[str, Any]) -> dict[str, Any]:
    """Append a verified, stratum-scoped recovery and re-enable only its site."""
    if not verification.get("chain_valid") or cycle.get("passport", {}).get("status") != "ISSUED":
        raise HTTPException(409, "Recovery evidence is not certified")
    state = get_deployment(conn, deployment_id)
    if state.get("fleet_status") != "HALTED_ROLLBACK":
        raise HTTPException(409, "Deployment is not halted for rollback")
    target = state.get("sites", {}).get(site)
    if not target or target.get("status") != "ROLLED_BACK":
        raise HTTPException(409, "Site is not rolled back")
    if target.get("task_family") != task_family:
        raise HTTPException(409, "Recovery stratum does not match the rolled-back task")
    receipt_inputs = {
        "deployment_id": deployment_id, "site": site, "task_family": task_family,
        "cycle_id": cycle["cycle_id"], "chain_sha256": cycle["chain_sha256"],
        "passport_id": cycle["passport"]["passport_id"],
        "verified_stages": verification["verified_stages"],
        "physical_episodes": physical_episodes,
    }
    receipt = db.save(conn, "fleet_recovery", "recovery_id", receipt_inputs,
                      {"chain_valid": True, "passport_status": "ISSUED"})
    target.update({"stage": "SHADOW", "status": "HEALTHY",
                   "active_revision": state["candidate_revision"],
                   "rollback_triggers": [], "last_recovery_id": receipt["recovery_id"]})
    state["cycle_id"] = cycle["cycle_id"]
    state["chain_sha256"] = cycle["chain_sha256"]
    state["passport_id"] = cycle["passport"]["passport_id"]
    state["passport_status"] = "ISSUED"
    state["fleet_status"] = "ACTIVE"
    state["current_stage"] = "SHADOW"
    state["auto_acquisition_plan"] = None
    _append_event(conn, state, "RECOVERY_RESUME", {
        "site": site, "task_family": task_family,
        "cycle_id": cycle["cycle_id"], "chain_sha256": cycle["chain_sha256"],
        "passport_id": cycle["passport"]["passport_id"],
        "recovery_id": receipt["recovery_id"], "resumed_stage": "SHADOW",
    })
    return _upsert_state(conn, deployment_id, state)
