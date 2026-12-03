"""Standalone HTTPAdapter v1 edge worker server for CosmoSmallWAMAdapter.

Run with:
    uvicorn app.workers.cosmo_http_worker:app --host 0.0.0.0 --port 8010
"""

from __future__ import annotations

import os
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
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


def create_worker_app(adapter: CosmoSmallWAMAdapter | None = None) -> FastAPI:
    """Build a standalone FastAPI HTTPAdapter v1 worker app."""
    resolved = adapter if adapter is not None else _default_adapter_from_env()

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
    def invoke(envelope: InvokeEnvelope) -> dict[str, Any]:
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
