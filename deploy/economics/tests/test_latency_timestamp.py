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
        cls.key, cls.cert = cls.root / "root.key", cls.root / "root.pem"
        subprocess.run([
            "openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "2",
            "-keyout", str(cls.key), "-out", str(cls.cert), "-subj", "/CN=WorldOS Test TSA",
            "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,digitalSignature,keyCertSign,cRLSign",
        ], check=True, capture_output=True)
        cls.cert_bytes = cls.cert.read_bytes()
        cls.cert_sha = hashlib.sha256(cls.cert_bytes).hexdigest()
        cls.tsa_key, cls.tsa_cert, csr = cls.root / "tsa.key", cls.root / "tsa.pem", cls.root / "tsa.csr"
        subprocess.run(["openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", str(cls.tsa_key),
                        "-out", str(csr), "-subj", "/CN=WorldOS RFC3161 Signer"], check=True, capture_output=True)
        cls.new_certs = cls.root / "newcerts"
        cls.new_certs.mkdir()
        database, serial, crlnumber = cls.root / "index.txt", cls.root / "serial", cls.root / "crlnumber"
        database.write_text("")
        serial.write_text("1000\n")
        crlnumber.write_text("1000\n")
        cls.ca_config = cls.root / "ca.cnf"
        cls.ca_config.write_text(
            f"[ ca ]\ndefault_ca=signing_ca\n[ signing_ca ]\ndatabase={database}\nnew_certs_dir={cls.new_certs}\n"
            f"certificate={cls.cert}\nprivate_key={cls.key}\nserial={serial}\ncrlnumber={crlnumber}\n"
            "default_md=sha256\ndefault_days=2\ndefault_crl_days=2\npolicy=signer_policy\nx509_extensions=tsa_signer\n"
            "[ signer_policy ]\ncommonName=supplied\n[ tsa_signer ]\nbasicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature\nextendedKeyUsage=critical,timeStamping\n"
        )
        subprocess.run(["openssl", "ca", "-batch", "-config", str(cls.ca_config), "-in", str(csr),
                        "-out", str(cls.tsa_cert)], check=True, capture_output=True)
        cls.crl = cls.root / "tsa.crl"
        subprocess.run(["openssl", "ca", "-gencrl", "-config", str(cls.ca_config), "-out", str(cls.crl)],
                       check=True, capture_output=True)
        cls.crl_bytes = cls.crl.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def make_request(self, freeze_bytes):
        data, query = self.root / "request-freeze.bin", self.root / "external-request.tsq"
        data.write_bytes(freeze_bytes)
        subprocess.run(["openssl", "ts", "-query", "-data", str(data), "-sha256", "-cert", "-out", str(query)],
                       check=True, capture_output=True)
        return query.read_bytes()

    def make_token(self, freeze_bytes, request_bytes=None):
        data, query, token = self.root / "freeze.bin", self.root / "request.tsq", self.root / "reply.tsr"
        config = self.root / "tsa.cnf"
        serial = self.root / "serial"
        serial.write_text("01\n")
        data.write_bytes(freeze_bytes)
        config.write_text(
            f"[ tsa ]\ndefault_tsa=tsa_config1\n[ tsa_config1 ]\nserial={serial}\n"
            f"crypto_device=builtin\nsigner_cert={self.tsa_cert}\nsigner_key={self.tsa_key}\n"
            "signer_digest=sha256\ndefault_policy=1.2.3.4.1\ndigests=sha256\n"
            "accuracy=secs:1\nordering=yes\ntsa_name=yes\ness_cert_id_chain=no\n"
        )
        if request_bytes is None:
            subprocess.run(["openssl", "ts", "-query", "-data", str(data), "-sha256", "-cert", "-out", str(query)], check=True, capture_output=True)
        else:
            query.write_bytes(request_bytes)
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

    def test_pinned_crl_is_checked_at_timestamp_time(self):
        freeze = self.freeze("2027-01-01T00:00:00Z")
        token = self.make_token(freeze)
        report = latency_timestamp.verify_timestamp_bytes(
            freeze, token, self.cert_bytes, self.cert_sha,
            crl_bytes=self.crl_bytes, crl_sha256=hashlib.sha256(self.crl_bytes).hexdigest(),
            tsa_signer_certificate_bytes=self.tsa_cert.read_bytes(),
            tsa_signer_certificate_sha256=hashlib.sha256(self.tsa_cert.read_bytes()).hexdigest(),
        )
        self.assertEqual("CHECKED_NOT_REVOKED_AT_TOKEN_TIME", report["revocation_status"])
        self.assertTrue(report["revocation_status_checked"])

    def test_revoked_tsa_signer_certificate_is_rejected(self):
        freeze = self.freeze("2027-01-01T00:00:00Z")
        revoked = self.root / "revoked.crl"
        subprocess.run(["openssl", "ca", "-batch", "-config", str(self.ca_config), "-revoke", str(self.tsa_cert)],
                       check=True, capture_output=True)
        subprocess.run(["openssl", "ca", "-gencrl", "-config", str(self.ca_config), "-out", str(revoked)],
                       check=True, capture_output=True)
        crl_bytes = revoked.read_bytes()
        token = self.make_token(freeze)
        with self.assertRaisesRegex(ValueError, "CRL validation at token time"):
            latency_timestamp.verify_timestamp_bytes(
                freeze, token, self.cert_bytes, self.cert_sha,
                crl_bytes=crl_bytes, crl_sha256=hashlib.sha256(crl_bytes).hexdigest(),
                tsa_signer_certificate_bytes=self.tsa_cert.read_bytes(),
                tsa_signer_certificate_sha256=hashlib.sha256(self.tsa_cert.read_bytes()).hexdigest(),
            )

    def test_timestamp_response_is_bound_to_the_original_request_nonce(self):
        freeze = self.freeze("2027-01-01T00:00:00Z")
        request = self.make_request(freeze)
        token = self.make_token(freeze, request)
        report = latency_timestamp.verify_timestamp_bytes(
            freeze, token, self.cert_bytes, self.cert_sha,
            request_bytes=request, request_sha256=hashlib.sha256(request).hexdigest(),
        )
        self.assertTrue(report["request_nonce_verified"])
        self.assertEqual(hashlib.sha256(request).hexdigest(), report["request_sha256"])
        substituted_request = self.make_request(freeze)
        self.assertNotEqual(request, substituted_request)
        with self.assertRaisesRegex(ValueError, "does not match the caller-pinned timestamp request"):
            latency_timestamp.verify_timestamp_bytes(
                freeze, token, self.cert_bytes, self.cert_sha,
                request_bytes=substituted_request,
                request_sha256=hashlib.sha256(substituted_request).hexdigest(),
            )

    def test_request_cli_writes_private_no_overwrite_timestamp_request(self):
        freeze_path = self.root / "request-cli-freeze.json"
        request_path = self.root / "request-cli.tsq"
        freeze_path.write_bytes(self.freeze("2027-01-01T00:00:00Z"))
        result = subprocess.run([
            sys.executable, str(ROOT / "latency_timestamp.py"), "request", str(freeze_path),
            "--request-out", str(request_path),
        ], capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(request_path.read_bytes())
        self.assertEqual(0o600, request_path.stat().st_mode & 0o777)
        repeated = subprocess.run([
            sys.executable, str(ROOT / "latency_timestamp.py"), "request", str(freeze_path),
            "--request-out", str(request_path),
        ], capture_output=True, text=True)
        self.assertNotEqual(0, repeated.returncode)

    def test_crl_requires_exact_pinned_bytes(self):
        with self.assertRaisesRegex(ValueError, "must be provided together"):
            latency_timestamp.verify_timestamp_bytes(
                self.freeze("2027-01-01T00:00:00Z"), b"token", self.cert_bytes,
                self.cert_sha, crl_bytes=b"crl",
            )
        with self.assertRaisesRegex(ValueError, "caller-pinned SHA-256"):
            latency_timestamp.verify_timestamp_bytes(
                self.freeze("2027-01-01T00:00:00Z"), b"token", self.cert_bytes,
                self.cert_sha, crl_bytes=b"crl", crl_sha256="0" * 64,
                tsa_signer_certificate_bytes=self.tsa_cert.read_bytes(),
                tsa_signer_certificate_sha256=hashlib.sha256(self.tsa_cert.read_bytes()).hexdigest(),
            )


if __name__ == "__main__":
    unittest.main()
