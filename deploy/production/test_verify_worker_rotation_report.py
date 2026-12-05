import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from measure_worker_rotation import REPORT_SCOPE
from verify_worker_rotation_report import verify_report


class WorkerRotationReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        producer = Path(__file__).with_name("measure_worker_rotation.py")
        acceptance = Path(__file__).with_name("test_stack.sh")
        self.report = {
            "schema_version": 1,
            "decision": "RECORDED",
            "source_commit": "a" * 40,
            "source_script_sha256": hashlib.sha256(producer.read_bytes()).hexdigest(),
            "acceptance_script_sha256": hashlib.sha256(acceptance.read_bytes()).hexdigest(),
            "repository": "mehtama1234/world-models-os",
            "workflow_run_id": 12345,
            "probe_interval_ms": 50,
            "sample_count": 8,
            "healthy_at_start": True,
            "healthy_at_end": True,
            "outage_windows_ms": [241.4, 198.2],
            "assertions_authenticated": False,
            "scope": REPORT_SCOPE,
        }

    def tearDown(self):
        self.temp.cleanup()

    def write_report(self, report=None):
        path = self.root / "worker-rotation.json"
        payload = json.dumps(self.report if report is None else report, sort_keys=True).encode("utf-8")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
        return path

    def test_valid_synthetic_report_binds_commit_run_and_producer(self):
        path = self.write_report()
        digest, report = verify_report(
            path,
            expected_commit="a" * 40,
            expected_repository="mehtama1234/world-models-os",
            expected_run_id=12345,
        )
        self.assertEqual(digest, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(report["outage_windows_ms"], [241.4, 198.2])
        self.assertFalse(report["assertions_authenticated"])

    def test_report_rejects_commit_repository_and_run_binding_mismatch(self):
        path = self.write_report()
        for kwargs, message in (
            ({"expected_commit": "b" * 40}, "source commit"),
            ({"expected_repository": "other/repo"}, "repository"),
            ({"expected_run_id": 12346}, "workflow run ID"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                options = {"expected_commit": "a" * 40, **kwargs}
                verify_report(path, **options)

    def test_report_rejects_an_unauthenticated_scope_upgrade(self):
        bad = {**self.report, "assertions_authenticated": True}
        with self.assertRaisesRegex(ValueError, "synthetic unauthenticated scope"):
            verify_report(self.write_report(bad), expected_commit="a" * 40)

    def test_report_rejects_changed_producer_digest(self):
        bad = {**self.report, "source_script_sha256": "0" * 64}
        with self.assertRaisesRegex(ValueError, "producer source digest"):
            verify_report(self.write_report(bad), expected_commit="a" * 40)

    def test_report_rejects_changed_acceptance_digest(self):
        bad = {**self.report, "acceptance_script_sha256": "0" * 64}
        with self.assertRaisesRegex(ValueError, "acceptance source digest"):
            verify_report(self.write_report(bad), expected_commit="a" * 40)

    def test_report_rejects_unbounded_or_nonfinite_outage_values(self):
        for value in (90001, float("inf"), -1, True):
            bad = {**self.report, "outage_windows_ms": [value]}
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "worker rotation report"):
                path = self.write_report(bad)
                verify_report(path, expected_commit="a" * 40)
            path.unlink()

    def test_report_requires_private_permissions_and_refuses_symlinks(self):
        path = self.write_report()
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "mode 0600"):
            verify_report(path, expected_commit="a" * 40)
        path.unlink()
        target = self.write_report()
        link = self.root / "linked.json"
        link.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "regular file"):
            verify_report(link, expected_commit="a" * 40)


if __name__ == "__main__":
    unittest.main()
