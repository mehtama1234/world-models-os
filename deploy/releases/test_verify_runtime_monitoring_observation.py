import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from verify_runtime_monitoring_observation import (
    SIGNATURE_NAMESPACE, validate_observation, verify_observation,
)


class RuntimeMonitoringObservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.packet = {
            "schema_version": 1, "decision": "PASS", "observation_id": "MON-RUNTIME-001",
            "observed_from_utc": "2026-12-06T10:00:00Z",
            "observed_until_utc": "2026-12-06T11:00:00Z",
            "deployment": {"deployment_ref": "prod-eu-7", "source_commit": "a" * 40,
                           "image_digest": "sha256:" + "b" * 64,
                           "monitoring_attestation_sha256": "c" * 64},
            "observer": {"principal": "runtime-audit", "role": "independent_runtime_monitoring_observer"},
            "components": {
                "prometheus": {"source_ref": "evidence://monitoring/prometheus/1", "loaded_config_sha256": "d" * 64},
                "alert_rules": {"source_ref": "evidence://monitoring/rules/1", "loaded_config_sha256": "f" * 64},
                "alertmanager": {"source_ref": "evidence://monitoring/alertmanager/1", "loaded_config_sha256": "e" * 64},
            },
        }
        self.packet_path = self.root / "runtime-observation.json"
        self.write()
        self.key = self.root / "observer"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       check=True, capture_output=True)
        pub = Path(str(self.key) + ".pub").read_text().split()
        self.signers = self.root / "allowed_signers"
        self.signers.write_text(f"runtime-audit {pub[0]} {pub[1]}\n")
        self.attestation = self.root / "attestation-report.json"
        self.attestation.write_text(json.dumps({
            "decision": "PASS", "signature_verified": True, "assertions_authenticated": False,
            "record_sha256": "c" * 64,
            "deployment_ref": "prod-eu-7", "source_commit": "a" * 40,
            "image_digest": "sha256:" + "b" * 64,
            "prometheus_config_sha256": "d" * 64, "alert_rules_sha256": "f" * 64,
            "alertmanager_config_sha256": "e" * 64,
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self):
        self.packet_path.write_text(json.dumps(self.packet, sort_keys=True, indent=2) + "\n")

    def sign(self):
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(self.key), "-n",
                        SIGNATURE_NAMESPACE, str(self.packet_path)], check=True, capture_output=True)
        sig = Path(str(self.packet_path) + ".sig")
        target = self.root / "runtime.sig"
        sig.rename(target)
        return target

    def test_valid_runtime_observation_is_scoped_and_signed(self):
        signature = self.sign()
        report, digest = verify_observation(self.packet_path, signature, self.signers, self.attestation, "runtime-audit")
        self.assertTrue(report["signature_verified"])
        self.assertFalse(report["assertions_authenticated"])
        self.assertEqual(report["record_sha256"], digest)
        self.assertEqual(report["components_verified"], 3)

    def test_rejects_unbounded_window_unknown_component_and_bad_reference(self):
        bad = json.loads(json.dumps(self.packet))
        bad["observed_until_utc"] = "2026-12-08T10:00:00Z"
        with self.assertRaisesRegex(ValueError, "no longer than 24 hours"):
            validate_observation(bad)
        bad = json.loads(json.dumps(self.packet))
        bad["components"]["prometheus"]["source_ref"] = "https://example.invalid"
        with self.assertRaisesRegex(ValueError, "evidence://"):
            validate_observation(bad)
        bad = json.loads(json.dumps(self.packet))
        bad["components"]["prometheus"]["source_ref"] = "evidence://"
        with self.assertRaisesRegex(ValueError, "evidence://"):
            validate_observation(bad)
        bad = json.loads(json.dumps(self.packet))
        bad["components"]["grafana"] = {}
        with self.assertRaisesRegex(ValueError, "exactly Prometheus, alert rules, and Alertmanager"):
            validate_observation(bad)

    def test_signature_binds_exact_packet_and_principal(self):
        signature = self.sign()
        self.packet["deployment"]["deployment_ref"] = "prod-other"
        self.write()
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            verify_observation(self.packet_path, signature, self.signers, self.attestation, "runtime-audit")

    def test_rejects_unverified_attestation_or_loaded_hash_mismatch(self):
        bad_attestation = json.loads(self.attestation.read_text())
        bad_attestation["assertions_authenticated"] = True
        self.attestation.write_text(json.dumps(bad_attestation))
        with self.assertRaisesRegex(ValueError, "signature-verified monitoring attestation"):
            validate_observation(self.packet, bad_attestation)
        bad_attestation["assertions_authenticated"] = False
        bad_attestation["prometheus_config_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "does not match the signed monitoring attestation"):
            validate_observation(self.packet, bad_attestation)


if __name__ == "__main__":
    unittest.main()
