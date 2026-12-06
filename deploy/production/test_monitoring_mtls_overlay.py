import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class MonitoringMTLSOverlayTests(unittest.TestCase):
    def test_compose_overlay_enables_tls_web_config_for_both_apis(self):
        overlay = (ROOT / "compose.monitoring-mtls.yaml.example").read_text(encoding="utf-8")
        prometheus, alertmanager = overlay.split("\n  alertmanager:\n", 1)
        service_blocks = {"prometheus": prometheus.split("services:\n", 1)[1],
                          "alertmanager": alertmanager.split("\nsecrets:\n", 1)[0]}
        for service, block in service_blocks.items():
            with self.subTest(service=service):
                self.assertIn("--web.config.file=/run/secrets/worldos_" + service + "_web_config", block)
                self.assertIn("worldos_monitoring_client_ca", block)
                self.assertIn(f"worldos_{service}_server_cert", block)
                self.assertIn(f"worldos_{service}_server_key", block)
        self.assertIn("worldos_monitoring_server_ca", overlay)
        self.assertIn("worldos_prometheus_alertmanager_client_cert", overlay)
        self.assertIn("worldos_prometheus_alertmanager_client_key", overlay)
        prometheus_config = (ROOT / "prometheus.mtls.yml.example").read_text(encoding="utf-8")
        self.assertIn("scheme: https", prometheus_config)
        self.assertIn("server_name: alertmanager", prometheus_config)

    def test_web_configs_require_and_verify_client_certificates(self):
        for service in ("prometheus", "alertmanager"):
            config = (ROOT / f"{service}-web.yml.example").read_text(encoding="utf-8")
            self.assertIn("client_auth_type: RequireAndVerifyClientCert", config)
            self.assertIn("client_ca_file: /run/secrets/worldos_monitoring_client_ca", config)
            self.assertIn(f"cert_file: /run/secrets/worldos_{service}_server_cert", config)
            self.assertIn(f"key_file: /run/secrets/worldos_{service}_server_key", config)
            self.assertNotIn("client_auth_type: NoClientCert", config)


if __name__ == "__main__":
    unittest.main()
