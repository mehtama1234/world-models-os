import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from monitoring_semantics import (alertmanager_config_semantic_sha256, prometheus_config_semantic_sha256,
                                  source_rules_semantic_sha256)
from verify_monitoring_semantics import reconcile


class MonitoringSemanticsReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.chmod(self.root, 0o700)
        self.sources = {
            "prometheus_config": b"global:\n  scrape_interval: 15s\n",
            "alert_rules": b"groups:\n  - name: worldos\n    interval: 1m\n    rules:\n      - alert: WorldOSUnavailable\n        expr: up == 0\n        for: 30s\n        labels:\n          severity: page\n        annotations:\n          summary: unavailable\n",
            "alertmanager_config": b'route:\n  receiver: "null"\n',
        }
        self.paths = {}
        for component, raw in self.sources.items():
            path = self.root / f"{component}.yml"
            path.write_bytes(raw)
            os.chmod(path, 0o644)
            self.paths[component] = path
        self.attestation = {
            "schema_version": 1, "decision": "PASS", "signature_verified": True,
            "assertions_authenticated": False, "record_sha256": "a" * 64,
            "deployment_ref": "deployment://test/worldos-1", "source_commit": "b" * 40,
            "image_digest": "sha256:" + "c" * 64,
            "prometheus_config_sha256": hashlib.sha256(self.sources["prometheus_config"]).hexdigest(),
            "alert_rules_sha256": hashlib.sha256(self.sources["alert_rules"]).hexdigest(),
            "alertmanager_config_sha256": hashlib.sha256(self.sources["alertmanager_config"]).hexdigest(),
            "config_files_verified": 3,
        }
        self.attestation_raw = json.dumps(self.attestation, sort_keys=True).encode()
        loaded_rules = [{"name": "worldos", "interval": "60s", "limit": 0,
                         "rules": [{"type": "alerting", "name": "WorldOSUnavailable", "query": "up == 0",
                                    "duration": 30, "keepFiringFor": 0, "labels": {"severity": "page"},
                                    "annotations": {"summary": "unavailable"}, "state": "firing"}]}]
        self.collection = {
            "schema_version": 1, "decision": "PASS", "runtime_identity": "UNKNOWN",
            "assertions_authenticated": False,
            "deployment": {"deployment_ref": "deployment://test/worldos-1", "source_commit": "b" * 40,
                           "image_digest": "sha256:" + "c" * 64},
            "tls_preflight_report_sha256": "d" * 64,
            "services": {
                "prometheus": [
                    {"path": "/api/v1/status/config",
                     "semantic_sha256": prometheus_config_semantic_sha256(self.sources["prometheus_config"], "loaded Prometheus")},
                    {"path": "/api/v1/rules", "semantic_sha256": source_rules_semantic_sha256(self.sources["alert_rules"])}
                ],
                "alertmanager": [
                    {"path": "/api/v2/status",
                     "semantic_sha256": alertmanager_config_semantic_sha256(self.sources["alertmanager_config"], "loaded Alertmanager")}
                ],
            },
        }
        self.collection_raw = json.dumps(self.collection, sort_keys=True).encode()

    def tearDown(self):
        self.tmp.cleanup()

    def test_reconcile_emits_digest_only_component_results(self):
        report = reconcile(self.attestation, self.collection, self.paths,
                           self.attestation_raw, self.collection_raw)
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["components_reconciled"], 3)
        self.assertFalse(report["assertions_authenticated"])
        encoded = json.dumps(report)
        self.assertNotIn("scrape_interval", encoded)
        self.assertNotIn("WorldOSUnavailable", encoded)
        self.assertTrue(all(item["semantic_match"] for item in report["components"].values()))

    def test_reconcile_fails_on_semantic_mismatch_or_unsigned_attestation(self):
        mismatch = json.loads(json.dumps(self.collection))
        mismatch["services"]["prometheus"][0]["semantic_sha256"] = "0" * 64
        mismatch_raw = json.dumps(mismatch).encode()
        with self.assertRaisesRegex(ValueError, "loaded prometheus_config semantics"):
            reconcile(self.attestation, mismatch, self.paths, self.attestation_raw, mismatch_raw)
        unsigned = dict(self.attestation, signature_verified=False)
        with self.assertRaisesRegex(ValueError, "signature-verified PASS"):
            reconcile(unsigned, self.collection, self.paths, self.attestation_raw, self.collection_raw)

    def test_reconcile_fails_if_staged_bytes_drift_from_signed_digest(self):
        self.paths["prometheus_config"].write_text("global: {scrape_interval: 30s}\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "do not match the signed monitoring attestation"):
            reconcile(self.attestation, self.collection, self.paths, self.attestation_raw, self.collection_raw)


if __name__ == "__main__":
    unittest.main()
