from __future__ import annotations

import copy
import hashlib
import io
import json
import stat
import tempfile
import unittest
from pathlib import Path

from verify_monitoring_reconciliation_artifact import (
    ArtifactError, prepare_release_record, verify_artifact_binding, verify_hosted_artifact,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).with_name("monitoring_live_reconciliation_acceptance.py")
REPOSITORY = "mehtama1234/world-models-os"
COMMIT = "b" * 40
RUN_ID = 123456
DIGEST = "a" * 64


def receipt() -> dict:
    return {
        "schema_version": 1, "decision": "PASS", "repository": REPOSITORY,
        "source_commit": COMMIT, "workflow_run_id": RUN_ID, "runtime_identity": "UNKNOWN",
        "assertions_authenticated": False, "components_reconciled": 3,
        "scope": "disposable same-host monitoring API acceptance; not production identity, source-system authentication, observer qualification, or field evidence",
        "tls_preflight_report_sha256": DIGEST, "observer_image_id": "sha256:" + DIGEST,
        "acceptance_script_sha256": hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
        "prometheus_image_ref": "prom/prometheus:v3.5.0@sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996",
        "alertmanager_image_ref": "prom/alertmanager:v0.28.1@sha256:27c475db5fb156cab31d5c18a4251ac7ed567746a2483ff264516437a39b15ba",
        "collection_window": {"from_utc": "2026-12-06T00:00:00Z", "until_utc": "2026-12-06T00:00:01Z"},
        "components": {name: {"semantic_match": True, "source_bytes_sha256": DIGEST,
            "source_semantic_sha256": DIGEST, "loaded_semantic_sha256": DIGEST}
            for name in ("prometheus_config", "alert_rules", "alertmanager_config")},
        "services": {
            "prometheus": {"peer_certificate_sha256": DIGEST, "responses": [
                {"path": path, "http_status": 200, "response_bytes": 10, "response_sha256": DIGEST}
                for path in ("/api/v1/status/config", "/api/v1/rules", "/api/v1/status/runtimeinfo")]},
            "alertmanager": {"peer_certificate_sha256": DIGEST, "responses": [
                {"path": "/api/v2/status", "http_status": 200, "response_bytes": 10, "response_sha256": DIGEST}]},
        },
    }


def run_payload() -> dict:
    return {
        "id": RUN_ID, "head_sha": COMMIT, "head_branch": "main", "status": "completed",
        "conclusion": "success", "name": "WorldOS CI Gate", "path": ".github/workflows/worldos-ci.yml",
        "event": "push",
        "head_repository": {"full_name": REPOSITORY},
    }


def artifacts_payload() -> dict:
    return {"artifacts": [{
        "id": 91, "name": f"worldos-monitoring-acceptance-{COMMIT}-run-{RUN_ID}",
        "expired": False, "size_in_bytes": 8192, "digest": "sha256:" + DIGEST,
        "created_at": "2026-12-06T00:00:00Z", "expires_at": "2027-03-06T00:00:00Z",
        "archive_download_url": f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts/91/zip",
        "workflow_run": {"id": RUN_ID, "head_sha": COMMIT, "head_branch": "main"},
    }]}


