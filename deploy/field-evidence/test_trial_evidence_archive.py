from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path
import stat
import subprocess
import sys
import unittest
import zipfile

from reconcile_trial_frame import _serialize, reconcile
from seal_trial_evidence_bundle import create_seal_manifest, sign_manifest, verify_trial_bundle
from test_reconcile_trial_frame import ReconcileTrialFrameTests
from trial_evidence_archive import ArchiveError, export_archive, verify_archive


ROOT = Path(__file__).resolve().parent


class TrialEvidenceArchiveTests(unittest.TestCase):
    def setUp(self):
        self.fixture = ReconcileTrialFrameTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.f = self.fixture
        self.f.prepare_episode_audit_links()
        self.report = self.f.base / "trial-reconciliation.json"
        value = reconcile(self.f.frame, self.f.assignments, self.f.ledger, self.f.audit_index,
                          self.f.audit_root, *self.f.auditor.verifier_args)
        self.report.write_bytes(_serialize(value))
        self.key = self.f.base / "partner-seal-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       check=True, capture_output=True)
        self.key.chmod(0o600)
        public = self.key.with_suffix(".pub").read_text(encoding="utf-8").split()
        self.seal_principal = "partner-evidence"
        self.seal_policy = self.f.base / "partner-allowed-signers"
        self.seal_policy.write_text(f"{self.seal_principal} {public[0]} {public[1]}\n", encoding="utf-8")
        self.seal_policy_sha256 = hashlib.sha256(self.seal_policy.read_bytes()).hexdigest()
        result = verify_trial_bundle(
            self.f.frame, self.f.assignments, self.f.ledger, self.report,
            audit_index_path=self.f.audit_index, audit_root=self.f.audit_root,
            auditor_allowed_signers=self.f.auditor.policy,
            auditor_principal=self.f.auditor.principal,
            auditor_policy_sha256=self.f.auditor.policy_sha256,
        )
        self.seal_manifest = create_seal_manifest(result, self.seal_principal)
        self.seal = self.f.base / "trial-seal.json"
        self.seal.write_bytes(sign_manifest(self.seal_manifest, self.key, self.seal_principal))
        self.archive = self.f.base / "trial-archive.zip"

    def _export(self):
        return export_archive(
            frame=self.f.frame, assignments=self.f.assignments, ledger=self.f.ledger, report=self.report,
            index=self.f.audit_index, audit_root=self.f.audit_root,
            auditor_policy=self.f.auditor.policy, auditor_principal=self.f.auditor.principal,
            auditor_policy_sha256=self.f.auditor.policy_sha256,
            seal=self.seal, seal_policy=self.seal_policy, seal_principal=self.seal_principal,
            seal_policy_sha256=self.seal_policy_sha256, output=self.archive,
        )

    def test_export_is_deterministic_and_replayable(self):
        _, report = self._export()
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["episode_audit_count"], 3)
        self.assertTrue(report["signature_verified"])
        self.assertFalse(report["signer_identity_verified"])
        self.assertFalse(report["physical_evidence_authenticity_verified"])
        archive_bytes = self.archive.read_bytes()
        self.archive.unlink()
        second_bytes, _ = self._export()
        self.assertEqual(archive_bytes, second_bytes)
        self.assertEqual(stat.S_IMODE(self.archive.stat().st_mode), 0o600)
        checked = verify_archive(
            self.archive,
            expected_auditor_principal=self.f.auditor.principal,
            expected_auditor_policy_sha256=self.f.auditor.policy_sha256,
            expected_seal_principal=self.seal_principal,
            expected_seal_policy_sha256=self.seal_policy_sha256,
        )
        self.assertEqual(checked["archive_sha256"], hashlib.sha256(archive_bytes).hexdigest())
        self.assertEqual(checked["decision"], "PASS")
        with self.assertRaisesRegex(ArchiveError, "caller-supplied trust pins"):
            verify_archive(
                self.archive,
                expected_auditor_principal=self.f.auditor.principal,
                expected_auditor_policy_sha256=self.f.auditor.policy_sha256,
                expected_seal_principal=self.seal_principal,
                expected_seal_policy_sha256="0" * 64,
            )

    def test_rejects_member_tampering(self):
        self._export()
        with zipfile.ZipFile(self.archive) as source:
            rows = [(info.filename, source.read(info)) for info in source.infolist()]
        tampered = self.f.base / "tampered.zip"
        with zipfile.ZipFile(tampered, "w", allowZip64=False) as target:
            for name, content in rows:
                if name == "ledger.json":
                    content += b" "
                target.writestr(name, content, compress_type=zipfile.ZIP_STORED)
        with self.assertRaises((ArchiveError, ValueError)):
            verify_archive(
                tampered,
                expected_auditor_principal=self.f.auditor.principal,
                expected_auditor_policy_sha256=self.f.auditor.policy_sha256,
                expected_seal_principal=self.seal_principal,
                expected_seal_policy_sha256=self.seal_policy_sha256,
            )

    def test_rejects_duplicate_archive_members(self):
        self._export()
        duplicate = self.f.base / "duplicate.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(duplicate, "w") as target:
            for info in source.infolist():
                target.writestr(info.filename, source.read(info), compress_type=zipfile.ZIP_STORED)
            target.writestr("ledger.json", b"{}", compress_type=zipfile.ZIP_STORED)
        with self.assertRaisesRegex(ArchiveError, "order or uniqueness"):
            verify_archive(
                duplicate,
                expected_auditor_principal=self.f.auditor.principal,
                expected_auditor_policy_sha256=self.f.auditor.policy_sha256,
                expected_seal_principal=self.seal_principal,
                expected_seal_policy_sha256=self.seal_policy_sha256,
            )

    def test_cli_exports_and_verifies(self):
        script = ROOT / "trial_evidence_archive.py"
        args = [sys.executable, str(script), "--frame", str(self.f.frame), "--assignments", str(self.f.assignments),
                "--ledger", str(self.f.ledger), "--reconciliation", str(self.report),
                "--audit-index", str(self.f.audit_index), "--audit-root", str(self.f.audit_root),
                "--auditor-allowed-signers", str(self.f.auditor.policy), "--auditor-principal", self.f.auditor.principal,
                "--auditor-policy-sha256", self.f.auditor.policy_sha256, "--seal", str(self.seal),
                "--seal-allowed-signers", str(self.seal_policy), "--seal-principal", self.seal_principal,
                "--seal-policy-sha256", self.seal_policy_sha256, "--archive-out", str(self.archive)]
        exported = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        restored = self.f.base / "restored-report.json"
        checked = subprocess.run([sys.executable, str(script), "--verify-archive", str(self.archive),
                                  "--expected-auditor-principal", self.f.auditor.principal,
                                  "--expected-auditor-policy-sha256", self.f.auditor.policy_sha256,
                                  "--expected-seal-principal", self.seal_principal,
                                  "--expected-seal-policy-sha256", self.seal_policy_sha256,
                                  "--report-out", str(restored)], capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertTrue(restored.exists())


if __name__ == "__main__":
    unittest.main()
