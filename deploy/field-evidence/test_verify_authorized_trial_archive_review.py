from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from test_capture_trial_archive_aws_s3 import TrialArchiveAwsS3CaptureTests
from trial_archive_review import create_review
from verify_authorized_trial_archive_review import verify_authorized_packet


class AuthorizedTrialArchiveReviewTests(unittest.TestCase):
    def setUp(self):
        self.capture = TrialArchiveAwsS3CaptureTests("test_second_profile_rechecks_same_archive_and_writes_bound_report")
        self.capture.setUp()
        self.addCleanup(self.capture.doCleanups)
        self.archive = self.capture.archive
        self.original = self.capture.parent / "original"
        self.recheck = self.capture.parent / "recheck"
        self.report = self.capture.parent / "recheck-report.json"
        self.assertEqual(self.capture._command(self.original, "--profile", "trial-archive-operator",
            "--region", "us-east-1").returncode, 0)
        self.assertEqual(self.capture._recheck_command(self.original, self.recheck,
            self.report).returncode, 0)
        self.key = self.capture.root / "reviewer-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        public = Path(str(self.key) + ".pub").read_text().split()
        self.reviewer = "independent-reviewer"
        self.policy = self.capture.root / "reviewers"
        self.policy.write_text(f"{self.reviewer} {public[0]} {public[1]}\n")
        self.policy.chmod(0o600)
        self.policy_sha = hashlib.sha256(self.policy.read_bytes()).hexdigest()
        self.qualification_policy_sha = "d" * 64
        self.review = self.capture.root / "review.json"
        create_review(self.report, self.review, self.key, principal=self.reviewer,
            policy_sha256=self.policy_sha, decision="ACCEPT", observed_utc="2026-12-07T12:00:00Z",
            qualification_ref="qualification-record-ref", rationale_ref="review-rationale-ref",
            qualification_policy_sha256=self.qualification_policy_sha)
        self.authorization = {name: self.capture.root / name for name in (
            "credential", "credential_signature", "authority_allowed_signers", "checkpoint",
            "checkpoint_signature", "checkpoint_allowed_signers", "checkpoint_history",
            "status_history", "status", "status_signature")}
        self.authorization.update({name: "qualification-authority" for name in (
            "authority_principal", "checkpoint_principal")})
        self.authorization.update({name: "e" * 64 for name in (
            "authority_allowed_signers_sha256", "checkpoint_sha256",
            "checkpoint_allowed_signers_sha256", "checkpoint_history_sha256",
            "status_history_sha256")})

    def test_accept_is_bound_to_scoped_authorization_and_current_status(self):
        authorized = {"credential_sha256": "1" * 64, "signature_sha256": "2" * 64,
            "status_sha256": "3" * 64, "status_sequence": "7",
            "status_history_manifest_sha256": "4" * 64,
            "checkpoint_sha256": "5" * 64,
            "checkpoint_history_manifest_sha256": "6" * 64,
            "authority_principal": "qualification-authority",
            "authority_allowed_signers_sha256": "e" * 64}
        with patch("verify_authorized_trial_archive_review.verify_reviewer_credential",
                   return_value=authorized) as verifier:
            result = verify_authorized_packet(archive_path=self.archive,
                capture_dir=self.original, recheck_dir=self.recheck, report_path=self.report,
                review_path=self.review, allowed_signers_path=self.policy,
                trust=self.capture.trust, reviewer_principal=self.reviewer,
                reviewer_policy_sha256=self.policy_sha, authorization=self.authorization)
        self.assertTrue(result["reviewer_scope_authorized"])
        self.assertTrue(result["reviewer_authorization_credential_signature_verified"])
        self.assertEqual(result["reviewer_authorization_status_sequence"], 7)
        self.assertFalse(result["reviewer_identity_verified"])
        self.assertFalse(result["reviewer_qualification_verified"])
        self.assertFalse(result["assertions_authenticated"])
        self.assertFalse(result["provider_queried"])
        self.assertEqual(verifier.call_args.kwargs["required_scope"], "trial_archive_s3_recheck_review")
        self.assertEqual(verifier.call_args.kwargs["qualification_policy_sha256"], self.qualification_policy_sha)
        self.assertEqual(verifier.call_args.kwargs["reviewer_allowed_signers_sha256"], self.policy_sha)

    def test_requires_complete_authority_status_chain_inputs(self):
        with self.assertRaisesRegex(ValueError, "complete credential and current status/checkpoint chain"):
            verify_authorized_packet(archive_path=self.archive, capture_dir=self.original,
                recheck_dir=self.recheck, report_path=self.report, review_path=self.review,
                allowed_signers_path=self.policy, trust=self.capture.trust,
                reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha,
                authorization={"credential": self.authorization["credential"]})


if __name__ == "__main__":
    unittest.main()
