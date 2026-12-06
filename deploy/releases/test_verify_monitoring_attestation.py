import hashlib
import json
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from verify_monitoring_attestation import (
    SIGNATURE_NAMESPACE, main, validate_attestation, verify_attestation,
)


class MonitoringAttestationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.evidence = self.root / "config"
        self.evidence.mkdir()
        self.packet = {
            "schema_version": 1, "decision": "PASS", "attestation_id": "MON-ATTEST-001",
            "observed_utc": "2026-12-06T11:00:00Z",
            "valid_from_utc": "2026-12-06T10:00:00Z",
            "valid_until_utc": "2026-12-07T10:00:00Z",
            "deployment": {"deployment_ref": "prod-eu-7", "source_commit": "a" * 40,
                            "image_digest": "sha256:" + "b" * 64},
            "signer": {"principal": "deploy-bot", "role": "deployment_monitoring_attestor"},
            "configs": {},
        }
        for name, content in (
            ("prometheus_config", b"global:\n  scrape_interval: 15s\n"),
            ("alert_rules", b"groups:\n- name: worldos\n"),
            ("alertmanager_config", b"route:\n  receiver: pager\n"),
        ):
            rel = f"{name}.yml"
            (self.evidence / rel).write_bytes(content)
            self.packet["configs"][name] = {"path": rel, "sha256": hashlib.sha256(content).hexdigest()}
        self.packet_path = self.root / "attestation.json"
        self.write_packet()
        self.key = self.root / "attestor"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       check=True, capture_output=True)
        public = Path(str(self.key) + ".pub").read_text().split()
        self.signers = self.root / "allowed_signers"
        self.signers.write_text(f"deploy-bot {public[0]} {public[1]}\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write_packet(self):
        self.packet_path.write_text(json.dumps(self.packet, sort_keys=True, indent=2) + "\n")

    def sign(self):
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(self.key), "-n",
                        SIGNATURE_NAMESPACE, str(self.packet_path)], check=True, capture_output=True)
        signature = Path(str(self.packet_path) + ".sig")
        target = self.root / "attestation.sig"
        signature.rename(target)
        return target

    def test_exact_configs_and_deployment_attestation_verify(self):
        signature = self.sign()
        report, digest = verify_attestation(self.packet_path, self.evidence, signature,
                                            self.signers, "deploy-bot")
        self.assertTrue(report["signature_verified"])
        self.assertFalse(report["assertions_authenticated"])
        self.assertEqual(report["record_sha256"], digest)
        self.assertEqual(report["config_files_verified"], 3)
        self.assertEqual(report["deployment_ref"], "prod-eu-7")

    def test_rejects_config_byte_mismatch(self):
        (self.evidence / "alert_rules.yml").write_bytes(b"modified: true\n")
        with self.assertRaisesRegex(ValueError, "bytes do not match"):
            validate_attestation(self.packet, self.evidence)

    def test_signature_binds_packet_and_expected_principal(self):
        signature = self.sign()
        self.packet["deployment"]["deployment_ref"] = "prod-other"
        self.write_packet()
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            verify_attestation(self.packet_path, self.evidence, signature, self.signers, "deploy-bot")

    def test_rejects_invalid_role_and_overlong_validity(self):
        bad = json.loads(json.dumps(self.packet))
        bad["signer"]["role"] = "operator"
        with self.assertRaisesRegex(ValueError, "signer role"):
            validate_attestation(bad, self.evidence)
        bad = json.loads(json.dumps(self.packet))
        bad["valid_until_utc"] = "2027-12-06T11:00:00Z"
        with self.assertRaisesRegex(ValueError, "must not exceed 90 days"):
            validate_attestation(bad, self.evidence)

    def test_not_run_template_preserves_unknown_runtime_claims(self):
        self.packet["decision"] = "NOT_RUN"
        report = validate_attestation(self.packet, self.evidence)
        self.assertFalse(report["signature_verified"])
        self.assertFalse(report["assertions_authenticated"])
        self.assertEqual(report["config_files_verified"], 0)

    def test_cli_writes_mode_0600_report_once(self):
        signature = self.sign()
        output = self.root / "report.json"
        args = [str(self.packet_path), "--evidence-root", str(self.evidence),
                "--signature", str(signature), "--allowed-signers", str(self.signers),
                "--principal", "deploy-bot", "--report-out", str(output)]
        self.assertEqual(main(args), 0)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(main(args), 1)


if __name__ == "__main__":
    unittest.main()
