"""Tests for WorldOS v8 Track 2: Tamper-Evident Hash-Chained & Ed25519 Signed Audit Ledger."""

from __future__ import annotations

import base64
import copy
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

from app import db
from app.engines.audit import (
    AUDIT_SCHEMA_VERSION,
    EPISTEMIC_NOTE,
    GENESIS_HASH,
    SIGNATURE_ALG_ED25519,
    build_audit_chain,
    canonical_json_bytes,
    compute_entry_hash,
    generate_ed25519_keypair,
    sign_audit_chain_bundle,
    verify_audit_chain_bundle,
)
from app.routers import audit as audit_router


@pytest.fixture
def audit_api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "audit.db"))
    monkeypatch.setattr(db, "engine", engine)
    db.meta.create_all(engine)

    test_app = FastAPI()
    test_app.include_router(audit_router.router, prefix="/api/v1")

    with TestClient(test_app, base_url="http://testserver/api/v1/") as client:
        yield client
    engine.dispose()


def _seed_events(client: TestClient) -> list[dict]:
    events = [
        {
            "actor": "reviewer-alice",
            "action": "meaning_review_started",
            "target_id": "dossier_001",
            "summary": "Opened Meaning Review for cell-alpha deployment candidate.",
            "metadata": {"site": "cell-alpha", "step": 1},
        },
        {
            "actor": "safety-officer-bob",
            "action": "gate_check_recorded",
            "target_id": "dossier_001",
            "summary": "Recorded 4-axis benchmark verification receipt.",
            "metadata": {"site": "cell-alpha", "step": 2},
        },
        {
            "actor": "release-lead-carol",
            "action": "promotion_hold",
            "target_id": "dossier_001",
            "summary": "Held release pending offline audit chain verification.",
            "metadata": {"site": "cell-alpha", "step": 3},
        },
    ]
    saved = []
    for payload in events:
        resp = client.post("/audit/append", json=payload)
        assert resp.status_code == 200, resp.text
        saved.append(resp.json())
    return saved


def test_empty_chain_is_intact_and_deterministic(audit_api: TestClient) -> None:
    resp = audit_api.get("/audit/chain")
    assert resp.status_code == 200, resp.text
    bundle = resp.json()

    assert bundle["schema_version"] == AUDIT_SCHEMA_VERSION
    assert bundle["genesis_hash"] == GENESIS_HASH
    assert bundle["chain_head_hash"] == GENESIS_HASH
    assert bundle["entry_count"] == 0
    assert bundle["entries"] == []
    assert bundle["integrity_status"] == "INTACT"
    assert bundle["claims_allowed"] is False
    assert bundle["epistemic_note"] == EPISTEMIC_NOTE

    verdict = verify_audit_chain_bundle(bundle)
    assert verdict == {
        "valid": True,
        "checked_entries": 0,
        "chain_head_hash": GENESIS_HASH,
        "first_broken_seq": None,
        "signature_verified": None,
        "error": None,
    }


def test_append_chain_build_and_verify_endpoints(audit_api: TestClient) -> None:
    saved = _seed_events(audit_api)

    # Every appended event updates the chain head hash and keeps claims_allowed=False.
    heads = [item["chain_head_hash"] for item in saved]
    assert len(set(heads)) == 3
    for idx, item in enumerate(saved, start=1):
        assert item["event_id"].startswith("audit_event_")
        assert item["claims_allowed"] is False
        assert item["review_status"] == "draft_awaiting_meaning_review"
        assert item["entry_count"] == idx
        assert re.fullmatch(r"[0-9a-f]{64}", item["chain_head_hash"])

    chain_resp = audit_api.get("/audit/chain?limit=50")
    assert chain_resp.status_code == 200, chain_resp.text
    bundle = chain_resp.json()

    assert bundle["schema_version"] == AUDIT_SCHEMA_VERSION
    assert bundle["genesis_hash"] == GENESIS_HASH
    assert bundle["entry_count"] == 3
    assert len(bundle["entries"]) == 3
    assert bundle["chain_head_hash"] == saved[-1]["chain_head_hash"]
    assert bundle["integrity_status"] == "INTACT"
    assert bundle["claims_allowed"] is False

    # Verify linkage explicitly
    expected_prev = GENESIS_HASH
    for idx, entry in enumerate(bundle["entries"], start=1):
        assert entry["seq"] == idx
        assert entry["prev_hash"] == expected_prev
        assert entry["kind"] == "audit_event"
        assert entry["entry_hash"] == compute_entry_hash(
            seq=entry["seq"],
            prev_hash=entry["prev_hash"],
            kind=entry["kind"],
            artifact_id=entry["artifact_id"],
            payload_sha256=entry["payload_sha256"],
        )
        expected_prev = entry["entry_hash"]
    assert expected_prev == bundle["chain_head_hash"]

    # Determinism check via direct engine call
    with db.engine.connect() as conn:
        direct_1 = build_audit_chain(conn, limit=50)
        direct_2 = build_audit_chain(conn, limit=50)
    assert direct_1 == direct_2 == bundle

    # Verify via POST /audit/verify
    verify_resp = audit_api.post("/audit/verify", json={"bundle": bundle})
    assert verify_resp.status_code == 200, verify_resp.text
    verdict = verify_resp.json()
    assert verdict["valid"] is True
    assert verdict["checked_entries"] == 3
    assert verdict["chain_head_hash"] == bundle["chain_head_hash"]
    assert verdict["first_broken_seq"] is None
    assert verdict["signature_verified"] is None
    assert verdict["error"] is None


