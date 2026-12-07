import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("latency_timestamp", ROOT / "latency_timestamp.py")
latency_timestamp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(latency_timestamp)


@unittest.skipUnless(subprocess.run(["openssl", "version"], capture_output=True).returncode == 0, "OpenSSL is required")
class LatencyTimestampTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.key, cls.cert = cls.root / "tsa.key", cls.root / "tsa.pem"
        subprocess.run([
            "openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "2",
            "-keyout", str(cls.key), "-out", str(cls.cert), "-subj", "/CN=WorldOS Test TSA",
            "-addext", "basicConstraints=critical,CA:FALSE", "-addext", "keyUsage=critical,digitalSignature",
            "-addext", "extendedKeyUsage=critical,timeStamping",
        ], check=True, capture_output=True)
        cls.cert_bytes = cls.cert.read_bytes()
        cls.cert_sha = hashlib.sha256(cls.cert_bytes).hexdigest()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def make_token(self, freeze_bytes):
        data, query, token = self.root / "freeze.bin", self.root / "request.tsq", self.root / "reply.tsr"
        config = self.root / "tsa.cnf"
        serial = self.root / "serial"
        serial.write_text("01\n")
        data.write_bytes(freeze_bytes)
        config.write_text(
            f"[ tsa ]\ndefault_tsa=tsa_config1\n[ tsa_config1 ]\nserial={serial}\n"
            f"crypto_device=builtin\nsigner_cert={self.cert}\nsigner_key={self.key}\n"
            "signer_digest=sha256\ndefault_policy=1.2.3.4.1\ndigests=sha256\n"
            "accuracy=secs:1\nordering=yes\ntsa_name=yes\ness_cert_id_chain=no\n"
        )
        subprocess.run(["openssl", "ts", "-query", "-data", str(data), "-sha256", "-cert", "-out", str(query)], check=True, capture_output=True)
        subprocess.run(["openssl", "ts", "-reply", "-queryfile", str(query), "-config", str(config), "-out", str(token)], check=True, capture_output=True)
        return token.read_bytes()

    @staticmethod
    def freeze(start):
        return json.dumps({
            "schema_version": 1, "measurement_id": "m-1", "deployment_id": "d-1",
            "source_commit": "a" * 40, "policy_revision": "p-1", "site": "site-1",
            "task_family": "task-1", "verified_setup_id": "setup-1", "start_utc": start,
            "end_utc": "2027-01-01T01:00:00Z", "frozen_utc": "2019-01-01T00:00:00Z",
            "targets": {"end_to_end_p95_max_ms": 10, "end_to_end_p99_max_ms": 20, "queue_p95_max_ms": 3},
            "planned_sample_ids": ["sample-1"],
        }, sort_keys=True).encode()

    def test_valid_token_authenticates_exact_freeze_pre_window(self):
        freeze = self.freeze("2027-01-01T00:00:00Z")
        token = self.make_token(freeze)
        report = latency_timestamp.verify_timestamp_bytes(freeze, token, self.cert_bytes, self.cert_sha)
        self.assertEqual("TRUSTED_PREWINDOW_TIMESTAMP", report["decision"])
        self.assertTrue(report["message_imprint_matches_freeze"])
        self.assertFalse(report["tsa_identity_independently_verified"])

    def test_changed_freeze_fails_imprint_check(self):
        freeze = self.freeze("2027-01-01T00:00:00Z")
        token = self.make_token(freeze)
        with self.assertRaisesRegex(ValueError, "imprint"):
            latency_timestamp.verify_timestamp_bytes(freeze + b" ", token, self.cert_bytes, self.cert_sha)

    def test_wrong_out_of_band_certificate_pin_is_rejected(self):
        freeze = self.freeze("2027-01-01T00:00:00Z")
        with self.assertRaisesRegex(ValueError, "pinned SHA-256"):
            latency_timestamp.verify_timestamp_bytes(freeze, b"unused", self.cert_bytes, "0" * 64)

    def test_valid_timestamp_after_window_start_does_not_claim_pre_window(self):
        freeze = self.freeze("2020-01-01T00:00:00Z")
        token = self.make_token(freeze)
        report = latency_timestamp.verify_timestamp_bytes(freeze, token, self.cert_bytes, self.cert_sha)
        self.assertEqual("TIMESTAMP_NOT_PREWINDOW", report["decision"])
        self.assertFalse(report["timestamp_precedes_measurement"])

    def test_certificate_chain_validation_uses_signed_generation_time(self):
        freeze = self.freeze("2027-01-01T00:00:00Z")
        decoded = subprocess.CompletedProcess([], 0, b"Time stamp: Jan 01 00:00:00.500 2026 GMT\n", b"")
        verified = subprocess.CompletedProcess([], 0, b"Verification: OK\n", b"")
        with patch.object(latency_timestamp.subprocess, "run", side_effect=[decoded, verified]) as run:
            report = latency_timestamp.verify_timestamp_bytes(freeze, b"fixture-token", self.cert_bytes, self.cert_sha)
        self.assertEqual("TRUSTED_PREWINDOW_TIMESTAMP", report["decision"])
        self.assertTrue(report["certificate_chain_evaluated_at_timestamp"])
        self.assertIn("-attime", run.call_args_list[1].args[0])
        self.assertEqual("1767225600", run.call_args_list[1].args[0][4])


if __name__ == "__main__":
    unittest.main()
