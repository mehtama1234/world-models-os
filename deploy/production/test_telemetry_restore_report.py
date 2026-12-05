from __future__ import annotations

import json
import stat
import tempfile
import unittest
from pathlib import Path

from test_telemetry_snapshot_restore import _write_report


class TelemetryRestoreReportTests(unittest.TestCase):
    def test_report_is_private_and_contains_exact_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "restore-report.json"
            report = {"decision": "PASS", "production_restore_proven": False}

            _write_report(path, report)

            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), report)

    def test_report_refuses_to_overwrite_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "restore-report.json"
            path.write_text("preserve", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                _write_report(path, {"decision": "PASS"})

            self.assertEqual(path.read_text(encoding="utf-8"), "preserve")


if __name__ == "__main__":
    unittest.main()
