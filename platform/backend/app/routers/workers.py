"""Federated HTTP worker registry and request router (WorldOS v5)."""

from __future__ import annotations

import hmac
import json
import os
import math
from threading import BoundedSemaphore
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import Literal

import httpx
from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import JSON, Column, String, Table, select
from sqlalchemy.dialects import postgresql, sqlite

from .. import db
from ..engines.adapters import HTTPAdapter, registry as local_registry
from ..engines.worker_url_policy import normalize_worker_endpoint
from ..worker_route_metrics import worker_route_metrics

router = APIRouter(prefix="/workers", tags=["workers"])
WORKER_ROUTE_MAX_IN_FLIGHT = 4
_worker_route_slots = BoundedSemaphore(WORKER_ROUTE_MAX_IN_FLIGHT)
MAX_REMOTE_ROUTE_ATTEMPTS = 2
workers = Table(
    "worker_registry", db.meta,
    Column("worker_id", String(120), primary_key=True),
    Column("state", JSON, nullable=False),
    extend_existing=True,
)

Operation = Literal["action", "rollout", "probe"]
RemoteOperation = Literal["rollout", "probe"]


class RegisterWorker(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120)
    protocol_version: Literal[2]
    adapter: str = Field(min_length=1, max_length=120)
    revision: str = Field(min_length=1, max_length=160)
    endpoint: str = Field(min_length=1, max_length=500)
    hardware: str = Field(default="edge", min_length=1, max_length=80)
    operations: list[RemoteOperation] = Field(min_length=1)
    cost_usd_per_call: float | None = Field(default=None, ge=0)

    @field_validator("endpoint")
    @classmethod
    def endpoint_must_be_allowed(cls, value):
        try:
            return normalize_worker_endpoint(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc


class Heartbeat(BaseModel):
    ready: bool = True
    queue_depth: int = Field(default=0, ge=0)
    latency_ms: float | None = Field(
        default=None,
        ge=0,
        description="Worker-reported latency; gateway observations are recorded in route receipts.",
    )


class RouteRequest(BaseModel):
    operation: Operation
    payload: dict
    adapter: str | None = None
    revision: str | None = None
    hardware: str | None = None
    max_latency_ms: float | None = Field(
        default=None,
        gt=0,
        description=(
            "Candidate filter on reported latency, not an end-to-end SLA guarantee. "
            "Candidates with unknown reported latency do not satisfy this bound."
        ),
    )
    max_cost_usd: float | None = Field(default=None, ge=0)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _worker_environment() -> str:
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test", "staging", "production"}:
        raise RuntimeError("WORLDOS_ENVIRONMENT must be development, test, staging, or production")
    return environment


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON object key: {key}")
        result[key] = value
    return result


def _worker_auth_tokens() -> dict[str, dict]:
    """Read outbound worker credentials from deployment environment, never the DB."""
    production = _worker_environment() == "production"
    raw = os.getenv("WORLDOS_WORKER_AUTH_TOKENS", "{}")
    try:
        tokens = json.loads(raw, object_pairs_hook=_unique_json_object)
    except (json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(
            "WORLDOS_WORKER_AUTH_TOKENS must be valid JSON without duplicate keys"
        ) from exc
    if not isinstance(tokens, dict):
        raise RuntimeError(
            "WORLDOS_WORKER_AUTH_TOKENS must map worker IDs to token configurations"
        )
    normalized = {}
    for worker_id, value in tokens.items():
        if not isinstance(worker_id, str) or not worker_id:
            raise RuntimeError("WORLDOS_WORKER_AUTH_TOKENS contains an invalid worker ID")
        current = value if isinstance(value, str) else (
            value.get("current") if isinstance(value, dict) else None
        )
        previous = value.get("previous") if isinstance(value, dict) else None
        if isinstance(value, dict) and set(value) != {"current", "previous"}:
            raise RuntimeError(
                "Worker token configuration must contain current and previous fields"
            )
        if not isinstance(current, str) or not current or not current.isascii():
            raise RuntimeError("Worker current token must be non-empty ASCII")
        if production and len(current) < 32:
            raise RuntimeError("Production worker tokens must contain at least 32 characters")
        normalized[worker_id] = {"current": current, "previous": None}
        if previous is not None:
            if not isinstance(previous, dict) or set(previous) != {"token", "expires_at"}:
                raise RuntimeError("Previous worker token requires token and expires_at")
            token, expires_at = previous["token"], previous["expires_at"]
            if not isinstance(token, str) or not token or not token.isascii():
                raise RuntimeError("Previous worker token must be non-empty ASCII")
            if production and len(token) < 32:
                raise RuntimeError("Production worker tokens must contain at least 32 characters")
            if not isinstance(expires_at, str):
                raise RuntimeError("Previous worker token expires_at must be an ISO-8601 string")
            try:
                expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise RuntimeError("Previous worker token expires_at is invalid") from exc
            if expiry.tzinfo is None or expiry.utcoffset() is None:
                raise RuntimeError("Previous worker token expires_at must include a timezone")
            if expiry > datetime.now(timezone.utc) + timedelta(hours=24):
                raise RuntimeError("Previous worker token overlap cannot exceed 24 hours")
            normalized[worker_id]["previous"] = {"token": token, "expires_at": expiry}
    return normalized


def _configured_worker_token(worker_id: str) -> str | None:
    try:
        credentials = _worker_auth_tokens().get(worker_id)
        return credentials["current"] if credentials else None
    except RuntimeError as exc:
        raise HTTPException(503, "Worker credential configuration is invalid") from exc


def _require_worker_token(authorization: str | None, worker_id: str) -> None:
    try:
        credentials = _worker_auth_tokens().get(worker_id)
    except RuntimeError as exc:
        raise HTTPException(503, "Worker credential configuration is invalid") from exc
    if credentials is None:
        raise HTTPException(503, f"Authentication is not configured for worker {worker_id} heartbeat")
    candidates = [credentials["current"]]
    previous = credentials["previous"]
    if previous and datetime.now(timezone.utc) < previous["expires_at"]:
        candidates.append(previous["token"])
    supplied = authorization or ""
    matches = False
    if supplied.isascii():
        for token in candidates:
            matches = hmac.compare_digest(supplied, f"Bearer {token}") | matches
    if not matches:
        raise HTTPException(
            401,
            f"Valid bearer authentication is required for worker {worker_id} heartbeat",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _worker_credentials_use_production_headers() -> bool:
    return _worker_environment() == "production"


def _worker_auth_required() -> bool:
    environment = _worker_environment()
    raw = os.getenv("WORLDOS_REQUIRE_WORKER_AUTH", "false").strip().lower()
    if raw not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise RuntimeError("WORLDOS_REQUIRE_WORKER_AUTH must be a boolean value")
    return environment == "production" or raw in {"1", "true", "yes", "on"}


def _require_token(authorization: str | None, expected: str | None, subject: str) -> None:
    production = _worker_environment() == "production"
    if (
        expected is None or not expected or not expected.isascii()
        or (production and len(expected) < 32)
    ):
        raise HTTPException(503, f"Authentication is not configured for {subject}")
    supplied = authorization or ""
    if not supplied.isascii() or not hmac.compare_digest(supplied, f"Bearer {expected}"):
        raise HTTPException(
            401,
            f"Valid bearer authentication is required for {subject}",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _ensure(conn):
    workers.create(bind=conn, checkfirst=True)


def _read(conn, worker_id):
    _ensure(conn)
    row = conn.scalar(select(workers.c.state).where(workers.c.worker_id == worker_id))
    if row is None:
        raise HTTPException(404, "Unknown worker")
    return row


def _worker_state_update_statement(worker_id):
    return (
        select(workers.c.state)
        .where(workers.c.worker_id == worker_id)
        .with_for_update()
    )


def _read_for_update(conn, worker_id):
    _ensure(conn)
    row = conn.scalar(_worker_state_update_statement(worker_id))
    if row is None:
        raise HTTPException(404, "Unknown worker")
    return row


def _put(conn, worker_id, state):
    _ensure(conn)
    dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
    conn.execute(dialect.insert(workers).values(worker_id=worker_id, state=state)
                 .on_conflict_do_update(index_elements=["worker_id"], set_={"state": state}))
    return state


def _all(conn):
    _ensure(conn)
    result = []
    for state in conn.scalars(select(workers.c.state).order_by(workers.c.worker_id)):
        if state["breaker"] == "OPEN" and state.get("breaker_opened_at"):
            opened = datetime.fromisoformat(state["breaker_opened_at"])
            if (datetime.now(timezone.utc) - opened).total_seconds() >= 30:
                state["breaker"] = "HALF_OPEN"
                _put(conn, state["worker_id"], state)
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(state["last_heartbeat"])).total_seconds()
        public_state = {k: v for k, v in state.items() if k != "auth_token"}
        public_state.setdefault("protocol_version", None)
        protocol_compatible = state.get("protocol_version") == 2
        public_state["auth_configured"] = state["worker_id"] in _worker_auth_tokens()
        auth_healthy = not _worker_auth_required() or public_state["auth_configured"]
        try:
            normalize_worker_endpoint(state["endpoint"])
            endpoint_policy_ok = True
        except (KeyError, TypeError, ValueError):
            endpoint_policy_ok = False
        result.append({**public_state, "heartbeat_age_seconds": round(max(0, age), 3),
                       "endpoint_policy_ok": endpoint_policy_ok,
                       "healthy": (protocol_compatible and age <= 30 and state["ready"]
                                   and state["breaker"] != "OPEN" and auth_healthy
                                   and endpoint_policy_ok)})
    return result


def _invoke_remote_worker(req: RouteRequest, selected: dict):
    if selected.get("protocol_version") != 2:
        raise HTTPException(503, "Worker protocol is incompatible; re-register it as HTTPAdapter v2")
    try:
        auth_required = _worker_auth_required()
    except RuntimeError as exc:
        raise HTTPException(503, "Worker authentication is not configured correctly") from exc
    worker_token = _configured_worker_token(selected["worker_id"])
    if auth_required and worker_token is None:
        raise HTTPException(503, "The selected worker has no deployment-managed token")
    adapter = HTTPAdapter(
        selected["adapter"], selected["revision"], selected["operations"],
        selected["endpoint"] + "/invoke", bearer_token=worker_token,
    )
    return adapter.invoke(req.operation, req.payload)


def _record_worker_failure(worker_id: str):
    with db.engine.begin() as conn:
        failed = _read_for_update(conn, worker_id)
        failed["failures"] += 1
        if failed["failures"] >= 3:
            failed["breaker"] = "OPEN"
            failed["breaker_opened_at"] = _now()
        _put(conn, worker_id, failed)


def _record_worker_success(worker_id: str):
    with db.engine.begin() as conn:
        remote = _read_for_update(conn, worker_id)
        remote["failures"] = 0
        remote["breaker"] = "CLOSED"
        remote["breaker_opened_at"] = None
        _put(conn, worker_id, remote)


def _estimated_route_cost(worker_attempts: list[dict]) -> float | str:
    costs = [attempt.get("estimated_cost_usd") for attempt in worker_attempts]
    if not costs or any(
        not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0
        for cost in costs
    ):
        return "UNKNOWN"
    return round(sum(costs), 8)


@router.get("")
def list_workers():
    with db.engine.connect() as conn:
        return {"registered": _all(conn), "local": [
            {"worker_id": name, "adapter": name, "revision": adapter.revision,
             "operations": sorted(adapter.operations), "hardware": "zero_gpu_cpu",
             "healthy": True, "cost_usd_per_call": None, "source": "local_kernel"}
            for name, adapter in local_registry().items()]}


@router.get("/routes")
def list_route_receipts(limit: int = Query(default=25, ge=1, le=200)):
    with db.engine.connect() as conn:
        return db.recent_with_timestamps(conn, "worker_route", limit=limit)


@router.get("/route-metrics")
def route_metrics(limit: int = Query(default=200, ge=1, le=200)):
    with db.engine.connect() as conn:
        receipts = db.recent_with_timestamps(conn, "worker_route", limit=limit)
    latencies = sorted(
        float(row["observed_route_latency_ms"])
        for row in receipts
        if row.get("observed_route_latency_ms") is not None
    )

    def percentile(fraction):
        if not latencies:
            return None
        return latencies[max(0, math.ceil(fraction * len(latencies)) - 1)]

    return {
        "window_size": limit,
        "route_count": len(receipts),
        "latency_sample_count": len(latencies),
        "route_latency_ms": {
            "p50": percentile(0.50),
            "p95": percentile(0.95),
            "p99": percentile(0.99),
            "percentile_method": "nearest_rank",
        },
        "fallback_count": sum(row.get("fallback_reason") is not None for row in receipts),
        "failed_route_count": sum(row.get("selected_worker") is None for row in receipts),
        "cost_per_1000_certified_decisions": "UNKNOWN",
        "cost_basis": "A billing basis and certified-decision denominator have not been supplied.",
        "evidence_scope": (
            "Descriptive measurements from recent persisted router receipts; "
            "not representative site evidence or billed-cost accounting."
        ),
    }


@router.post("/register")
def register_worker(
    req: RegisterWorker,
    authorization: str | None = Header(default=None),
    worker_admin_token: str | None = Header(default=None, alias="X-WorldOS-Worker-Admin-Token"),
):
    if _worker_auth_required():
        admin_credential = worker_admin_token
        if admin_credential is None and not _worker_credentials_use_production_headers():
            admin_credential = authorization
        _require_token(
            admin_credential,
            os.getenv("WORLDOS_WORKER_ADMIN_TOKEN"),
            "worker registration",
        )
        if _configured_worker_token(req.worker_id) is None:
            raise HTTPException(422, "A deployment-managed token is required for this worker")
    state = {**req.model_dump(), "last_heartbeat": _now(), "ready": False,
             "queue_depth": 0, "latency_ms": None, "failures": 0,
             "breaker": "CLOSED", "breaker_opened_at": None}
    with db.engine.begin() as conn:
        return _put(conn, req.worker_id, state)


@router.post("/{worker_id}/heartbeat")
def heartbeat(
    worker_id: str,
    req: Heartbeat,
    authorization: str | None = Header(default=None),
    worker_token: str | None = Header(default=None, alias="X-WorldOS-Worker-Token"),
):
    if _worker_auth_required():
        heartbeat_credential = worker_token
        if heartbeat_credential is None and not _worker_credentials_use_production_headers():
            heartbeat_credential = authorization
        _require_worker_token(heartbeat_credential, worker_id)
    with db.engine.begin() as conn:
        state = _read(conn, worker_id)
        state.update(req.model_dump(), last_heartbeat=_now())
        return _put(conn, worker_id, state)


@router.post("/route")
def route_request(req: RouteRequest):
    if not _worker_route_slots.acquire(blocking=False):
        worker_route_metrics.observe_route("overloaded")
        raise HTTPException(
            429,
            "Worker route capacity is full; retry the request",
            headers={"Retry-After": "1"},
        )
    try:
        return _route_request(req)
    finally:
        _worker_route_slots.release()


def _route_request(req: RouteRequest):
    with db.engine.begin() as conn:
        # Action selection is a local control-path responsibility. Remote workers
        # may process noncritical probe/rollout work, but must never enter an
        # action route even when an operator registered that capability.
        candidates = [w for w in _all(conn) if w["healthy"]
                     and req.operation != "action"
                     and req.operation in w["operations"]
                     and (not req.adapter or w["adapter"] == req.adapter)
                     and (not req.revision or w["revision"] == req.revision)
                     and (not req.hardware or w["hardware"] == req.hardware)
                     and (req.max_cost_usd is None
                          or (w["cost_usd_per_call"] is not None
                              and w["cost_usd_per_call"] <= req.max_cost_usd))
                     and (req.max_latency_ms is None
                          or (w["latency_ms"] is not None
                              and w["latency_ms"] <= req.max_latency_ms))]
        local = local_registry()
        if not req.hardware or req.hardware == "zero_gpu_cpu":
            candidates.extend({"worker_id": name, "adapter": name, "revision": adapter.revision,
                               "operations": list(adapter.operations), "hardware": "zero_gpu_cpu",
                               "healthy": True, "cost_usd_per_call": None, "queue_depth": 0,
                               "latency_ms": None, "source": "local_kernel"}
                              for name, adapter in local.items()
                              if not isinstance(adapter, HTTPAdapter)
                              and req.operation in adapter.operations
                              and (not req.adapter or name == req.adapter)
                              and (not req.revision or adapter.revision == req.revision)
                              and req.max_latency_ms is None
                              and req.max_cost_usd is None)
        no_candidates = not candidates
        if candidates:
            candidates.sort(key=lambda w: (w.get("cost_usd_per_call") is None,
                                          w.get("cost_usd_per_call") or 0,
                                          w.get("queue_depth", 0), w["worker_id"]))

    if no_candidates:
        worker_route_metrics.observe_route("no_candidate")
        raise HTTPException(503, "No healthy worker matches the pinned request")

    # Candidate discovery ends its transaction before any local model or remote worker runs.
    selected = candidates[0]
    attempted_worker = selected["worker_id"]
    attempted_workers = []
    worker_attempts = []
    fallback_reason = None
    worker_error_type = None
    route_started = perf_counter()
    result = None
    observed_worker_latency_ms = 0.0
    remote_attempt_count = 0
    local = local_registry()
    for candidate in candidates:
        is_remote = candidate.get("source") != "local_kernel"
        if is_remote and remote_attempt_count >= MAX_REMOTE_ROUTE_ATTEMPTS:
            continue
        attempted_workers.append(candidate["worker_id"])
        attempt_started = perf_counter()
        try:
            if is_remote:
                remote_attempt_count += 1
                candidate_result = _invoke_remote_worker(req, candidate)
            else:
                candidate_result = local[candidate["adapter"]].invoke(
                    req.operation, req.payload
                )
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            attempt_latency_ms = round((perf_counter() - attempt_started) * 1000, 3)
            worker_attempts.append({
                "worker_id": candidate["worker_id"],
                "observed_latency_ms": attempt_latency_ms,
                "estimated_cost_usd": candidate.get("cost_usd_per_call"),
                "error_type": type(exc).__name__,
            })
            worker_error_type = type(exc).__name__
            fallback_reason = (
                "remote_worker_request_failed" if is_remote
                else "local_worker_request_failed"
            )
            if is_remote:
                _record_worker_failure(candidate["worker_id"])
            continue

        attempt_latency_ms = round((perf_counter() - attempt_started) * 1000, 3)
        worker_attempts.append({
            "worker_id": candidate["worker_id"],
            "observed_latency_ms": attempt_latency_ms,
            "estimated_cost_usd": candidate.get("cost_usd_per_call"),
            "error_type": None,
        })
        selected = candidate
        result = candidate_result
        observed_worker_latency_ms = attempt_latency_ms
        if is_remote:
            _record_worker_success(candidate["worker_id"])
        if len(worker_attempts) > 1:
            fallback_reason = (
                "remote_worker_request_failed"
                if not is_remote and any(
                    attempt["error_type"] is not None for attempt in worker_attempts[:-1]
                )
                else "remote_worker_failover"
            )
            worker_error_type = next(
                (attempt["error_type"] for attempt in worker_attempts
                 if attempt["error_type"] is not None),
                None,
            )
        else:
            fallback_reason = None
            worker_error_type = None
        break

    inputs = {"request": req.model_dump(), "candidates": [w["worker_id"] for w in candidates]}
    if result is None:
        attempted = candidates[0]
        observed_worker_latency_ms = round(
            sum(attempt["observed_latency_ms"] for attempt in worker_attempts), 3
        )
        observed_route_latency_ms = round((perf_counter() - route_started) * 1000, 3)
        cost = attempted.get("cost_usd_per_call")
        with db.engine.begin() as conn:
            receipt = db.save(conn, "worker_route", "route_id", inputs, {
                "operation": req.operation,
                "adapter": req.adapter or attempted["adapter"],
                "attempted_worker": attempted_worker,
                "attempted_workers": attempted_workers,
                "worker_attempts": worker_attempts,
                "selected_worker": None,
                "revision": attempted["revision"],
                "hardware": attempted["hardware"],
                "latency_ms": None,
                "reported_latency_ms": None,
                "observed_worker_latency_ms": observed_worker_latency_ms,
                "observed_route_latency_ms": observed_route_latency_ms,
                "estimated_cost_usd": cost,
                "estimated_cost_usd_per_1000_calls": round(cost * 1000, 8) if cost is not None else "UNKNOWN",
                "estimated_route_cost_usd": _estimated_route_cost(worker_attempts),
                "estimated_route_cost_basis": "Sum of declared per-call estimates for attempted workers; not billed-cost accounting.",
                "cost_per_1000_certified_decisions": "UNKNOWN",
                "decision_cost_note": "Call economics are not certified-decision economics; a certified-decision denominator and billing basis are required.",
                "fallback_reason": "all_attempted_workers_failed",
                "worker_error_type": worker_error_type,
            })
            worker_route_metrics.observe_route(
                "failed",
                ["error" if attempt["error_type"] is not None else "success"
                 for attempt in worker_attempts],
                conn=conn,
            )
        return JSONResponse(
            status_code=502,
            content={"detail": {
                "message": "All attempted workers failed; no result was selected",
                "route_id": receipt["route_id"],
            }},
        )

    latency = result.get("latency_ms")
    observed_route_latency_ms = round((perf_counter() - route_started) * 1000, 3)
    cost = selected.get("cost_usd_per_call")
    with db.engine.begin() as conn:
        receipt = db.save(conn, "worker_route", "route_id", inputs, {
            "attempted_worker": attempted_worker,
            "attempted_workers": attempted_workers,
            "worker_attempts": worker_attempts,
            "operation": req.operation,
            "adapter": req.adapter or selected["adapter"],
            "selected_worker": selected["worker_id"], "revision": selected["revision"],
            "hardware": selected["hardware"], "latency_ms": latency,
            "reported_latency_ms": latency,
            "observed_worker_latency_ms": observed_worker_latency_ms,
            "observed_route_latency_ms": observed_route_latency_ms,
            "estimated_cost_usd": cost,
            "estimated_cost_usd_per_1000_calls": round(cost * 1000, 8) if cost is not None else "UNKNOWN",
            "estimated_route_cost_usd": _estimated_route_cost(worker_attempts),
            "estimated_route_cost_basis": "Sum of declared per-call estimates for attempted workers; not billed-cost accounting.",
            "cost_per_1000_certified_decisions": "UNKNOWN",
            "decision_cost_note": "Call economics are not certified-decision economics; a certified-decision denominator and billing basis are required.",
            "fallback_reason": fallback_reason,
            "worker_error_type": worker_error_type,
            "result": result,
        })
        worker_route_metrics.observe_route(
            "fallback" if len(worker_attempts) > 1 else "success",
            ["error" if attempt["error_type"] is not None else "success"
             for attempt in worker_attempts],
            conn=conn,
        )
    return receipt
