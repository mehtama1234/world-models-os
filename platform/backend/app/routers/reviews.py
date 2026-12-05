"""Append-only human Meaning Review receipts."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
import httpx
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from .. import db
from ..config import ROOT

router = APIRouter(prefix="/reviews", tags=["reviews"])


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key {key!r}")
        result[key] = value
    return result


class ReviewInput(BaseModel):
    target_type: Literal["finding", "vision", "passport"]
    target_id: str = Field(min_length=1, max_length=300)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["Accept", "Revise", "Reject"]
    reviewer_identity: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1, max_length=4000)
    qualification_policy_ref: str | None = Field(default=None, min_length=1, max_length=1000)
    qualification_policy_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    eligibility_evidence_ref: str | None = Field(default=None, min_length=1, max_length=1000)
    eligibility_evidence_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    conflict_check_ref: str | None = Field(default=None, min_length=1, max_length=1000)
    conflict_check_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    conflict_status: Literal["clear", "conflict", "unknown"] | None = None

    @model_validator(mode="after")
    def evidence_references_are_pinned(self):
        for ref_field, sha_field in (
            ("qualification_policy_ref", "qualification_policy_sha256"),
            ("eligibility_evidence_ref", "eligibility_evidence_sha256"),
            ("conflict_check_ref", "conflict_check_sha256"),
        ):
            ref = getattr(self, ref_field)
            digest = getattr(self, sha_field)
            if (ref is None) != (digest is None):
                raise ValueError(f"{ref_field} and {sha_field} must be provided together")
        return self


def _review_environment() -> str:
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test", "staging", "production"}:
        raise RuntimeError("WORLDOS_ENVIRONMENT must be development, test, staging, or production")
    return environment


def _review_auth_required() -> bool:
    environment = _review_environment()
    raw = os.getenv("WORLDOS_REQUIRE_REVIEWER_AUTH", "false").strip().lower()
    if raw not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise RuntimeError("WORLDOS_REQUIRE_REVIEWER_AUTH must be a boolean value")
    return environment == "production" or raw in {"1", "true", "yes", "on"}


def _reviewer_auth_tokens() -> dict[str, str]:
    production = _review_environment() == "production"
    raw = os.getenv("WORLDOS_REVIEWER_AUTH_TOKENS", "{}")
    try:
        tokens = json.loads(raw, object_pairs_hook=_unique_json_object)
    except (json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(
            "WORLDOS_REVIEWER_AUTH_TOKENS must be a JSON object without duplicate keys"
        ) from exc
    if not isinstance(tokens, dict) or any(
        not isinstance(identity, str) or not identity
        or not isinstance(token, str) or not token or not token.isascii()
        or (production and len(token) < 32)
        for identity, token in tokens.items()
    ):
        raise RuntimeError(
            "WORLDOS_REVIEWER_AUTH_TOKENS must map reviewer identities to non-empty ASCII tokens"
            " of at least 32 characters in production"
        )
    # A credential must identify exactly one reviewer. Reusing the API token
    # would also let the general service credential attest a human review.
    if len(set(tokens.values())) != len(tokens):
        raise RuntimeError("WORLDOS_REVIEWER_AUTH_TOKENS must use a unique token per reviewer")
    api_token = os.getenv("WORLDOS_API_TOKEN", "")
    if api_token and any(hmac.compare_digest(token, api_token) for token in tokens.values()):
        raise RuntimeError("Reviewer tokens must not reuse WORLDOS_API_TOKEN")
    return tokens


def _authenticate_reviewer(identity: str, authorization: str | None) -> None:
    if _review_environment() == "production":
        _authenticate_reviewer_oidc(identity, authorization)
        return
    try:
        tokens = _reviewer_auth_tokens()
    except RuntimeError as exc:
        raise HTTPException(503, "Reviewer authentication is not configured correctly") from exc
    if not tokens:
        raise HTTPException(503, "No authorized reviewers are configured")
    expected = tokens.get(identity)
    if expected is None:
        raise HTTPException(403, "This reviewer identity is not authorized")
    supplied = authorization or ""
    if not supplied.isascii() or not hmac.compare_digest(supplied, f"Bearer {expected}"):
        raise HTTPException(
            401,
            "Valid reviewer authentication is required",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _authenticate_reviewer_oidc(identity: str, authorization: str | None) -> None:
    """Validate a provider-issued access token through RFC 7662 introspection."""
    issuer = os.getenv("WORLDOS_REVIEWER_OIDC_ISSUER", "")
    endpoint = os.getenv("WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL", "")
    client_id = os.getenv("WORLDOS_REVIEWER_OIDC_CLIENT_ID", "")
    client_secret = os.getenv("WORLDOS_REVIEWER_OIDC_CLIENT_SECRET", "")
    audience = os.getenv("WORLDOS_REVIEWER_OIDC_AUDIENCE", "")
    required_role = os.getenv("WORLDOS_REVIEWER_OIDC_REQUIRED_ROLE", "worldos-meaning-reviewer")
    role_claim = os.getenv("WORLDOS_REVIEWER_OIDC_ROLE_CLAIM", "roles")
    if (not issuer.startswith("https://") or not endpoint.startswith("https://")
            or not client_id or not client_secret or not audience or not required_role or not role_claim):
        raise HTTPException(503, "Reviewer identity provider is not configured correctly")
    token = (authorization or "").removeprefix("Bearer ")
    if not token or token == authorization or not token.isascii():
        raise HTTPException(401, "Valid reviewer authentication is required",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        response = httpx.post(endpoint, auth=(client_id, client_secret), data={"token": token},
                              timeout=5.0, follow_redirects=False)
        response.raise_for_status()
        claims = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "Reviewer identity provider could not validate the token") from exc
    if not isinstance(claims, dict):
        raise HTTPException(503, "Reviewer identity provider returned an invalid response")
    if claims.get("active") is not True:
        raise HTTPException(401, "Reviewer token is inactive or expired",
                            headers={"WWW-Authenticate": "Bearer"})
    import time
    if (claims.get("iss") != issuer or claims.get("sub") != identity
            or not isinstance(claims.get("exp"), (int, float)) or claims["exp"] <= time.time()):
        raise HTTPException(403, "Reviewer token identity, issuer, or expiry does not match")
    aud = claims.get("aud")
    if audience not in (aud if isinstance(aud, list) else [aud]):
        raise HTTPException(403, "Reviewer token audience does not match")
    roles = claims.get(role_claim)
    if required_role not in (roles if isinstance(roles, list) else [roles]):
        raise HTTPException(403, "Reviewer token does not have the required role")


def _require_review_intake(req: ReviewInput) -> None:
    required = {
        "qualification_policy_ref": req.qualification_policy_ref,
        "qualification_policy_sha256": req.qualification_policy_sha256,
        "eligibility_evidence_ref": req.eligibility_evidence_ref,
        "eligibility_evidence_sha256": req.eligibility_evidence_sha256,
        "conflict_check_ref": req.conflict_check_ref,
        "conflict_check_sha256": req.conflict_check_sha256,
        "conflict_status": req.conflict_status,
    }
    missing = [name for name, value in required.items() if value is None]
    if missing or req.conflict_status != "clear":
        raise HTTPException(
            422,
            "Production Meaning Review requires pinned qualification and conflict-check references with conflict_status=clear",
        )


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
def create_review(
    req: ReviewInput,
    reviewer_authorization: str | None = Header(default=None, alias="X-WorldOS-Reviewer-Token"),
):
    try:
        auth_required = _review_auth_required()
        if auth_required:
            _authenticate_reviewer(req.reviewer_identity, reviewer_authorization)
            _require_review_intake(req)
    except RuntimeError as exc:
        raise HTTPException(503, "Reviewer authentication is not configured correctly") from exc
    with db.engine.begin() as conn:
        db.lock_review_chain(conn)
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
                        "qualification_policy_ref": req.qualification_policy_ref,
                        "qualification_policy_sha256": req.qualification_policy_sha256,
                        "eligibility_evidence_ref": req.eligibility_evidence_ref,
                        "eligibility_evidence_sha256": req.eligibility_evidence_sha256,
                        "conflict_check_ref": req.conflict_check_ref,
                        "conflict_check_sha256": req.conflict_check_sha256,
                        "conflict_status": req.conflict_status,
                        "qualification_evidence_status": (
                            "OPERATOR_SUPPLIED_UNVERIFIED" if req.eligibility_evidence_ref else "NOT_PROVIDED"
                        ),
                        "conflict_check_evidence_status": (
                            "OPERATOR_SUPPLIED_CLEAR_UNVERIFIED"
                            if req.conflict_check_ref and req.conflict_status == "clear"
                            else "NOT_PROVIDED"
                        ),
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
        if not isinstance(inputs, dict) or not isinstance(result, dict):
            checked.append({
                "review_id": result.get("review_id") if isinstance(result, dict) else None,
                "valid": False,
                "receipt_sha256": result.get("receipt_sha256") if isinstance(result, dict) else None,
            })
            return {"chain_valid": False, "checked": checked}
        expected = db.digest({"kind": "meaning_review", "inputs": inputs})
        output_fields = {
            "target_type", "target_id", "decision", "reviewer_identity", "rationale",
            "qualification_policy_ref", "eligibility_evidence_ref", "eligibility_evidence_sha256",
            "qualification_policy_sha256",
            "conflict_check_ref", "conflict_check_sha256", "conflict_status",
            "qualification_evidence_status", "conflict_check_evidence_status",
            "previous_receipt_sha256", "receipt_sha256", "claims_allowed", "effect",
        }
        outputs = {key: result[key] for key in output_fields if key in result}
        artifact_sha = db.digest({"kind": "meaning_review", "inputs": inputs, "outputs": outputs})
        valid = (
            result.get("receipt_sha256") == expected
            and result.get("sha256") == artifact_sha
            and result.get("review_id") == "meaning_review_" + artifact_sha
            and inputs.get("previous_receipt_sha256") == previous
        )
        checked.append({"review_id": result.get("review_id"), "valid": valid,
                        "receipt_sha256": result.get("receipt_sha256")})
        if not valid:
            return {"chain_valid": False, "checked": checked}
        previous = expected
    return {"chain_valid": True, "checked": checked}


@router.get("/{review_id}")
def get_review(review_id: str):
    with db.engine.connect() as conn:
        return db.get(conn, review_id, "meaning_review")
