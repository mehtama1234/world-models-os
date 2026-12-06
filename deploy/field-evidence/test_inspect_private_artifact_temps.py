import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from inspect_private_artifact_temps import main
from secure_file_paths import inspect_private_artifact_temps


class InspectPrivateArtifactTempsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.stale = self.directory / ".worldos-artifact-0123456789abcdef01234567.tmp"
        self.recent = self.directory / ".worldos-artifact-fedcba9876543210fedcba98.tmp"
        self.invalid_name = self.directory / ".worldos-artifact-not-a-token.tmp"
        for path in (self.stale, self.recent, self.invalid_name):
            path.write_bytes(b"private staging data")
            path.chmod(0o600)
        os.utime(self.stale, (1000, 1000))
        os.utime(self.recent, (9990, 9990))

    def tearDown(self):
        self.temp.cleanup()

    def test_read_only_inventory_marks_old_private_staging_file(self):
        before = {path.name: path.read_bytes() for path in self.directory.iterdir()}
        inventory = inspect_private_artifact_temps(self.directory, 3600, now=10000)
        self.assertEqual(inventory, {"truncated": False, "findings": [{
            "name": self.stale.name,
            "status": "STALE_CANDIDATE",
            "size_bytes": len(b"private staging data"),
            "age_seconds": 9000,
        }, {
            "name": self.recent.name,
            "status": "RECENT",
            "size_bytes": len(b"private staging data"),
            "age_seconds": 10,
        }]})
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.directory.iterdir()})

    def test_matching_symlink_is_reported_unsafe_without_following(self):
        target = self.directory / "target"
        target.write_text("do not read")
        target.chmod(0o600)
        link = self.directory / ".worldos-artifact-aaaaaaaaaaaaaaaaaaaaaaaa.tmp"
        link.symlink_to(target)
        inventory = inspect_private_artifact_temps(self.directory, 0, now=10000)
        finding = next(item for item in inventory["findings"] if item["name"] == link.name)
        self.assertEqual(finding["status"], "UNSAFE")
        self.assertIsNone(finding["size_bytes"])

    def test_rejects_non_private_or_invalid_age(self):
        self.directory.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "mode-0700"):
            inspect_private_artifact_temps(self.directory, 0)
        with self.assertRaisesRegex(ValueError, "nonnegative integer"):
            inspect_private_artifact_temps(self.directory, -1)

    def test_caps_report_and_marks_truncation(self):
        inventory = inspect_private_artifact_temps(self.directory, 0, max_entries=1, now=10000)
        self.assertEqual(len(inventory["findings"]), 1)
        self.assertTrue(inventory["truncated"])
        with self.assertRaisesRegex(ValueError, "1 to 10000"):
            inspect_private_artifact_temps(self.directory, 0, max_entries=0)

    def test_cli_emits_bounded_read_only_json_contract(self):
        extra = self.directory / ".worldos-artifact-aaaaaaaaaaaaaaaaaaaaaaaa.tmp"
        extra.write_bytes(b"second private artifact")
        extra.chmod(0o600)
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["inspect_private_artifact_temps.py", "--directory", str(self.directory),
                                         "--minimum-age-seconds", "0", "--max-entries", "1"]):
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(main(), 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["schema"], "worldos-private-artifact-temp-inventory/v1")
        self.assertTrue(report["read_only"])
        self.assertTrue(report["truncated"])
        self.assertEqual(len(report["findings"]), 1)
        self.assertNotIn(str(self.directory), stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
