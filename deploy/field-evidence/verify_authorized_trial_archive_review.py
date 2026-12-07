#!/usr/bin/env python3
"""Verify an accepted S3 recheck review against a current signed authorization chain."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

RELEASES_ROOT = Path(__file__).resolve().parents[1] / "releases"
if str(RELEASES_ROOT) not in sys.path:
    sys.path.insert(0, str(RELEASES_ROOT))

from reviewer_authorization import verify_reviewer_credential  # noqa: E402
from trial_archive_retention import RetentionError, _parse_time  # noqa: E402
from trial_archive_review import _json  # noqa: E402
from secure_file_paths import read_bounded_regular_file  # noqa: E402
from verify_trial_archive_recheck_review import verify_packet  # noqa: E402


AUTH_FIELDS = (
    "credential", "credential_signature", "authority_allowed_signers", "authority_principal",
    "authority_allowed_signers_sha256", "checkpoint", "checkpoint_sha256", "checkpoint_signature",
    "checkpoint_allowed_signers", "checkpoint_principal", "checkpoint_allowed_signers_sha256",
    "checkpoint_history", "checkpoint_history_sha256", "status_history", "status_history_sha256",
    "status", "status_signature",
)


def verify_authorized_packet(*, archive_path: Path, capture_dir: Path, recheck_dir: Path,
                             report_path: Path, review_path: Path, allowed_signers_path: Path,
                             trust: dict[str, str], reviewer_principal: str,
                             reviewer_policy_sha256: str, authorization: dict[str, Any],
                             runner: Any = subprocess.run) -> dict[str, Any]:
    if not isinstance(authorization, dict) or set(authorization) != set(AUTH_FIELDS):
        raise RetentionError("reviewer authorization inputs must include the complete credential and current status/checkpoint chain")
    packet = verify_packet(archive_path=archive_path, capture_dir=capture_dir,
        recheck_dir=recheck_dir, report_path=report_path, review_path=review_path,
        allowed_signers_path=allowed_signers_path, trust=trust,
        reviewer_principal=reviewer_principal, reviewer_policy_sha256=reviewer_policy_sha256)
    if packet["decision"] != "ACCEPT":
        raise RetentionError("reviewer authorization verification applies only to a signed ACCEPT decision")
    review_raw = read_bounded_regular_file(review_path, 16 * 1024 * 1024, "authorized S3 review receipt")
    if hashlib.sha256(review_raw).hexdigest() != packet["review_sha256"]:
        raise RetentionError("signed review bytes changed during authorization verification")
    review = _json(review_raw, "S3 recheck review receipt")
    if review.get("schema") != "worldos-trial-archive-review/v3":
        raise RetentionError("authorized S3 recheck review requires qualification-bound review schema v3")
    if not isinstance(review.get("qualification_policy_sha256"), str):
        raise RetentionError("authorized S3 recheck review must bind its qualification policy digest")
    credential = verify_reviewer_credential(
        Path(authorization["credential"]), Path(authorization["credential_signature"]),
        Path(authorization["authority_allowed_signers"]), authorization["authority_principal"],
        authorization["authority_allowed_signers_sha256"],
        Path(authorization["checkpoint"]), authorization["checkpoint_sha256"],
        Path(authorization["checkpoint_signature"]), Path(authorization["checkpoint_allowed_signers"]),
        authorization["checkpoint_principal"], authorization["checkpoint_allowed_signers_sha256"],
        Path(authorization["checkpoint_history"]), authorization["checkpoint_history_sha256"],
        Path(authorization["status_history"]), authorization["status_history_sha256"],
        Path(authorization["status"]), Path(authorization["status_signature"]),
        reviewer_principal=review["reviewer_principal"],
        reviewer_allowed_signers_sha256=review["reviewer_policy_sha256"],
        qualification_ref=review["qualification_ref"],
        qualification_policy_sha256=review.get("qualification_policy_sha256", ""),
        reviewed_utc=_parse_time(review["observed_utc"], "review observed_utc"),
        runner=runner, required_scope="trial_archive_s3_recheck_review",
    )
    return {**packet, "reviewer_scope_authorized": True,
        "reviewer_authorization_credential_signature_verified": True,
        "reviewer_authorization_credential_sha256": credential["credential_sha256"],
        "reviewer_authorization_signature_sha256": credential["signature_sha256"],
        "reviewer_authorization_status_sha256": credential["status_sha256"],
        "reviewer_authorization_status_sequence": int(credential["status_sequence"]),
        "reviewer_authorization_status_history_manifest_sha256": credential["status_history_manifest_sha256"],
        "reviewer_authorization_checkpoint_sha256": credential["checkpoint_sha256"],
        "reviewer_authorization_checkpoint_history_manifest_sha256": credential["checkpoint_history_manifest_sha256"],
        "qualification_authority_principal": credential["authority_principal"],
        "qualification_authority_allowed_signers_sha256": credential["authority_allowed_signers_sha256"],
        "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
        "assertions_authenticated": False,
        "scope": "The exact S3 recheck and signed ACCEPT receipt replay consistently; the reviewer credential and current signed status/checkpoint chains authorize the declared review scope under caller-pinned keys. Real-world identity, professional qualification, independence, authority standing, provider behavior, assertion truth, and off-host custody remain unverified."}


def _authorization(args: argparse.Namespace) -> dict[str, Any]:
    names = {"credential": "credential", "credential_signature": "credential_signature",
        "authority_allowed_signers": "authority_allowed_signers", "authority_principal": "authority_principal",
        "authority_allowed_signers_sha256": "authority_allowed_signers_sha256",
        "checkpoint": "checkpoint", "checkpoint_sha256": "checkpoint_sha256",
        "checkpoint_signature": "checkpoint_signature", "checkpoint_allowed_signers": "checkpoint_allowed_signers",
        "checkpoint_principal": "checkpoint_principal",
        "checkpoint_allowed_signers_sha256": "checkpoint_allowed_signers_sha256",
        "checkpoint_history": "checkpoint_history", "checkpoint_history_sha256": "checkpoint_history_sha256",
        "status_history": "status_history", "status_history_sha256": "status_history_sha256",
        "status": "status", "status_signature": "status_signature"}
    return {key: getattr(args, arg) for key, arg in names.items()}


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
    for name in AUTH_FIELDS:
        kind = Path if name in {"credential", "credential_signature", "authority_allowed_signers", "checkpoint",
            "checkpoint_signature", "checkpoint_allowed_signers", "checkpoint_history", "status_history",
            "status", "status_signature"} else str
        parser.add_argument("--" + name.replace("_", "-"), type=kind, required=True)
    args = parser.parse_args(argv)
    trust = {"auditor_principal": args.auditor_principal,
        "auditor_policy_sha256": args.auditor_policy_sha256,
        "seal_principal": args.seal_principal, "seal_policy_sha256": args.seal_policy_sha256}
    try:
        result = verify_authorized_packet(archive_path=args.archive, capture_dir=args.capture_dir,
            recheck_dir=args.recheck_dir, report_path=args.recheck_report,
            review_path=args.review, allowed_signers_path=args.allowed_signers, trust=trust,
            reviewer_principal=args.reviewer_principal,
            reviewer_policy_sha256=args.reviewer_policy_sha256, authorization=_authorization(args))
        sys.stdout.write(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: authorized S3 recheck review failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
