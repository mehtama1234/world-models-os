import os
import tempfile
import unittest
from pathlib import Path

from verify_production_config import SECRET_FILES, validate_config


class ProductionConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.secret_dir = self.root / "secrets"
        self.secret_dir.mkdir(mode=0o700)
        os.chmod(self.secret_dir, 0o700)
        contents = {
            "api_token": "worldos-api-token-value-0123456789abc",
            "metrics_token": "worldos-metrics-token-value-0123456789",
            "postgres_password": "database-secret-value",
            "reviewer_oidc_client_secret": "oidc-client-secret-value",
            "alertmanager_config": "route: {receiver: worldos-webhook}\n",
            "alertmanager_webhook_url": "https://alerts.example.invalid/notify\n",
            "alertmanager_webhook_token": "worldos-webhook-token-value-0123456789",
        }
        self.env = {
            "WORLDOS_API_IMAGE": "registry.example/worldos-api@sha256:" + "a" * 64,
            "WORLDOS_POSTGRES_IMAGE": "postgres@sha256:" + "b" * 64,
            "WORLDOS_PROMETHEUS_IMAGE": "prom/prometheus@sha256:" + "c" * 64,
            "WORLDOS_ALERTMANAGER_IMAGE": "prom/alertmanager@sha256:" + "d" * 64,
            "WORLDOS_REVIEWER_OIDC_ISSUER": "https://identity.example.invalid/",
            "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL": "https://identity.example.invalid/introspect",
            "WORLDOS_REVIEWER_OIDC_CLIENT_ID": "worldos-production",
            "WORLDOS_REVIEWER_OIDC_AUDIENCE": "worldos-review",
        }
        for label, variable in SECRET_FILES.items():
            path = self.secret_dir / label
            path.write_text(contents[label], encoding="ascii")
            os.chmod(path, 0o644)
            self.env[variable] = str(path)
        self.networks = []

    def tearDown(self):
        self.temp.cleanup()

    def inspect_network(self, name):
        self.networks.append(name)
        return {"exists": True, "internal": False}

    def test_valid_config_passes_without_disclosing_secret_material(self):
        report = validate_config(self.env, self.inspect_network)
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(len(report["images"]), 4)
        self.assertEqual(len(report["secret_files"]), 7)
        self.assertEqual(report["destination_allowlists"], "UNKNOWN")
        self.assertEqual(self.networks, ["worldos-worker-egress", "worldos-alert-egress"])
        rendered = str(report)
        self.assertNotIn("worldos-api-token-value", rendered)
        self.assertNotIn(str(self.secret_dir), rendered)

    def test_rejects_weak_duplicate_or_insecure_bearer_credentials(self):
        api_path = Path(self.env["WORLDOS_API_TOKEN_FILE"])
        api_path.write_text("short\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "at least 32"):
            validate_config(self.env, self.inspect_network)
        api_path.write_text("worldos-metrics-token-value-0123456789\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "must all differ"):
            validate_config(self.env, self.inspect_network)

    def test_rejects_non_https_provider_or_notification_urls(self):
        self.env["WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL"] = "http://identity.example.invalid/introspect"
        with self.assertRaisesRegex(ValueError, "must be an HTTPS URL"):
            validate_config(self.env, self.inspect_network)
        self.env["WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL"] = "https://identity.example.invalid/introspect"
        Path(self.env["WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE"]).write_text(
            "http://alerts.example.invalid/notify\n", encoding="ascii"
        )
        with self.assertRaisesRegex(ValueError, "must be an HTTPS URL"):
            validate_config(self.env, self.inspect_network)

    def test_rejects_multiline_secret_values(self):
        Path(self.env["WORLDOS_POSTGRES_PASSWORD_FILE"]).write_text(
            "password-line-one\npassword-line-two\n", encoding="ascii"
        )
        with self.assertRaisesRegex(ValueError, "exactly one line"):
            validate_config(self.env, self.inspect_network)

    def test_rejects_publicly_accessible_secret_directory_and_missing_egress_network(self):
        os.chmod(self.secret_dir, 0o755)
        with self.assertRaisesRegex(ValueError, "mode 0700"):
            validate_config(self.env, self.inspect_network)
        os.chmod(self.secret_dir, 0o700)
        with self.assertRaisesRegex(ValueError, "missing or not inspectable"):
            validate_config(self.env, lambda _: (_ for _ in ()).throw(ValueError("missing or not inspectable")))


if __name__ == "__main__":
    unittest.main()