def test_single_byte_tampering_detected(audit_api: TestClient) -> None:
    _seed_events(audit_api)
    bundle = audit_api.get("/audit/chain").json()

    # Flip a single hex character in entry 2's payload_sha256
    tampered = copy.deepcopy(bundle)
    orig = tampered["entries"][1]["payload_sha256"]
    flipped_char = "0" if orig[-1] != "0" else "1"
    tampered["entries"][1]["payload_sha256"] = orig[:-1] + flipped_char

    resp = audit_api.post("/audit/verify", json={"bundle": tampered})
    assert resp.status_code == 200
    verdict = resp.json()
    assert verdict["valid"] is False
    assert verdict["first_broken_seq"] == 2
    assert verdict["error"] is not None
    assert "entry_hash mismatch" in verdict["error"]


def test_entry_deletion_and_reordering_detected(audit_api: TestClient) -> None:
    _seed_events(audit_api)
    bundle = audit_api.get("/audit/chain").json()

    # Middle deletion (remove seq 2)
    mid_deleted = copy.deepcopy(bundle)
    del mid_deleted["entries"][1]
    verdict_mid = verify_audit_chain_bundle(mid_deleted)
    assert verdict_mid["valid"] is False
    assert verdict_mid["first_broken_seq"] == 2

    # Tail deletion (remove seq 3 without updating entry_count / chain_head_hash)
    tail_deleted = copy.deepcopy(bundle)
    del tail_deleted["entries"][-1]
    verdict_tail = verify_audit_chain_bundle(tail_deleted)
    assert verdict_tail["valid"] is False
    assert "entry_count mismatch" in (verdict_tail["error"] or "")

    # Tail deletion even if attacker also updates entry_count (caught by chain_head_hash)
    tail_deleted["entry_count"] = len(tail_deleted["entries"])
    verdict_tail_head = verify_audit_chain_bundle(tail_deleted)
    assert verdict_tail_head["valid"] is False
    assert "chain_head_hash" in (verdict_tail_head["error"] or "")

    # Reordering (swap entry 1 and entry 2)
    reordered = copy.deepcopy(bundle)
    reordered["entries"][0], reordered["entries"][1] = (
        reordered["entries"][1],
        reordered["entries"][0],
    )
    verdict_reordered = verify_audit_chain_bundle(reordered)
    assert verdict_reordered["valid"] is False
    assert verdict_reordered["first_broken_seq"] == 1


def test_ed25519_signing_verification_and_forged_rejection(audit_api: TestClient) -> None:
    _seed_events(audit_api)
    bundle = audit_api.get("/audit/chain").json()

    priv_pem, pub_pem = generate_ed25519_keypair()
    _, wrong_pub_pem = generate_ed25519_keypair()

    signed = sign_audit_chain_bundle(bundle, priv_pem)
    assert signed["signature_alg"] == SIGNATURE_ALG_ED25519
    assert isinstance(signed["signature_b64"], str) and len(signed["signature_b64"]) > 20
    # Original bundle was not mutated
    assert "signature_b64" not in bundle

    # Verify via POST /audit/verify with matching public key
    ok_resp = audit_api.post(
        "/audit/verify",
        json={"bundle": signed, "public_key_pem": pub_pem},
    )
    assert ok_resp.status_code == 200
    ok_verdict = ok_resp.json()
    assert ok_verdict["valid"] is True
    assert ok_verdict["signature_verified"] is True
    assert ok_verdict["checked_entries"] == 3
    assert ok_verdict["error"] is None

    # Forged signature (flip one byte of the decoded signature)
    forged = copy.deepcopy(signed)
    raw_sig = bytearray(base64.b64decode(forged["signature_b64"]))
    raw_sig[0] ^= 0xFF
    forged["signature_b64"] = base64.b64encode(bytes(raw_sig)).decode("ascii")

    forged_resp = audit_api.post(
        "/audit/verify",
        json={"bundle": forged, "public_key_pem": pub_pem},
    )
    assert forged_resp.status_code == 200
    forged_verdict = forged_resp.json()
    assert forged_verdict["valid"] is False
    assert forged_verdict["signature_verified"] is False
    assert forged_verdict["error"] is not None

    # Wrong public key must fail verification
    wrong_key_verdict = verify_audit_chain_bundle(signed, public_key_pem=wrong_pub_pem)
    assert wrong_key_verdict["valid"] is False
    assert wrong_key_verdict["signature_verified"] is False

    # Metadata tamper after signing (even without breaking entry hashes) fails signature check
    meta_tampered = copy.deepcopy(signed)
    meta_tampered["epistemic_note"] = "Altered note after signing."
    meta_verdict = verify_audit_chain_bundle(meta_tampered, public_key_pem=pub_pem)
    assert meta_verdict["valid"] is False
    assert meta_verdict["signature_verified"] is False

    # canonical_json_bytes determinism check
    assert canonical_json_bytes({"b": 1, "a": 2}) == b'{"a":2,"b":1}'
