"""Explicit endpoint for the optional, checkpoint-backed PyTorch inference path."""

import os
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..engines.torch_cosmo_bridge import TorchCosmoSmallWAMBridge

router = APIRouter(prefix="/torch", tags=["optional-pytorch"])
RGBChannel = Annotated[int, Field(ge=0, le=255)]
_bridge = (
    TorchCosmoSmallWAMBridge(
        os.environ["COSMO_CHECKPOINT_DIR"],
        device=os.getenv("COSMO_DEVICE", "auto"),
        ddim_steps=int(os.getenv("COSMO_DDIM_STEPS", "10")),
    )
    if os.getenv("COSMO_CHECKPOINT_DIR")
    else None
)
_inference_slots = BoundedSemaphore(value=1)


class TorchActionRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=500)
    frames: list[list[list[tuple[RGBChannel, RGBChannel, RGBChannel]]]]
    past_actions: list[list[Annotated[float, Field(allow_inf_nan=False)]]]
    state: list[Annotated[float, Field(allow_inf_nan=False)]]
    seed: int = Field(default=0, ge=0, le=2**32 - 1)


class TorchActionResponse(BaseModel):
    actions: list[list[float]]
    latency_ms: float
    revision: str
    checkpoint_sha256: str
    checkpoint_backed: bool
    device: str
    physical_actuation_allowed: Literal[False]
    safety_gate_status: Literal["NOT_APPLIED"]
    field_validation_status: Literal["NOT_ESTABLISHED"]


@router.post("/action", response_model=TorchActionResponse)
def torch_action(req: TorchActionRequest):
    if _bridge is None:
        raise HTTPException(
            503,
            "Optional PyTorch inference is disabled. Set COSMO_CHECKPOINT_DIR to an exported checkpoint directory.",
        )
    if not _inference_slots.acquire(blocking=False):
        raise HTTPException(
            429,
            "Optional PyTorch inference is busy; retry after the active action completes.",
            headers={"Retry-After": "1"},
        )
    try:
        return {
            **_bridge.invoke("action", req.model_dump()),
            "physical_actuation_allowed": False,
            "safety_gate_status": "NOT_APPLIED",
            "field_validation_status": "NOT_ESTABLISHED",
        }
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    finally:
        _inference_slots.release()
