from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from test_capture_trial_archive_aws_s3 import TrialArchiveAwsS3CaptureTests
from trial_archive_review import create_review


class TrialArchiveRecheckReviewPacketTests(unittest.TestCase):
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
        self.receipt = self.capture.root / "recheck-review.json"
        create_review(self.report, self.receipt, self.key, principal=self.reviewer,
            policy_sha256=self.policy_sha, decision="ACCEPT", observed_utc="2026-12-07T12:00:00Z",
            qualification_ref="qualification-record-ref", rationale_ref="review-rationale-ref")

    def _verify(self):
        script = Path(__file__).with_name("verify_trial_archive_recheck_review.py")
        return subprocess.run([sys.executable, str(script), "--archive", str(self.archive),
            "--capture-dir", str(self.original), "--recheck-dir", str(self.recheck),
            "--recheck-report", str(self.report), "--review", str(self.receipt),
            "--allowed-signers", str(self.policy), "--reviewer-principal", self.reviewer,
            "--reviewer-policy-sha256", self.policy_sha,
            "--auditor-principal", self.capture.trust["auditor_principal"],
            "--auditor-policy-sha256", self.capture.trust["auditor_policy_sha256"],
            "--seal-principal", self.capture.trust["seal_principal"],
            "--seal-policy-sha256", self.capture.trust["seal_policy_sha256"]],
            capture_output=True, text=True)

    def test_end_to_end_packet_replay_and_signed_review(self):
        before = len(self.capture.log.read_text().splitlines())
        result = self._verify()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["decision"], "ACCEPT")
        self.assertTrue(report["signature_verified"])
        self.assertTrue(report["saved_recheck_claims_consistent"])
        self.assertFalse(report["provider_queried"])
        self.assertFalse(report["provider_responses_authenticated"])
        self.assertFalse(report["reviewer_identity_verified"])
        self.assertFalse(report["reviewer_qualification_verified"])
        self.assertEqual(len(self.capture.log.read_text().splitlines()), before)

    def test_packet_rejects_changed_recheck_report(self):
        self.report.write_bytes(self.report.read_bytes() + b" ")
        result = self._verify()
        self.assertEqual(result.returncode, 1)
        self.assertIn("saved recheck report differs", result.stderr)


if __name__ == "__main__":
    unittest.main()
