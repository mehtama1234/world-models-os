import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from verify_monitoring_api_tls import INPUTS, _verify_client_identity, _verify_server_identity, main, validate_config


class MonitoringAPITLSTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.secret_dir = self.root / "secrets"
        self.secret_dir.mkdir(mode=0o700)
        os.chmod(self.secret_dir, 0o700)
        self.overlay = self.root / "compose.monitoring-mtls.yaml"
        self.overlay.write_bytes(Path(__file__).with_name("compose.monitoring-mtls.yaml.example").read_bytes())
        self.env = {
            "WORLDOS_MONITORING_MTLS_OVERLAY_FILE": str(self.overlay),
            "WORLDOS_DEPLOYMENT_REF": "deployment://test/worldos-1",
            "WORLDOS_SOURCE_COMMIT": "a" * 40,
            "WORLDOS_API_IMAGE": "registry.example/worldos@sha256:" + "b" * 64,
        }
        for name, variable in INPUTS.items():
            path = self.secret_dir / name
            if name == "prometheus_web_config":
                content = Path(__file__).with_name("prometheus-web.yml.example").read_bytes()
            elif name == "alertmanager_web_config":
                content = Path(__file__).with_name("alertmanager-web.yml.example").read_bytes()
            elif name == "prometheus_mtls_config":
                content = Path(__file__).with_name("prometheus.mtls.yml.example").read_bytes()
            else:
                content = ("TLS fixture " + name + "\n").encode()
            path.write_bytes(content)
            os.chmod(path, 0o644)
            self.env[variable] = str(path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_reviewed_web_profiles_and_compose_overlay(self):
        with patch("verify_monitoring_api_tls._certificates", return_value=[b"CERT\n"]), \
             patch("verify_monitoring_api_tls._verify_server_identity",
                   side_effect=lambda service, *args: service + "-fingerprint"), \
             patch("verify_monitoring_api_tls._verify_ca_bundle"), \
             patch("verify_monitoring_api_tls._verify_client_identity", return_value="client-fingerprint"), \
             patch("verify_monitoring_api_tls.subprocess.run", return_value=SimpleNamespace(returncode=0)):
            report = validate_config(self.env)
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["deployment"]["source_commit"], "a" * 40)
        self.assertEqual(report["deployment"]["image_digest"], "sha256:" + "b" * 64)
        self.assertEqual(len(report["reviewed_compose_overlay_sha256"]), 64)
        self.assertTrue(report["services"]["prometheus"]["client_certificate_required"])
        self.assertEqual(report["services"]["alertmanager"]["server_name"], "alertmanager")
        self.assertEqual(report["runtime_identity"], "UNKNOWN")
        self.assertFalse(report["assertions_authenticated"])

    def test_rejects_changed_client_auth_profile_and_unprotected_parent(self):
        config = Path(self.env["WORLDOS_PROMETHEUS_WEB_CONFIG_SOURCE"])
        config.write_text(config.read_text().replace("RequireAndVerifyClientCert", "NoClientCert"))
        with self.assertRaisesRegex(ValueError, "must match the reviewed prometheus mTLS web config"):
            validate_config(self.env)
        config.write_bytes(Path(__file__).with_name("prometheus-web.yml.example").read_bytes())
        os.chmod(self.secret_dir, 0o755)
        with self.assertRaisesRegex(ValueError, "mode 0700"):
            validate_config(self.env)

    def test_rejects_unreviewed_compose_overlay(self):
        self.overlay.write_text("services: {}\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "match the reviewed monitoring mTLS overlay"):
            validate_config(self.env)

    def test_requires_deployment_identity_and_digest_pinned_image(self):
        env = dict(self.env, WORLDOS_SOURCE_COMMIT="short")
        with self.assertRaisesRegex(ValueError, "full lowercase Git commit SHA"):
            validate_config(env)
        env = dict(self.env, WORLDOS_API_IMAGE="registry.example/worldos:latest")
        with self.assertRaisesRegex(ValueError, "immutable digest-pinned image reference"):
            validate_config(env)

    def test_client_and_server_roots_must_be_separate(self):
        client_ca = Path(self.env["WORLDOS_MONITORING_CLIENT_CA_SOURCE"])
        server_ca = Path(self.env["WORLDOS_MONITORING_SERVER_CA_SOURCE"])
        server_ca.write_bytes(client_ca.read_bytes())
        with patch("verify_monitoring_api_tls._certificates", return_value=[b"CERT\n"]):
            with self.assertRaisesRegex(ValueError, "must be distinct trust roots"):
                validate_config(self.env)

    def test_cli_writes_private_report_without_overwrite(self):
        output = self.root / "report.json"
        with patch("verify_monitoring_api_tls._certificates", return_value=[b"CERT\n"]), \
             patch("verify_monitoring_api_tls._verify_server_identity",
                   side_effect=lambda service, *args: service + "-fingerprint"), \
             patch("verify_monitoring_api_tls._verify_ca_bundle"), \
             patch("verify_monitoring_api_tls._verify_client_identity", return_value="client-fingerprint"), \
             patch("verify_monitoring_api_tls.subprocess.run", return_value=SimpleNamespace(returncode=0)):
            args = ["--report", str(output)]
            self.assertEqual(main(args, env=self.env), 0)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            self.assertEqual(main(args, env=self.env), 1)
        self.assertEqual(json.loads(output.read_text())["decision"], "PASS")

    def test_server_certificate_chain_purpose_hostname_and_key_match(self):
        ca_key, ca_cert = self.root / "ca.key", self.root / "ca.pem"
        server_key, request, server_cert = self.root / "server.key", self.root / "server.csr", self.root / "server.pem"
        extension = self.root / "server.ext"
        subprocess_commands = [
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key),
             "-out", str(ca_cert), "-subj", "/CN=monitoring-test-ca", "-days", "30"],
            ["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(server_key),
             "-out", str(request), "-subj", "/CN=prometheus"],
        ]
        for command in subprocess_commands:
            subprocess.run(command, check=True, capture_output=True)
        extension.write_text("subjectAltName=DNS:prometheus\nextendedKeyUsage=serverAuth\n")
        subprocess.run(["openssl", "x509", "-req", "-in", str(request), "-CA", str(ca_cert),
                        "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(server_cert),
                        "-days", "30", "-extfile", str(extension)], check=True, capture_output=True)
        fingerprint = _verify_server_identity("prometheus", server_cert, server_key, ca_cert, 3600)
        self.assertEqual(len(fingerprint), 64)
        with self.assertRaisesRegex(ValueError, "SAN must include alertmanager"):
            _verify_server_identity("alertmanager", server_cert, server_key, ca_cert, 3600)
        client_key, client_request, client_cert = self.root / "client.key", self.root / "client.csr", self.root / "client.pem"
        subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(client_key),
                        "-out", str(client_request), "-subj", "/CN=prometheus-to-alertmanager"],
                       check=True, capture_output=True)
        extension.write_text("extendedKeyUsage=clientAuth\n")
        subprocess.run(["openssl", "x509", "-req", "-in", str(client_request), "-CA", str(ca_cert),
                        "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(client_cert),
                        "-days", "30", "-extfile", str(extension)], check=True, capture_output=True)
        client_fingerprint = _verify_client_identity(client_cert, client_key, ca_cert, 3600)
        self.assertEqual(len(client_fingerprint), 64)
        from verify_monitoring_api_tls import _certificates, _verify_ca_bundle
        _verify_ca_bundle(_certificates(ca_cert, "test CA"), "test CA", 3600)


if __name__ == "__main__":
    unittest.main()
