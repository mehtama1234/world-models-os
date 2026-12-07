"""REST endpoints for WorldOS v8 Tamper-Evident Audit Ledger."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import Field, JsonValue

from .. import db
from ..engines.audit import build_audit_chain, verify_audit_chain_bundle
from ..schemas import Contract, Name

router = APIRouter(prefix="/audit", tags=["audit"])


class AuditAppendRequest(Contract):
    actor: Name
    action: Name
    target_id: Name
    summary: Annotated[str, Field(min_length=1, max_length=1000)]
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class AuditVerifyRequest(Contract):
    bundle: dict[str, Any]
    public_key_pem: str | None = None


@router.get("/chain")
def get_audit_chain(limit: int = Query(200, ge=1, le=2000)) -> dict[str, Any]:
    with db.engine.connect() as conn:
        return build_audit_chain(conn, limit=limit)


@router.post("/append")
def append_audit_event(req: AuditAppendRequest) -> dict[str, Any]:
    inputs = req.model_dump()
    outputs = {
        "actor": req.actor,
        "action": req.action,
        "target_id": req.target_id,
        "summary": req.summary,
        "metadata": req.metadata,
    }
    with db.engine.begin() as conn:
        saved = db.save(conn, "audit_event", "event_id", inputs, outputs)
        chain = build_audit_chain(conn, limit=None)
    return {
        **saved,
        "chain_head_hash": chain["chain_head_hash"],
        "entry_count": chain["entry_count"],
    }


@router.post("/verify")
def verify_audit_bundle(req: AuditVerifyRequest) -> dict[str, Any]:
    return verify_audit_chain_bundle(req.bundle, public_key_pem=req.public_key_pem)