class VerifyMonitoringReconciliationArtifactTests(unittest.TestCase):
    def test_accepts_exact_run_artifact_and_receipt_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            path.write_text(json.dumps(receipt()))
            report = verify_artifact_binding(
                path, repository=REPOSITORY, source_commit=COMMIT, run_id=RUN_ID,
                run=run_payload(), artifacts_response=artifacts_payload(), acceptance_script_path=SCRIPT,
            )
        self.assertEqual(report["decision"], "ACCEPTED_SYNTHETIC_MONITORING_RECONCILIATION_ARTIFACT")
        self.assertEqual(report["receipt_sha256"], hashlib.sha256(json.dumps(receipt()).encode()).hexdigest())
        self.assertEqual(report["artifact_archive_sha256"], DIGEST)
        self.assertFalse(report["assertions_authenticated"])
        self.assertFalse(report["production_identity_verified"])

    def test_rejects_mismatched_run_or_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            path.write_text(json.dumps(receipt()))
            for run_changes in ({"id": RUN_ID + 1}, {"head_sha": "c" * 40}, {"conclusion": "failure"}):
                changed_run = {**run_payload(), **run_changes}
                with self.subTest(run_changes=run_changes), self.assertRaises(ArtifactError):
                    verify_artifact_binding(path, repository=REPOSITORY, source_commit=COMMIT,
                        run_id=RUN_ID, run=changed_run, artifacts_response=artifacts_payload(),
                        acceptance_script_path=SCRIPT)
            changed_receipt = receipt()
            changed_receipt["workflow_run_id"] = RUN_ID + 1
            path.write_text(json.dumps(changed_receipt))
            with self.assertRaises(ArtifactError):
                verify_artifact_binding(path, repository=REPOSITORY, source_commit=COMMIT,
                    run_id=RUN_ID, run=run_payload(), artifacts_response=artifacts_payload(),
                    acceptance_script_path=SCRIPT)

    def test_rejects_expired_duplicate_or_malformed_artifact_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            path.write_text(json.dumps(receipt()))
            for mutate in (
                lambda p: p["artifacts"][0].update(expired=True),
                lambda p: p["artifacts"].append(copy.deepcopy(p["artifacts"][0])),
                lambda p: p["artifacts"][0].update(digest="sha256:invalid"),
            ):
                payload = artifacts_payload()
                mutate(payload)
                with self.assertRaises(ArtifactError):
                    verify_artifact_binding(path, repository=REPOSITORY, source_commit=COMMIT,
                        run_id=RUN_ID, run=run_payload(), artifacts_response=payload,
                        acceptance_script_path=SCRIPT)

    def test_rejects_receipt_digest_and_source_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            changed_receipt = receipt()
            changed_receipt["acceptance_script_sha256"] = DIGEST
            path.write_text(json.dumps(changed_receipt))
            with self.assertRaises(ArtifactError):
                verify_artifact_binding(path, repository=REPOSITORY, source_commit=COMMIT,
                    run_id=RUN_ID, run=run_payload(), artifacts_response=artifacts_payload(),
                    acceptance_script_path=SCRIPT)

    def test_api_verification_and_release_binding_stay_not_run(self):
        class Opener:
            def __call__(self, request, timeout=20):
                if request.full_url.endswith("/jobs?per_page=100"):
                    from verify_ci import REQUIRED_JOBS
                    return io.BytesIO(json.dumps({"jobs": [
                        {"name": name, "status": "completed", "conclusion": "success"}
                        for name in REQUIRED_JOBS.values()
                    ]}).encode())
                if request.full_url.endswith("/artifacts?per_page=100"):
                    return io.BytesIO(json.dumps(artifacts_payload()).encode())
                return io.BytesIO(json.dumps(run_payload()).encode())

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt_path = root / "report.json"
            receipt_path.write_text(json.dumps(receipt()))
            report, ci = verify_hosted_artifact(
                receipt_path, repository=REPOSITORY, source_commit=COMMIT, run_id=RUN_ID,
                acceptance_script_path=SCRIPT, opener=Opener(),
            )
            output = root / "prepared-record.json"
            digest = prepare_release_record(
                ROOT / "deploy/releases/record.template.json", output,
                artifact_report=report, ci_report=ci,
            )
            prepared = json.loads(output.read_text())
            mode = stat.S_IMODE(output.stat().st_mode)
            with self.assertRaises(FileExistsError):
                prepare_release_record(ROOT / "deploy/releases/record.template.json", output,
                    artifact_report=report, ci_report=ci)
        self.assertEqual(len(digest), 64)
        self.assertEqual(prepared["decision"], "NOT_RUN")
        self.assertEqual(prepared["checks"]["exact_commit_ci"]["status"], "NOT_RUN")
        self.assertEqual(prepared["checks"]["private_telemetry_and_alerting"]["status"], "NOT_RUN")
        self.assertEqual(prepared["ci"]["run_id"], RUN_ID)
        self.assertEqual(mode, 0o600)

    def test_rejects_unredacted_receipt_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            unsafe = receipt()
            unsafe["raw_api_response"] = "sensitive content"
            path.write_text(json.dumps(unsafe))
            with self.assertRaises(ArtifactError):
                verify_artifact_binding(path, repository=REPOSITORY, source_commit=COMMIT,
                    run_id=RUN_ID, run=run_payload(), artifacts_response=artifacts_payload(),
                    acceptance_script_path=SCRIPT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
