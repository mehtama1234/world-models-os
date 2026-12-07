from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import unittest
import zipfile
from unittest.mock import patch

from test_capture_trial_archive_aws_s3 import TrialArchiveAwsS3CaptureTests
from trial_archive_review import create_review
from trial_archive_recheck_bundle import AUTH_FILE_MEMBERS, export_bundle, verify_bundle
from verify_trial_archive_recheck_review import verify_packet


class TrialArchiveRecheckBundleTests(unittest.TestCase):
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
        self.trust = dict(self.capture.trust)

    def _export(self, path: Path):
        return export_bundle(archive_path=self.archive, capture_dir=self.original,
            recheck_dir=self.recheck, report_path=self.report, review_path=self.receipt,
            allowed_signers_path=self.policy, output_path=path, trust=self.trust,
            reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha)

    def test_portable_bundle_replays_and_is_deterministic(self):
        one, two = self.capture.parent / "bundle-one.zip", self.capture.parent / "bundle-two.zip"
        result = self._export(one)
        self._export(two)
        self.assertEqual(one.read_bytes(), two.read_bytes())
        self.assertEqual(stat.S_IMODE(one.stat().st_mode), 0o600)
        self.assertEqual(result["decision"], "EXPORTED_VERIFIED_PACKET")
        verified = verify_bundle(bundle_path=one, trust=self.trust, reviewer_principal=self.reviewer,
            reviewer_policy_sha256=self.policy_sha)
        self.assertEqual(verified["decision"], "PASS")
        self.assertEqual(verified["review_decision"], "ACCEPT")
        self.assertFalse(verified["provider_queried"])
        self.assertFalse(verified["offhost_retention_verified"])
        self.assertEqual(verified["member_count"], 19)

    def test_authorized_portable_bundle_carries_replayable_chain(self):
        authorized_receipt = self.capture.root / "authorized-recheck-review.json"
        create_review(self.report, authorized_receipt, self.key, principal=self.reviewer,
            policy_sha256=self.policy_sha, decision="ACCEPT", observed_utc="2026-12-07T12:00:00Z",
            qualification_ref="qualification-record-ref", qualification_policy_sha256="d" * 64,
            rationale_ref="review-rationale-ref")
        auth = {name: self.capture.root / f"authorization-{name}" for name in AUTH_FILE_MEMBERS}
        auth.update({name: f"pin-{name}" for name in (
            "authority_principal", "authority_allowed_signers_sha256", "checkpoint_sha256",
            "checkpoint_principal", "checkpoint_allowed_signers_sha256",
            "checkpoint_history_sha256", "status_history_sha256")})
        for name, path in ((key, value) for key, value in auth.items() if key in AUTH_FILE_MEMBERS):
            path.write_text(f"synthetic {name}\n")
            path.chmod(0o600)

        def replay(*args, authorization, **kwargs):
            packet = verify_packet(*args, **kwargs)
            return {**packet, "reviewer_scope_authorized": True,
                "reviewer_authorization_credential_signature_verified": True,
                "reviewer_identity_verified": False, "reviewer_qualification_verified": False,
                "assertions_authenticated": False}

        bundle = self.capture.parent / "authorized-bundle.zip"
        with patch("trial_archive_recheck_bundle.verify_authorized_packet", side_effect=replay):
            created = export_bundle(archive_path=self.archive, capture_dir=self.original,
                recheck_dir=self.recheck, report_path=self.report, review_path=authorized_receipt,
                allowed_signers_path=self.policy, output_path=bundle, trust=self.trust,
                reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha,
                authorization=auth)
            verified = verify_bundle(bundle_path=bundle, trust=self.trust,
                reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha,
                authorization=auth)
        self.assertTrue(created["reviewer_scope_authorized"])
        self.assertTrue(verified["reviewer_scope_authorized"])
        self.assertFalse(verified["reviewer_identity_verified"])
        self.assertFalse(verified["reviewer_qualification_verified"])
        with zipfile.ZipFile(bundle) as archive:
            self.assertTrue(set(AUTH_FILE_MEMBERS.values()).issubset(archive.namelist()))

    def test_portable_bundle_rejects_tampered_member(self):
        bundle = self.capture.parent / "bundle.zip"
        self._export(bundle)
        changed = self.capture.parent / "changed.zip"
        with zipfile.ZipFile(bundle, "r") as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_STORED) as target:
            for info in source.infolist():
                data = source.read(info.filename)
                if info.filename == "review/recheck-report.json":
                    data += b" "
                target.writestr(info, data)
        with self.assertRaisesRegex(ValueError, "member digests"):
            verify_bundle(bundle_path=changed, trust=self.trust, reviewer_principal=self.reviewer,
                reviewer_policy_sha256=self.policy_sha)

    def test_portable_bundle_requires_external_trust_pins(self):
        bundle = self.capture.parent / "bundle.zip"
        self._export(bundle)
        with self.assertRaisesRegex(ValueError, "trust pins"):
            verify_bundle(bundle_path=bundle, trust={**self.trust, "seal_policy_sha256": "0" * 64},
                reviewer_principal=self.reviewer, reviewer_policy_sha256=self.policy_sha)

    def test_portable_bundle_rejects_path_traversal_member(self):
        bundle = self.capture.parent / "bundle.zip"
        self._export(bundle)
        changed = self.capture.parent / "traversal.zip"
        with zipfile.ZipFile(bundle, "r") as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_STORED) as target:
            for info in source.infolist():
                name = "../escape" if info.filename == "review/recheck-report.json" else info.filename
                target.writestr(name, source.read(info.filename))
        with self.assertRaisesRegex(ValueError, "unsafe member paths"):
            verify_bundle(bundle_path=changed, trust=self.trust, reviewer_principal=self.reviewer,
                reviewer_policy_sha256=self.policy_sha)

    def test_cli_create_and_verify_round_trip(self):
        script = Path(__file__).with_name("trial_archive_recheck_bundle.py")
        bundle = self.capture.parent / "cli-bundle.zip"
        pins = ["--auditor-principal", self.trust["auditor_principal"],
            "--auditor-policy-sha256", self.trust["auditor_policy_sha256"],
            "--seal-principal", self.trust["seal_principal"],
            "--seal-policy-sha256", self.trust["seal_policy_sha256"],
            "--reviewer-principal", self.reviewer, "--reviewer-policy-sha256", self.policy_sha]
        created = subprocess.run([sys.executable, str(script), "create", "--archive", str(self.archive),
            "--capture-dir", str(self.original), "--recheck-dir", str(self.recheck),
            "--recheck-report", str(self.report), "--review", str(self.receipt),
            "--allowed-signers", str(self.policy), "--output", str(bundle), *pins],
            capture_output=True, text=True)
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertEqual(json.loads(created.stdout)["decision"], "EXPORTED_VERIFIED_PACKET")
        verified = subprocess.run([sys.executable, str(script), "verify", "--bundle", str(bundle), *pins],
            capture_output=True, text=True)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(json.loads(verified.stdout)["decision"], "PASS")


if __name__ == "__main__":
    unittest.main()
