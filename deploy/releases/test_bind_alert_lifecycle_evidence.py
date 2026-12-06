from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request

from bind_alert_lifecycle_evidence import prepare_record
from record_alert_lifecycle import EXPECTED_COUNTS, write_report

REPOSITORY = "mehtama1234/world-models-os"
SOURCE_COMMIT = "a" * 40
RUN_ID = 12345
TEMPLATE = Path(__file__).with_name("record.template.json")


def _receiver_log() -> str:
    names = {
        "material_change": "WorldOSWorkerTLSMaterialChanged",
        "monitor_unavailable": "WorldOSWorkerTLSCertificateMonitorUnavailable",
        "renewal_required": "WorldOSWorkerTLSCertificateRenewalRequired",
    }
    lines = []
    for key, counts in EXPECTED_COUNTS.items():
        for status, count in counts.items():
            for _ in range(count):
                payload = {
                    "alerts": [{"status": status, "labels": {"alertname": names[key]}}],
                }
                lines.append("WORLDOS_ALERT_WEBHOOK_RECEIVED " + json.dumps(payload))
    return "\n".join(lines) + "\n"


class _GitHubOpener:
    def __init__(self, *, branch: str = "main", commit: str = SOURCE_COMMIT, conclusion: str = "success"):
        self.branch = branch
        self.commit = commit
        self.conclusion = conclusion

    def __call__(self, request: Request, timeout: int = 20) -> io.BytesIO:
        url = request.full_url
        if url.endswith("/jobs?per_page=100"):
            payload = {"jobs": [
                {"name": "Platform Acceptance (Pytest, Live FastAPI, Next.js Build, Playwright E2E)", "status": "completed", "conclusion": "success"},
                {"name": "PostgreSQL Backup/Restore Integration Gate", "status": "completed", "conclusion": "success"},
                {"name": "Zero-GPU Labs & Findings Ledger Gate", "status": "completed", "conclusion": "success"},
            ]}
        else:
            payload = {
                "name": "WorldOS CI Gate",
                "path": ".github/workflows/worldos-ci.yml",
                "head_branch": self.branch,
                "event": "push",
                "head_repository": {"full_name": REPOSITORY},
                "head_sha": self.commit,
                "status": "completed",
                "conclusion": self.conclusion,
            }
        return io.BytesIO(json.dumps(payload).encode())


class BindAlertLifecycleEvidenceTests(unittest.TestCase):
    def _inputs(self, directory: str) -> tuple[Path, Path, Path]:
        root = Path(directory)
        record = root / "template.json"
        record.write_bytes(TEMPLATE.read_bytes())
        alert_report = root / "alert-report.json"
        write_report(
            alert_report, _receiver_log(), source_commit=SOURCE_COMMIT,
            repository=REPOSITORY, workflow_run_id=RUN_ID,
        )
        output = root / "prepared-record.json"
        return record, alert_report, output

    def test_binds_report_and_hosted_ci_without_promoting_release(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            record_path, alert_path, output_path = self._inputs(temp_dir)
            digest, record = prepare_record(
                record_path, alert_path, output_path,
                evidence_ref="evidence://release/test/alert-lifecycle",
                ci_evidence_ref="evidence://release/test/hosted-ci",
                expected_commit=SOURCE_COMMIT, repository=REPOSITORY, run_id=RUN_ID,
                opener=_GitHubOpener(),
            )
            self.assertEqual(output_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(record["decision"], "NOT_RUN")
            self.assertEqual(record["checks"]["private_telemetry_and_alerting"]["status"], "NOT_RUN")
            self.assertEqual(record["checks"]["exact_commit_ci"]["status"], "NOT_RUN")
            self.assertEqual(record["source_commit"], SOURCE_COMMIT)
            self.assertEqual(record["ci"]["run_id"], RUN_ID)
            self.assertEqual(record["checks"]["private_telemetry_and_alerting"]["evidence"][0]["ref"],
                             "evidence://release/test/alert-lifecycle")
            self.assertEqual(len(digest), 64)

    def test_refuses_report_from_another_commit_or_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            record_path, alert_path, output_path = self._inputs(temp_dir)
            with self.assertRaisesRegex(ValueError, "source commit"):
                prepare_record(
                    record_path, alert_path, output_path,
                    evidence_ref="evidence://release/test/alert",
                    ci_evidence_ref="evidence://release/test/ci",
                    expected_commit="b" * 40, repository=REPOSITORY, run_id=RUN_ID,
                    opener=_GitHubOpener(),
                )
            self.assertFalse(output_path.exists())

    def test_refuses_unverified_or_other_hosted_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            record_path, alert_path, output_path = self._inputs(temp_dir)
            with self.assertRaisesRegex(ValueError, "target main"):
                prepare_record(
                    record_path, alert_path, output_path,
                    evidence_ref="evidence://release/test/alert",
                    ci_evidence_ref="evidence://release/test/ci",
                    expected_commit=SOURCE_COMMIT, repository=REPOSITORY, run_id=RUN_ID,
                    opener=_GitHubOpener(branch="feature"),
                )
            self.assertFalse(output_path.exists())

    def test_never_overwrites_an_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            record_path, alert_path, output_path = self._inputs(temp_dir)
            output_path.write_bytes(b"preserve")
            with self.assertRaises(FileExistsError):
                prepare_record(
                    record_path, alert_path, output_path,
                    evidence_ref="evidence://release/test/alert",
                    ci_evidence_ref="evidence://release/test/ci",
                    expected_commit=SOURCE_COMMIT, repository=REPOSITORY, run_id=RUN_ID,
                    opener=_GitHubOpener(),
                )
            self.assertEqual(output_path.read_bytes(), b"preserve")


if __name__ == "__main__":
    unittest.main()
