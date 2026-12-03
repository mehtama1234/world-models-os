"""Standalone HTTPAdapter v1 edge worker server for CosmoSmallWAMAdapter.

Run with:
    uvicorn app.workers.cosmo_http_worker:app --host 0.0.0.0 --port 8010
"""

from __future__ import annotations

import hmac
import os
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app.engines.cosmo_wam_adapter import CosmoSmallWAMAdapter

WorkerOperation = Literal["action", "rollout", "probe"]


class InvokeEnvelope(BaseModel):
    version: Literal[1]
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
) -> FastAPI:
    """Build a standalone FastAPI HTTPAdapter v1 worker app."""
    resolved = adapter if adapter is not None else _default_adapter_from_env()
    token = bearer_token if bearer_token is not None else os.getenv("COSMO_WORKER_TOKEN")
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test", "staging", "production"}:
        raise ValueError("WORLDOS_ENVIRONMENT must be development, test, staging, or production")
    if token == "" or (token is not None and not token.isascii()):
        raise ValueError("COSMO_WORKER_TOKEN must be non-empty ASCII")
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
        version="1.0.0",
    )

    @worker_app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "name": resolved.name,
            "revision": resolved.revision,
            "operations": sorted(resolved.operations),
            "checkpoint_present": resolved.has_local_checkpoint(),
            "checkpoint_loaded": resolved.checkpoint_loaded,
        }

    @worker_app.post("/invoke")
    def invoke(
        envelope: InvokeEnvelope,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if token is not None and not hmac.compare_digest(
            authorization or "", f"Bearer {token}"
        ):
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
        try:
            result = resolved.invoke(envelope.operation, envelope.payload)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "version": 1,
            "revision": resolved.revision,
            "result": result,
        }

    return worker_app


app = create_worker_app()
