from __future__ import annotations

import hashlib
import json
import stat
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from monitoring_evidence_bundle import BundleError, export_bundle
from reviewer_authorization import REVIEWER_AUTHORIZATION_NAMESPACE
from test_monitoring_evidence_bundle import MonitoringEvidenceBundleTests
from verify_monitoring_evidence_retention import (
    RetentionError,
    REVIEW_SIGNATURE_NAMESPACE,
    initialize_record,
    main as retention_main,
    verify_record,
)


class MonitoringEvidenceRetentionTests(unittest.TestCase):
    def _bundle(self, root: Path) -> Path:
        fixture = MonitoringEvidenceBundleTests()
        receipt, artifact, ci, record = fixture._inputs(root)
        private = root / "bundle-output"
        private.mkdir(mode=0o700)
        private.chmod(0o700)
        output = private / "monitoring-evidence.zip"
        export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                      ci_report_path=ci, release_record_path=record, output_path=output)
        return output

    def _record(self, root: Path) -> tuple[Path, Path, Path]:
        bundle = self._bundle(root)
        restored_bundle = root / "restored-monitoring-evidence.zip"
        restored_bundle.write_bytes(bundle.read_bytes())
        packet_path = root / "retention-record.json"
        initialize_record(bundle, packet_path)
        packet = json.loads(packet_path.read_text())
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
        observed = datetime.now(timezone.utc).replace(microsecond=0)
        start = observed - timedelta(minutes=2)
        end = observed - timedelta(minutes=1)
        packet["object"] = {
            "provider_ref": "provider:operator-selected", "object_ref": "opaque/object/ref",
            "version_id": "opaque-version-17", "sha256": digest,
            "size_bytes": bundle.stat().st_size,
        }
        packet["protection"] = {
            "server_side_encrypted": True, "versioning_enabled": True,
            "lock_mode": "COMPLIANCE", "retain_until_utc": (observed + timedelta(days=120)).isoformat().replace("+00:00", "Z"),
        }
        packet["policy"] = {"minimum_retention_days": 90, "access_policy_ref": "opaque-policy:worldos-evidence"}
        packet["restore"] = {
            "target_ref": "isolated-restore-target", "retrieved_bundle_sha256": digest,
            "started_utc": start.isoformat().replace("+00:00", "Z"),
            "completed_utc": end.isoformat().replace("+00:00", "Z"),
        }
        packet["operator"] = {"principal": "operator-asserted", "observed_utc": observed.isoformat().replace("+00:00", "Z")}
        evidence_root = root / "evidence"
        evidence_root.mkdir(mode=0o700)
        for kind in ("provider_object_capture", "access_policy_capture", "restore_capture"):
            path = evidence_root / f"{kind}.json"
            payload = json.dumps({"synthetic_test_fixture": True, "kind": kind}, sort_keys=True).encode()
            path.write_bytes(payload)
            packet["evidence"].append({"kind": kind, "path": path.name, "sha256": hashlib.sha256(payload).hexdigest()})
        packet_path.write_text(json.dumps(packet, sort_keys=True, indent=2) + "\n")
        return bundle, restored_bundle, packet_path, evidence_root

    def test_initializer_binds_exact_bundle_and_keeps_decision_not_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = self._bundle(root)
            packet_path = root / "retention.json"
            packet = initialize_record(bundle, packet_path)
            self.assertEqual(packet["decision"], "NOT_RUN")
            self.assertEqual(packet["bundle_source"]["bundle_sha256"], hashlib.sha256(bundle.read_bytes()).hexdigest())
            self.assertEqual(packet["bundle_source"]["bundle_size_bytes"], bundle.stat().st_size)
            report = verify_record(bundle, packet_path, root)
            self.assertEqual(report["decision"], "NOT_RUN")
            self.assertIn("object.object_ref", report["missing"])
            self.assertFalse(report["offhost_retention_verified"])

    def test_complete_external_assertion_packet_is_only_ready_for_human_review(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle, restored, packet, evidence = self._record(Path(directory))
            report = verify_record(bundle, packet, evidence, restored)
            self.assertEqual(report["decision"], "READY_FOR_INDEPENDENT_REVIEW")
            self.assertFalse(report["assertions_authenticated"])
            self.assertFalse(report["production_identity_verified"])
            self.assertFalse(report["offhost_retention_verified"])
            self.assertFalse(report["reviewer_identity_verified"])
            self.assertEqual(len(report["evidence"]), 3)

    def test_rejects_object_or_restore_digest_mismatch_and_short_retention(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle, restored, packet_path, evidence = self._record(root)
            packet = json.loads(packet_path.read_text())
            packet["object"]["sha256"] = "0" * 64
            packet_path.write_text(json.dumps(packet))
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)
            packet["object"]["sha256"] = packet["bundle_source"]["bundle_sha256"]
            packet["restore"]["retrieved_bundle_sha256"] = "1" * 64
            packet_path.write_text(json.dumps(packet))
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)
            packet["restore"]["retrieved_bundle_sha256"] = packet["bundle_source"]["bundle_sha256"]
            packet["protection"]["retain_until_utc"] = "2026-12-07T00:00:00Z"
            packet_path.write_text(json.dumps(packet))
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)

    def test_rejects_expired_retention_and_future_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle, restored, packet_path, evidence = self._record(root)
            packet = json.loads(packet_path.read_text())
            packet["protection"]["retain_until_utc"] = "2000-01-01T00:00:00Z"
            packet_path.write_text(json.dumps(packet))
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)
            packet["protection"]["retain_until_utc"] = "2027-12-06T00:00:00Z"
            packet["operator"]["observed_utc"] = "2027-01-01T00:00:00Z"
            packet_path.write_text(json.dumps(packet))
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)

    def test_rejects_tampered_or_symlinked_provider_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle, restored, packet_path, evidence = self._record(root)
            first = evidence / "provider_object_capture.json"
            first.write_text("tampered")
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)
            first.unlink()
            outside = root / "outside.json"
            outside.write_text("private")
            first.symlink_to(outside)
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)

    def test_requires_private_evidence_root_and_not_run_input_decision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle, restored, packet_path, evidence = self._record(root)
            evidence.chmod(0o755)
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)
            evidence.chmod(0o700)
            packet = json.loads(packet_path.read_text())
            packet["decision"] = "PASS"
            packet_path.write_text(json.dumps(packet))
            with self.assertRaises(RetentionError):
                verify_record(bundle, packet_path, evidence, restored)

    def test_requires_the_retrieved_bundle_bytes_to_match(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle, restored, packet, evidence = self._record(Path(directory))
            restored.write_bytes(b"not the original evidence bundle")
            with self.assertRaises(BundleError):
                verify_record(bundle, packet, evidence, restored)

    def test_cli_initializes_and_verifies_private_no_overwrite_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle, restored, packet, evidence = self._record(root)
            report = root / "retention-verification.json"
            self.assertEqual(retention_main([
                "verify", "--bundle", str(bundle), "--restored-bundle", str(restored),
                "--record", str(packet), "--evidence-root", str(evidence), "--report-out", str(report),
            ]), 0)
            self.assertEqual(stat.S_IMODE(report.stat().st_mode), 0o600)
            self.assertEqual(json.loads(report.read_text())["decision"], "READY_FOR_INDEPENDENT_REVIEW")
            self.assertEqual(retention_main([
                "verify", "--bundle", str(bundle), "--restored-bundle", str(restored),
                "--record", str(packet), "--evidence-root", str(evidence), "--report-out", str(report),
            ]), 2)

    def test_signed_review_binds_exact_packet_and_remains_unauthenticated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle, restored, packet_path, evidence = self._record(root)
            key = root / "review-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                           check=True, capture_output=True)
            public = Path(str(key) + ".pub").read_text().split()
            allowed_signers = root / "allowed_signers"
            allowed_signers.write_text(f"reviewer-asserted {public[0]} {public[1]}\n")
            allowed_signers_digest = hashlib.sha256(allowed_signers.read_bytes()).hexdigest()
            packet = json.loads(packet_path.read_text())
            reviewed = datetime.now(timezone.utc).replace(microsecond=0)
            packet["review"] = {
                "decision": "ACCEPT", "reviewer_principal": "reviewer-asserted",
                "qualification_ref": "opaque-qualification-record",
                "qualification_policy_sha256": "f" * 64,
                "conflict_check_ref": "opaque-conflict-check",
                "allowed_signers_sha256": allowed_signers_digest,
                "reviewed_utc": reviewed.isoformat().replace("+00:00", "Z"),
            }
            packet_path.write_text(json.dumps(packet, sort_keys=True, indent=2) + "\n")
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key), "-n",
                            REVIEW_SIGNATURE_NAMESPACE, str(packet_path)], check=True, capture_output=True)
            signature = Path(str(packet_path) + ".sig")
            authority_key = root / "qualification-authority-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(authority_key)],
                           check=True, capture_output=True)
            authority_public = Path(str(authority_key) + ".pub").read_text().split()
            authority_signers = root / "qualification-authority-signers"
            authority_signers.write_text(f"qualification-authority {authority_public[0]} {authority_public[1]}\n")
            authority_digest = hashlib.sha256(authority_signers.read_bytes()).hexdigest()
            valid_from = reviewed - timedelta(days=1)
            valid_until = reviewed + timedelta(days=1)
            credential = {
                "schema_version": 1, "credential_id": "test-reviewer-credential-1",
                "reviewer_principal": "reviewer-asserted",
                "review_allowed_signers_sha256": allowed_signers_digest,
                "qualification_ref": "opaque-qualification-record",
                "qualification_policy_sha256": "f" * 64,
                "scopes": ["monitoring_evidence_retention"],
                "valid_from_utc": valid_from.isoformat().replace("+00:00", "Z"),
                "valid_until_utc": valid_until.isoformat().replace("+00:00", "Z"),
            }
            credential_path = root / "reviewer-authorization.json"
            credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
                            REVIEWER_AUTHORIZATION_NAMESPACE, str(credential_path)], check=True, capture_output=True)
            status_path = root / "reviewer-authorization-status.json"
            status = {
                "schema_version": 1, "status_id": "reviewer-status-test-1", "sequence": 1,
                "previous_status_sha256": None,
                "issued_utc": (reviewed - timedelta(minutes=1)).isoformat().replace("+00:00", "Z"),
                "valid_until_utc": (reviewed + timedelta(hours=23)).isoformat().replace("+00:00", "Z"),
                "revoked_credentials": [],
            }
            status_path.write_text(json.dumps(status, sort_keys=True, indent=2) + "\n")
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
                            "worldos-reviewer-authorization-status-v1", str(status_path)],
                           check=True, capture_output=True)
            status_signature = Path(str(status_path) + ".sig")
            status_history_path = root / "reviewer-status-history.json"
            status_history_path.write_text(json.dumps({
                "schema_version": 1, "history_id": "reviewer-status-history-test-1",
                "qualification_authority_principal": "qualification-authority",
                "statuses": [{"status": status_path.name, "signature": status_signature.name,
                              "allowed_signers": authority_signers.name,
                              "principal": "qualification-authority",
                              "allowed_signers_sha256": authority_digest,
                              "expected_sha256": hashlib.sha256(status_path.read_bytes()).hexdigest()}],
            }, sort_keys=True, indent=2) + "\n")
            status_history_sha256 = hashlib.sha256(status_history_path.read_bytes()).hexdigest()
            checkpoint_key = root / "checkpoint-approver-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(checkpoint_key)],
                           check=True, capture_output=True)
            checkpoint_public = Path(str(checkpoint_key) + ".pub").read_text().split()
            checkpoint_signers = root / "checkpoint-approver-signers"
            checkpoint_signers.write_text(f"checkpoint-approver {checkpoint_public[0]} {checkpoint_public[1]}\n")
            checkpoint_signers_sha256 = hashlib.sha256(checkpoint_signers.read_bytes()).hexdigest()
            checkpoint_path = root / "reviewer-status-checkpoint.json"
            checkpoint = {
                "schema_version": 1, "checkpoint_id": "reviewer-checkpoint-test-1",
                "minimum_sequence": 1, "previous_checkpoint_sha256": None,
                "authority_allowed_signers_sha256": authority_digest,
                "status_history_manifest_sha256": status_history_sha256,
                "status_tip_sha256": hashlib.sha256(status_path.read_bytes()).hexdigest(),
                "status_tip_sequence": status["sequence"],
                "issued_utc": (reviewed - timedelta(minutes=1)).isoformat().replace("+00:00", "Z"),
                "valid_until_utc": (reviewed + timedelta(hours=23)).isoformat().replace("+00:00", "Z"),
            }
            checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
            checkpoint_signature = Path(str(checkpoint_path) + ".sig")
            def sign_checkpoint() -> None:
                checkpoint_signature.unlink(missing_ok=True)
                subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(checkpoint_key), "-n",
                                "worldos-reviewer-authorization-status-checkpoint-v1", str(checkpoint_path)],
                               check=True, capture_output=True)
            sign_checkpoint()
            checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            checkpoint_history_path = root / "reviewer-checkpoint-history.json"
            checkpoint_history = {
                "schema_version": 1, "history_id": "reviewer-history-test-1",
                "qualification_authority_principal": "qualification-authority",
                "checkpoints": [{
                    "checkpoint": checkpoint_path.name, "signature": checkpoint_signature.name,
                    "allowed_signers": checkpoint_signers.name, "principal": "checkpoint-approver",
                    "allowed_signers_sha256": checkpoint_signers_sha256,
                    "authority_allowed_signers_sha256": authority_digest,
                    "expected_sha256": checkpoint_sha256,
                }],
            }
            checkpoint_history_path.write_text(json.dumps(checkpoint_history, sort_keys=True, indent=2) + "\n")
            checkpoint_history_sha256 = hashlib.sha256(checkpoint_history_path.read_bytes()).hexdigest()
            report = verify_record(
                bundle, packet_path, evidence, restored, review_signature=signature,
                review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                review_allowed_signers_sha256=allowed_signers_digest,
                reviewer_credential=credential_path,
                reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                reviewer_authorization_checkpoint=checkpoint_path,
                reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                reviewer_authorization_checkpoint_signature=checkpoint_signature,
                reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                reviewer_authorization_checkpoint_principal="checkpoint-approver",
                reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                reviewer_authorization_checkpoint_history=checkpoint_history_path,
                reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                reviewer_authorization_status_history=status_history_path,
                reviewer_authorization_status_history_sha256=status_history_sha256,
                reviewer_authorization_status=status_path,
                reviewer_authorization_status_signature=status_signature,
                qualification_authority_allowed_signers=authority_signers,
                qualification_authority_principal="qualification-authority",
                qualification_authority_allowed_signers_sha256=authority_digest,
            )
            self.assertEqual(report["decision"], "SIGNED_REVIEW_ASSERTION_BOUND")
            self.assertTrue(report["review_signature_verified"])
            self.assertEqual(report["record_sha256"], hashlib.sha256(packet_path.read_bytes()).hexdigest())
            self.assertEqual(report["reviewer_principal"], "reviewer-asserted")
            self.assertEqual(report["qualification_policy_sha256"], "f" * 64)
            self.assertEqual(report["review_signature_sha256"], hashlib.sha256(signature.read_bytes()).hexdigest())
            self.assertEqual(report["review_allowed_signers_sha256"], allowed_signers_digest)
            self.assertTrue(report["reviewer_authorization_credential_signature_verified"])
            self.assertEqual(report["reviewer_authorization_credential_sha256"],
                             hashlib.sha256(credential_path.read_bytes()).hexdigest())
            self.assertEqual(report["reviewer_authorization_signature_sha256"],
                             hashlib.sha256(Path(str(credential_path) + ".sig").read_bytes()).hexdigest())
            self.assertEqual(report["qualification_authority_allowed_signers_sha256"], authority_digest)
            self.assertEqual(report["reviewer_authorization_status_id"], "reviewer-status-test-1")
            self.assertEqual(report["reviewer_authorization_checkpoint_history_manifest_sha256"], checkpoint_history_sha256)
            self.assertEqual(report["reviewer_authorization_checkpoint_history_count"], 1)
            self.assertEqual(report["reviewer_authorization_status_history_manifest_sha256"], status_history_sha256)
            self.assertEqual(report["reviewer_authorization_status_history_count"], 1)
            self.assertEqual(report["reviewer_authorization_status_sequence"], 1)
            self.assertEqual(report["reviewer_authorization_checkpoint_id"], "reviewer-checkpoint-test-1")
            self.assertEqual(report["reviewer_authorization_checkpoint_minimum_sequence"], 1)
            self.assertEqual(report["reviewer_authorization_checkpoint_sha256"], checkpoint_sha256)
            self.assertEqual(report["reviewer_authorization_checkpoint_signature_sha256"],
                             hashlib.sha256(checkpoint_signature.read_bytes()).hexdigest())
            self.assertEqual(report["reviewer_authorization_checkpoint_approver_principal"], "checkpoint-approver")
            self.assertEqual(report["reviewer_authorization_checkpoint_allowed_signers_sha256"], checkpoint_signers_sha256)
            self.assertTrue(report["reviewer_authorization_checkpoint_signature_verified"])
            self.assertFalse(report["reviewer_identity_verified"])
            self.assertFalse(report["reviewer_qualification_verified"])
            self.assertFalse(report["assertions_authenticated"])
            self.assertFalse(report["independent_review_authenticated"])
            with self.assertRaisesRegex(RetentionError, "approver principal must differ"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="qualification-authority",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            with self.assertRaisesRegex(RetentionError, "signer policy must differ from the qualification authority policy"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=authority_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=authority_digest,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            checkpoint["checkpoint_id"] = "tampered-checkpoint"
            checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
            checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            with self.assertRaisesRegex(RetentionError, "checkpoint signature verification failed"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            checkpoint["checkpoint_id"] = "reviewer-checkpoint-test-1"
            checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
            sign_checkpoint()
            checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            checkpoint["minimum_sequence"] = 2
            checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
            sign_checkpoint()
            checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            with self.assertRaisesRegex(RetentionError, "below the pinned checkpoint floor"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            checkpoint["minimum_sequence"] = 1
            checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
            sign_checkpoint()
            checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            checkpoint["authority_allowed_signers_sha256"] = "0" * 64
            checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
            sign_checkpoint()
            checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            with self.assertRaisesRegex(RetentionError, "does not bind the supplied authority allowed-signers policy"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            checkpoint["authority_allowed_signers_sha256"] = authority_digest
            checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
            sign_checkpoint()
            checkpoint_sha256 = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            revoked_status = dict(status)
            revoked_status["revoked_credentials"] = [{
                "credential_id": "test-reviewer-credential-1",
                "revoked_utc": (reviewed - timedelta(seconds=5)).isoformat().replace("+00:00", "Z"),
            }]
            revoked_path = root / "revoked-status.json"
            revoked_path.write_text(json.dumps(revoked_status, sort_keys=True, indent=2) + "\n")
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
                            "worldos-reviewer-authorization-status-v1", str(revoked_path)],
                           check=True, capture_output=True)
            with self.assertRaisesRegex(RetentionError, "credential was revoked at the recorded review time"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=revoked_path,
                    reviewer_authorization_status_signature=Path(str(revoked_path) + ".sig"),
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            stale_status = dict(status)
            stale_status["valid_until_utc"] = reviewed.isoformat().replace("+00:00", "Z")
            stale_path = root / "stale-status.json"
            stale_path.write_text(json.dumps(stale_status, sort_keys=True, indent=2) + "\n")
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
                            "worldos-reviewer-authorization-status-v1", str(stale_path)],
                           check=True, capture_output=True)
            with self.assertRaisesRegex(RetentionError, "does not cover reviewed_utc"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=stale_path,
                    reviewer_authorization_status_signature=Path(str(stale_path) + ".sig"),
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            overlong_status = dict(status)
            overlong_status["issued_utc"] = (reviewed - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
            overlong_status["valid_until_utc"] = (reviewed + timedelta(days=1)).isoformat().replace("+00:00", "Z")
            overlong_path = root / "overlong-status.json"
            overlong_path.write_text(json.dumps(overlong_status, sort_keys=True, indent=2) + "\n")
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(authority_key), "-n",
                            "worldos-reviewer-authorization-status-v1", str(overlong_path)],
                           check=True, capture_output=True)
            with self.assertRaisesRegex(RetentionError, "validity window exceeds 24 hours"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=overlong_path,
                    reviewer_authorization_status_signature=Path(str(overlong_path) + ".sig"),
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            with self.assertRaisesRegex(RetentionError, "requires an authorization credential"):
                verify_record(bundle, packet_path, evidence, restored,
                              review_signature=signature, review_allowed_signers=allowed_signers,
                              review_principal="reviewer-asserted",
                              review_allowed_signers_sha256=allowed_signers_digest)
            credential["scopes"] = ["unrelated_scope"]
            credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
            with self.assertRaisesRegex(RetentionError, "scope must be monitoring_evidence_retention"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            credential["scopes"] = ["monitoring_evidence_retention"]
            credential["valid_until_utc"] = (reviewed - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
            credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
            with self.assertRaisesRegex(RetentionError, "outside the reviewer authorization credential validity window"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            credential["valid_until_utc"] = valid_until.isoformat().replace("+00:00", "Z")
            credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
            credential["credential_id"] = "tampered-credential"
            credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
            with self.assertRaisesRegex(RetentionError, "credential signature verification failed"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                    reviewer_credential=credential_path,
                    reviewer_credential_signature=Path(str(credential_path) + ".sig"),
                    reviewer_authorization_checkpoint=checkpoint_path,
                    reviewer_authorization_checkpoint_sha256=checkpoint_sha256,
                    reviewer_authorization_checkpoint_signature=checkpoint_signature,
                    reviewer_authorization_checkpoint_allowed_signers=checkpoint_signers,
                    reviewer_authorization_checkpoint_principal="checkpoint-approver",
                    reviewer_authorization_checkpoint_allowed_signers_sha256=checkpoint_signers_sha256,
                    reviewer_authorization_checkpoint_history=checkpoint_history_path,
                    reviewer_authorization_checkpoint_history_sha256=checkpoint_history_sha256,
                    reviewer_authorization_status_history=status_history_path,
                    reviewer_authorization_status_history_sha256=status_history_sha256,
                    reviewer_authorization_status=status_path,
                    reviewer_authorization_status_signature=status_signature,
                    qualification_authority_allowed_signers=authority_signers,
                    qualification_authority_principal="qualification-authority",
                    qualification_authority_allowed_signers_sha256=authority_digest,
                )
            credential["credential_id"] = "test-reviewer-credential-1"
            credential_path.write_text(json.dumps(credential, sort_keys=True, indent=2) + "\n")
            packet["object"]["object_ref"] = "changed-object-reference"
            packet_path.write_text(json.dumps(packet, sort_keys=True, indent=2) + "\n")
            with self.assertRaisesRegex(RetentionError, "signature verification failed"):
                verify_record(
                    bundle, packet_path, evidence, restored, review_signature=signature,
                    review_allowed_signers=allowed_signers, review_principal="reviewer-asserted",
                    review_allowed_signers_sha256=allowed_signers_digest,
                )

    def test_reviewer_must_differ_from_operator_and_match_allowlist_pin(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle, restored, packet_path, evidence = self._record(root)
            packet = json.loads(packet_path.read_text())
            packet["review"] = {
                "decision": "ACCEPT", "reviewer_principal": packet["operator"]["principal"],
                "qualification_ref": "opaque-qualification-record",
                "qualification_policy_sha256": "f" * 64,
                "conflict_check_ref": "opaque-conflict-check",
                "allowed_signers_sha256": "a" * 64,
                "reviewed_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            }
            packet_path.write_text(json.dumps(packet))
            with self.assertRaisesRegex(RetentionError, "must differ"):
                verify_record(bundle, packet_path, evidence, restored)


if __name__ == "__main__":
    unittest.main(verbosity=2)
