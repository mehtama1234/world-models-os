"""Append-only human Meaning Review receipts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import db
from ..config import ROOT

router = APIRouter(prefix="/reviews", tags=["reviews"])


class ReviewInput(BaseModel):
    target_type: Literal["finding", "vision", "passport"]
    target_id: str = Field(min_length=1, max_length=300)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["Accept", "Revise", "Reject"]
    reviewer_identity: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1, max_length=4000)


def _canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                   ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _target_content(req: ReviewInput, conn):
    if req.target_type == "finding":
        ledger = json.loads((ROOT / "papers/findings-ledger.json").read_text())
        entry = next((p for p in ledger["papers"] if p["paper_id"] == req.target_id), None)
        if entry is None:
            raise HTTPException(404, "Unknown finding")
        return entry
    if req.target_type == "vision":
        rel = Path(req.target_id)
        target = (ROOT / rel).resolve()
        vision = (ROOT / "vision").resolve()
        if not rel.as_posix().startswith("vision/") or vision not in target.parents or not target.is_file():
            raise HTTPException(404, "Unknown vision document")
        return target.read_text()
    artifact = db.get(conn, req.target_id, "passport")
    return artifact


@router.post("")
def create_review(req: ReviewInput):
    with db.engine.begin() as conn:
        content = _target_content(req, conn)
        actual = _canonical_hash(content)
        # Passport receipts expose their digest as the canonical content identity.
        if req.target_type == "passport" and isinstance(content, dict):
            actual = content.get("sha256") or content.get("passport_sha256") or actual
        if actual != req.content_sha256:
            raise HTTPException(409, "Content changed since review began; refresh before signing")
        prior = db.recent(conn, "meaning_review", limit=1)
        inputs = {**req.model_dump(), "previous_receipt_sha256": prior[0]["receipt_sha256"] if prior else None}
        receipt_sha = db.digest({"kind": "meaning_review", "inputs": inputs})
        return db.save(conn, "meaning_review", "review_id", inputs,
                       {"target_type": req.target_type, "target_id": req.target_id,
                        "decision": req.decision, "reviewer_identity": req.reviewer_identity,
                        "rationale": req.rationale,
                        "previous_receipt_sha256": inputs["previous_receipt_sha256"],
                        "receipt_sha256": receipt_sha,
                        "claims_allowed": False,
                        "effect": "Editorial receipt only; technical certification and source status are unchanged."})


@router.get("")
def list_reviews(limit: int = 50):
    with db.engine.connect() as conn:
        return db.recent(conn, "meaning_review", max(1, min(200, limit)))


@router.get("/verify-chain")
def verify_review_chain():
    with db.engine.connect() as conn:
        rows = conn.execute(select(db.records.c.inputs, db.records.c.result)
                            .where(db.records.c.kind == "meaning_review")
                            .order_by(db.records.c.created_at, db.records.c.id)).all()
    previous = None
    checked = []
    for inputs, result in rows:
        expected = db.digest({"kind": "meaning_review", "inputs": inputs})
        valid = (result.get("receipt_sha256") == expected
                 and inputs.get("previous_receipt_sha256") == previous)
        checked.append({"review_id": result["review_id"], "valid": valid,
                        "receipt_sha256": result.get("receipt_sha256")})
        if not valid:
            return {"chain_valid": False, "checked": checked}
        previous = expected
    return {"chain_valid": True, "checked": checked}


@router.get("/{review_id}")
def get_review(review_id: str):
    with db.engine.connect() as conn:
        return db.get(conn, review_id, "meaning_review")
