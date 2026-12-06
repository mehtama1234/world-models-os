import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("economics_retention_review", ROOT / "retention_review.py")
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)


class EconomicsRetentionReviewTests(unittest.TestCase):
    def setUp(self):
        self.case = importlib.import_module("test_retention").EconomicsRetentionTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        record = json.loads(self.case.record_path.read_text())
        record["object"].update({
            "provider_ref": "arn:aws:s3:::worldos-retention-test",
            "object_ref": "s3://worldos-retention-test/economics/portable.zip",
            "version_id": "version-42",
        })
        self.case.record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        self.case.record_path.chmod(0o600)
        self.report_path = self.case.packet_case.root / "retention-verification.json"
        self.assertion_path = self.case.packet_case.root / "retention-review.json"
        self.signature_path = self.case.packet_case.root / "retention-review.json.sig"
        self.final_report = self.case.packet_case.root / "signed-retention-review.json"
        self.operator_report = self.case._verify(restored=self.case.restored)
        self.report_bytes = (json.dumps(self.operator_report, sort_keys=True, indent=2) + "\n").encode()
        self.report_path.write_bytes(self.report_bytes)
        self.report_path.chmod(0o600)
        self.recheck_report_path = self.case.packet_case.root / "provider-recheck.json"

    def _prepare_and_sign(self, *, principal="retention-reviewer", key=None, signers=None,
                          outcome="REJECT", note="I checked the versioned object and restore capture."):
        case = self.case.packet_case
        record = json.loads(self.case.record_path.read_text())
        recheck_report = {
            "schema_version": 1,
            "decision": "READY_FOR_INDEPENDENT_PROVIDER_RECHECK",
            "provider": "aws-s3",
            "bucket": "worldos-retention-test",
            "key": "economics/portable.zip",
            "version_id": "version-42",
            "source_bundle_sha256": self.operator_report["bundle_sha256"],
            "original_caller_arn": record["operator"]["principal"],
            "recheck_caller_arn": "arn:aws:sts::123456789012:assumed-role/independent-reviewer/session",
            "distinct_caller_principal_claimed": True,
            "object_protection_matches": True,
            "public_access_policy_matches": True,
            "retrieved_bundle_matches": True,
            "original_capture_manifest_sha256": "a" * 64,
            "recheck_capture_manifest_sha256": "b" * 64,
            "recheck_capture_offline_decision": "READY_FOR_OFFLINE_RECORD_REVIEW",
            "provider_rechecked": True,
            "provider_responses_authenticated": False,
            "reviewer_identity_verified": False,
            "reviewer_qualification_verified": False,
            "scope": review.PROVIDER_RECHECK_SCOPE,
        }
        self.recheck_report_path.write_text(json.dumps(recheck_report, sort_keys=True, indent=2) + "\n")
        self.recheck_report_path.chmod(0o600)
        assertion = review.prepare_assertion(
            self.case.record_path, self.report_path, reviewer_principal=principal,
            outcome=outcome, review_note=note, reviewed_utc="2026-12-06T11:30:00Z",
            qualification_ref="credential:retention-reviewer",
            qualification_policy_sha256="f" * 64,
            conflict_check_ref="conflict-check:retention-2026-12-06",
            provider_recheck_report_path=self.recheck_report_path,
            bundle_path=self.case.bundle, restored_bundle_path=self.case.restored,
            evidence_root=self.case.evidence_root,
            preparer_allowed_signers_sha256=self.case.preparer_sha,
            reviewer_allowed_signers_sha256=self.case.reviewer_sha,
        )
        self.assertion_path.write_bytes(assertion)
        self.assertion_path.chmod(0o600)
        if key is None or signers is None:
            key, signers = case._make_key(principal)
        self.signature_path = case._sign(assertion, key, review.NAMESPACE, "retention-review")
        self.signers = signers
        return assertion

    def _verify(self):
        case = self.case
        return review.verify_signed_review(
            case.bundle, case.restored, case.record_path, case.evidence_root,
            self.report_path, self.assertion_path, self.signature_path, self.signers,
            preparer_allowed_signers_sha256=case.preparer_sha,
            reviewer_allowed_signers_sha256=case.reviewer_sha,
            review_allowed_signers_sha256=hashlib.sha256(self.signers.read_bytes()).hexdigest(),
            provider_recheck_report_path=self.recheck_report_path,
            now=case.now,
        )

    def test_signed_review_binds_record_and_deterministic_report(self):
        self._prepare_and_sign()
        result = self._verify()
        self.assertEqual(result["decision"], "SIGNED_RETENTION_REJECTION_BOUND")
        self.assertTrue(result["review_signature_verified"])
        self.assertFalse(result["reviewer_identity_verified"])
        self.assertFalse(result["reviewer_qualification_verified"])
        self.assertFalse(result["provider_queried"])
        self.assertFalse(result["offhost_retention_verified"])
        self.assertTrue(result["provider_recheck_verified"])
        self.assertEqual(len(result["provider_recheck_report_sha256"]), 64)

    def test_rejects_accept_for_not_run_record(self):
        report = {"schema_version": 2, "decision": "NOT_RUN",
                  "record_sha256": hashlib.sha256(self.case.record_path.read_bytes()).hexdigest()}
        self.report_path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        with self.assertRaisesRegex(ValueError, "ACCEPT is permitted only"):
            review.prepare_assertion(
                self.case.record_path, self.report_path, reviewer_principal="retention-reviewer",
                outcome="ACCEPT", review_note="not ready", reviewed_utc="2026-12-06T11:30:00Z",
                qualification_ref="credential:retention-reviewer",
                qualification_policy_sha256="f" * 64,
                conflict_check_ref="conflict-check:test",
            )

    def test_rejects_accept_without_provider_recheck(self):
        with self.assertRaisesRegex(ValueError, "ACCEPT requires a bound independent provider recheck"):
            review.prepare_assertion(
                self.case.record_path, self.report_path, reviewer_principal="retention-reviewer",
                outcome="ACCEPT", review_note="accept without a second profile recheck",
                reviewed_utc="2026-12-06T11:30:00Z", qualification_ref="credential:reviewer",
                qualification_policy_sha256="f" * 64, conflict_check_ref="conflict-check:test",
            )

    def test_rejects_forged_ready_report_before_accept_assertion(self):
        report = json.loads(self.report_path.read_text())
        report["offhost_retention_verified"] = True
        self.report_path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        self.report_path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "verification report differs from the deterministic current report"):
            self._prepare_and_sign(outcome="ACCEPT")
        self.assertFalse(self.assertion_path.exists())

    def test_rejects_recheck_report_for_another_bundle_or_operator(self):
        self._prepare_and_sign(outcome="REJECT")
        report = json.loads(self.recheck_report_path.read_text())
        report["original_caller_arn"] = "another-operator"
        self.recheck_report_path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        self.recheck_report_path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "does not bind a matching"):
            review.prepare_assertion(
                self.case.record_path, self.report_path, reviewer_principal="retention-reviewer",
                outcome="REJECT", review_note="wrong source scope", reviewed_utc="2026-12-06T11:30:00Z",
                qualification_ref="credential:reviewer", qualification_policy_sha256="f" * 64,
                conflict_check_ref="conflict-check:test",
                provider_recheck_report_path=self.recheck_report_path,
            )

    def test_rejects_unknown_provider_recheck_report_fields(self):
        self._prepare_and_sign(outcome="REJECT")
        report = json.loads(self.recheck_report_path.read_text())
        report["unreviewed_extension"] = "must not be silently accepted"
        self.recheck_report_path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        self.recheck_report_path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "provider recheck report must be a deterministic JSON object"):
            self._verify()

    def test_rejects_provider_recheck_for_another_s3_object(self):
        self._prepare_and_sign(outcome="REJECT")
        original = json.loads(self.recheck_report_path.read_text())
        for field, replacement in (
            ("bucket", "another-retention-bucket"),
            ("key", "economics/another.zip"),
            ("version_id", "another-version"),
        ):
            with self.subTest(field=field):
                report = dict(original)
                report[field] = replacement
                self.recheck_report_path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
                self.recheck_report_path.chmod(0o600)
                with self.assertRaisesRegex(ValueError, "does not match the retention record object"):
                    self._verify()

    def test_rejects_provider_recheck_scope_inflation(self):
        self._prepare_and_sign(outcome="REJECT")
        report = json.loads(self.recheck_report_path.read_text())
        report["scope"] = "AWS identity and provider responses independently authenticated"
        self.recheck_report_path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        self.recheck_report_path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "does not bind a matching, offline-verified second capture"):
            self._verify()

    def test_review_signature_binds_exact_provider_recheck_report(self):
        self._prepare_and_sign(outcome="REJECT")
        original_digest = hashlib.sha256(self.recheck_report_path.read_bytes()).hexdigest()
        result = self._verify()
        self.assertEqual(result["provider_recheck_report_sha256"], original_digest)
        recheck = json.loads(self.recheck_report_path.read_text())
        recheck["public_access_policy_matches"] = False
        self.recheck_report_path.write_text(json.dumps(recheck, sort_keys=True, indent=2) + "\n")
        self.recheck_report_path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "provider recheck report does not bind"):
            self._verify()

    def test_rejects_operator_self_review(self):
        with self.assertRaisesRegex(ValueError, "differ from the declared operator"):
            review.prepare_assertion(
                self.case.record_path, self.report_path, reviewer_principal="retention-operator",
                outcome="ACCEPT", review_note="self review", reviewed_utc="2026-12-06T11:30:00Z",
                qualification_ref="credential:retention-reviewer",
                qualification_policy_sha256="f" * 64,
                conflict_check_ref="conflict-check:test",
            )

    def test_rejects_changed_record_or_report_after_signing(self):
        self._prepare_and_sign()
        self.report_path.write_bytes(self.report_bytes + b" ")
        self.report_path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "differs from the deterministic"):
            self._verify()

    def test_rejects_changed_retention_record_after_signing(self):
        self._prepare_and_sign()
        record = json.loads(self.case.record_path.read_text())
        record["object"]["object_ref"] = "bucket/other-object.zip"
        self.case.record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        with self.assertRaises(ValueError):
            self._verify()

    def test_rejects_reuse_of_economics_preparer_or_reviewer_key(self):
        case = self.case.packet_case
        self._prepare_and_sign(principal="independent-reviewer", key=case.reviewer_key,
                               signers=case.reviewer_signers)
        with self.assertRaisesRegex(ValueError, "key must differ"):
            self._verify()

    def test_rejects_signature_under_a_mismatched_policy_pin(self):
        self._prepare_and_sign(outcome="ACCEPT")
        with self.assertRaisesRegex(ValueError, "policy does not match"):
            review.verify_signed_review(
                self.case.bundle, self.case.restored, self.case.record_path,
                self.case.evidence_root, self.report_path, self.assertion_path,
                self.signature_path, self.signers,
                preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha,
                review_allowed_signers_sha256="0" * 64, now=self.case.now,
                provider_recheck_report_path=self.recheck_report_path,
            )

    def test_binds_signed_reviewer_credential_and_current_status_chain(self):
        self._prepare_and_sign(outcome="ACCEPT")
        authorization = {
            "credential": "credential.json", "credential_signature": "credential.json.sig",
            "authority_allowed_signers": "authority.allowed_signers", "authority_principal": "qualification-authority",
            "authority_allowed_signers_sha256": "1" * 64, "checkpoint": "checkpoint.json",
            "checkpoint_sha256": "2" * 64, "checkpoint_signature": "checkpoint.json.sig",
            "checkpoint_allowed_signers": "checkpoint.allowed_signers", "checkpoint_principal": "checkpoint-approver",
            "checkpoint_allowed_signers_sha256": "3" * 64, "checkpoint_history": "checkpoint-history.json",
            "checkpoint_history_sha256": "4" * 64, "status_history": "status-history.json",
            "status_history_sha256": "5" * 64, "status": "status.json", "status_signature": "status.json.sig",
        }
        credential_report = {
            "credential_sha256": "6" * 64, "status_sha256": "7" * 64,
            "status_sequence": "4", "checkpoint_sha256": "8" * 64,
        }
        with patch.object(review, "verify_reviewer_credential", return_value=credential_report) as verifier:
            result = review.verify_signed_review(
                self.case.bundle, self.case.restored, self.case.record_path, self.case.evidence_root,
                self.report_path, self.assertion_path, self.signature_path, self.signers,
                preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha,
                review_allowed_signers_sha256=hashlib.sha256(self.signers.read_bytes()).hexdigest(),
                provider_recheck_report_path=self.recheck_report_path,
                authorization=authorization, now=self.case.now,
            )
        self.assertTrue(result["reviewer_authorization_credential_signature_verified"])
        self.assertTrue(result["provider_recheck_verified"])
        self.assertEqual(result["decision"], "SIGNED_RETENTION_REVIEW_BOUND")
        self.assertEqual(result["reviewer_authorization_credential_sha256"], "6" * 64)
        self.assertEqual(result["reviewer_authorization_status_sequence"], "4")
        self.assertFalse(result["reviewer_qualification_verified"])
        self.assertEqual(verifier.call_args.kwargs["required_scope"], "economics_retention_review")
        self.assertEqual(verifier.call_args.kwargs["reviewer_principal"], "retention-reviewer")

    def test_rejects_partial_reviewer_authorization_inputs(self):
        self._prepare_and_sign(outcome="ACCEPT")
        with self.assertRaisesRegex(ValueError, "inputs must be complete"):
            review.verify_signed_review(
                self.case.bundle, self.case.restored, self.case.record_path, self.case.evidence_root,
                self.report_path, self.assertion_path, self.signature_path, self.signers,
                preparer_allowed_signers_sha256=self.case.preparer_sha,
                reviewer_allowed_signers_sha256=self.case.reviewer_sha,
                review_allowed_signers_sha256=hashlib.sha256(self.signers.read_bytes()).hexdigest(),
                provider_recheck_report_path=self.recheck_report_path,
                authorization={}, now=self.case.now,
            )

    def test_cli_prepares_private_assertion_and_verifies_signed_review(self):
        self._prepare_and_sign()
        result_path = self.case.packet_case.root / "cli-review-report.json"
        completed = subprocess.run([
            sys.executable, str(ROOT / "retention_review.py"), "verify",
            "--bundle", str(self.case.bundle), "--restored-bundle", str(self.case.restored),
            "--record", str(self.case.record_path), "--evidence-root", str(self.case.evidence_root),
            "--report", str(self.report_path), "--assertion", str(self.assertion_path),
            "--signature", str(self.signature_path), "--allowed-signers", str(self.signers),
            "--provider-recheck-report", str(self.recheck_report_path),
            "--preparer-allowed-signers-sha256", self.case.preparer_sha,
            "--reviewer-allowed-signers-sha256", self.case.reviewer_sha,
            "--review-allowed-signers-sha256", hashlib.sha256(self.signers.read_bytes()).hexdigest(),
            "--report-out", str(result_path),
        ], text=True, capture_output=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(result_path.read_text())["decision"], "SIGNED_RETENTION_REJECTION_BOUND")


if __name__ == "__main__":
    unittest.main()
