import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from monitoring_semantics import (
    duration_seconds,
    loaded_rules_semantic_sha256,
    source_rules_semantic_sha256,
    yaml_semantic_sha256,
)


class MonitoringSemanticTests(unittest.TestCase):
    def test_yaml_canonicalization_ignores_comments_and_mapping_order(self):
        left = b"global:\n  scrape_interval: 15s\nexternal_labels:\n  env: prod\n"
        right = b"# different comments\nexternal_labels: {env: prod}\nglobal: {scrape_interval: 15s}\n"
        self.assertEqual(yaml_semantic_sha256(left, "config"), yaml_semantic_sha256(right, "config"))
        self.assertNotEqual(yaml_semantic_sha256(left, "config"),
                            yaml_semantic_sha256(b"global: {scrape_interval: 30s}\n", "config"))

    def test_yaml_fails_closed_on_duplicates_secrets_and_credential_urls(self):
        with self.assertRaisesRegex(ValueError, "invalid or ambiguous YAML"):
            yaml_semantic_sha256(b"global:\n  scrape_interval: 15s\nglobal: {}\n", "config")
        with self.assertRaisesRegex(ValueError, "inline secret-like"):
            yaml_semantic_sha256(b"webhook:\n  bearer_token: plain-secret\n", "config")
        with self.assertRaisesRegex(ValueError, "inline secret-like"):
            yaml_semantic_sha256(b"webhook:\n  password:\n    nested: value\n", "config")
        self.assertEqual(len(yaml_semantic_sha256(b"webhook:\n  bearer_token_file: /run/secrets/token\n", "config")), 64)
        with self.assertRaisesRegex(ValueError, "inline URL credentials"):
            yaml_semantic_sha256(b"webhook:\n  url: https://operator:secret@example.test/hook\n", "config")

    def test_rules_source_matches_loaded_projection_without_dynamic_state(self):
        source = b"""groups:
  - name: worldos
    interval: 1m
    rules:
      - alert: WorldOSUnavailable
        expr: up == 0
        for: 30s
        labels:
          severity: page
        annotations:
          summary: unavailable
"""
        loaded = [{"name": "worldos", "file": "/etc/prometheus/rules.yml", "interval": "60s", "limit": 0,
                   "rules": [{"type": "alerting", "name": "WorldOSUnavailable", "query": "up == 0",
                              "duration": 30, "keepFiringFor": 0, "labels": {"severity": "page"},
                              "annotations": {"summary": "unavailable"}, "state": "firing",
                              "lastEvaluation": "dynamic", "alerts": [{"activeAt": "now"}]}]}]
        self.assertEqual(source_rules_semantic_sha256(source), loaded_rules_semantic_sha256(loaded))
        loaded[0]["rules"][0]["query"] = "up == 1"
        self.assertNotEqual(source_rules_semantic_sha256(source), loaded_rules_semantic_sha256(loaded))

    def test_rules_reject_duplicate_identities_and_unsupported_fields(self):
        source = b"""groups:
  - name: worldos
    rules:
      - alert: Duplicate
        expr: up == 0
      - alert: Duplicate
        expr: up == 1
"""
        with self.assertRaisesRegex(ValueError, "duplicate alert rule identity"):
            source_rules_semantic_sha256(source)
        unsupported = b"groups:\n  - name: worldos\n    rules: []\n    future_option: true\n"
        with self.assertRaisesRegex(ValueError, "unsupported fields"):
            source_rules_semantic_sha256(unsupported)

    def test_rule_duration_normalization_and_unsupported_format(self):
        self.assertEqual(duration_seconds("1m30s", "duration"), "90")
        self.assertEqual(duration_seconds(90.0, "duration"), "90")
        with self.assertRaisesRegex(ValueError, "unsupported duration format"):
            duration_seconds("1 month", "duration")
        with self.assertRaisesRegex(ValueError, "supported depth"):
            yaml_semantic_sha256(b"a: " + b"[" * 50 + b"0" + b"]" * 50, "deep config")


if __name__ == "__main__":
    unittest.main()
