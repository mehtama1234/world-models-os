import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from verify_telemetry_retention import validate_telemetry_retention_record
from validate_record import verify_pass_telemetry_retention


TEMPLATE = Path(__file__).with_name("telemetry-retention-record.template.json")


class TelemetryRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence_root = self.root / "evidence"
        self.evidence_root.mkdir()
        self.record = json.loads(TEMPLATE.read_text())

    def make_pass(self):
        raw = b"provider retention metadata capture"
        (self.evidence_root / "provider-capture.json").write_bytes(raw)
        restore_raw = b"restored Prometheus query check output"
        (self.evidence_root / "restore-query-check.json").write_bytes(restore_raw)
        self.record.update({
            "record_id": "TELEMETRY-RETENTION-001",
            "decision": "PASS",
            "observed_utc": "2026-12-05T12:00:00Z",
            "scope": {
                "deployment_ref": "deployment:metrics-prod-1",
                "prometheus_version": "3.8.1",
                "prometheus_retention_time": "30d",
                "coverage_start_utc": "2026-11-05T12:00:00Z",
                "coverage_end_utc": "2026-12-05T12:00:00Z",
                "archive_sha256": "a" * 64,
            },
            "object": {
                "provider_ref": "provider:prod",
                "object_ref": "object://metrics/archive-1",
                "version_id": "version-1",
                "sha256": "a" * 64,
                "size_bytes": 4096,
            },
            "protection": {
                "server_side_encrypted": True,
                "versioning_enabled": True,
                "lock_mode": "COMPLIANCE",
                "retain_until_utc": "2027-12-05T12:00:00Z",
            },
            "policy": {"minimum_retention_days": 365, "access_policy_ref": "policy:telemetry-read"},
            "restore": {
                "decision": "PASS",
                "target_deployment_ref": "deployment:metrics-restore-drill-1",
                "prometheus_version": "3.8.1",
                "archive_sha256": "a" * 64,
                "started_utc": "2026-12-05T12:05:00Z",
                "completed_utc": "2026-12-05T12:10:00Z",
                "duration_seconds": 300,
                "query_check_ref": "evidence://restore/query-check-001",
                "evidence": [{"path": "restore-query-check.json",
                              "sha256": hashlib.sha256(restore_raw).hexdigest()}],
            },
            "review": {
                "operator_principal": "metrics-operator",
                "independent_reviewer_principal": "metrics-reviewer",
                "reviewed_utc": "2026-12-05T13:00:00Z",
                "qualification_ref": "qualification:metrics-reviewer-17",
                "qualification_policy_sha256": "b" * 64,
                "conflict_check_ref": "conflict-check:metrics-reviewer-17",
                "review_status": "OPERATOR_REPORTED_UNVERIFIED",
            },
            "evidence": [{"path": "provider-capture.json", "sha256": hashlib.sha256(raw).hexdigest()}],
        })
        return self.record

    def test_not_run_template_preserves_unverified_boundary(self):
        report = validate_telemetry_retention_record(self.record, self.evidence_root,
                                                     expected_retention="30d")
        self.assertEqual(report["decision"], "NOT_RUN")
        self.assertFalse(report["assertions_authenticated"])

    def test_pass_binds_archive_window_and_remote_retention(self):
        report = validate_telemetry_retention_record(self.make_pass(), self.evidence_root,
                                                     expected_retention="30d")
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["evidence_files_verified"], 2)
        self.assertFalse(report["assertions_authenticated"])

    def test_rejects_preflight_retention_mismatch(self):
        with self.assertRaisesRegex(ValueError, "match the production preflight"):
            validate_telemetry_retention_record(self.make_pass(), self.evidence_root,
                                                 expected_retention="45d")

    def test_rejects_incomplete_archive_coverage(self):
        record = self.make_pass()
        record["scope"]["coverage_start_utc"] = "2026-11-20T12:00:00Z"
        with self.assertRaisesRegex(ValueError, "coverage must meet configured"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_rejects_short_remote_lock_window(self):
        record = self.make_pass()
        record["protection"]["retain_until_utc"] = "2026-12-06T12:00:00Z"
        with self.assertRaisesRegex(ValueError, "shorter than the declared minimum"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_rejects_remote_retention_policy_shorter_than_minimum(self):
        record = self.make_pass()
        record["policy"]["minimum_retention_days"] = 14
        with self.assertRaisesRegex(ValueError, "integer from 15 to 36500"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_rejects_object_digest_not_bound_to_archive(self):
        record = self.make_pass()
        record["object"]["sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "must match scope.archive_sha256"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_restore_drill_must_use_the_exact_retained_archive(self):
        record = self.make_pass()
        record["restore"]["archive_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "restore archive digest must match"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_restore_drill_uses_the_archived_prometheus_version(self):
        record = self.make_pass()
        record["restore"]["prometheus_version"] = "3.9.0"
        with self.assertRaisesRegex(ValueError, "must match the archived source version"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_restore_drill_requires_a_distinct_target_and_query_evidence(self):
        record = self.make_pass()
        record["restore"]["target_deployment_ref"] = record["scope"]["deployment_ref"]
        with self.assertRaisesRegex(ValueError, "distinct deployment reference"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")
        record = self.make_pass()
        record["restore"]["evidence"] = []
        with self.assertRaisesRegex(ValueError, "requires staged restore and query-check evidence"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_restore_duration_must_match_measured_utc_window(self):
        record = self.make_pass()
        record["restore"]["duration_seconds"] = 302
        with self.assertRaisesRegex(ValueError, "must match the recorded UTC restore window"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    def test_rejects_tampered_provider_evidence(self):
        record = self.make_pass()
        (self.evidence_root / "provider-capture.json").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "digest does not match exact file bytes"):
            validate_telemetry_retention_record(record, self.evidence_root,
                                                expected_retention="30d")

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_release_gate_requires_signed_review_and_authority_credential(self):
        record = self.make_pass()
        raw = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
        packet_path = self.root / "retention-record.json"
        packet_path.write_bytes(raw)
        key_path = self.root / "telemetry-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_path)],
                       check=True, capture_output=True, timeout=30)
        public_key = Path(str(key_path) + ".pub").read_text().split()
        signers = self.root / "allowed_signers"
        signers.write_text(f"metrics-reviewer {public_key[0]} {public_key[1]}\n")
        signers_sha256 = hashlib.sha256(signers.read_bytes()).hexdigest()
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key_path), "-n",
                        "worldos-telemetry-retention-v1", str(packet_path)],
                       check=True, capture_output=True, timeout=30)
        signature = Path(str(packet_path) + ".sig")

        authority_key = self.root / "qualification-authority-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(authority_key)],
                       check=True, capture_output=True, timeout=30)
        authority_public = Path(str(authority_key) + ".pub").read_text().split()
        authority_signers = self.root / "qualification-authority-signers"
        authority_signers.write_text(f"qualification-authority {authority_public[0]} {authority_public[1]}\n")
        authority_signers_sha256 = hashlib.sha256(authority_signers.read_bytes()).hexdigest()
        credential = {
            "schema_version": 1, "credential_id": "telemetry-review-credential-1",
            "reviewer_principal": "metrics-reviewer",
            "review_allowed_signers_sha256": signers_sha256,
            "qualification_ref": record["review"]["qualification_ref"],
            "qualification_policy_sha256": record["review"]["qualification_policy_sha256"],
            "scopes": ["private_telemetry_retention"],
            "valid_from_utc": "2026-12-01T00:00:00Z",
            "valid_until_utc": "2026-12-31T00:00:00Z",
        }
        credential_path = self.root / "reviewer-authorization.json"
        credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
                        "worldos-reviewer-authorization-v1", str(credential_path)],
                       check=True, capture_output=True, timeout=30)
        credential_signature = Path(str(credential_path) + ".sig")
        status_path = self.root / "reviewer-status.json"
        status = {
            "schema_version": 1, "status_id": "telemetry-reviewer-status-1", "sequence": 1,
            "previous_status_sha256": None,
            "issued_utc": "2026-12-05T12:55:00Z", "valid_until_utc": "2026-12-06T12:55:00Z",
            "revoked_credentials": [],
        }
        status_path.write_text(json.dumps(status, sort_keys=True, indent=2) + "\n")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
                        "worldos-reviewer-authorization-status-v1", str(status_path)],
                       check=True, capture_output=True, timeout=30)
        status_signature = Path(str(status_path) + ".sig")
        status_history = self.root / "status-history.json"
        status_history.write_text(json.dumps({
            "schema_version": 1, "history_id": "telemetry-status-history-1",
            "qualification_authority_principal": "qualification-authority",
            "statuses": [{"status": status_path.name, "signature": status_signature.name,
                          "allowed_signers": authority_signers.name,
                          "principal": "qualification-authority",
                          "allowed_signers_sha256": authority_signers_sha256,
                          "expected_sha256": hashlib.sha256(status_path.read_bytes()).hexdigest()}],
        }, sort_keys=True, indent=2) + "\n")
        status_history_sha256 = hashlib.sha256(status_history.read_bytes()).hexdigest()
        checkpoint_path = self.root / "reviewer-status-checkpoint.json"
        checkpoint = {
            "schema_version": 1, "checkpoint_id": "telemetry-reviewer-checkpoint-1",
            "minimum_sequence": 1,
            "previous_checkpoint_sha256": None,
            "authority_allowed_signers_sha256": authority_signers_sha256,
            "status_history_manifest_sha256": status_history_sha256,
            "status_tip_sha256": hashlib.sha256(status_path.read_bytes()).hexdigest(),
            "status_tip_sequence": status["sequence"],
            "issued_utc": "2026-12-05T12:55:00Z", "valid_until_utc": "2026-12-06T12:55:00Z",
        }
        checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
        checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
        checkpoint_key = self.root / "checkpoint-approver-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(checkpoint_key)],
                       check=True, capture_output=True, timeout=30)
        checkpoint_public = Path(str(checkpoint_key) + ".pub").read_text().split()
        checkpoint_signers = self.root / "checkpoint-approver-signers"
        checkpoint_signers.write_text(f"checkpoint-approver {checkpoint_public[0]} {checkpoint_public[1]}\n")
        checkpoint_signers_sha256 = hashlib.sha256(checkpoint_signers.read_bytes()).hexdigest()
        checkpoint_signature = Path(str(checkpoint_path) + ".sig")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(checkpoint_key), "-n",
                        "worldos-reviewer-authorization-status-checkpoint-v1", str(checkpoint_path)],
                       check=True, capture_output=True, timeout=30)
        checkpoint_history = self.root / "checkpoint-history.json"
        checkpoint_history.write_text(json.dumps({
            "schema_version": 1, "history_id": "telemetry-checkpoint-history-1",
            "qualification_authority_principal": "qualification-authority",
            "checkpoints": [{"checkpoint": checkpoint_path.name, "signature": checkpoint_signature.name,
                             "allowed_signers": checkpoint_signers.name, "principal": "checkpoint-approver",
                             "allowed_signers_sha256": checkpoint_signers_sha256,
                             "authority_allowed_signers_sha256": authority_signers_sha256,
                             "expected_sha256": checkpoint_sha256}],
        }, sort_keys=True, indent=2) + "\n")
        checkpoint_history_sha256 = hashlib.sha256(checkpoint_history.read_bytes()).hexdigest()
        credential_bytes = credential_path.read_bytes()

        initial_report = validate_telemetry_retention_record(record, self.evidence_root,
                                                             expected_retention="30d")
        initial_report.update({
            "record_sha256": hashlib.sha256(raw).hexdigest(),
            "signature_verified": True,
            "review_signature_sha256": hashlib.sha256(signature.read_bytes()).hexdigest(),
            "signer_principal": "metrics-reviewer",
            "allowed_signers_sha256": signers_sha256,
            "reviewer_authorization_credential_signature_verified": True,
            "reviewer_authorization_credential_sha256": hashlib.sha256(credential_path.read_bytes()).hexdigest(),
            "reviewer_authorization_signature_sha256": hashlib.sha256(credential_signature.read_bytes()).hexdigest(),
            "qualification_authority_principal": "qualification-authority",
            "qualification_authority_allowed_signers_sha256": authority_signers_sha256,
            "reviewer_authorization_status_sha256": hashlib.sha256(status_path.read_bytes()).hexdigest(),
            "reviewer_authorization_status_signature_sha256": hashlib.sha256(status_signature.read_bytes()).hexdigest(),
            "reviewer_authorization_status_id": "telemetry-reviewer-status-1",
            "reviewer_authorization_status_sequence": 1,
            "reviewer_authorization_status_history_manifest_sha256": status_history_sha256,
            "reviewer_authorization_status_history_count": 1,
            "reviewer_authorization_checkpoint_sha256": checkpoint_sha256,
            "reviewer_authorization_checkpoint_id": "telemetry-reviewer-checkpoint-1",
            "reviewer_authorization_checkpoint_minimum_sequence": 1,
            "reviewer_authorization_checkpoint_status_history_manifest_sha256": status_history_sha256,
            "reviewer_authorization_checkpoint_status_tip_sha256": hashlib.sha256(status_path.read_bytes()).hexdigest(),
            "reviewer_authorization_checkpoint_status_tip_sequence": 1,
            "reviewer_authorization_checkpoint_authority_allowed_signers_sha256": authority_signers_sha256,
            "reviewer_authorization_checkpoint_signature_sha256": hashlib.sha256(checkpoint_signature.read_bytes()).hexdigest(),
            "reviewer_authorization_checkpoint_approver_principal": "checkpoint-approver",
            "reviewer_authorization_checkpoint_allowed_signers_sha256": checkpoint_signers_sha256,
            "reviewer_authorization_checkpoint_signature_verified": True,
            "reviewer_authorization_checkpoint_history_manifest_sha256": checkpoint_history_sha256,
            "reviewer_authorization_checkpoint_history_count": 1,
            "reviewer_identity_verified": False,
            "reviewer_qualification_verified": False,
        })
        initial_report["scope"] = (
            "declared telemetry object metadata and exact staged evidence bytes; reviewer authorization signature "
            "validates a scoped declaration only; identity, qualification, provider facts, and independent judgment "
            "are not authenticated"
        )
        initial_report["assertions_authenticated"] = False
        report_bytes = (json.dumps(initial_report, sort_keys=True, indent=2) + "\n").encode()
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        release_record = {"checks": {"private_telemetry_and_alerting": {"evidence": [
            {"ref": "evidence://release/telemetry-retention-packet", "sha256": hashlib.sha256(raw).hexdigest()},
            {"ref": "evidence://release/telemetry-retention-report", "sha256": report_digest},
            {"ref": "evidence://release/reviewer-checkpoint-history", "sha256": checkpoint_history_sha256},
            {"ref": "evidence://release/reviewer-status-history", "sha256": status_history_sha256},
        ]}}}
        output = self.root / "verified-report.json"
        verification_args = (
            credential_path, credential_signature, checkpoint_path, checkpoint_sha256,
            checkpoint_signature, checkpoint_signers, "checkpoint-approver", checkpoint_signers_sha256,
            checkpoint_history, checkpoint_history_sha256,
            status_history, status_history_sha256,
            status_path, status_signature,
            authority_signers, "qualification-authority", authority_signers_sha256,
        )
        credential["scopes"] = ["monitoring_evidence_retention"]
        credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
        with self.assertRaisesRegex(ValueError, "scope must be private_telemetry_retention only"):
            verify_pass_telemetry_retention(
                release_record, packet_path, self.evidence_root, self.root / "bad-scope-report.json",
                signature, signers, "metrics-reviewer", signers_sha256, *verification_args,
                expected_retention="30d")
        credential_path.write_bytes(credential_bytes)
        with self.assertRaisesRegex(ValueError, "allowed-signers policy does not match its pinned digest"):
            verify_pass_telemetry_retention(
                release_record, packet_path, self.evidence_root, self.root / "bad-digest-report.json",
                signature, signers, "metrics-reviewer", "b" * 64, *verification_args,
                expected_retention="30d")
        digest = verify_pass_telemetry_retention(
            release_record, packet_path, self.evidence_root, output, signature, signers,
            "metrics-reviewer", signers_sha256, *verification_args, expected_retention="30d")
        self.assertEqual(digest, report_digest)
        report = json.loads(output.read_text())
        self.assertFalse(report["assertions_authenticated"])
        self.assertFalse(report["reviewer_identity_verified"])
        self.assertFalse(report["reviewer_qualification_verified"])
        self.assertTrue(report["reviewer_authorization_credential_signature_verified"])
        self.assertEqual(report["reviewer_authorization_credential_sha256"],
                         hashlib.sha256(credential_path.read_bytes()).hexdigest())
        unpinned_history_record = json.loads(json.dumps(release_record))
        unpinned_history_record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
            item for item in unpinned_history_record["checks"]["private_telemetry_and_alerting"]["evidence"]
            if item["sha256"] != checkpoint_history_sha256
        ]
        with self.assertRaisesRegex(ValueError, "must pin the reviewer checkpoint history manifest"):
            verify_pass_telemetry_retention(
                unpinned_history_record, packet_path, self.evidence_root,
                self.root / "unpinned-history-report.json", signature, signers,
                "metrics-reviewer", signers_sha256, *verification_args, expected_retention="30d")
        unpinned_status_history_record = json.loads(json.dumps(release_record))
        unpinned_status_history_record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
            item for item in unpinned_status_history_record["checks"]["private_telemetry_and_alerting"]["evidence"]
            if item["sha256"] != status_history_sha256
        ]
        with self.assertRaisesRegex(ValueError, "must pin the reviewer status history manifest"):
            verify_pass_telemetry_retention(
                unpinned_status_history_record, packet_path, self.evidence_root,
                self.root / "unpinned-status-history-report.json", signature, signers,
                "metrics-reviewer", signers_sha256, *verification_args, expected_retention="30d")

    def test_rejects_review_principal_mismatch(self):
        record = self.make_pass()
        packet = self.root / "retention-record.json"
        packet.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "principal must match"):
            verify_pass_telemetry_retention(
                {"checks": {"private_telemetry_and_alerting": {"evidence": []}}},
                packet, self.evidence_root, self.root / "out.json",
                self.root / "signature", self.root / "signers", "wrong-reviewer", "a" * 64,
                self.root / "credential.json", self.root / "credential.sig",
                self.root / "status-checkpoint.json", "e" * 64,
                self.root / "status-checkpoint.sig", self.root / "checkpoint-signers",
                "checkpoint-approver", "f" * 64,
                self.root / "history.json", "c" * 64,
                self.root / "status-history.json", "b" * 64,
                self.root / "status.json", self.root / "status.sig",
                self.root / "authority-signers", "qualification-authority", "d" * 64,
                expected_retention="30d")


if __name__ == "__main__":
    unittest.main()
