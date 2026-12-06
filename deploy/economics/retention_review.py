#!/usr/bin/env python3
"""Prepare and verify a separately signed review of an economics retention record."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import retention
import verify_packet

RELEASES = Path(__file__).resolve().parents[1] / "releases"
sys.path.insert(0, str(RELEASES))
from reviewer_authorization import verify_reviewer_credential  # noqa: E402

NAMESPACE = "worldos-economics-retention-review-v1"
MAX_ASSERTION_BYTES = verify_packet.MAX_REVIEW_BYTES
PROVIDER_RECHECK_SCOPE = (
    "second AWS CLI profile capture; distinct caller claim and response consistency only"
)
PROVIDER_RECHECK_FIELDS = {
    "schema_version", "decision", "provider", "bucket", "key", "version_id",
    "source_bundle_sha256", "original_caller_arn", "recheck_caller_arn",
    "original_capture_manifest_sha256", "distinct_caller_principal_claimed",
    "object_protection_matches", "public_access_policy_matches", "retrieved_bundle_matches",
    "recheck_capture_manifest_sha256", "recheck_capture_offline_decision", "provider_rechecked",
    "provider_responses_authenticated", "reviewer_identity_verified", "reviewer_qualification_verified",
    "scope",
}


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


def _provider_recheck(path: Path, *, record: dict[str, Any],
                     verification_report: dict[str, Any]) -> tuple[dict[str, Any], str]:
    raw = retention._read_regular(path, "independent provider recheck report", MAX_ASSERTION_BYTES)
    value = verify_packet._json_bytes(raw, "independent provider recheck report")
    if (not isinstance(value, dict) or set(value) != PROVIDER_RECHECK_FIELDS
            or raw != _canonical(value)):
        raise retention.RetentionError("provider recheck report must be a deterministic JSON object")
    digest = hashlib.sha256(raw).hexdigest()
    original = record.get("operator", {}).get("principal") if isinstance(record.get("operator"), dict) else None
    expected = verification_report.get("bundle_sha256")
    object_record = record.get("object") if isinstance(record.get("object"), dict) else {}
    object_ref = object_record.get("object_ref")
    provider_ref = object_record.get("provider_ref")
    version_id = object_record.get("version_id")
    if not isinstance(object_ref, str) or not object_ref.startswith("s3://"):
        raise retention.RetentionError("retention record object reference is not an AWS S3 URI")
    bucket_and_key = object_ref[len("s3://"):]
    expected_bucket, separator, expected_key = bucket_and_key.partition("/")
    if (not separator or not expected_bucket or not expected_key
            or provider_ref != f"arn:aws:s3:::{expected_bucket}"
            or not isinstance(version_id, str) or not version_id):
        raise retention.RetentionError("retention record does not contain a versioned AWS S3 object reference")
    if (value.get("provider") != "aws-s3" or value.get("bucket") != expected_bucket
            or value.get("key") != expected_key or value.get("version_id") != version_id):
        raise retention.RetentionError("provider recheck report does not match the retention record object")
    if (value.get("schema_version") != 1
            or value.get("decision") != "READY_FOR_INDEPENDENT_PROVIDER_RECHECK"
            or value.get("provider") != "aws-s3"
            or value.get("scope") != PROVIDER_RECHECK_SCOPE
            or not isinstance(value.get("bucket"), str) or not value["bucket"]
            or not isinstance(value.get("key"), str) or not value["key"]
            or not isinstance(value.get("version_id"), str) or not value["version_id"]
            or value.get("source_bundle_sha256") != expected
            or value.get("original_caller_arn") != original
            or not isinstance(value.get("recheck_caller_arn"), str)
            or value.get("recheck_caller_arn") == original
            or value.get("distinct_caller_principal_claimed") is not True
            or value.get("object_protection_matches") is not True
            or value.get("public_access_policy_matches") is not True
            or value.get("retrieved_bundle_matches") is not True
            or value.get("provider_rechecked") is not True
            or value.get("provider_responses_authenticated") is not False
            or value.get("reviewer_identity_verified") is not False
            or value.get("reviewer_qualification_verified") is not False
            or not isinstance(value.get("original_capture_manifest_sha256"), str)
            or not verify_packet.SHA256_RE.fullmatch(value["original_capture_manifest_sha256"])
            or not isinstance(value.get("recheck_capture_manifest_sha256"), str)
            or not verify_packet.SHA256_RE.fullmatch(value["recheck_capture_manifest_sha256"])
            or value.get("recheck_capture_offline_decision") != "READY_FOR_OFFLINE_RECORD_REVIEW"):
        raise retention.RetentionError("provider recheck report does not bind a matching, offline-verified second capture")
    return value, digest


def prepare_assertion(record_path: Path, report_path: Path, *, reviewer_principal: str,
                      outcome: str, review_note: str, reviewed_utc: str,
                      qualification_ref: str, qualification_policy_sha256: str,
                      conflict_check_ref: str,
                      provider_recheck_report_path: Path | None = None,
                      bundle_path: Path | None = None,
                      restored_bundle_path: Path | None = None,
                      evidence_root: Path | None = None,
                      preparer_allowed_signers_sha256: str | None = None,
                      reviewer_allowed_signers_sha256: str | None = None) -> bytes:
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
    recheck_report = recheck_digest = None
    if provider_recheck_report_path is not None:
        recheck_report, recheck_digest = _provider_recheck(
            provider_recheck_report_path, record=record, verification_report=report,
        )
    if outcome == "ACCEPT" and recheck_digest is None:
        raise retention.RetentionError("ACCEPT requires a bound independent provider recheck report")
    if outcome == "ACCEPT":
        verification_inputs = (
            bundle_path, restored_bundle_path, evidence_root,
            preparer_allowed_signers_sha256, reviewer_allowed_signers_sha256,
        )
        if any(item is None for item in verification_inputs):
            raise retention.RetentionError("ACCEPT preparation requires the bundle, restored bundle, evidence root, and pinned signer policies")
        current_report = retention.verify_record(
            bundle_path, record_path, evidence_root, restored_bundle_path,
            preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
            reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
        )
        if report_raw != _canonical(current_report):
            raise retention.RetentionError("verification report differs from the deterministic current report")
    if not isinstance(review_note, str) or not review_note.strip() or len(review_note.encode("utf-8")) > 4096:
        raise retention.RetentionError("review note must contain 1 to 4096 UTF-8 bytes")
    if not isinstance(qualification_ref, str) or not qualification_ref.strip():
        raise retention.RetentionError("qualification reference must be nonempty")
    if not isinstance(qualification_policy_sha256, str) or not verify_packet.SHA256_RE.fullmatch(qualification_policy_sha256):
        raise retention.RetentionError("qualification policy digest must be lowercase SHA-256")
    if not isinstance(conflict_check_ref, str) or not conflict_check_ref.strip():
        raise retention.RetentionError("conflict-check reference must be nonempty")
    reviewed = _timestamp(reviewed_utc, "reviewed_utc")
    operator_observed = report.get("operator_observed_utc")
    if operator_observed is None or reviewed < _timestamp(operator_observed, "operator_observed_utc"):
        raise retention.RetentionError("review timestamp must follow the operator observation")
    if reviewed > datetime.now(timezone.utc):
        raise retention.RetentionError("review timestamp cannot be in the future")
    assertion = {
        "schema_version": 3,
        "retention_record_sha256": hashlib.sha256(record_raw).hexdigest(),
        "verification_report_sha256": hashlib.sha256(report_raw).hexdigest(),
        "reviewer_principal": reviewer_principal,
        "reviewed_utc": reviewed_utc,
        "outcome": outcome,
        "review_note": review_note,
        "qualification_ref": qualification_ref,
        "qualification_policy_sha256": qualification_policy_sha256,
        "conflict_check_ref": conflict_check_ref,
        "provider_recheck_report_sha256": recheck_digest,
    }
    return _canonical(assertion)


def verify_signed_review(bundle_path: Path, restored_bundle_path: Path | None,
                         record_path: Path, evidence_root: Path, report_path: Path,
                         assertion_path: Path, signature_path: Path,
                         allowed_signers_path: Path, *,
                         preparer_allowed_signers_sha256: str,
                         reviewer_allowed_signers_sha256: str,
                         review_allowed_signers_sha256: str,
                         provider_recheck_report_path: Path | None = None,
                         authorization: dict[str, Any] | None = None,
                         ssh_keygen: str = "ssh-keygen",
                         now: datetime | None = None,
                         authorization_runner: Any = subprocess.run) -> dict[str, Any]:
    verification = retention.verify_record(
        bundle_path, record_path, evidence_root, restored_bundle_path,
        preparer_allowed_signers_sha256=preparer_allowed_signers_sha256,
        reviewer_allowed_signers_sha256=reviewer_allowed_signers_sha256,
        now=now,
    )
    record_raw = retention._read_regular(record_path, "retention record", retention.MAX_RECORD_BYTES)
    record = retention._decode_record(record_raw)
    supplied_report = retention._read_regular(report_path, "retention verification report", MAX_ASSERTION_BYTES)
    expected_report = _canonical(verification)
    if supplied_report != expected_report:
        raise retention.RetentionError("verification report differs from the deterministic current report")
    recheck_report = recheck_digest = None
    if provider_recheck_report_path is not None:
        recheck_report, recheck_digest = _provider_recheck(
            provider_recheck_report_path, record=record, verification_report=verification,
        )
    assertion_raw = verify_packet._read_file(assertion_path, "retention review assertion", MAX_ASSERTION_BYTES)
    assertion = verify_packet._json_bytes(assertion_raw, "retention review assertion")
    required = {"schema_version", "retention_record_sha256", "verification_report_sha256",
                "reviewer_principal", "reviewed_utc", "outcome", "review_note",
                "qualification_ref", "qualification_policy_sha256", "conflict_check_ref",
                "provider_recheck_report_sha256"}
    if (not isinstance(assertion, dict) or set(assertion) != required
            or type(assertion.get("schema_version")) is not int or assertion.get("schema_version") != 3):
        raise retention.RetentionError("retention review assertion fields do not match schema version 3")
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
    if assertion["provider_recheck_report_sha256"] != recheck_digest:
        raise retention.RetentionError("review assertion does not bind the supplied provider recheck report")
    if outcome == "ACCEPT" and recheck_digest is None:
        raise retention.RetentionError("ACCEPT requires a bound independent provider recheck report")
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
    qualification_ref = assertion["qualification_ref"]
    qualification_policy_sha256 = assertion["qualification_policy_sha256"]
    conflict_check_ref = assertion["conflict_check_ref"]
    if not isinstance(qualification_ref, str) or not qualification_ref.strip():
        raise retention.RetentionError("qualification reference must be nonempty")
    if not isinstance(qualification_policy_sha256, str) or not verify_packet.SHA256_RE.fullmatch(qualification_policy_sha256):
        raise retention.RetentionError("qualification policy digest must be lowercase SHA-256")
    if not isinstance(conflict_check_ref, str) or not conflict_check_ref.strip():
        raise retention.RetentionError("conflict-check reference must be nonempty")
    signature = verify_packet._verify_signature(
        assertion_raw, signature_path, allowed_signers_path,
        review_allowed_signers_sha256, reviewer, NAMESPACE, ssh_keygen,
    )
    if signature["key_fingerprint"] in {
        verification["preparer_key_fingerprint"],
        verification["packet_reviewer_key_fingerprint"],
    }:
        raise retention.RetentionError("retention reviewer key must differ from economics preparer and packet reviewer keys")
    authorization_report: dict[str, Any] | None = None
    if authorization is not None:
        auth_fields = {
            "credential", "credential_signature", "authority_allowed_signers", "authority_principal",
            "authority_allowed_signers_sha256", "checkpoint", "checkpoint_sha256", "checkpoint_signature",
            "checkpoint_allowed_signers", "checkpoint_principal", "checkpoint_allowed_signers_sha256",
            "checkpoint_history", "checkpoint_history_sha256", "status_history", "status_history_sha256",
            "status", "status_signature",
        }
        if not isinstance(authorization, dict) or set(authorization) != auth_fields:
            raise retention.RetentionError("reviewer authorization inputs must be complete and match the signed status contract")
        try:
            authorization_report = verify_reviewer_credential(
                Path(authorization["credential"]), Path(authorization["credential_signature"]),
                Path(authorization["authority_allowed_signers"]), authorization["authority_principal"],
                authorization["authority_allowed_signers_sha256"],
                Path(authorization["checkpoint"]), authorization["checkpoint_sha256"],
                Path(authorization["checkpoint_signature"]), Path(authorization["checkpoint_allowed_signers"]),
                authorization["checkpoint_principal"], authorization["checkpoint_allowed_signers_sha256"],
                Path(authorization["checkpoint_history"]), authorization["checkpoint_history_sha256"],
                Path(authorization["status_history"]), authorization["status_history_sha256"],
                Path(authorization["status"]), Path(authorization["status_signature"]),
                reviewer_principal=reviewer,
                reviewer_allowed_signers_sha256=review_allowed_signers_sha256,
                qualification_ref=qualification_ref,
                qualification_policy_sha256=qualification_policy_sha256,
                reviewed_utc=reviewed,
                runner=authorization_runner,
                required_scope="economics_retention_review",
            )
        except ValueError as exc:
            raise retention.RetentionError(f"reviewer authorization could not be verified: {exc}") from exc
    elif outcome == "ACCEPT":
        raise retention.RetentionError("ACCEPT requires a signed reviewer authorization credential and current status checkpoint")
    return {
        "schema_version": 1,
        "decision": "SIGNED_RETENTION_REVIEW_BOUND" if outcome == "ACCEPT" else "SIGNED_RETENTION_REJECTION_BOUND",
        "retention_verification_decision": verification["decision"],
        "retention_record_sha256": record_sha,
        "verification_report_sha256": report_sha,
        "provider_recheck_report_sha256": recheck_digest,
        "provider_recheck_verified": recheck_report is not None,
        "bundle_sha256": verification["bundle_sha256"],
        "reviewer_principal": reviewer,
        "reviewed_utc": assertion["reviewed_utc"],
        "review_outcome": outcome,
        "qualification_ref": qualification_ref,
        "qualification_policy_sha256": qualification_policy_sha256,
        "conflict_check_ref": conflict_check_ref,
        "reviewer": signature,
        "review_note_sha256": hashlib.sha256(note.encode("utf-8")).hexdigest(),
        "review_signature_verified": True,
        "reviewer_authorization_credential_signature_verified": authorization_report is not None,
        "reviewer_authorization_credential_sha256": authorization_report["credential_sha256"] if authorization_report else None,
        "reviewer_authorization_status_sha256": authorization_report["status_sha256"] if authorization_report else None,
        "reviewer_authorization_status_sequence": authorization_report["status_sequence"] if authorization_report else None,
        "reviewer_authorization_checkpoint_sha256": authorization_report["checkpoint_sha256"] if authorization_report else None,
        "reviewer_identity_verified": False,
        "reviewer_qualification_verified": False,
        "operator_identity_verified": False,
        "provider_queried": False,
        "offhost_retention_verified": False,
        "assertions_authenticated": False,
        "scope": "configured-key signature binds the retention, verification, and optional provider-recheck reports; provider responses and reviewer identity remain unauthenticated",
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
    prepare.add_argument("--qualification-ref", required=True)
    prepare.add_argument("--qualification-policy-sha256", required=True)
    prepare.add_argument("--conflict-check-ref", required=True)
    prepare.add_argument("--provider-recheck-report", type=Path)
    prepare.add_argument("--bundle", type=Path)
    prepare.add_argument("--restored-bundle", type=Path)
    prepare.add_argument("--evidence-root", type=Path)
    prepare.add_argument("--preparer-allowed-signers-sha256")
    prepare.add_argument("--reviewer-allowed-signers-sha256")
    prepare.add_argument("--assertion-out", type=Path, required=True)
    verify = commands.add_parser("verify", help="verify a separately signed retention review")
    for name in ("bundle", "record", "evidence-root", "report", "assertion", "signature", "allowed-signers"):
        verify.add_argument(f"--{name}", type=Path, required=True)
    verify.add_argument("--restored-bundle", type=Path)
    verify.add_argument("--preparer-allowed-signers-sha256", required=True)
    verify.add_argument("--reviewer-allowed-signers-sha256", required=True)
    verify.add_argument("--review-allowed-signers-sha256", required=True)
    verify.add_argument("--provider-recheck-report", type=Path)
    for name in (
        "reviewer-credential", "reviewer-credential-signature", "qualification-authority-allowed-signers",
        "qualification-authority-principal", "qualification-authority-allowed-signers-sha256",
        "reviewer-status-checkpoint", "reviewer-status-checkpoint-sha256",
        "reviewer-status-checkpoint-signature", "reviewer-status-checkpoint-allowed-signers",
        "reviewer-status-checkpoint-principal", "reviewer-status-checkpoint-allowed-signers-sha256",
        "reviewer-status-checkpoint-history", "reviewer-status-checkpoint-history-sha256",
        "reviewer-status-history", "reviewer-status-history-sha256", "reviewer-status",
        "reviewer-status-signature",
    ):
        verify.add_argument(f"--{name}")
    verify.add_argument("--ssh-keygen", default="ssh-keygen")
    verify.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            raw = prepare_assertion(
                args.record, args.report, reviewer_principal=args.reviewer_principal,
                outcome=args.outcome, review_note=args.review_note, reviewed_utc=args.reviewed_utc,
                qualification_ref=args.qualification_ref,
                qualification_policy_sha256=args.qualification_policy_sha256,
                conflict_check_ref=args.conflict_check_ref,
                provider_recheck_report_path=args.provider_recheck_report,
                bundle_path=args.bundle, restored_bundle_path=args.restored_bundle,
                evidence_root=args.evidence_root,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
            )
            retention._write_private_exclusive(args.assertion_out, raw)
            result = json.loads(raw)
        else:
            auth_names = (
                "reviewer_credential", "reviewer_credential_signature", "qualification_authority_allowed_signers",
                "qualification_authority_principal", "qualification_authority_allowed_signers_sha256",
                "reviewer_status_checkpoint", "reviewer_status_checkpoint_sha256",
                "reviewer_status_checkpoint_signature", "reviewer_status_checkpoint_allowed_signers",
                "reviewer_status_checkpoint_principal", "reviewer_status_checkpoint_allowed_signers_sha256",
                "reviewer_status_checkpoint_history", "reviewer_status_checkpoint_history_sha256",
                "reviewer_status_history", "reviewer_status_history_sha256", "reviewer_status",
                "reviewer_status_signature",
            )
            auth_values = {name: getattr(args, name) for name in auth_names}
            supplied_auth = [value is not None for value in auth_values.values()]
            if any(supplied_auth) and not all(supplied_auth):
                raise retention.RetentionError("reviewer authorization requires the complete credential, authority, checkpoint, and status-chain input set")
            authorization = None
            if all(supplied_auth):
                authorization = {
                    "credential": auth_values["reviewer_credential"],
                    "credential_signature": auth_values["reviewer_credential_signature"],
                    "authority_allowed_signers": auth_values["qualification_authority_allowed_signers"],
                    "authority_principal": auth_values["qualification_authority_principal"],
                    "authority_allowed_signers_sha256": auth_values["qualification_authority_allowed_signers_sha256"],
                    "checkpoint": auth_values["reviewer_status_checkpoint"],
                    "checkpoint_sha256": auth_values["reviewer_status_checkpoint_sha256"],
                    "checkpoint_signature": auth_values["reviewer_status_checkpoint_signature"],
                    "checkpoint_allowed_signers": auth_values["reviewer_status_checkpoint_allowed_signers"],
                    "checkpoint_principal": auth_values["reviewer_status_checkpoint_principal"],
                    "checkpoint_allowed_signers_sha256": auth_values["reviewer_status_checkpoint_allowed_signers_sha256"],
                    "checkpoint_history": auth_values["reviewer_status_checkpoint_history"],
                    "checkpoint_history_sha256": auth_values["reviewer_status_checkpoint_history_sha256"],
                    "status_history": auth_values["reviewer_status_history"],
                    "status_history_sha256": auth_values["reviewer_status_history_sha256"],
                    "status": auth_values["reviewer_status"],
                    "status_signature": auth_values["reviewer_status_signature"],
                }
            result = verify_signed_review(
                args.bundle, args.restored_bundle, args.record, args.evidence_root, args.report,
                args.assertion, args.signature, args.allowed_signers,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
                review_allowed_signers_sha256=args.review_allowed_signers_sha256,
                provider_recheck_report_path=args.provider_recheck_report,
                authorization=authorization,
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
