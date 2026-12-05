from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from verify_telemetry_restore_acceptance import ReportError, verify_report


class TelemetryRestoreAcceptanceVerificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.test_script = self.root / "producer.py"
        self.test_script.write_text("synthetic producer", encoding="utf-8")
        self.report_path = self.root / "report.json"
        self.report = self._valid_report()
        self._write_report()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _valid_report(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "decision": "PASS",
            "scope": "disposable pinned Prometheus image; synthetic metric only",
            "prometheus_image": "prom/prometheus:v3.5.0@sha256:" + "a" * 64,
            "fixture_exporter_image": "python:3.12-alpine@sha256:" + "b" * 64,
            "snapshot_name": "20261205T000000Z-fixture",
            "archive_sha256": "c" * 64,
            "archive_size_bytes": 1234,
            "restored_query_value": "913.5",
            "promtool_analysis": ["1 worldos_acceptance_telemetry_restore_value"],
            "provider_facts_authenticated": False,
            "production_restore_proven": False,
            "source_commit": "1" * 40,
            "repository": "owner/repo",
            "workflow_run_id": "12345",
            "workflow_run_attempt": "1",
            "workflow_run_url": "https://github.com/owner/repo/actions/runs/12345",
            "test_script_sha256": hashlib.sha256(self.test_script.read_bytes()).hexdigest(),
        }

    def _write_report(self) -> None:
        self.report_path.write_text(json.dumps(self.report), encoding="utf-8")

    def _verify(self) -> dict[str, Any]:
        return verify_report(
            self.report_path,
            test_script_path=self.test_script,
            source_commit="1" * 40,
            repository="owner/repo",
            run_id="12345",
            run_attempt="1",
            server_url="https://github.com",
        )

    def test_accepts_run_bound_synthetic_report_without_authenticating_assertions(self) -> None:
        result = self._verify()

        self.assertEqual(result["decision"], "ACCEPTED_SYNTHETIC_MECHANICS_REPORT")
        self.assertFalse(result["assertions_authenticated"])
        self.assertFalse(result["production_restore_proven"])

    def test_rejects_production_restore_claim(self) -> None:
        self.report["production_restore_proven"] = True
        self._write_report()

        with self.assertRaisesRegex(ReportError, "production restore proof"):
            self._verify()

    def test_rejects_provider_authenticity_claim(self) -> None:
        self.report["provider_facts_authenticated"] = True
        self._write_report()

        with self.assertRaisesRegex(ReportError, "provider authentication"):
            self._verify()

    def test_rejects_changed_script_hash(self) -> None:
        self.report["test_script_sha256"] = "d" * 64
        self._write_report()

        with self.assertRaisesRegex(ReportError, "test_script_sha256"):
            self._verify()

    def test_rejects_mismatched_workflow_binding(self) -> None:
        self.report["workflow_run_id"] = "54321"
        self._write_report()

        with self.assertRaisesRegex(ReportError, "workflow_run_id"):
            self._verify()

    def test_rejects_mutable_image_reference(self) -> None:
        self.report["prometheus_image"] = "prom/prometheus:v3.5.0"
        self._write_report()

        with self.assertRaisesRegex(ReportError, "immutable sha256"):
            self._verify()

    def test_rejects_duplicate_json_keys(self) -> None:
        self.report_path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")

        with self.assertRaisesRegex(ReportError, "duplicate JSON key"):
            self._verify()


if __name__ == "__main__":
    unittest.main()
