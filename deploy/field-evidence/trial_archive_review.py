#!/usr/bin/env python3
"""Sign and verify a human review receipt for a trial archive restore handoff."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any

from secure_file_paths import read_bounded_regular_file, read_owned_private_regular_file, write_private_file_exclusive
from trial_archive_retention import RetentionError, _pairs, _parse_time

SCHEMA = "worldos-trial-archive-review/v1"
NAMESPACE = "worldos-trial-archive-review-v1"
RECHECK_SCHEMA = "worldos-trial-archive-review/v2"
RECHECK_NAMESPACE = "worldos-trial-archive-review-v2"
AUTHORIZED_RECHECK_SCHEMA = "worldos-trial-archive-review/v3"
AUTHORIZED_RECHECK_NAMESPACE = "worldos-trial-archive-review-v3"
MAX_BYTES = 16 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,255}$")


def _canonical(value: dict[str, Any]) -> bytes:
    core = {key: item for key, item in value.items() if key != "signature_openssh"}
    return (json.dumps(core, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def _json(raw: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=lambda item: (_ for _ in ()).throw(RetentionError(item)))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise RetentionError(f"{label} must be valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise RetentionError(f"{label} must be a JSON object")
    return value


def _pins(principal: str, policy_sha256: str) -> None:
    if not isinstance(principal, str) or not IDENTIFIER_RE.fullmatch(principal):
        raise RetentionError("reviewer principal is invalid")
    if not isinstance(policy_sha256, str) or not SHA256_RE.fullmatch(policy_sha256):
        raise RetentionError("reviewer policy digest must be lowercase SHA-256")


def _review_subject(report: dict[str, Any]) -> tuple[str, str, str]:
    """Return report kind, exact report-hash field, and OpenSSH namespace."""
    if (report.get("schema") == "worldos-trial-archive-retention-verification/v1"
            and report.get("decision") == "READY_FOR_INDEPENDENT_REVIEW"):
        return "trial-archive-retention", "retention_report_sha256", NAMESPACE
    if (report.get("schema") == "worldos-trial-archive-s3-recheck/v1"
            and report.get("decision") == "READY_FOR_INDEPENDENT_REVIEW"
            and report.get("distinct_caller_claimed") is True
            and report.get("object_protection_matches") is True
            and report.get("public_access_policy_matches") is True
            and report.get("restored_archive_matches") is True
            and report.get("provider_responses_authenticated") is False
            and report.get("offhost_retention_verified") is False):
        return "trial-archive-s3-recheck", "subject_report_sha256", RECHECK_NAMESPACE
    if report.get("schema") == "worldos-trial-archive-retention-verification/v1":
        raise RetentionError("review can be issued only for a READY_FOR_INDEPENDENT_REVIEW report")
    raise RetentionError("review requires a READY retention or consistent S3 recheck report")


def create_review(report_path: Path, output_path: Path, key_path: Path, *, principal: str,
                  policy_sha256: str, decision: str, observed_utc: str, qualification_ref: str,
                  rationale_ref: str, qualification_policy_sha256: str | None = None) -> dict[str, Any]:
    _pins(principal, policy_sha256)
    if decision not in {"ACCEPT", "HOLD"}:
        raise RetentionError("review decision must be ACCEPT or HOLD")
    for name, value in (("observed_utc", observed_utc), ("qualification_ref", qualification_ref),
                        ("rationale_ref", rationale_ref)):
        if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
            raise RetentionError(f"{name} must be a nonempty reference using the supported identifier characters")
    _parse_time(observed_utc, "review observed_utc")
    if qualification_policy_sha256 is not None and not SHA256_RE.fullmatch(qualification_policy_sha256):
        raise RetentionError("qualification policy digest must be lowercase SHA-256")
    report_raw = read_bounded_regular_file(report_path, MAX_BYTES, "retention verification report")
    report = _json(report_raw, "retention verification report")
    subject_kind, report_hash_field, namespace = _review_subject(report)
    digest = hashlib.sha256(report_raw).hexdigest()
    authorized_recheck = namespace == RECHECK_NAMESPACE and qualification_policy_sha256 is not None
    value: dict[str, Any] = {
        "schema": (AUTHORIZED_RECHECK_SCHEMA if authorized_recheck else
                   RECHECK_SCHEMA if namespace == RECHECK_NAMESPACE else SCHEMA),
        "decision": decision, report_hash_field: digest,
        "archive_sha256": report.get("archive_sha256"), "reviewer_principal": principal,
        "reviewer_policy_sha256": policy_sha256, "observed_utc": observed_utc,
        "qualification_ref": qualification_ref, "rationale_ref": rationale_ref,
        "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
        "assertions_authenticated": False,
        "scope": "Signature verifies byte binding and possession of a key accepted by the caller-pinned policy. It does not authenticate real-world identity, qualification, independence, the truth of the reviewer assertions, provider behavior, or off-host retention.",
    }
    if qualification_policy_sha256 is not None:
        if namespace != RECHECK_NAMESPACE:
            raise RetentionError("qualification-policy binding is supported only for S3 recheck reports")
        value["qualification_policy_sha256"] = qualification_policy_sha256
    signing_namespace = AUTHORIZED_RECHECK_NAMESPACE if authorized_recheck else namespace
    try:
        key = read_owned_private_regular_file(key_path, 1024 * 1024, "reviewer signing key")
    except (OSError, ValueError) as exc:
        raise RetentionError("cannot safely read reviewer signing key") from exc
    with tempfile.TemporaryDirectory(prefix="worldos-retention-review-") as directory:
        payload, temporary_key = Path(directory) / "review.json", Path(directory) / "reviewer-key"
        payload.write_bytes(_canonical(value))
        temporary_key.write_bytes(key)
        temporary_key.chmod(0o600)
        try:
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(temporary_key), "-n", signing_namespace, str(payload)],
                           check=True, capture_output=True, timeout=60)
            value["signature_openssh"] = Path(str(payload) + ".sig").read_text(encoding="ascii")
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, UnicodeError) as exc:
            raise RetentionError(f"review signing failed: {type(exc).__name__}") from exc
    encoded = (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    write_private_file_exclusive(output_path, encoded, "signed trial archive review")
    return value


def verify_review(report_path: Path, review_path: Path, allowed_signers_path: Path, *,
                  expected_principal: str, expected_policy_sha256: str) -> dict[str, Any]:
    _pins(expected_principal, expected_policy_sha256)
    report_raw = read_bounded_regular_file(report_path, MAX_BYTES, "retention verification report")
    report = _json(report_raw, "retention verification report")
    subject_kind, report_hash_field, namespace = _review_subject(report)
    review_raw = read_bounded_regular_file(review_path, MAX_BYTES, "trial archive review")
    review = _json(review_raw, "trial archive review")
    review_schema = review.get("schema")
    authorized_recheck = review_schema == AUTHORIZED_RECHECK_SCHEMA
    expected_schema = (AUTHORIZED_RECHECK_SCHEMA if authorized_recheck else
        RECHECK_SCHEMA if namespace == RECHECK_NAMESPACE else SCHEMA)
    verification_namespace = AUTHORIZED_RECHECK_NAMESPACE if authorized_recheck else namespace
    if authorized_recheck:
        report_hash_field = "subject_report_sha256"
    exact = {"schema", "decision", report_hash_field, "archive_sha256", "reviewer_principal",
             "reviewer_policy_sha256", "observed_utc", "qualification_ref", "rationale_ref",
             "reviewer_identity_verified", "reviewer_qualification_verified", "assertions_authenticated", "scope", "signature_openssh"}
    if authorized_recheck:
        exact.add("qualification_policy_sha256")
    if set(review) != exact or review.get("schema") != expected_schema or review.get("decision") not in {"ACCEPT", "HOLD"}:
        raise RetentionError("trial archive review has an unsupported schema or decision")
    if authorized_recheck and (not isinstance(review.get("qualification_policy_sha256"), str)
            or not SHA256_RE.fullmatch(review["qualification_policy_sha256"])):
        raise RetentionError("authorized recheck review qualification policy digest is invalid")
    if review.get(report_hash_field) != hashlib.sha256(report_raw).hexdigest() or review.get("archive_sha256") != report.get("archive_sha256"):
        raise RetentionError("review does not bind the exact ready report and archive")
    if review.get("reviewer_principal") != expected_principal or review.get("reviewer_policy_sha256") != expected_policy_sha256:
        raise RetentionError("reviewer identity or policy digest does not match caller pins")
    if any(review.get(flag) is not False for flag in ("reviewer_identity_verified", "reviewer_qualification_verified", "assertions_authenticated")):
        raise RetentionError("review must preserve unverified identity, qualification, and assertion flags")
    try:
        policy = read_bounded_regular_file(allowed_signers_path, 1024 * 1024, "reviewer allowed-signers policy")
    except (OSError, ValueError) as exc:
        raise RetentionError("cannot safely read reviewer allowed-signers policy") from exc
    if hashlib.sha256(policy).hexdigest() != expected_policy_sha256:
        raise RetentionError("reviewer allowed-signers policy does not match caller-pinned digest")
    signature_text = review.get("signature_openssh")
    if not isinstance(signature_text, str) or len(signature_text) > 64 * 1024:
        raise RetentionError("review signature must be a bounded string")
    with tempfile.TemporaryDirectory(prefix="worldos-retention-review-verify-") as directory:
        payload, signature, policy_file = Path(directory) / "review.json", Path(directory) / "review.sig", Path(directory) / "allowed_signers"
        payload.write_bytes(_canonical(review))
        signature.write_text(signature_text, encoding="ascii")
        policy_file.write_bytes(policy)
        try:
            result = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(policy_file), "-I", expected_principal,
                                     "-n", verification_namespace, "-s", str(signature)], check=False, capture_output=True,
                                    input=_canonical(review), timeout=60)
        except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
            raise RetentionError(f"review signature verification failed: {type(exc).__name__}") from exc
        if result.returncode:
            raise RetentionError("review signature verification failed")
    return {"schema": "worldos-trial-archive-review-verification/v3" if authorized_recheck else "worldos-trial-archive-review-verification/v2" if namespace == RECHECK_NAMESPACE else "worldos-trial-archive-review-verification/v1", "decision": review["decision"],
            "review_sha256": hashlib.sha256(review_raw).hexdigest(), report_hash_field: hashlib.sha256(report_raw).hexdigest(),
            "subject_kind": subject_kind,
            "archive_sha256": review["archive_sha256"], "signature_verified": True,
            "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
            "assertions_authenticated": False,
            "scope": "Signature verified under the externally pinned reviewer policy. Real-world identity, qualification, independence, truth of assertions, provider behavior, and off-host retention remain unverified."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--report", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("--key", type=Path, required=True)
    create.add_argument("--principal", required=True)
    create.add_argument("--policy-sha256", required=True)
    create.add_argument("--decision", choices=("ACCEPT", "HOLD"), required=True)
    create.add_argument("--observed-utc", required=True)
    create.add_argument("--qualification-ref", required=True)
    create.add_argument("--rationale-ref", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--report", type=Path, required=True)
    verify.add_argument("--review", type=Path, required=True)
    verify.add_argument("--allowed-signers", type=Path, required=True)
    verify.add_argument("--principal", required=True)
    verify.add_argument("--policy-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            result = create_review(args.report, args.output, args.key, principal=args.principal,
                policy_sha256=args.policy_sha256, decision=args.decision, observed_utc=args.observed_utc,
                qualification_ref=args.qualification_ref, rationale_ref=args.rationale_ref)
        else:
            result = verify_review(args.report, args.review, args.allowed_signers,
                expected_principal=args.principal, expected_policy_sha256=args.policy_sha256)
        sys.stdout.buffer.write(_canonical(result))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: trial archive review failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
