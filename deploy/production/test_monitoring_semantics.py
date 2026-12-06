import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from monitoring_semantics import (
    alertmanager_config_semantic_sha256,
    duration_seconds,
    loaded_rules_semantic_sha256,
    prometheus_config_semantic_sha256,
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

    def test_prometheus_config_defaults_and_runtime_projection_are_normalized(self):
        source = b"""global:
  scrape_interval: 15s
  evaluation_interval: 15s
rule_files:
  - /etc/prometheus/worldos-alerts.yml
scrape_configs:
  - job_name: worldos-test
    static_configs:
      - targets: ['localhost:9090']
"""
        loaded = b"""global:
  scrape_interval: 15s
  scrape_timeout: 10s
  scrape_protocols: [OpenMetricsText1.0.0, OpenMetricsText0.0.1, PrometheusText1.0.0, PrometheusText0.0.4]
  evaluation_interval: 15s
runtime:
  gogc: 75
rule_files: [/etc/prometheus/worldos-alerts.yml]
scrape_configs:
  - job_name: worldos-test
    honor_timestamps: true
    track_timestamps_staleness: false
    scrape_interval: 15s
    scrape_timeout: 10s
    scrape_protocols: [OpenMetricsText1.0.0, OpenMetricsText0.0.1, PrometheusText1.0.0, PrometheusText0.0.4]
    always_scrape_classic_histograms: false
    convert_classic_histograms_to_nhcb: false
    metrics_path: /metrics
    scheme: http
    enable_compression: true
    metric_name_validation_scheme: utf8
    metric_name_escaping_scheme: allow-utf-8
    follow_redirects: true
    enable_http2: true
    static_configs:
      - targets: [localhost:9090]
otlp:
  translation_strategy: UnderscoreEscapingWithSuffixes
"""
        self.assertEqual(prometheus_config_semantic_sha256(source, "source"),
                         prometheus_config_semantic_sha256(loaded, "loaded"))

    def test_alertmanager_status_defaults_are_normalized(self):
        source = b'route:\n  receiver: "null"\nreceivers:\n  - name: "null"\n'
        loaded = b'''global:
  resolve_timeout: 5m
  http_config: {follow_redirects: true, enable_http2: true}
  smtp_hello: localhost
  smtp_require_tls: true
  smtp_tls_config: {insecure_skip_verify: false}
  pagerduty_url: https://events.pagerduty.com/v2/enqueue
  opsgenie_api_url: https://api.opsgenie.com/
  wechat_api_url: https://qyapi.weixin.qq.com/cgi-bin/
  victorops_api_url: https://alert.victorops.com/integrations/generic/20131114/alert/
  telegram_api_url: https://api.telegram.org
  webex_api_url: https://webexapis.com/v1/messages
  rocketchat_api_url: https://open.rocket.chat/
route:
  receiver: "null"
  continue: false
receivers:
  - name: "null"
templates: []
'''
        self.assertEqual(alertmanager_config_semantic_sha256(source, "source"),
                         alertmanager_config_semantic_sha256(loaded, "loaded"))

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
