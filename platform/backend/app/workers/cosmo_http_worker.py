"""Standalone HTTPAdapter v2 edge worker server for CosmoSmallWAMAdapter.

Run with:
    uvicorn app.workers.cosmo_http_worker:app --host 0.0.0.0 --port 8010
"""

from __future__ import annotations

import hmac
import os
from threading import BoundedSemaphore
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app.engines.cosmo_wam_adapter import CosmoSmallWAMAdapter
from app.request_limits import MODEL_INFERENCE_BODY_LIMIT_BYTES, RequestBodyLimitMiddleware

WorkerOperation = Literal["rollout", "probe"]
EXPORTED_WORKER_OPERATIONS = frozenset({"rollout", "probe"})


class InvokeEnvelope(BaseModel):
    version: Literal[2]
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: str = Field(min_length=1)
    operation: WorkerOperation
    payload: dict[str, Any]


def _parse_bool_env(name: str, default: str = "true") -> bool:
    raw = os.getenv(name, default).strip().lower()
    return raw not in {"0", "false", "no", "off", ""}


def _default_adapter_from_env() -> CosmoSmallWAMAdapter:
    use_dino = _parse_bool_env("COSMO_USE_DINO", "true")
    ddim_steps = int(os.getenv("COSMO_DDIM_STEPS", "10"))
    checkpoint_dir = os.getenv("COSMO_CHECKPOINT_DIR") or None
    name = "Cosmo_Small_WAM" if use_dino else "Cosmo_Small_WAM_NoDINO"
    return CosmoSmallWAMAdapter(
        name=name,
        use_dino=use_dino,
        ddim_steps=ddim_steps,
        checkpoint_dir=checkpoint_dir,
    )


def create_worker_app(
    adapter: CosmoSmallWAMAdapter | None = None,
    bearer_token: str | None = None,
    previous_bearer_token: str | None = None,
    previous_token_expires_at: str | None = None,
) -> FastAPI:
    """Build a standalone FastAPI HTTPAdapter v2 worker app."""
    resolved = adapter if adapter is not None else _default_adapter_from_env()
    token = bearer_token if bearer_token is not None else os.getenv("COSMO_WORKER_TOKEN")
    previous_token = (
        previous_bearer_token
        if previous_bearer_token is not None
        else os.getenv("COSMO_WORKER_PREVIOUS_TOKEN")
    )
    previous_expiry_raw = (
        previous_token_expires_at
        if previous_token_expires_at is not None
        else os.getenv("COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT")
    )
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test", "staging", "production"}:
        raise ValueError("WORLDOS_ENVIRONMENT must be development, test, staging, or production")
    if token == "" or (token is not None and not token.isascii()):
        raise ValueError("COSMO_WORKER_TOKEN must be non-empty ASCII")
    if (previous_token is None) != (previous_expiry_raw is None):
        raise ValueError(
            "COSMO_WORKER_PREVIOUS_TOKEN and COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT must be set together"
        )
    if previous_token is not None:
        if token is None or not previous_token or not previous_token.isascii():
            raise ValueError("Previous worker token requires a current non-empty ASCII token")
        if environment == "production" and len(previous_token) < 32:
            raise ValueError("Previous worker token must contain at least 32 characters in production")
        try:
            previous_expiry = datetime.fromisoformat(previous_expiry_raw.replace("Z", "+00:00"))
        except (AttributeError, ValueError) as exc:
            raise ValueError("COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT must be ISO-8601") from exc
        if previous_expiry.tzinfo is None or previous_expiry.utcoffset() is None:
            raise ValueError("COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT must include a timezone")
        if previous_expiry > datetime.now(timezone.utc) + timedelta(hours=24):
            raise ValueError("Previous worker token overlap cannot exceed 24 hours")
    else:
        previous_expiry = None
    require_auth = os.getenv("WORLDOS_REQUIRE_WORKER_AUTH", "false").strip().lower()
    if require_auth not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ValueError("WORLDOS_REQUIRE_WORKER_AUTH must be a boolean value")
    auth_required = require_auth in {"1", "true", "yes", "on"} or environment == "production"
    if auth_required and token is None:
        raise ValueError("COSMO_WORKER_TOKEN is required when worker authentication is required")
    if environment == "production" and len(token or "") < 32:
        raise ValueError("COSMO_WORKER_TOKEN must contain at least 32 ASCII characters in production")

    worker_app = FastAPI(
        title="WorldOS Cosmo HTTPAdapter Worker",
        version="2.0.0",
    )
    invoke_slots = BoundedSemaphore(value=1)
    worker_app.state.invoke_slots = invoke_slots
    worker_app.add_middleware(RequestBodyLimitMiddleware, limits={
        "POST /invoke": MODEL_INFERENCE_BODY_LIMIT_BYTES,
    })

    @worker_app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "protocol_version": 2,
            "name": resolved.name,
            "revision": resolved.revision,
            "operations": sorted(resolved.operations & EXPORTED_WORKER_OPERATIONS),
            "checkpoint_present": resolved.has_local_checkpoint(),
            "checkpoint_loaded": resolved.checkpoint_loaded,
        }

    @worker_app.post("/invoke")
    def invoke(
        envelope: InvokeEnvelope,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        supplied = authorization or ""
        accepted_tokens = [token] if token is not None else []
        if previous_token and previous_expiry and datetime.now(timezone.utc) < previous_expiry:
            accepted_tokens.append(previous_token)
        matches = False
        if token is not None and supplied.isascii():
            for candidate in accepted_tokens:
                matches = hmac.compare_digest(supplied, f"Bearer {candidate}") | matches
        if token is not None and not matches:
            raise HTTPException(
                status_code=401,
                detail="Worker authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if envelope.revision != resolved.revision:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Revision mismatch: worker serves {resolved.revision!r}, "
                    f"request asked for {envelope.revision!r}"
                ),
            )
        if envelope.operation not in resolved.operations:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported operation: {envelope.operation}",
            )
        if not invoke_slots.acquire(blocking=False):
            raise HTTPException(
                status_code=429,
                detail="Worker is busy; retry after the active invocation completes.",
                headers={"Retry-After": "1"},
            )
        try:
            try:
                result = resolved.invoke(envelope.operation, envelope.payload)
            except (ValueError, KeyError, TypeError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            invoke_slots.release()
        return {
            "version": 2,
            "request_id": envelope.request_id,
            "revision": resolved.revision,
            "result": result,
        }

    return worker_app


app = create_worker_app()
