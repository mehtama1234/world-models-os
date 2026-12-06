import hashlib
import importlib
import importlib.util
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("economics_retention", ROOT / "retention.py")
retention = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(retention)
BUNDLE_SPEC = importlib.util.spec_from_file_location("test_economics_bundle", ROOT / "evidence_bundle.py")
bundle_module = importlib.util.module_from_spec(BUNDLE_SPEC)
BUNDLE_SPEC.loader.exec_module(bundle_module)


class EconomicsRetentionTests(unittest.TestCase):
    def setUp(self):
        self.packet_case = importlib.import_module("test_verify_packet").EconomicsPacketTests()
        self.packet_case.setUp()
        self.addCleanup(self.packet_case.doCleanups)
        assertion, assertion_path, review_signature = self.packet_case._review()
        self.measurement = self.packet_case.root / "bundle-measurement.json"
        self.measurement.write_bytes(self.packet_case.measurement_bytes)
        self.bundle = self.packet_case.root / "economics-evidence.zip"
        self.preparer_sha = hashlib.sha256(self.packet_case.preparer_signers.read_bytes()).hexdigest()
        self.reviewer_sha = hashlib.sha256(self.packet_case.reviewer_signers.read_bytes()).hexdigest()
        bundle_module.export_bundle(
            packet_path=self.packet_case.packet_path, measurement_path=self.measurement,
            evidence_root=self.packet_case.evidence,
            packet_signature_path=self.packet_case.packet_signature,
            preparer_allowed_signers_path=self.packet_case.preparer_signers,
            preparer_allowed_signers_sha256=self.preparer_sha,
            review_assertion_path=assertion_path, review_signature_path=review_signature,
            reviewer_allowed_signers_path=self.packet_case.reviewer_signers,
            reviewer_allowed_signers_sha256=self.reviewer_sha, output_path=self.bundle,
        )
        self.record_path = self.packet_case.root / "retention.json"
        self.now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
        retention.initialize_record(
            self.bundle, self.record_path,
            preparer_allowed_signers_sha256=self.preparer_sha,
            reviewer_allowed_signers_sha256=self.reviewer_sha,
        )
        self.initial_record = json.loads(self.record_path.read_text())
        self.restored = self.packet_case.root / "restored-economics-evidence.zip"
        self.restored.write_bytes(self.bundle.read_bytes())
        self.restored.chmod(0o600)
        self.evidence_root = self.packet_case.root / "retention-captures"
        self.evidence_root.mkdir(mode=0o700)
        self._complete_record()

    def _complete_record(self):
        record = json.loads(self.record_path.read_text())
        record["object"] = {
            "provider_ref": "provider:test-store", "object_ref": "bucket/path/economics.zip",
            "version_id": "version-17", "sha256": record["bundle"]["sha256"],
            "size_bytes": record["bundle"]["size_bytes"],
        }
        record["protection"] = {
            "server_side_encrypted": True, "versioning_enabled": True,
            "lock_mode": "COMPLIANCE", "retain_until_utc": "2027-12-06T00:00:00Z",
            "observed_utc": "2026-12-06T00:00:00Z",
        }
        record["policy"] = {"minimum_retention_days": 365, "access_policy_ref": "policy:test-access"}
        record["restore"] = {
            "target_ref": "restore-target:test", "retrieved_bundle_sha256": record["bundle"]["sha256"],
            "started_utc": "2026-12-06T01:00:00Z", "completed_utc": "2026-12-06T01:01:00Z",
        }
        record["operator"] = {"principal": "retention-operator", "observed_utc": "2026-12-06T00:00:00Z"}
        entries = []
        for kind, name, body in (
            ("provider_object_capture", "object.json", b"synthetic provider object capture"),
            ("access_policy_capture", "policy.json", b"synthetic access policy capture"),
            ("restore_capture", "restore.json", b"synthetic restore capture"),
        ):
            path = self.evidence_root / name
            path.write_bytes(body)
            path.chmod(0o600)
            entries.append({"kind": kind, "path": name, "sha256": hashlib.sha256(body).hexdigest()})
        record["evidence"] = entries
        self.record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        self.record_path.chmod(0o600)

    def _verify(self, *, restored=None):
        return retention.verify_record(
            self.bundle, self.record_path, self.evidence_root, restored,
            preparer_allowed_signers_sha256=self.preparer_sha,
            reviewer_allowed_signers_sha256=self.reviewer_sha, now=self.now,
        )

    def test_complete_receipt_binds_exact_bundle_and_restore_without_claiming_provider_truth(self):
        report = self._verify(restored=self.restored)
        self.assertEqual(report["decision"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertEqual(report["bundle_sha256"], hashlib.sha256(self.bundle.read_bytes()).hexdigest())
        self.assertEqual(report["object_version_id"], "version-17")
        self.assertFalse(report["provider_queried"])
        self.assertFalse(report["assertions_authenticated"])
        self.assertFalse(report["offhost_retention_verified"])
        self.assertFalse(report["reviewer_identity_verified"])

    def test_incomplete_template_stays_not_run_and_lists_required_evidence(self):
        record = json.loads(self.record_path.read_text())
        record["object"] = {"provider_ref": None, "object_ref": None, "version_id": None,
                            "sha256": None, "size_bytes": None}
        record["protection"] = {"server_side_encrypted": False, "versioning_enabled": False,
                               "lock_mode": "NONE", "retain_until_utc": None, "observed_utc": None}
        record["policy"] = {"minimum_retention_days": None, "access_policy_ref": None}
        record["restore"] = {"target_ref": None, "retrieved_bundle_sha256": None,
                             "started_utc": None, "completed_utc": None}
        record["operator"] = {"principal": None, "observed_utc": None}
        record["evidence"] = []
        self.record_path.write_text(json.dumps(record))
        report = self._verify()
        self.assertEqual(report["decision"], "NOT_RUN")
        self.assertIn("evidence.provider_object_capture", report["missing"])
        self.assertIn("restore.retrieved_bundle_bytes", report["missing"])

    def test_rejects_object_digest_or_size_mismatch(self):
        record = json.loads(self.record_path.read_text())
        record["object"]["sha256"] = "0" * 64
        self.record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(retention.RetentionError, "does not match"):
            self._verify(restored=self.restored)
        record["object"]["sha256"] = record["bundle"]["sha256"]
        record["object"]["size_bytes"] += 1
        self.record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(retention.RetentionError, "size_bytes"):
            self._verify(restored=self.restored)

    def test_rejects_short_or_expired_retention(self):
        record = json.loads(self.record_path.read_text())
        record["protection"]["retain_until_utc"] = "2027-01-01T00:00:00Z"
        self.record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(retention.RetentionError, "shorter than"):
            self._verify(restored=self.restored)
        record["protection"]["observed_utc"] = "2026-12-04T00:00:00Z"
        record["protection"]["retain_until_utc"] = "2026-12-06T00:00:00Z"
        record["policy"]["minimum_retention_days"] = 1
        self.record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(retention.RetentionError, "expired"):
            self._verify(restored=self.restored)

    def test_rejects_future_observation_and_naive_verification_time(self):
        record = json.loads(self.record_path.read_text())
        record["protection"]["observed_utc"] = "2026-12-07T00:00:00Z"
        self.record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(retention.RetentionError, "in the future"):
            self._verify(restored=self.restored)
        record["protection"]["observed_utc"] = "2026-12-06T00:00:00Z"
        self.record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(retention.RetentionError, "timezone-aware"):
            retention.verify_record(
                self.bundle, self.record_path, self.evidence_root, self.restored,
                preparer_allowed_signers_sha256=self.preparer_sha,
                reviewer_allowed_signers_sha256=self.reviewer_sha,
                now=datetime(2026, 12, 6),
            )

    def test_rejects_changed_restore_archive_and_invalid_restore_interval(self):
        self.restored.write_bytes(b"changed archive")
        with self.assertRaises(ValueError):
            self._verify(restored=self.restored)
        self.restored.write_bytes(self.bundle.read_bytes())
        record = json.loads(self.record_path.read_text())
        record["restore"]["completed_utc"] = "2026-12-06T00:59:00Z"
        self.record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(retention.RetentionError, "precedes"):
            self._verify(restored=self.restored)

    def test_evidence_bytes_are_bound_and_symlinks_rejected(self):
        record = json.loads(self.record_path.read_text())
        first = record["evidence"][0]
        (self.evidence_root / first["path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(retention.RetentionError, "digest mismatch"):
            self._verify(restored=self.restored)
        (self.evidence_root / first["path"]).unlink()
        outside = self.packet_case.root / "outside-capture"
        outside.write_text("private")
        (self.evidence_root / first["path"]).symlink_to(outside)
        with self.assertRaisesRegex(retention.RetentionError, "symlink"):
            self._verify(restored=self.restored)

    def test_nested_evidence_paths_are_opened_beneath_the_pinned_root(self):
        record = json.loads(self.record_path.read_text())
        first = record["evidence"][0]
        nested = self.evidence_root / "nested"
        nested.mkdir(mode=0o700)
        capture = nested / "object.json"
        capture.write_bytes(b"nested capture")
        capture.chmod(0o600)
        first["path"] = "nested/object.json"
        first["sha256"] = hashlib.sha256(capture.read_bytes()).hexdigest()
        self.record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        self.assertEqual(self._verify(restored=self.restored)["decision"], "READY_FOR_INDEPENDENT_REVIEW")
        (self.evidence_root / "linked").symlink_to(nested, target_is_directory=True)
        first["path"] = "linked/object.json"
        self.record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        with self.assertRaisesRegex(retention.RetentionError, "symlink"):
            self._verify(restored=self.restored)

    def test_rejects_capture_mutated_during_descriptor_read(self):
        record = json.loads(self.record_path.read_text())
        capture = self.evidence_root / record["evidence"][0]["path"]
        target = capture.stat()
        real_read = retention.os.read
        mutated = False

        def read_then_mutate(fd, size):
            nonlocal mutated
            data = real_read(fd, size)
            opened = os.fstat(fd)
            if not mutated and (opened.st_dev, opened.st_ino) == (target.st_dev, target.st_ino):
                mutated = True
                capture.write_bytes(b"changed while descriptor remains open")
            return data

        with patch.object(retention.os, "read", side_effect=read_then_mutate):
            with self.assertRaisesRegex(retention.RetentionError, "changed while being read"):
                self._verify(restored=self.restored)

    def test_rejects_duplicate_json_keys_and_non_private_evidence_directory(self):
        self.record_path.write_text('{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(retention.RetentionError, "duplicate JSON key"):
            self._verify(restored=self.restored)
        self.record_path.write_text(json.dumps(self.initial_record, sort_keys=True, indent=2) + "\n")
        self._complete_record()
        self.evidence_root.chmod(0o755)
        with self.assertRaisesRegex(retention.RetentionError, "private mode-0700"):
            self._verify(restored=self.restored)

    def test_cli_initializes_and_verifies_private_no_overwrite_report(self):
        fresh = self.packet_case.root / "cli-record.json"
        init = subprocess.run([
            sys.executable, str(ROOT / "retention.py"), "init", "--bundle", str(self.bundle),
            "--record-out", str(fresh), "--preparer-allowed-signers-sha256", self.preparer_sha,
            "--reviewer-allowed-signers-sha256", self.reviewer_sha,
        ], text=True, capture_output=True)
        self.assertEqual(init.returncode, 0, init.stderr)
        self.assertEqual(stat.S_IMODE(fresh.stat().st_mode), 0o600)
        report_path = self.packet_case.root / "retention-report.json"
        verify = subprocess.run([
            sys.executable, str(ROOT / "retention.py"), "verify", "--bundle", str(self.bundle),
            "--restored-bundle", str(self.restored), "--record", str(self.record_path),
            "--evidence-root", str(self.evidence_root), "--preparer-allowed-signers-sha256", self.preparer_sha,
            "--reviewer-allowed-signers-sha256", self.reviewer_sha, "--report-out", str(report_path),
        ], text=True, capture_output=True)
        self.assertEqual(verify.returncode, 0, verify.stderr)
        self.assertEqual(json.loads(report_path.read_text())["decision"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertEqual(stat.S_IMODE(report_path.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
