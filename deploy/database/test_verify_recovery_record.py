import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from verify_recovery_record import (
    CHECK_IDS,
    _unique_object,
    sign_record_bytes,
    validate_recovery_record,
    verify_record_signature,
)


TEMPLATE = Path(__file__).with_name("recovery-record.template.json")


class RecoveryRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.record = json.loads(TEMPLATE.read_text())

    def _complete_pass_record(self):
        self.record["decision"] = "PASS"
        self.record["scope"] = {
            "source_deployment_ref": "deployment:source-1",
            "source_backup_utc": "2026-12-05T09:55:00Z",
            "encrypted_backup_ref": "object://recovery/bundle-1",
            "encrypted_backup_sha256": "a" * 64,
            "restore_target_ref": "deployment:isolated-restore-1",
            "recovery_started_utc": "2026-12-05T10:00:00Z",
            "recovery_completed_utc": "2026-12-05T10:01:00Z",
        }
        self.record["objectives"] = {
            "rpo_limit_seconds": 600,
            "rpo_actual_seconds": 300,
            "rto_limit_seconds": 120,
            "rto_actual_seconds": 60,
        }
        self.record["review"] = {
            "operator_principal": "recovery-operator",
            "independent_reviewer_principal": "reviewer-2",
            "reviewed_utc": "2026-12-05T10:10:00Z",
            "review_status": "OPERATOR_REPORTED_UNVERIFIED",
        }
        for check_id in CHECK_IDS:
            artifact = self.root / f"{check_id}.json"
            artifact.write_text(json.dumps({"evidence": check_id}, sort_keys=True))
            self.record["checks"][check_id] = {
                "status": "PASS",
                "evidence": [{"path": artifact.name, "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest()}],
            }
        receipt = {
            "schema_version": 1,
            "receipt_id": "RETENTION-001",
            "observed_utc": "2026-12-05T09:00:00Z",
            "object": {"provider_ref": "provider:prod", "object_ref": "object://recovery/bundle-1",
                       "version_id": "version-1", "sha256": "a" * 64, "size_bytes": 1024},
            "protection": {"server_side_encrypted": True, "versioning_enabled": True,
                           "lock_mode": "COMPLIANCE", "retain_until_utc": "2027-12-05T09:00:00Z"},
            "policy": {"minimum_retention_days": 365, "access_policy_ref": "policy:recovery-read"},
        }
        artifact = self.root / "offhost-retention-receipt.json"
        artifact.write_text(json.dumps(receipt, sort_keys=True))
        provider_capture = self.root / "provider-retention-capture.json"
        provider_capture.write_text('{"capture":"operator-staged raw provider response"}')
        self.record["checks"]["offhost_retention"]["evidence"] = [
            {"path": artifact.name, "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest()},
            {"path": provider_capture.name, "sha256": hashlib.sha256(provider_capture.read_bytes()).hexdigest()},
        ]

    def test_not_run_template_is_valid_and_preserves_claim_boundary(self):
        result = validate_recovery_record(self.record, self.root)
        self.assertEqual(result["decision"], "NOT_RUN")
        self.assertFalse(result["assertions_authenticated"])

    def test_complete_pass_requires_and_verifies_all_staged_evidence(self):
        self._complete_pass_record()
        result = validate_recovery_record(self.record, self.root)
        self.assertEqual(result["decision"], "PASS")
        self.assertEqual(result["evidence_files_verified"], len(CHECK_IDS) + 1)
        self.assertEqual(result["evidence_bytes_verified"], sum(
            (self.root / entry["path"]).stat().st_size
            for check in self.record["checks"].values() for entry in check["evidence"]))

    def test_rejects_tampered_evidence_bytes(self):
        self._complete_pass_record()
        (self.root / "signed_backup.json").write_text("changed")
        with self.assertRaisesRegex(ValueError, "digest does not match exact file bytes"):
            validate_recovery_record(self.record, self.root)

    def test_offhost_retention_pass_binds_encrypted_backup_and_lock_window(self):
        self._complete_pass_record()
        receipt_path = self.root / "offhost-retention-receipt.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["object"]["sha256"] = "b" * 64
        receipt_path.write_text(json.dumps(receipt, sort_keys=True))
        self.record["checks"]["offhost_retention"]["evidence"][0]["sha256"] = hashlib.sha256(
            receipt_path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "does not match scope.encrypted_backup_sha256"):
            validate_recovery_record(self.record, self.root)

    def test_offhost_retention_pass_requires_raw_provider_capture(self):
        self._complete_pass_record()
        self.record["checks"]["offhost_retention"]["evidence"] = self.record["checks"][
            "offhost_retention"]["evidence"][:1]
        with self.assertRaisesRegex(ValueError, "normalized receipt and raw provider evidence"):
            validate_recovery_record(self.record, self.root)

    def test_offhost_retention_pass_rejects_short_lock_window(self):
        self._complete_pass_record()
        receipt_path = self.root / "offhost-retention-receipt.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["protection"]["retain_until_utc"] = "2026-12-06T09:00:00Z"
        receipt_path.write_text(json.dumps(receipt, sort_keys=True))
        self.record["checks"]["offhost_retention"]["evidence"][0]["sha256"] = hashlib.sha256(
            receipt_path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "shorter than the declared minimum"):
            validate_recovery_record(self.record, self.root)

    def test_offhost_retention_pass_requires_a_scoped_backup_digest(self):
        self._complete_pass_record()
        self.record["scope"]["encrypted_backup_sha256"] = None
        with self.assertRaisesRegex(ValueError, "requires scope.encrypted_backup_sha256"):
            validate_recovery_record(self.record, self.root)

    def test_rejects_evidence_path_traversal_and_symlinks(self):
        self._complete_pass_record()
        entry = self.record["checks"]["source_scope"]["evidence"][0]
        entry["path"] = "../outside.json"
        with self.assertRaisesRegex(ValueError, "stay beneath"):
            validate_recovery_record(self.record, self.root)
        entry["path"] = "link.json"
        (self.root / "link.json").symlink_to(self.root / "source_scope.json")
        with self.assertRaisesRegex(ValueError, "must not contain symlinks"):
            validate_recovery_record(self.record, self.root)

    def test_rejects_symlinked_parent_directories(self):
        self._complete_pass_record()
        (self.root / "actual").mkdir()
        artifact = self.root / "actual" / "evidence.json"
        artifact.write_text("staged")
        (self.root / "alias").symlink_to(self.root / "actual", target_is_directory=True)
        entry = self.record["checks"]["source_scope"]["evidence"][0]
        entry["path"] = "alias/evidence.json"
        entry["sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "must not contain symlinks"):
            validate_recovery_record(self.record, self.root)

    def test_rejects_directory_as_evidence_file(self):
        self._complete_pass_record()
        entry = self.record["checks"]["source_scope"]["evidence"][0]
        evidence = self.root / entry["path"]
        evidence.unlink()
        evidence.mkdir()
        with self.assertRaisesRegex(ValueError, "regular file"):
            validate_recovery_record(self.record, self.root)

    def test_rejects_evidence_mutated_during_descriptor_read(self):
        self._complete_pass_record()
        entry = self.record["checks"]["source_scope"]["evidence"][0]
        evidence = self.root / entry["path"]
        identity = evidence.stat()
        original_read = os.read
        changed = False

        def mutate_after_read(fd, count):
            nonlocal changed
            result = original_read(fd, count)
            opened = os.fstat(fd)
            if not changed and (opened.st_dev, opened.st_ino) == (identity.st_dev, identity.st_ino):
                changed = True
                evidence.write_bytes(b"changed while verifier held the descriptor")
            return result

        with mock.patch("verify_recovery_record.os.read", side_effect=mutate_after_read):
            with self.assertRaisesRegex(ValueError, "changed while being read"):
                validate_recovery_record(self.record, self.root)
        self.assertTrue(changed)

    def test_pass_requires_evidence_for_every_criterion(self):
        self.record["decision"] = "PASS"
        self.record["checks"]["source_scope"]["status"] = "PASS"
        with self.assertRaisesRegex(ValueError, "PASS requires at least one evidence"):
            validate_recovery_record(self.record, self.root)

    def test_rpo_and_rto_must_meet_predeclared_limits(self):
        self._complete_pass_record()
        self.record["objectives"]["rto_actual_seconds"] = 121
        self.record["scope"]["recovery_completed_utc"] = "2026-12-05T10:02:01Z"
        with self.assertRaisesRegex(ValueError, "RTO actual exceeds"):
            validate_recovery_record(self.record, self.root)

    def test_rto_measurement_must_match_the_recorded_utc_window(self):
        self._complete_pass_record()
        self.record["objectives"]["rto_actual_seconds"] = 58
        with self.assertRaisesRegex(ValueError, "must match the UTC recovery window"):
            validate_recovery_record(self.record, self.root)

    def test_independent_review_cannot_name_the_operator_as_reviewer(self):
        self._complete_pass_record()
        self.record["review"]["independent_reviewer_principal"] = "recovery-operator"
        with self.assertRaisesRegex(ValueError, "distinct operator/reviewer"):
            validate_recovery_record(self.record, self.root)

    def test_decision_must_follow_fail_closed_check_states(self):
        self.record["checks"]["restore"]["status"] = "FAIL"
        with self.assertRaisesRegex(ValueError, "decision must be HOLD"):
            validate_recovery_record(self.record, self.root)

    def test_recovery_completion_cannot_precede_start(self):
        self._complete_pass_record()
        self.record["scope"]["recovery_completed_utc"] = "2026-12-05T09:59:00Z"
        with self.assertRaisesRegex(ValueError, "must not precede recovery start"):
            validate_recovery_record(self.record, self.root)

    def test_duplicate_json_keys_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            _unique_object([("decision", "PASS"), ("decision", "NOT_RUN")])

    def test_malformed_json_types_fail_with_validation_errors_not_type_errors(self):
        record = copy.deepcopy(self.record)
        record["decision"] = []
        with self.assertRaisesRegex(ValueError, "decision must be"):
            validate_recovery_record(record, self.root)
        record = copy.deepcopy(self.record)
        record["checks"]["source_scope"]["status"] = []
        with self.assertRaisesRegex(ValueError, "status is invalid"):
            validate_recovery_record(record, self.root)
        record = copy.deepcopy(self.record)
        record["objectives"]["rto_limit_seconds"] = float("inf")
        with self.assertRaisesRegex(ValueError, "finite"):
            validate_recovery_record(record, self.root)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_real_openssh_signature_authenticates_exact_packet_bytes(self):
        raw = TEMPLATE.read_bytes()
        signing_key = self.root / "recovery-review-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(signing_key)],
                       check=True, capture_output=True, timeout=30)
        key_type, key_data, *_ = Path(f"{signing_key}.pub").read_text().split()
        allowed_signers = self.root / "allowed_signers"
        allowed_signers.write_text(f"recovery-reviewer {key_type} {key_data}\n")
        signature = self.root / "recovery-record.json.sig"

        created = sign_record_bytes(raw, signature, signing_key=signing_key,
                                    principal="recovery-reviewer")
        verified = verify_record_signature(raw, signature, allowed_signers,
                                           principal="recovery-reviewer")
        self.assertTrue(created["signature_created"])
        self.assertTrue(verified["signature_verified"])
        self.assertEqual(created["record_sha256"], verified["record_sha256"])
        with self.assertRaisesRegex(ValueError, "OpenSSH signature operation failed"):
            verify_record_signature(raw + b" ", signature, allowed_signers,
                                    principal="recovery-reviewer")
        with self.assertRaises(FileExistsError):
            sign_record_bytes(raw, signature, signing_key=signing_key,
                              principal="recovery-reviewer")

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_cli_sign_and_verify_round_trip_the_validated_packet(self):
        record_path = self.root / "recovery-record.json"
        record_path.write_bytes(TEMPLATE.read_bytes())
        signing_key = self.root / "recovery-review-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(signing_key)],
                       check=True, capture_output=True, timeout=30)
        key_type, key_data, *_ = Path(f"{signing_key}.pub").read_text().split()
        allowed_signers = self.root / "allowed_signers"
        allowed_signers.write_text(f"recovery-reviewer {key_type} {key_data}\n")
        signature = self.root / "recovery-record.json.sig"
        verifier = Path(__file__).with_name("verify_recovery_record.py")
        common = [sys.executable, str(verifier), str(record_path), "--evidence-root", str(self.root)]

        signed = subprocess.run(
            common + ["--signing-key", str(signing_key), "--signature-out", str(signature),
                      "--principal", "recovery-reviewer"],
            check=True, capture_output=True, text=True, timeout=30,
        )
        self.assertTrue(json.loads(signed.stdout)["signature_created"])
        verified = subprocess.run(
            common + ["--signature", str(signature), "--allowed-signers", str(allowed_signers),
                      "--principal", "recovery-reviewer"],
            check=True, capture_output=True, text=True, timeout=30,
        )
        verification_report = json.loads(verified.stdout)
        self.assertTrue(verification_report["signature_verified"])
        self.assertFalse(verification_report["assertions_authenticated"])
        record_path.write_bytes(record_path.read_bytes() + b" ")
        rejected = subprocess.run(
            common + ["--signature", str(signature), "--allowed-signers", str(allowed_signers),
                      "--principal", "recovery-reviewer"],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("OpenSSH signature operation failed", rejected.stderr)
        record = copy.deepcopy(self.record)
        record["objectives"]["rto_limit_seconds"] = 10 ** 1000
        with self.assertRaisesRegex(ValueError, "finite"):
            validate_recovery_record(record, self.root)


if __name__ == "__main__":
    unittest.main()
