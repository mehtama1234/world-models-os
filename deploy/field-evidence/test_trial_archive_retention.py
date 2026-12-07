from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from test_trial_evidence_archive import TrialEvidenceArchiveTests
from trial_archive_retention import initialize_record, verify_record


class TrialArchiveRetentionTests(unittest.TestCase):
    def setUp(self):
        self.builder = TrialEvidenceArchiveTests("test_export_is_deterministic_and_replayable")
        self.builder.setUp()
        self.addCleanup(self.builder.f.tearDown)
        self.builder._export()
        self.archive = self.builder.archive
        self.trust = {
            "auditor_principal": self.builder.f.auditor.principal,
            "auditor_policy_sha256": self.builder.f.auditor.policy_sha256,
            "seal_principal": self.builder.seal_principal,
            "seal_policy_sha256": self.builder.seal_policy_sha256,
        }
        self.record_path = self.builder.f.base / "retention-record.json"
        self.record = initialize_record(self.archive, self.record_path, trust=self.trust)
        self.evidence_root = self.builder.f.base / "retention-evidence"
        self.evidence_root.mkdir(mode=0o700)
        self.restored = self.builder.f.base / "retrieved-trial-archive.zip"
        shutil.copyfile(self.archive, self.restored)
        self._complete_record()

    def _capture(self, name: str, value: dict) -> dict:
        path = self.evidence_root / name
        raw = (json.dumps(value, sort_keys=True) + "\n").encode()
        path.write_bytes(raw)
        path.chmod(0o600)
        return {"kind": name.removesuffix(".json").replace("-", "_"),
                "path": name, "sha256": hashlib.sha256(raw).hexdigest()}

    def _complete_record(self):
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        size = self.archive.stat().st_size
        self.record["destination"].update({"provider_ref": "partner-store", "object_ref": "field/study-001.zip",
                                           "version_ref": "object-version-09", "sha256": digest,
                                           "size_bytes": size})
        self.record["protection"].update({"server_side_encrypted": True, "versioning_enabled": True,
                                          "lock_mode": "COMPLIANCE", "retain_until_utc": "2027-01-06T01:00:00Z"})
        self.record["policy"].update({"minimum_retention_days": 30, "access_policy_ref": "policy-field-evidence-v4"})
        self.record["restore"].update({"target_ref": "separate-restore-host", "started_utc": "2026-12-07T01:01:00Z",
                                       "completed_utc": "2026-12-07T01:05:00Z", "retrieved_sha256": digest})
        self.record["operator"].update({"principal": "partner-operator", "observed_utc": "2026-12-07T01:00:00Z"})
        self.record["evidence"] = [
            self._capture("provider_object_capture.json", {"sha256": digest, "version": "object-version-09"}),
            self._capture("access_policy_capture.json", {"policy_ref": "policy-field-evidence-v4"}),
            self._capture("restore_capture.json", {"target": "separate-restore-host", "sha256": digest}),
        ]
        self.record_path.write_text(json.dumps(self.record, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    def _verify(self):
        return verify_record(self.archive, self.restored, self.record_path, self.evidence_root, trust=self.trust)

    def test_ready_means_replayable_and_reviewable_but_not_verified_retention(self):
        report = self._verify()
        self.assertEqual(report["decision"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertEqual(report["archive_sha256"], report["restore_sha256"])
        self.assertFalse(report["assertions_authenticated"])
        self.assertFalse(report["offhost_retention_verified"])
        self.assertFalse(report["provider_authenticity_verified"])
        self.assertFalse(report["reviewer_identity_verified"])

    def test_changed_restored_archive_is_rejected(self):
        self.restored.write_bytes(self.restored.read_bytes() + b"extra")
        with self.assertRaisesRegex(ValueError, "exactly match"):
            self._verify()

    def test_capture_tamper_is_rejected(self):
        (self.evidence_root / "provider_object_capture.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "evidence digest mismatch"):
            self._verify()

    def test_short_retention_window_is_rejected(self):
        self.record["protection"]["retain_until_utc"] = "2026-12-20T01:00:00Z"
        self.record_path.write_text(json.dumps(self.record), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "shorter than the minimum"):
            self._verify()

    def test_unfilled_record_remains_not_run(self):
        initialize_record(self.archive, self.record_path.parent / "empty-record.json", trust=self.trust)
        empty = self.record_path.parent / "empty-record.json"
        value = verify_record(self.archive, self.restored, empty, self.evidence_root, trust=self.trust)
        self.assertEqual(value["decision"], "NOT_RUN")
        self.assertTrue(value["missing"])

    def test_cli_initializes_not_run_record_without_overwrite(self):
        output = self.builder.f.base / "cli-retention-record.json"
        script = Path(__file__).with_name("trial_archive_retention.py")
        command = [sys.executable, str(script), "--initialize", "--archive", str(self.archive),
                   "--record", str(output), "--auditor-principal", self.trust["auditor_principal"],
                   "--auditor-policy-sha256", self.trust["auditor_policy_sha256"],
                   "--seal-principal", self.trust["seal_principal"],
                   "--seal-policy-sha256", self.trust["seal_policy_sha256"]]
        first = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(first.stdout)["decision"], "NOT_RUN")
        second = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(second.returncode, 1)
        self.assertIn("exists", second.stderr)

    def test_cli_verifies_review_ready_restore_packet(self):
        output = self.builder.f.base / "cli-retention-report.json"
        script = Path(__file__).with_name("trial_archive_retention.py")
        command = [sys.executable, str(script), "--archive", str(self.archive),
                   "--restored-archive", str(self.restored), "--record", str(self.record_path),
                   "--evidence-root", str(self.evidence_root), "--report-out", str(output),
                   "--auditor-principal", self.trust["auditor_principal"],
                   "--auditor-policy-sha256", self.trust["auditor_policy_sha256"],
                   "--seal-principal", self.trust["seal_principal"],
                   "--seal-policy-sha256", self.trust["seal_policy_sha256"]]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["decision"],
                         "READY_FOR_INDEPENDENT_REVIEW")


if __name__ == "__main__":
    unittest.main()
