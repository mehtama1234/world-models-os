from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from reconcile_trial_frame import _serialize, reconcile
from test_reconcile_trial_frame import ReconcileTrialFrameTests
from seal_trial_evidence_bundle import (
    create_seal_manifest,
    sign_manifest,
    verify_seal,
    verify_trial_bundle,
)


ROOT = Path(__file__).resolve().parent


class TrialEvidenceBundleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = ReconcileTrialFrameTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.f = self.fixture
        self.report_path = self.f.base / "trial-reconciliation.json"

    def _complete_inputs(self):
        self.f.prepare_episode_audit_links()
        report = reconcile(self.f.frame, self.f.assignments, self.f.ledger,
                           self.f.audit_index, self.f.audit_root, *self.f.auditor.verifier_args)
        self.report_path.write_bytes(_serialize(report))
        return report

    def _verify(self):
        return verify_trial_bundle(
            self.f.frame, self.f.assignments, self.f.ledger, self.report_path,
            audit_index_path=self.f.audit_index, audit_root=self.f.audit_root,
            auditor_allowed_signers=self.f.auditor.policy,
            auditor_principal=self.f.auditor.principal,
            auditor_policy_sha256=self.f.auditor.policy_sha256,
        )

    def _make_seal_key(self):
        key = self.f.base / "partner-seal-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                       check=True, capture_output=True)
        key.chmod(0o600)
        public = key.with_suffix(".pub").read_text(encoding="utf-8").split()
        principal = "partner-evidence"
        policy = self.f.base / "partner-allowed-signers"
        policy.write_text(f"{principal} {public[0]} {public[1]}\n", encoding="utf-8")
        return key, policy, principal, hashlib.sha256(policy.read_bytes()).hexdigest()

    def test_recomputes_complete_trial_chain_but_keeps_identity_claims_false(self):
        self._complete_inputs()
        report = self._verify()
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["reconciliation_decision"], "TARGET_COUNT_MET")
        self.assertEqual(report["evaluable_trial_count"], 3)
        self.assertEqual(report["linked_evaluable_trial_count"], 3)
        self.assertEqual(len(report["episode_audit_reports"]), 3)
        self.assertFalse(report["assertions_authenticated"])
        self.assertFalse(report["signer_identity_verified"])
        self.assertFalse(report["physical_evidence_authenticity_verified"])

    def test_no_episode_audit_chain_remains_incomplete(self):
        raw = reconcile(self.f.frame, self.f.assignments, self.f.ledger)
        self.report_path.write_bytes(_serialize(raw))
        report = verify_trial_bundle(self.f.frame, self.f.assignments, self.f.ledger, self.report_path)
        self.assertEqual(report["reconciliation_decision"], "TARGET_COUNT_MET")
        self.assertEqual(report["decision"], "INCOMPLETE")
        self.assertEqual(report["linked_evaluable_trial_count"], 0)

    def test_rejects_changed_report_inputs_and_audit_bytes(self):
        self._complete_inputs()
        self.f.ledger.write_text(self.f.ledger.read_text().replace("COMPLETED", "FAILED"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not bind|does not match"):
            self._verify()
        self.f.write_inputs()
        self._complete_inputs()
        (self.f.audit_root / "trial-001.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not match|changed after|audit report bytes"):
            self._verify()

    def test_signs_and_verifies_exact_trial_bundle_manifest(self):
        self._complete_inputs()
        report = self._verify()
        key, policy, principal, policy_sha = self._make_seal_key()
        manifest = create_seal_manifest(report, principal)
        signed = sign_manifest(manifest, key, principal)
        seal = self.f.base / "trial-seal.json"
        seal.write_bytes(signed)
        verification = verify_seal(seal, manifest, policy, policy_sha, principal)
        self.assertEqual(verification["seal_sha256"], hashlib.sha256(signed).hexdigest())
        with self.assertRaisesRegex(ValueError, "current verified trial evidence"):
            verify_seal(seal, manifest | {"decision": "INCOMPLETE"}, policy, policy_sha, principal)
        with self.assertRaisesRegex(ValueError, "out-of-band SHA-256"):
            verify_seal(seal, manifest, policy, "0" * 64, principal)

    def test_cli_seals_and_verifies_exact_bundle(self):
        self._complete_inputs()
        key, policy, principal, policy_sha = self._make_seal_key()
        seal = self.f.base / "cli-trial-seal.json"
        script = ROOT / "seal_trial_evidence_bundle.py"
        common = [sys.executable, str(script), "--frame", str(self.f.frame),
                  "--assignments", str(self.f.assignments), "--ledger", str(self.f.ledger),
                  "--report", str(self.report_path), "--episode-audit-index", str(self.f.audit_index),
                  "--audit-root", str(self.f.audit_root), "--auditor-allowed-signers", str(self.f.auditor.policy),
                  "--auditor-principal", self.f.auditor.principal,
                  "--auditor-allowed-signers-sha256", self.f.auditor.policy_sha256,
                  "--principal", principal]
        sealed = subprocess.run(common + ["--signing-key", str(key), "--seal-out", str(seal)],
                                text=True, capture_output=True)
        self.assertEqual(sealed.returncode, 0, sealed.stderr)
        checked = subprocess.run(common + ["--seal", str(seal), "--allowed-signers", str(policy),
                                           "--allowed-signers-sha256", policy_sha],
                                 text=True, capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        result = json.loads(checked.stdout)
        self.assertEqual(result["decision"], "PASS")
        self.assertTrue(result["signature_verified"])
        self.assertFalse(result["signer_identity_verified"])


if __name__ == "__main__":
    unittest.main()
