#!/usr/bin/env python3
"""Prepare and verify a separately signed review of an economics retention record."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

import retention
import verify_packet

NAMESPACE = "worldos-economics-retention-review-v1"
MAX_ASSERTION_BYTES = verify_packet.MAX_REVIEW_BYTES


def _timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise retention.RetentionError(f"{label} must be a UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise retention.RetentionError(f"{label} must be a UTC timestamp ending in Z") from exc
    if parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise retention.RetentionError(f"{label} must be UTC")
    return parsed


def _canonical(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def prepare_assertion(record_path: Path, report_path: Path, *, reviewer_principal: str,
                      outcome: str, review_note: str, reviewed_utc: str) -> bytes:
    record_raw = retention._read_regular(record_path, "retention record", retention.MAX_RECORD_BYTES)
    report_raw = retention._read_regular(report_path, "retention verification report", MAX_ASSERTION_BYTES)
    record = retention._decode_record(record_raw)
    report = verify_packet._json_bytes(report_raw, "retention verification report")
    if not isinstance(record.get("operator"), dict) or not isinstance(report, dict):
        raise retention.RetentionError("record operator and verification report must be structured")
    if report.get("schema_version") != 2 or report.get("record_sha256") != hashlib.sha256(record_raw).hexdigest():
        raise retention.RetentionError("verification report does not bind these exact retention-record bytes")
    if report.get("decision") not in {"NOT_RUN", "READY_FOR_INDEPENDENT_REVIEW"}:
        raise retention.RetentionError("verification report decision is unsupported")
    if not isinstance(reviewer_principal, str) or not verify_packet.PRINCIPAL_RE.fullmatch(reviewer_principal):
        raise retention.RetentionError("reviewer principal must be a simple allowlist identity")
    operator = record["operator"].get("principal")
    if not isinstance(operator, str) or not operator.strip() or reviewer_principal == operator:
        raise retention.RetentionError("reviewer principal must differ from the declared operator principal")
    if outcome not in {"ACCEPT", "REJECT"}:
        raise retention.RetentionError("review outcome must be ACCEPT or REJECT")
    if outcome == "ACCEPT" and report["decision"] != "READY_FOR_INDEPENDENT_REVIEW":
        raise retention.RetentionError("ACCEPT is permitted only for READY_FOR_INDEPENDENT_REVIEW")
    if not isinstance(review_note, str) or not review_note.strip() or len(review_note.encode("utf-8")) > 4096:
        raise retention.RetentionError("review note must contain 1 to 4096 UTF-8 bytes")
    reviewed = _timestamp(reviewed_utc, "reviewed_utc")
    operator_observed = report.get("operator_observed_utc")
    if operator_observed is None or reviewed < _timestamp(operator_observed, "operator_observed_utc"):
        raise retention.RetentionError("review timestamp must follow the operator observation")
    if reviewed > datetime.now(timezone.utc):
        raise retention.RetentionError("review timestamp cannot be in the future")
    assertion = {
        "schema_version": 1,
        "retention_record_sha256": hashlib.sha256(record_raw).hexdigest(),
        "verification_report_sha256": hashlib.sha256(report_raw).hexdigest(),
        "reviewer_principal": reviewer_principal,
        "reviewed_utc": reviewed_utc,
        "outcome": outcome,
        "review_note": review_note,
    }
    return _canonical(assertion)


def verify_signed_review(bundle_path: Path, restored_bundle_path: Path | None,
                         record_path: Path, evidence_root: Path, report_path: Path,
                         assertion_path: Path, signature_path: Path,
                         allowed_signers_path: Path, *,
                         preparer_allowed_signers_sha256: str,
                         reviewer_allowed_signers_sha256: str,
                         review_allowed_signers_sha256: str,
                         ssh_keygen: str = "ssh-keygen",
                         now: datetime | None = None) -> dict[str, Any]:
    verification = retention.verify_record(
        bundle_path, record_path, evidence_root, restored_bundle_path,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
        now=now,
    )
    record_raw = retention._read_regular(record_path, "retention record", retention.MAX_RECORD_BYTES)
    supplied_report = retention._read_regular(report_path, "retention verification report", MAX_ASSERTION_BYTES)
    expected_report = _canonical(verification)
    if supplied_report != expected_report:
        raise retention.RetentionError("verification report differs from the deterministic current report")
    assertion_raw = verify_packet._read_file(assertion_path, "retention review assertion", MAX_ASSERTION_BYTES)
    assertion = verify_packet._json_bytes(assertion_raw, "retention review assertion")
    required = {"schema_version", "retention_record_sha256", "verification_report_sha256",
                "reviewer_principal", "reviewed_utc", "outcome", "review_note"}
    if (not isinstance(assertion, dict) or set(assertion) != required
            or type(assertion.get("schema_version")) is not int or assertion.get("schema_version") != 1):
        raise retention.RetentionError("retention review assertion fields do not match schema version 1")
    record_sha = hashlib.sha256(record_raw).hexdigest()
    report_sha = hashlib.sha256(supplied_report).hexdigest()
    if assertion["retention_record_sha256"] != record_sha:
        raise retention.RetentionError("review assertion does not bind these exact retention record bytes")
    if assertion["verification_report_sha256"] != report_sha:
        raise retention.RetentionError("review assertion does not bind this exact verification report")
    outcome = assertion["outcome"]
    if not isinstance(outcome, str) or outcome not in {"ACCEPT", "REJECT"}:
        raise retention.RetentionError("review outcome must be ACCEPT or REJECT")
    if outcome == "ACCEPT" and verification["decision"] != "READY_FOR_INDEPENDENT_REVIEW":
        raise retention.RetentionError("ACCEPT is permitted only for READY_FOR_INDEPENDENT_REVIEW")
    reviewer = assertion["reviewer_principal"]
    if reviewer == verification["operator_principal"]:
        raise retention.RetentionError("reviewer principal must differ from the declared operator principal")
    reviewed = _timestamp(assertion["reviewed_utc"], "reviewed_utc")
    operator_observed = _timestamp(verification["operator_observed_utc"], "operator_observed_utc")
    current = now or datetime.now(timezone.utc)
    if reviewed < operator_observed or reviewed > current:
        raise retention.RetentionError("review timestamp must follow operator observation and not be in the future")
    note = assertion["review_note"]
    if not isinstance(note, str) or not note.strip() or len(note.encode("utf-8")) > 4096:
        raise retention.RetentionError("review note must contain 1 to 4096 UTF-8 bytes")
    signature = verify_packet._verify_signature(
        assertion_raw, signature_path, allowed_signers_path,
        review_allowed_signers_sha256, reviewer, NAMESPACE, ssh_keygen,
    )
    if signature["key_fingerprint"] in {
        verification["preparer_key_fingerprint"],
        verification["packet_reviewer_key_fingerprint"],
    }:
        raise retention.RetentionError("retention reviewer key must differ from economics preparer and packet reviewer keys")
    return {
        "schema_version": 1,
        "decision": "SIGNED_RETENTION_REVIEW_BOUND" if outcome == "ACCEPT" else "SIGNED_RETENTION_REJECTION_BOUND",
        "retention_verification_decision": verification["decision"],
        "retention_record_sha256": record_sha,
        "verification_report_sha256": report_sha,
        "bundle_sha256": verification["bundle_sha256"],
        "reviewer_principal": reviewer,
        "reviewed_utc": assertion["reviewed_utc"],
        "review_outcome": outcome,
        "reviewer": signature,
        "review_note_sha256": hashlib.sha256(note.encode("utf-8")).hexdigest(),
        "review_signature_verified": True,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "operator_identity_verified": False,
        "provider_queried": False,
        "offhost_retention_verified": False,
        "assertions_authenticated": False,
        "scope": "configured-key signature and exact-byte binding only; no identity, qualification, provider, or custody verification",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="create a review assertion template")
    prepare.add_argument("--record", type=Path, required=True)
    prepare.add_argument("--report", type=Path, required=True)
    prepare.add_argument("--reviewer-principal", required=True)
    prepare.add_argument("--outcome", choices=("ACCEPT", "REJECT"), required=True)
    prepare.add_argument("--review-note", required=True)
    prepare.add_argument("--reviewed-utc", required=True)
    prepare.add_argument("--assertion-out", type=Path, required=True)
    verify = commands.add_parser("verify", help="verify a separately signed retention review")
    for name in ("bundle", "record", "evidence-root", "report", "assertion", "signature", "allowed-signers"):
        verify.add_argument(f"--{name}", type=Path, required=True)
    verify.add_argument("--restored-bundle", type=Path)
    verify.add_argument("--preparer-allowed-signers-sha256", required=True)
    verify.add_argument("--reviewer-allowed-signers-sha256", required=True)
    verify.add_argument("--review-allowed-signers-sha256", required=True)
    verify.add_argument("--ssh-keygen", default="ssh-keygen")
    verify.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            raw = prepare_assertion(
                args.record, args.report, reviewer_principal=args.reviewer_principal,
                outcome=args.outcome, review_note=args.review_note, reviewed_utc=args.reviewed_utc,
            )
            retention._write_private_exclusive(args.assertion_out, raw)
            result = json.loads(raw)
        else:
            result = verify_signed_review(
                args.bundle, args.restored_bundle, args.record, args.evidence_root, args.report,
                args.assertion, args.signature, args.allowed_signers,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
                review_allowed_signers_sha256=args.review_allowed_signers_sha256,
                ssh_keygen=args.ssh_keygen,
            )
            retention._write_private_exclusive(args.report_out, _canonical(result))
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError) as exc:
        print(json.dumps({"decision": "HOLD", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
