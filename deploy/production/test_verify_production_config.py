import contextlib
import copy
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from verify_production_config import (SECRET_FILES, WORKER_MTLS_SECRETS, _assert_worker_mtls_overlay_only_changes_tls,
                                      _inspect_compose, _inspect_network, _validate_metrics_retention,
                                      _validate_worker_mtls, _validate_worker_tls_material,
                                      _read_pem_certificates, _worker_tls_min_validity_seconds,
                                      main, validate_config)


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
            "WORLDOS_FRONTEND_IMAGE": "registry.example/worldos-frontend@sha256:" + "e" * 64,
            "WORLDOS_POSTGRES_IMAGE": "postgres@sha256:" + "b" * 64,
            "WORLDOS_PROMETHEUS_IMAGE": "prom/prometheus@sha256:" + "c" * 64,
            "WORLDOS_ALERTMANAGER_IMAGE": "prom/alertmanager@sha256:" + "d" * 64,
            "WORLDOS_REVIEWER_OIDC_ISSUER": "https://identity.example.invalid/",
            "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL": "https://identity.example.invalid/introspect",
            "WORLDOS_REVIEWER_OIDC_CLIENT_ID": "worldos-production",
            "WORLDOS_REVIEWER_OIDC_AUDIENCE": "worldos-review",
            "WORLDOS_ORIGINS": "https://worldos.example.invalid",
            "WORLDOS_METRICS_RETENTION": "30d",
            "WORLDOS_ALERTMANAGER_ALLOWED_HOSTS": "alerts.example.invalid",
            "WORLDOS_FRONTEND_NETWORK": "worldos-frontend-ingress",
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

    def inspect_compose(self, env, images):
        return {"sha256": "0" * 64, "security_topology_checked": True}

    def valid_compose_model(self):
        services = {
            "api": {"networks": {"backend": None, "monitoring": None, "worker_egress": None},
                    "environment": {"WORLDOS_ORIGINS": self.env["WORLDOS_ORIGINS"]},
                    "secrets": [{"source": item} for item in ("worldos_api_token", "worldos_metrics_token", "worldos_postgres_password", "worldos_reviewer_oidc_client_secret")],
                    "read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
                    "ports": [{"host_ip": "127.0.0.1", "target": 8000}]},
            "frontend": {"networks": {"backend": None, "frontend_ingress": None}, "secrets": [],
                         "read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
                         "ports": [{"host_ip": "127.0.0.1", "target": 3000}], "volumes": []},
            "postgres": {"networks": {"backend": None}, "secrets": [{"source": "worldos_postgres_password"}],
                         "security_opt": ["no-new-privileges:true"], "ports": []},
            "prometheus": {"networks": {"monitoring": None}, "secrets": [{"source": "worldos_metrics_token"}],
                           "command": ["--config.file=/etc/prometheus/prometheus.yml",
                                       "--storage.tsdb.path=/prometheus",
                                       f"--storage.tsdb.retention.time={self.env['WORLDOS_METRICS_RETENTION']}"],
                           "read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"], "ports": []},
            "alertmanager": {"networks": {"monitoring": None, "alert_egress": None},
                             "secrets": [{"source": item} for item in ("worldos_alertmanager_config", "worldos_alertmanager_webhook_url", "worldos_alertmanager_webhook_token")],
                             "read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"], "ports": []},
        }
        for service in services:
            services[service]["image"] = self.env[f"WORLDOS_{service.upper()}_IMAGE"]
        production_dir = Path(__file__).resolve().parent
        services["api"]["tmpfs"] = ["/tmp:size=64m,noexec,nosuid,nodev"]
        services["postgres"]["volumes"] = [
            {"type": "volume", "source": "worldos_postgres_data", "target": "/var/lib/postgresql/data"}
        ]
        services["prometheus"]["volumes"] = [
            {"type": "bind", "source": str(production_dir / "prometheus.yml"),
             "target": "/etc/prometheus/prometheus.yml", "read_only": True},
            {"type": "bind", "source": str(production_dir.parent / "observability" / "worldos-alerts.yml"),
             "target": "/etc/prometheus/worldos-alerts.yml", "read_only": True},
            {"type": "volume", "source": "worldos_prometheus_data", "target": "/prometheus"},
        ]
        services["alertmanager"]["volumes"] = [
            {"type": "volume", "source": "worldos_alertmanager_data", "target": "/alertmanager"}
        ]
        secret_names = {
            "worldos_api_token": "WORLDOS_API_TOKEN_FILE",
            "worldos_metrics_token": "WORLDOS_METRICS_TOKEN_FILE",
            "worldos_postgres_password": "WORLDOS_POSTGRES_PASSWORD_FILE",
            "worldos_reviewer_oidc_client_secret": "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE",
            "worldos_alertmanager_config": "WORLDOS_ALERTMANAGER_CONFIG_FILE",
            "worldos_alertmanager_webhook_url": "WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE",
            "worldos_alertmanager_webhook_token": "WORLDOS_ALERTMANAGER_WEBHOOK_TOKEN_FILE",
        }
        return {
            "services": services,
            "networks": {
                "backend": {"internal": True}, "monitoring": {"internal": True},
                "worker_egress": {"external": True, "name": "worldos-worker-egress"},
                "alert_egress": {"external": True, "name": "worldos-alert-egress"},
                "frontend_ingress": {"external": True, "name": "worldos-frontend-ingress"},
            },
            "secrets": {name: {"file": self.env[variable]} for name, variable in secret_names.items()},
        }

    def run_config_check(self):
        return validate_config(self.env, self.inspect_network, self.inspect_compose)

    def test_valid_config_passes_without_disclosing_secret_material(self):
        report = self.run_config_check()
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["schema_version"], 7)
        self.assertEqual(report["metrics_retention"], {
            "status": "CONFIGURED_UNVERIFIED", "prometheus_retention_time": "30d",
            "storage": "named_local_volume", "off_host_retention": "UNKNOWN",
        })
        self.assertEqual(len(report["images"]), 5)
        self.assertEqual(len(report["secret_files"]), 7)
        self.assertEqual(report["worker_tls"], {
            "minimum_certificate_validity_seconds": None,
            "certificate_profile_check": "NOT_CONFIGURED",
        })
        monitoring = report["worker_tls_monitoring"]
        self.assertEqual(monitoring["configuration_status"], "NOT_CONFIGURED")
        self.assertEqual(monitoring["runtime_state"], "UNKNOWN")
        self.assertEqual(monitoring["monitored_bundles"], ["worker_ca", "gateway_client"])
        self.assertEqual(monitoring["alert_names"], [
            "WorldOSWorkerTLSCertificateMonitorUnavailable",
            "WorldOSWorkerTLSCertificateRenewalRequired",
            "WorldOSWorkerTLSMaterialChanged",
        ])
        for field, source in (
            ("monitor_source_sha256", "platform/backend/app/worker_tls_metrics.py"),
            ("alert_rules_sha256", "deploy/observability/worldos-alerts.yml"),
            ("alert_rule_tests_sha256", "deploy/observability/worldos-alerts.test.yml"),
        ):
            self.assertEqual(monitoring[field], hashlib.sha256(Path(__file__).resolve().parents[2].joinpath(source).read_bytes()).hexdigest())
        policy = report["alertmanager_policy"]
        self.assertEqual(policy["configuration_status"], "CONFIGURED_UNVERIFIED")
        self.assertEqual(policy["runtime_state"], "UNKNOWN")
        self.assertEqual(policy["destination_state"], "UNKNOWN")
        self.assertEqual(policy["reference_receiver"], "worldos-webhook")
        self.assertEqual(policy["acceptance_delivery"], "SYNTHETIC_TEST_RECEIVER")
        self.assertEqual(policy["allowlist_status"], "HOSTNAME_MATCHED")
        self.assertEqual(policy["allowlisted_host_count"], 1)
        self.assertEqual(policy["normalized_allowlist_sha256"], hashlib.sha256(b"alerts.example.invalid").hexdigest())
        for field, source in (
            ("reference_config_sha256", "deploy/production/alertmanager.yml.example"),
            ("acceptance_source_sha256", "deploy/production/test_stack.sh"),
        ):
            self.assertEqual(policy[field], hashlib.sha256(Path(__file__).resolve().parents[2].joinpath(source).read_bytes()).hexdigest())
        self.assertEqual(report["destination_allowlists"], "UNKNOWN")
        self.assertEqual(self.networks, ["worldos-worker-egress", "worldos-alert-egress", "worldos-frontend-ingress"])
        rendered = str(report)
        self.assertNotIn("worldos-api-token-value", rendered)
        self.assertNotIn(str(self.secret_dir), rendered)

    def test_worker_mtls_overlay_requires_three_protected_source_files(self):
        overlay = self.root / "compose.worker-mtls.yaml"
        overlay.write_text("services: {}\n", encoding="utf-8")
        env = dict(self.env)
        env["WORLDOS_WORKER_MTLS_OVERLAY_FILE"] = str(overlay)
        env["WORLDOS_WORKER_ALLOWED_HOSTS"] = "worker.example.invalid,backup.example.invalid"
        env["WORLDOS_REQUIRE_WORKER_TLS"] = "true"
        for secret_name, (source_var, _, _) in WORKER_MTLS_SECRETS.items():
            source = self.secret_dir / secret_name
            source.write_text("TLS material", encoding="utf-8")
            os.chmod(source, 0o644)
            env[source_var] = str(source)

        with patch("verify_production_config._validate_worker_tls_material"):
            self.assertEqual(_validate_worker_mtls(env), overlay)

        env.pop("WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE")
        with self.assertRaisesRegex(ValueError, "WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE is required"):
            _validate_worker_mtls(env)

    def test_worker_mtls_requires_exact_nonduplicate_host_allowlist(self):
        overlay = self.root / "compose.worker-mtls.yaml"
        overlay.write_text("services: {}\n", encoding="utf-8")
        env = dict(self.env)
        env["WORLDOS_WORKER_MTLS_OVERLAY_FILE"] = str(overlay)
        env["WORLDOS_WORKER_ALLOWED_HOSTS"] = "*.example.invalid"
        with self.assertRaisesRegex(ValueError, "without wildcards"):
            _validate_worker_mtls(env)
        env["WORLDOS_WORKER_ALLOWED_HOSTS"] = "worker.example.invalid,WORKER.example.invalid."
        with self.assertRaisesRegex(ValueError, "duplicate hostnames"):
            _validate_worker_mtls(env)

    def test_worker_tls_file_settings_require_the_compose_overlay(self):
        env = dict(self.env)
        env["WORLDOS_WORKER_TLS_CA_FILE"] = "/run/secrets/worldos_worker_tls_ca"
        with self.assertRaisesRegex(ValueError, "WORLDOS_WORKER_MTLS_OVERLAY_FILE is required"):
            _validate_worker_mtls(env)

    def test_worker_tls_minimum_validity_window_has_bounded_decimal_input(self):
        self.assertEqual(_worker_tls_min_validity_seconds({}), 604800)
        self.assertEqual(_worker_tls_min_validity_seconds({"WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS": "3600"}), 3600)
        for raw in ("0", "59", "31536001", "1.5", " 3600x", "１２３"):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS"):
                _worker_tls_min_validity_seconds({"WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS": raw})

    def test_worker_tls_material_requires_validity_window_and_client_auth_profile(self):
        ca = self.secret_dir / "ca.pem"
        cert = self.secret_dir / "client.pem"
        key = self.secret_dir / "client.key"
        pem = "-----BEGIN CERTIFICATE-----\nYWJj\n-----END CERTIFICATE-----\n"
        ca.write_text(pem + pem, encoding="ascii")
        cert.write_text(pem, encoding="ascii")
        key.write_text("private key", encoding="ascii")
        results = [
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="SSL client : Yes\n", stderr=""),
        ]
        with patch("verify_production_config.ssl.create_default_context") as make_context, \
             patch("verify_production_config.subprocess.run", side_effect=results) as run:
            _validate_worker_tls_material(ca, cert, key, 3600)
        make_context.return_value.load_cert_chain.assert_called_once_with(certfile=str(cert), keyfile=str(key))
        self.assertEqual(run.call_count, 4)
        self.assertEqual(run.call_args_list[0].args[0][-2:], ["-checkend", "3600"])

    def test_worker_tls_material_rejects_near_expiry_certificates(self):
        ca = self.secret_dir / "ca.pem"
        cert = self.secret_dir / "client.pem"
        key = self.secret_dir / "client.key"
        pem = "-----BEGIN CERTIFICATE-----\nYWJj\n-----END CERTIFICATE-----\n"
        ca.write_text(pem, encoding="ascii")
        cert.write_text(pem, encoding="ascii")
        key.write_text("private key", encoding="ascii")
        with patch("verify_production_config.ssl.create_default_context"), \
             patch("verify_production_config.subprocess.run", return_value=SimpleNamespace(
                 returncode=1, stdout="", stderr="Certificate will expire"
             )):
            with self.assertRaisesRegex(ValueError, "expires before the configured validity window"):
                _validate_worker_tls_material(ca, cert, key, 3600)

    def test_worker_tls_material_rejects_wrong_certificate_purpose(self):
        ca = self.secret_dir / "ca.pem"
        cert = self.secret_dir / "client.pem"
        key = self.secret_dir / "client.key"
        pem = "-----BEGIN CERTIFICATE-----\nYWJj\n-----END CERTIFICATE-----\n"
        ca.write_text(pem, encoding="ascii")
        cert.write_text(pem, encoding="ascii")
        key.write_text("private key", encoding="ascii")
        results = [
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="SSL client : No\n", stderr=""),
        ]
        with patch("verify_production_config.ssl.create_default_context"), \
             patch("verify_production_config.subprocess.run", side_effect=results):
            with self.assertRaisesRegex(ValueError, "not valid for TLS client authentication"):
                _validate_worker_tls_material(ca, cert, key, 3600)

    def test_worker_tls_certificate_bundles_are_size_bounded(self):
        bundle = self.secret_dir / "oversized.pem"
        bundle.write_bytes(b"x" * (5 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "exceeds the size limit"):
            _read_pem_certificates(bundle)

    def test_worker_mtls_overlay_may_only_add_tls_settings_and_secrets(self):
        base = {
            "services": {"api": {"environment": {"WORLDOS_ORIGINS": "https://worldos.invalid"},
                                   "secrets": [{"source": "worldos_api_token"}],
                                   "image": "api@sha256:abc"}},
            "secrets": {"worldos_api_token": {"file": "/secure/api-token"}},
        }
        combined = copy.deepcopy(base)
        api = combined["services"]["api"]
        api["environment"].update({
            "WORLDOS_REQUIRE_WORKER_TLS": "true",
            "WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS": "604800",
            "WORLDOS_WORKER_ALLOWED_HOSTS": "worker.example.invalid",
            "NO_PROXY": "api,postgres,prometheus,alertmanager,localhost,127.0.0.1,worker.example.invalid",
            "no_proxy": "api,postgres,prometheus,alertmanager,localhost,127.0.0.1,worker.example.invalid",
            "WORLDOS_WORKER_TLS_CA_FILE": "/run/secrets/worldos_worker_tls_ca",
            "WORLDOS_WORKER_TLS_CLIENT_CERT_FILE": "/run/secrets/worldos_worker_tls_client_cert",
            "WORLDOS_WORKER_TLS_CLIENT_KEY_FILE": "/run/secrets/worldos_worker_tls_client_key",
        })
        api["secrets"].extend({"source": name} for name in WORKER_MTLS_SECRETS)
        combined["secrets"].update({name: {"file": "/secure/" + name} for name in WORKER_MTLS_SECRETS})

        allowed_hosts_env = {
            "WORLDOS_WORKER_ALLOWED_HOSTS": "worker.example.invalid",
            "WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS": "604800",
        }
        _assert_worker_mtls_overlay_only_changes_tls(base, combined, allowed_hosts_env)

        with self.assertRaisesRegex(ValueError, "does not match the validated setting"):
            _assert_worker_mtls_overlay_only_changes_tls(
                base, combined, {
                    "WORLDOS_WORKER_ALLOWED_HOSTS": "other.example.invalid",
                    "WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS": "604800",
                },
            )

        combined["services"]["api"]["image"] = "attacker@sha256:bad"
        with self.assertRaisesRegex(ValueError, "may only add worker TLS"):
            _assert_worker_mtls_overlay_only_changes_tls(base, combined, allowed_hosts_env)

    def test_rejects_weak_duplicate_or_insecure_bearer_credentials(self):
        api_path = Path(self.env["WORLDOS_API_TOKEN_FILE"])
        api_path.write_text("short\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "at least 32"):
            self.run_config_check()
        api_path.write_text("worldos-metrics-token-value-0123456789\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "must all differ"):
            self.run_config_check()

    def test_metrics_retention_is_explicit_valid_and_at_least_fifteen_days(self):
        for value in ("", "14d", "0d", "15days", "30d;--web.enable-lifecycle", "1.5d"):
            with self.subTest(value=value):
                self.env["WORLDOS_METRICS_RETENTION"] = value
                with self.assertRaises(ValueError):
                    self.run_config_check()
        self.env["WORLDOS_METRICS_RETENTION"] = "2w1d"
        self.assertEqual(_validate_metrics_retention(self.env), "2w1d")
        self.assertEqual(self.run_config_check()["metrics_retention"]["prometheus_retention_time"], "2w1d")

    def test_rejects_non_https_provider_or_notification_urls(self):
        self.env["WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL"] = "http://identity.example.invalid/introspect"
        with self.assertRaisesRegex(ValueError, "must be an HTTPS URL"):
            self.run_config_check()
        self.env["WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL"] = "https://identity.example.invalid/introspect"
        Path(self.env["WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE"]).write_text(
            "http://alerts.example.invalid/notify\n", encoding="ascii"
        )
        with self.assertRaisesRegex(ValueError, "must be an HTTPS URL"):
            self.run_config_check()

    def test_alertmanager_webhook_requires_exact_host_allowlist_match(self):
        self.env["WORLDOS_ALERTMANAGER_ALLOWED_HOSTS"] = "other.example.invalid"
        with self.assertRaisesRegex(ValueError, "hostname must match WORLDOS_ALERTMANAGER_ALLOWED_HOSTS"):
            self.run_config_check()
        for value in ("", "*.example.invalid", "alerts.example.invalid,alerts.example.invalid", "bad host"):
            with self.subTest(value=value):
                self.env["WORLDOS_ALERTMANAGER_ALLOWED_HOSTS"] = value
                with self.assertRaises(ValueError):
                    self.run_config_check()
        self.env["WORLDOS_ALERTMANAGER_ALLOWED_HOSTS"] = "ALERTS.example.invalid.,backup.example.invalid"
        policy = self.run_config_check()["alertmanager_policy"]
        self.assertEqual(policy["allowlisted_host_count"], 2)
        self.assertEqual(
            policy["normalized_allowlist_sha256"],
            hashlib.sha256(b"alerts.example.invalid,backup.example.invalid").hexdigest(),
        )

    def test_rejects_multiline_secret_values(self):
        Path(self.env["WORLDOS_POSTGRES_PASSWORD_FILE"]).write_text(
            "password-line-one\npassword-line-two\n", encoding="ascii"
        )
        with self.assertRaisesRegex(ValueError, "exactly one line"):
            self.run_config_check()

    def test_requires_explicit_unique_https_browser_origins(self):
        self.env.pop("WORLDOS_ORIGINS")
        with self.assertRaisesRegex(ValueError, "must be explicitly set"):
            self.run_config_check()
        for value in (
            "http://worldos.example.invalid",
            "https://worldos.example.invalid/console",
            "https://*.example.invalid",
            "https://worldos.example.invalid,https://worldos.example.invalid:443",
            "https://worldos.example.invalid:0",
            "https://worldos.example.invalid:",
            "https://world os.example.invalid",
        ):
            self.env["WORLDOS_ORIGINS"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.run_config_check()
        self.env["WORLDOS_ORIGINS"] = "https://worldos.example.invalid, https://review.example.invalid:8443"
        self.assertEqual(self.run_config_check()["browser_origin_count"], 2)

    def test_rejects_publicly_accessible_secret_directory_and_missing_egress_network(self):
        os.chmod(self.secret_dir, 0o755)
        with self.assertRaisesRegex(ValueError, "mode 0700"):
            self.run_config_check()
        os.chmod(self.secret_dir, 0o700)
        with self.assertRaisesRegex(ValueError, "missing or not inspectable"):
            validate_config(self.env, lambda _: (_ for _ in ()).throw(ValueError("missing or not inspectable")), self.inspect_compose)

    def test_cli_writes_private_redacted_report_and_refuses_overwrite(self):
        report_path = self.root / "reports" / "production-config.json"
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = main(["--report", str(report_path)], env=self.env, network_inspector=self.inspect_network,
                          compose_inspector=self.inspect_compose)
        self.assertEqual(result, 0, stderr.getvalue())
        original = report_path.read_bytes()
        self.assertEqual(report_path.stat().st_mode & 0o777, 0o600)
        report = json.loads(original)
        rendered = report_path.read_text(encoding="utf-8")
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["browser_origin_count"], 1)
        self.assertNotIn(str(self.root), rendered)
        self.assertNotIn("worldos.example.invalid", rendered)
        self.assertNotIn("worldos-worker-egress", rendered)
        self.assertNotIn("worldos-alert-egress", rendered)
        for secret in ("worldos-api-token-value", "worldos-metrics-token-value", "worldos-webhook-token-value"):
            self.assertNotIn(secret, rendered)

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = main(["--report", str(report_path)], env=self.env, network_inspector=self.inspect_network,
                          compose_inspector=self.inspect_compose)
        self.assertEqual(result, 2)
        self.assertEqual(report_path.read_bytes(), original)

    @patch("verify_production_config.subprocess.run")
    def test_docker_network_inspection_accepts_only_existing_external_networks(self, run):
        run.return_value = SimpleNamespace(returncode=0, stdout='{"Name":"worker-egress","Internal":false}')
        self.assertEqual(_inspect_network("worker-egress"), {"exists": True, "internal": False})
        self.assertEqual(run.call_args.args[0][-1], "worker-egress")

        run.return_value = SimpleNamespace(returncode=0, stdout='{"Name":"worker-egress","Internal":true}')
        with self.assertRaisesRegex(ValueError, "Internal=false"):
            _inspect_network("worker-egress")

        run.return_value = SimpleNamespace(returncode=1, stdout="")
        with self.assertRaisesRegex(ValueError, "missing or not inspectable"):
            _inspect_network("missing-network")

    @patch("verify_production_config.subprocess.run")
    def test_resolved_compose_model_binds_images_secrets_networks_and_security(self, run):
        images = {name: self.env[f"WORLDOS_{name.upper()}_IMAGE"]
                  for name in ("api", "frontend", "postgres", "prometheus", "alertmanager")}
        model = self.valid_compose_model()
        raw = json.dumps(model, sort_keys=True)
        run.return_value = SimpleNamespace(returncode=0, stdout=raw)
        result = _inspect_compose(self.env, images)
        self.assertEqual(result["sha256"], hashlib.sha256(raw.encode()).hexdigest())
        self.assertTrue(result["security_topology_checked"])

        model = self.valid_compose_model()
        model["services"]["frontend"]["ports"][0]["host_ip"] = "0.0.0.0"
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "frontend ingress must be bound only to loopback"):
            _inspect_compose(self.env, images)

        model = self.valid_compose_model()
        model["services"]["prometheus"]["command"][-1] = "--storage.tsdb.retention.time=14d"
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "validated retention"):
            _inspect_compose(self.env, images)

        model = self.valid_compose_model()
        model["services"]["prometheus"]["volumes"][1]["source"] = "/tmp/unreviewed-alerts.yml"
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "mount at /etc/prometheus/worldos-alerts.yml"):
            _inspect_compose(self.env, images)

        model = self.valid_compose_model()
        model["services"]["postgres"]["volumes"] = []
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "mount targets"):
            _inspect_compose(self.env, images)

        model = self.valid_compose_model()
        model["services"]["api"]["tmpfs"] = ["/tmp:size=64m"]
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "bounded noexec/nosuid/nodev"):
            _inspect_compose(self.env, images)

        model["services"]["api"]["image"] = "registry.example/other@sha256:" + "e" * 64
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "image for api"):
            _inspect_compose(self.env, images)

        model = self.valid_compose_model()
        model["networks"]["monitoring"]["internal"] = False
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "monitoring network must be internal"):
            _inspect_compose(self.env, images)

        model = self.valid_compose_model()
        model["services"]["unexpected"] = {}
        run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(model))
        with self.assertRaisesRegex(ValueError, "service set does not match"):
            _inspect_compose(self.env, images)


if __name__ == "__main__":
    unittest.main()
