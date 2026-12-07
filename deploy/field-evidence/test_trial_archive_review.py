from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from trial_archive_review import create_review, verify_review


class TrialArchiveReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="worldos-trial-review-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.key = self.root / "reviewer-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        public = Path(str(self.key) + ".pub").read_text().split()
        self.principal = "independent-reviewer"
        self.policy = self.root / "reviewers"
        self.policy.write_text(f"{self.principal} {public[0]} {public[1]}\n")
        self.policy.chmod(0o600)
        self.policy_sha = hashlib.sha256(self.policy.read_bytes()).hexdigest()
        self.report = self.root / "ready-report.json"
        self.report.write_text(json.dumps({"schema": "worldos-trial-archive-retention-verification/v1",
            "decision": "READY_FOR_INDEPENDENT_REVIEW", "archive_sha256": "a" * 64}, sort_keys=True, indent=2) + "\n")
        self.review = self.root / "review.json"

    def _create(self, decision="ACCEPT"):
        return create_review(self.report, self.review, self.key, principal=self.principal,
            policy_sha256=self.policy_sha, decision=decision, observed_utc="2026-12-07T12:00:00Z",
            qualification_ref="governed-qualification-record", rationale_ref="review-notes-009")

    def _verify(self):
        return verify_review(self.report, self.review, self.policy,
            expected_principal=self.principal, expected_policy_sha256=self.policy_sha)

    def test_signed_accept_receipt_binds_exact_ready_report(self):
        self._create()
        result = self._verify()
        self.assertTrue(result["signature_verified"])
        self.assertFalse(result["reviewer_identity_verified"])
        self.assertFalse(result["reviewer_qualification_verified"])
        self.assertFalse(result["assertions_authenticated"])

    def test_hold_is_a_valid_signed_review_decision(self):
        self._create("HOLD")
        self.assertEqual(self._verify()["decision"], "HOLD")

    def test_changed_report_bytes_break_binding(self):
        self._create()
        self.report.write_text(self.report.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "exact ready report"):
            self._verify()

    def test_nonready_report_cannot_be_reviewed(self):
        value = json.loads(self.report.read_text())
        value["decision"] = "NOT_RUN"
        self.report.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, "only for a READY"):
            self._create()

    def test_caller_policy_pin_is_required(self):
        self._create()
        with self.assertRaisesRegex(ValueError, "policy digest does not match"):
            verify_review(self.report, self.review, self.policy, expected_principal=self.principal,
                          expected_policy_sha256="0" * 64)

    def test_cli_create_and_verify_round_trip(self):
        script = Path(__file__).with_name("trial_archive_review.py")
        create = subprocess.run([sys.executable, str(script), "create", "--report", str(self.report),
            "--output", str(self.review), "--key", str(self.key), "--principal", self.principal,
            "--policy-sha256", self.policy_sha, "--decision", "ACCEPT", "--observed-utc", "2026-12-07T12:00:00Z",
            "--qualification-ref", "governed-qualification-record", "--rationale-ref", "review-notes-009"],
            capture_output=True, text=True)
        self.assertEqual(create.returncode, 0, create.stderr)
        verify = subprocess.run([sys.executable, str(script), "verify", "--report", str(self.report),
            "--review", str(self.review), "--allowed-signers", str(self.policy), "--principal", self.principal,
            "--policy-sha256", self.policy_sha], capture_output=True, text=True)
        self.assertEqual(verify.returncode, 0, verify.stderr)
        self.assertTrue(json.loads(verify.stdout)["signature_verified"])
        again = subprocess.run([sys.executable, str(script), "create", "--report", str(self.report),
            "--output", str(self.review), "--key", str(self.key), "--principal", self.principal,
            "--policy-sha256", self.policy_sha, "--decision", "ACCEPT", "--observed-utc", "2026-12-07T12:00:00Z",
            "--qualification-ref", "governed-qualification-record", "--rationale-ref", "review-notes-009"],
            capture_output=True, text=True)
        self.assertEqual(again.returncode, 1)
        self.assertIn("exists", again.stderr)

    def test_signed_recheck_review_binds_exact_comparison_report(self):
        self.report.write_text(json.dumps({"schema": "worldos-trial-archive-s3-recheck/v1",
            "decision": "READY_FOR_INDEPENDENT_REVIEW", "archive_sha256": "b" * 64,
            "distinct_caller_claimed": True, "object_protection_matches": True,
            "public_access_policy_matches": True, "restored_archive_matches": True,
            "provider_responses_authenticated": False, "offhost_retention_verified": False},
            sort_keys=True, indent=2) + "\n")
        receipt = self._create()
        self.assertEqual(receipt["schema"], "worldos-trial-archive-review/v2")
        self.assertIn("subject_report_sha256", receipt)
        self.assertNotIn("retention_report_sha256", receipt)
        verified = self._verify()
        self.assertEqual(verified["subject_kind"], "trial-archive-s3-recheck")
        self.assertTrue(verified["signature_verified"])
        self.assertFalse(verified["reviewer_identity_verified"])
        self.assertFalse(verified["reviewer_qualification_verified"])
        self.report.write_text(self.report.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "exact ready report"):
            self._verify()

    def test_recheck_review_rejects_inconsistent_report(self):
        self.report.write_text(json.dumps({"schema": "worldos-trial-archive-s3-recheck/v1",
            "decision": "READY_FOR_INDEPENDENT_REVIEW", "archive_sha256": "b" * 64,
            "distinct_caller_claimed": True, "object_protection_matches": False,
            "public_access_policy_matches": True, "restored_archive_matches": True,
            "provider_responses_authenticated": False, "offhost_retention_verified": False}))
        with self.assertRaisesRegex(ValueError, "consistent S3 recheck"):
            self._create()

    def test_authorized_recheck_review_signs_qualification_policy_digest(self):
        self.report.write_text(json.dumps({"schema": "worldos-trial-archive-s3-recheck/v1",
            "decision": "READY_FOR_INDEPENDENT_REVIEW", "archive_sha256": "c" * 64,
            "distinct_caller_claimed": True, "object_protection_matches": True,
            "public_access_policy_matches": True, "restored_archive_matches": True,
            "provider_responses_authenticated": False, "offhost_retention_verified": False},
            sort_keys=True, indent=2) + "\n")
        qualification_policy_sha = "d" * 64
        receipt = create_review(self.report, self.review, self.key, principal=self.principal,
            policy_sha256=self.policy_sha, decision="ACCEPT", observed_utc="2026-12-07T12:00:00Z",
            qualification_ref="governed-qualification-record", rationale_ref="review-notes-009",
            qualification_policy_sha256=qualification_policy_sha)
        self.assertEqual(receipt["schema"], "worldos-trial-archive-review/v3")
        self.assertEqual(receipt["qualification_policy_sha256"], qualification_policy_sha)
        verified = self._verify()
        self.assertEqual(verified["schema"], "worldos-trial-archive-review-verification/v3")
        self.assertEqual(verified["subject_kind"], "trial-archive-s3-recheck")
        self.assertFalse(verified["reviewer_qualification_verified"])


if __name__ == "__main__":
    unittest.main()
