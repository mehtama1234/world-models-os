import hashlib
import json
import os
import ssl
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from collect_runtime_monitoring import _decode_response, _fetch, _validate_preflight, collect, main


class RuntimeMonitoringCollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.chmod(self.root, 0o700)
        self.server_ca = self.root / "server-ca.pem"
        self.client_ca = self.root / "client-ca.pem"
        self.server_ca.write_bytes(b"server CA fixture\n")
        self.client_ca.write_bytes(b"client CA fixture\n")
        self.preflight = {
            "schema_version": 2, "decision": "PASS", "runtime_identity": "UNKNOWN",
            "assertions_authenticated": False,
            "deployment": {"deployment_ref": "deployment://test/worldos-1",
                           "source_commit": "a" * 40, "image_digest": "sha256:" + "b" * 64},
            "server_ca_bundle_sha256": hashlib.sha256(self.server_ca.read_bytes()).hexdigest(),
            "client_ca_bundle_sha256": hashlib.sha256(self.client_ca.read_bytes()).hexdigest(),
            "services": {name: {"server_name": name, "client_certificate_required": True,
                                "server_certificate_sha256": fingerprint}
                         for name, fingerprint in (("prometheus", "c" * 64), ("alertmanager", "d" * 64))},
        }
        self.preflight_path = self.root / "preflight.json"
        self.preflight_path.write_text(json.dumps(self.preflight), encoding="utf-8")
        self.client_cert = self.root / "client.pem"
        self.client_key = self.root / "client.key"
        self.client_cert.write_bytes(b"client cert fixture\n")
        self.client_key.write_bytes(b"private key fixture\n")
        for path in (self.server_ca, self.client_ca, self.preflight_path, self.client_cert):
            os.chmod(path, 0o644)
        os.chmod(self.client_key, 0o600)

    def tearDown(self):
        self.tmp.cleanup()

    def test_preflight_binds_deployment_and_both_ca_bundles(self):
        raw = self.preflight_path.read_bytes()
        bound = _validate_preflight(self.preflight, raw, self.server_ca.read_bytes(), self.client_ca.read_bytes())
        self.assertEqual(bound["deployment"]["deployment_ref"], "deployment://test/worldos-1")
        with self.assertRaisesRegex(ValueError, "server CA bundle does not match"):
            _validate_preflight(self.preflight, raw, b"wrong server CA", self.client_ca.read_bytes())

    def test_fetch_records_only_response_metadata_and_peer_fingerprint(self):
        cert = b"peer certificate fixture"
        response_payloads = [
            b'{"status":"success","data":{"yaml":"global:\\n  scrape_interval: 15s\\n"}}',
            b'{"status":"success","data":{"groups":[{"name":"worldos","file":"alerts.yml","rules":[{"type":"alerting","name":"WorldOSDown","query":"up == 0","labels":{"severity":"page"},"annotations":{"summary":"down"},"state":"firing","lastEvaluation":"dynamic"}]}]}}',
            b'{"status":"success","data":{"startTime":"now"}}',
        ]

        class FakeResponse:
            status = 200

            def __init__(self, content):
                self.content = content

            def read(self, limit):
                return self.content

        class FakeSocket:
            def getpeercert(self, binary_form=False):
                return cert

        class FakeConnection:
            def __init__(self, *args, **kwargs):
                self.sock = FakeSocket()

            def connect(self):
                pass

            def request(self, *args, **kwargs):
                self.path = args[1]

            def getresponse(self):
                return FakeResponse(response_payloads.pop(0))

            def close(self):
                pass

        with patch("collect_runtime_monitoring.http.client.HTTPSConnection", FakeConnection):
            result = _fetch("prometheus", "https://prometheus:9090", ssl.create_default_context(),
                            hashlib.sha256(cert).hexdigest())
        self.assertEqual(len(result), 3)
        self.assertTrue(all(item["peer_certificate_sha256"] == hashlib.sha256(cert).hexdigest() for item in result))
        self.assertNotIn("data", json.dumps(result))
        self.assertTrue(all("response_sha256" in item for item in result))
        self.assertTrue(all("loaded_config_sha256" in item and "semantic_sha256" in item for item in result[:2]))

    def test_fetch_rejects_peer_mismatch_and_non_reviewed_host(self):
        with self.assertRaisesRegex(ValueError, "endpoint must be https"):
            _fetch("prometheus", "https://example.org:9090", ssl.create_default_context(), "c" * 64)

        class FakeResponse:
            status = 200
            def read(self, limit):
                return b'{"status":"success","data":{}}'

        class FakeConnection:
            sock = SimpleNamespace(getpeercert=lambda binary_form=True: b"unexpected cert")
            def __init__(self, *args, **kwargs): pass
            def connect(self): pass
            def request(self, *args, **kwargs): pass
            def getresponse(self): return FakeResponse()
            def close(self): pass

        with patch("collect_runtime_monitoring.http.client.HTTPSConnection", FakeConnection):
            with self.assertRaisesRegex(ValueError, "peer certificate does not match"):
                _fetch("prometheus", "https://prometheus:9090", ssl.create_default_context(), "c" * 64)

    def test_loaded_hashes_extract_config_and_stable_rule_projection(self):
        loaded = _decode_response("prometheus", "/api/v1/status/config", 200,
                                  b'{"status":"success","data":{"yaml":"global:\\n  scrape_interval: 15s"}}')
        self.assertEqual(loaded[0], hashlib.sha256(b"global:\n  scrape_interval: 15s").hexdigest())
        self.assertEqual(len(loaded[1]), 64)
        rules_a = b'{"status":"success","data":{"groups":[{"name":"g","file":"rules.yml","rules":[{"type":"alerting","name":"A","query":"up == 0","state":"firing","lastEvaluation":"t1"}]}]}}'
        rules_b = b'{"status":"success","data":{"groups":[{"name":"g","file":"rules.yml","rules":[{"type":"alerting","name":"A","query":"up == 0","state":"inactive","lastEvaluation":"t2"}]}]}}'
        hashes_a = _decode_response("prometheus", "/api/v1/rules", 200, rules_a)
        hashes_b = _decode_response("prometheus", "/api/v1/rules", 200, rules_b)
        self.assertEqual(hashes_a[0], hashes_b[0])
        self.assertEqual(hashes_a[1], hashes_b[1])
        alertmanager = _decode_response("alertmanager", "/api/v2/status", 200,
                                        b'{"versionInfo":{},"config":{"original":"route:\\n  receiver: null"}}')
        self.assertEqual(alertmanager[0], hashlib.sha256(b"route:\n  receiver: null").hexdigest())
        self.assertEqual(len(alertmanager[1]), 64)
        with self.assertRaisesRegex(ValueError, "missing the loaded YAML"):
            _decode_response("prometheus", "/api/v1/status/config", 200,
                             b'{"status":"success","data":{}}')

    def test_collect_returns_redacted_observation_bound_to_preflight(self):
        def fetch(service, endpoint, context, expected_fingerprint):
            return [{"path": "/status", "http_status": 200, "response_bytes": 16,
                     "response_sha256": "e" * 64, "peer_certificate_sha256": expected_fingerprint}]

        with patch("collect_runtime_monitoring.ssl.create_default_context") as create_context, \
             patch("collect_runtime_monitoring._fetch", side_effect=fetch):
            create_context.return_value = SimpleNamespace(load_cert_chain=lambda **kwargs: None)
            report = collect(tls_preflight_report=self.preflight_path, server_ca_path=self.server_ca,
                             client_ca_path=self.client_ca, client_cert_path=self.client_cert,
                             client_key_path=self.client_key, prometheus_url="https://prometheus:9090",
                             alertmanager_url="https://alertmanager:9093")
        self.assertEqual(report["tls_preflight_report_sha256"], hashlib.sha256(self.preflight_path.read_bytes()).hexdigest())
        self.assertEqual(report["deployment"], self.preflight["deployment"])
        self.assertEqual(report["runtime_identity"], "UNKNOWN")
        self.assertFalse(report["assertions_authenticated"])
        encoded = json.dumps(report)
        self.assertNotIn("client cert fixture", encoded)
        self.assertNotIn("private key fixture", encoded)
        self.assertNotIn('"data":', encoded)

    def test_report_writer_uses_private_file_and_refuses_overwrite(self):
        report = {"schema_version": 1, "decision": "PASS", "services": {},
                  "runtime_identity": "UNKNOWN", "assertions_authenticated": False}
        output = self.root / "observation.json"
        with patch("collect_runtime_monitoring.collect", return_value=report):
            self.assertEqual(main(["--tls-preflight-report", str(self.preflight_path),
                                   "--server-ca-bundle", str(self.server_ca),
                                   "--client-ca-bundle", str(self.client_ca),
                                   "--client-cert", str(self.client_cert),
                                   "--client-key", str(self.client_key),
                                   "--report-out", str(output)]), 0)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            self.assertEqual(main(["--tls-preflight-report", str(self.preflight_path),
                                   "--server-ca-bundle", str(self.server_ca),
                                   "--client-ca-bundle", str(self.client_ca),
                                   "--client-cert", str(self.client_cert),
                                   "--client-key", str(self.client_key),
                                   "--report-out", str(output)]), 1)


if __name__ == "__main__":
    unittest.main()
