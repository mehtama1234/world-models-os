#!/usr/bin/env python3
"""Verify a saved two-profile S3 recheck packet and its signed reviewer decision."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

from capture_trial_archive_aws_s3 import verify_saved_recheck_report
from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive
from trial_archive_retention import RetentionError
from trial_archive_review import verify_review


def verify_packet(*, archive_path: Path, capture_dir: Path, recheck_dir: Path,
                  report_path: Path, review_path: Path, allowed_signers_path: Path,
                  trust: dict[str, str], reviewer_principal: str,
                  reviewer_policy_sha256: str) -> dict[str, Any]:
    offline = verify_saved_recheck_report(archive_path=archive_path, capture_dir=capture_dir,
        recheck_dir=recheck_dir, report_path=report_path, trust=trust)
    review = verify_review(report_path, review_path, allowed_signers_path,
        expected_principal=reviewer_principal, expected_policy_sha256=reviewer_policy_sha256)
    if review.get("schema") not in {"worldos-trial-archive-review-verification/v2",
                                      "worldos-trial-archive-review-verification/v3"} \
            or review.get("subject_kind") != "trial-archive-s3-recheck":
        raise RetentionError("signed review is not bound to an S3 recheck report")
    archive = read_bounded_regular_file(archive_path, 256 * 1024 * 1024, "source trial archive")
    return {"schema": "worldos-trial-archive-s3-recheck-review-packet/v1",
        "decision": review["decision"], "archive_sha256": hashlib.sha256(archive).hexdigest(),
        "offline_verification_sha256": hashlib.sha256(json.dumps(offline, sort_keys=True,
            indent=2, ensure_ascii=False, allow_nan=False).encode() + b"\n").hexdigest(),
        "recheck_report_sha256": offline["saved_recheck_report_sha256"],
        "review_sha256": review["review_sha256"], "reviewer_principal": reviewer_principal,
        "reviewer_policy_sha256": reviewer_policy_sha256, "signature_verified": True,
        "saved_recheck_claims_consistent": True, "provider_queried": False,
        "provider_responses_authenticated": False, "caller_identity_authenticated": False,
        "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
        "assertions_authenticated": False, "offhost_retention_verified": False,
        "scope": "The saved recheck packet is internally consistent and the exact report has a valid signature under the caller-pinned reviewer policy. This does not authenticate provider responses, caller or reviewer identity, qualification, independence, assertion truth, or off-host custody."}


def _serialize(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--capture-dir", type=Path, required=True)
    parser.add_argument("--recheck-dir", type=Path, required=True)
    parser.add_argument("--recheck-report", type=Path, required=True)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--allowed-signers", type=Path, required=True)
    parser.add_argument("--reviewer-principal", required=True)
    parser.add_argument("--reviewer-policy-sha256", required=True)
    parser.add_argument("--auditor-principal", required=True)
    parser.add_argument("--auditor-policy-sha256", required=True)
    parser.add_argument("--seal-principal", required=True)
    parser.add_argument("--seal-policy-sha256", required=True)
    parser.add_argument("--report-out", type=Path)
    args = parser.parse_args(argv)
    trust = {"auditor_principal": args.auditor_principal,
        "auditor_policy_sha256": args.auditor_policy_sha256,
        "seal_principal": args.seal_principal, "seal_policy_sha256": args.seal_policy_sha256}
    try:
        result = verify_packet(archive_path=args.archive, capture_dir=args.capture_dir,
            recheck_dir=args.recheck_dir, report_path=args.recheck_report,
            review_path=args.review, allowed_signers_path=args.allowed_signers, trust=trust,
            reviewer_principal=args.reviewer_principal,
            reviewer_policy_sha256=args.reviewer_policy_sha256)
        if args.report_out:
            write_private_file_exclusive(args.report_out, _serialize(result), "S3 recheck review packet")
        sys.stdout.buffer.write(_serialize(result))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: S3 recheck review packet failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
