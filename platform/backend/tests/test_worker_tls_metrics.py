import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.worker_tls_metrics import WorkerTLSMetrics


class WorkerTLSMetricsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ca = self.root / "ca.pem"
        self.client = self.root / "client.pem"
        self.key = self.root / "client.key"
        self.ca.write_bytes(b"-----BEGIN CERTIFICATE-----\nAQ==\n-----END CERTIFICATE-----\n")
        self.client.write_bytes(b"-----BEGIN CERTIFICATE-----\nAg==\n-----END CERTIFICATE-----\n")
        self.key.write_bytes(b"private-key-material")
        self.environment = patch.dict(os.environ, {
            "WORLDOS_REQUIRE_WORKER_TLS": "true",
            "WORLDOS_WORKER_TLS_CA_FILE": str(self.ca),
            "WORLDOS_WORKER_TLS_CLIENT_CERT_FILE": str(self.client),
            "WORLDOS_WORKER_TLS_CLIENT_KEY_FILE": str(self.key),
            "WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS": "604800",
        }, clear=False)
        self.environment.start()
        self.metrics = WorkerTLSMetrics()

    def tearDown(self):
        self.environment.stop()
        self.temp.cleanup()

    def test_expiring_bundle_exports_remaining_time_and_fixed_labels(self):
        self.metrics.initialize()
        with patch("app.worker_tls_metrics.time.time", return_value=1893283200), patch(
            "app.worker_tls_metrics.ssl._ssl._test_decode_cert",
            return_value={"notAfter": "Jan  1 00:00:00 2030 GMT"},
        ):
            report = self.metrics.render()
        self.assertIn("worldos_worker_tls_certificate_monitor_enabled 1", report)
        self.assertIn('worldos_worker_tls_certificate_validity_seconds{bundle="worker_ca"} 172800.000', report)
        self.assertIn('worldos_worker_tls_certificate_validity_seconds{bundle="gateway_client"} 172800.000', report)
        self.assertIn("worldos_worker_tls_certificate_renewal_window_seconds 604800", report)
        self.assertNotIn("private-key-material", report)
        self.assertNotIn("AQ==", report)

    def test_replaced_mounted_identity_is_reported_without_exposing_digest(self):
        self.metrics.initialize()
        self.client.write_bytes(b"-----BEGIN CERTIFICATE-----\nAw==\n-----END CERTIFICATE-----\n")
        with patch(
            "app.worker_tls_metrics.ssl._ssl._test_decode_cert",
            return_value={"notAfter": "Jan  1 00:00:00 2030 GMT"},
        ):
            report = self.metrics.render()
        self.assertIn('worldos_worker_tls_certificate_material_changed{bundle="gateway_client"} 1', report)
        self.assertNotIn("sha256", report)
        self.assertNotIn("Aw==", report)

    def test_malformed_mounted_certificate_fails_closed(self):
        self.metrics.initialize()
        with patch(
            "app.worker_tls_metrics.ssl._ssl._test_decode_cert",
            side_effect=ValueError("invalid certificate fixture"),
        ):
            report = self.metrics.render()
        self.assertIn("worldos_worker_tls_certificate_monitor_status 0", report)
        self.assertNotIn("worldos_worker_tls_certificate_validity_seconds{", report)
        self.assertNotIn("invalid certificate fixture", report)

    def test_unconfigured_worker_tls_is_disabled_without_alarm_state(self):
        with patch.dict(os.environ, {
            "WORLDOS_REQUIRE_WORKER_TLS": "false",
            "WORLDOS_WORKER_TLS_CA_FILE": "",
            "WORLDOS_WORKER_TLS_CLIENT_CERT_FILE": "",
            "WORLDOS_WORKER_TLS_CLIENT_KEY_FILE": "",
        }):
            report = WorkerTLSMetrics().render()
        self.assertIn("worldos_worker_tls_certificate_monitor_enabled 0", report)
        self.assertIn("worldos_worker_tls_certificate_monitor_status 1", report)


if __name__ == "__main__":
    unittest.main()
