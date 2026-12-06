from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from record_alert_lifecycle import EXPECTED_COUNTS, REPORT_SCOPE, verify_report, write_report

SOURCE_COMMIT = "a" * 40


def _receiver_log() -> str:
    alert_names = {
        "material_change": "WorldOSWorkerTLSMaterialChanged",
        "monitor_unavailable": "WorldOSWorkerTLSCertificateMonitorUnavailable",
        "renewal_required": "WorldOSWorkerTLSCertificateRenewalRequired",
    }
    lines = []
    for key, counts in EXPECTED_COUNTS.items():
        for status, count in counts.items():
            for _ in range(count):
                payload = {
                    "status": status,
                    "alerts": [{"status": status, "labels": {"alertname": alert_names[key]}}],
                }
                lines.append("WORLDOS_ALERT_WEBHOOK_RECEIVED " + json.dumps(payload))
    return "\n".join(lines) + "\n"


class AlertLifecycleReportTests(unittest.TestCase):
    def test_report_is_redacted_source_bound_and_verified(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.json"
            digest = write_report(
                path, _receiver_log(), source_commit=SOURCE_COMMIT,
                repository="mehtama1234/world-models-os", workflow_run_id=12345,
            )
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            raw = path.read_text()
            self.assertNotIn("WORLDOS_ALERT_WEBHOOK_RECEIVED", raw)
            self.assertNotIn("credential", raw)
            actual_digest, report = verify_report(
                path, expected_commit=SOURCE_COMMIT,
                expected_repository="mehtama1234/world-models-os", expected_run_id=12345,
            )
            self.assertEqual(actual_digest, digest)
            self.assertEqual(report["notification_counts"], EXPECTED_COUNTS)
            self.assertFalse(report["assertions_authenticated"])
            self.assertEqual(report["scope"], REPORT_SCOPE)

    def test_writer_refuses_to_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.json"
            path.write_bytes(b"preserve")
            with self.assertRaises(FileExistsError):
                write_report(path, _receiver_log(), source_commit=SOURCE_COMMIT)
            self.assertEqual(path.read_bytes(), b"preserve")

    def test_unexpected_or_missing_events_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.json"
            with self.assertRaisesRegex(ValueError, "counts"):
                write_report(path, "", source_commit=SOURCE_COMMIT)

    def test_invalid_run_binding_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.json"
            write_report(path, _receiver_log(), source_commit=SOURCE_COMMIT, workflow_run_id=12345)
            with self.assertRaisesRegex(ValueError, "run ID"):
                verify_report(path, expected_commit=SOURCE_COMMIT, expected_run_id=67890)

    def test_source_drift_and_permissions_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.json"
            write_report(path, _receiver_log(), source_commit=SOURCE_COMMIT)
            report = json.loads(path.read_text())
            report["notification_counts"]["material_change"]["firing"] = True
            path.write_text(json.dumps(report))
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "counts"):
                verify_report(path, expected_commit=SOURCE_COMMIT)
            report["notification_counts"]["material_change"]["firing"] = 2
            report["source_sha256"]["alert_rules"] = "0" * 64
            path.write_text(json.dumps(report))
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "digest"):
                verify_report(path, expected_commit=SOURCE_COMMIT)
            path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "mode 0600"):
                verify_report(path, expected_commit=SOURCE_COMMIT)

    def test_duplicate_json_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.json"
            path.write_text('{"schema_version":1,"schema_version":1}')
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "unambiguous JSON"):
                verify_report(path, expected_commit=SOURCE_COMMIT)


if __name__ == "__main__":
    unittest.main()
