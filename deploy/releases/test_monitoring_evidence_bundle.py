from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path

from monitoring_evidence_bundle import BundleError, export_bundle, verify_bundle
from verify_monitoring_reconciliation_artifact import prepare_release_record

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "mehtama1234/world-models-os"
COMMIT = "b" * 40
SOURCE_RUN = 123456
VERIFIER_RUN = 123457
DIGEST = "a" * 64


def make_receipt() -> dict:
    return {
        "schema_version": 1, "decision": "PASS", "repository": REPOSITORY,
        "source_commit": COMMIT, "workflow_run_id": SOURCE_RUN, "runtime_identity": "UNKNOWN",
        "assertions_authenticated": False, "components_reconciled": 3,
        "scope": "disposable same-host monitoring API acceptance; not production identity, source-system authentication, observer qualification, or field evidence",
        "tls_preflight_report_sha256": DIGEST, "observer_image_id": "sha256:" + DIGEST,
        "acceptance_script_sha256": DIGEST,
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


def ci_report() -> dict:
    return {
        "repository": REPOSITORY, "run_id": SOURCE_RUN, "workflow_name": "WorldOS CI Gate",
        "workflow_path": ".github/workflows/worldos-ci.yml", "event": "push", "head_branch": "main",
        "source_commit": COMMIT, "run_conclusion": "success",
        "jobs": {"platform-acceptance": "success", "postgres-backup-integration": "success",
                 "zero-gpu-labs": "success"},
    }


class MonitoringEvidenceBundleTests(unittest.TestCase):
    def _inputs(self, root: Path) -> tuple[Path, Path, Path, Path]:
        receipt_path = root / "receipt.json"
        receipt = make_receipt()
        receipt_raw = (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
        receipt_path.write_bytes(receipt_raw)
        artifact_report = {
            "schema_version": 1, "decision": "ACCEPTED_SYNTHETIC_MONITORING_RECONCILIATION_ARTIFACT",
            "repository": REPOSITORY, "source_commit": COMMIT, "workflow_run_id": SOURCE_RUN,
            "verification_run_id": VERIFIER_RUN, "artifact_id": 91,
            "artifact_name": f"worldos-monitoring-acceptance-{COMMIT}-run-{SOURCE_RUN}",
            "artifact_archive_sha256": DIGEST, "artifact_size_bytes": 8192,
            "receipt_sha256": hashlib.sha256(receipt_raw).hexdigest(),
            "acceptance_script_sha256": DIGEST, "artifact_created_at": "2026-12-06T00:00:00Z",
            "artifact_expires_at": "2027-03-06T00:00:00Z",
            "github_metadata_source": "GitHub Actions REST API; unsigned metadata",
            "assertions_authenticated": False, "production_identity_verified": False,
            "scope": "same-host disposable monitoring API semantic reconciliation only; not production identity, source-system truth, reviewer qualification, or field evidence",
        }
        artifact_path = root / "artifact-verification.json"
        artifact_path.write_text(json.dumps(artifact_report, sort_keys=True, indent=2) + "\n")
        ci_path = root / "ci-verification.json"
        ci_path.write_text(json.dumps(ci_report(), sort_keys=True, indent=2) + "\n")
        release_path = root / "prepared-release-record.json"
        prepare_release_record(ROOT / "deploy/releases/record.template.json", release_path,
                               artifact_report=artifact_report, ci_report=ci_report())
        return receipt_path, artifact_path, ci_path, release_path

    def test_export_is_deterministic_and_verifies_all_bindings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt, artifact, ci, record = self._inputs(root)
            out1, out2 = root / "export-one", root / "export-two"
            out1.mkdir(mode=0o700)
            out2.mkdir(mode=0o700)
            first = out1 / "worldos-evidence.zip"
            second = out2 / "worldos-evidence.zip"
            digest1, manifest1 = export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                ci_report_path=ci, release_record_path=record, output_path=first)
            digest2, manifest2 = export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                ci_report_path=ci, release_record_path=record, output_path=second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(digest1, digest2)
            self.assertEqual(manifest1, manifest2)
            self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o600)
            report = verify_bundle(first)
            self.assertEqual(report["decision"], "VERIFIED_PORTABLE_SYNTHETIC_EVIDENCE_BUNDLE")
            self.assertFalse(report["offhost_retention_verified"])
            self.assertFalse(report["assertions_authenticated"])
            self.assertEqual(report["member_count"], 4)

    def test_export_refuses_insecure_directory_and_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt, artifact, ci, record = self._inputs(root)
            unsafe_dir = root / "unsafe"
            unsafe_dir.mkdir(mode=0o755)
            unsafe_dir.chmod(0o755)
            with self.assertRaises(BundleError):
                export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                    ci_report_path=ci, release_record_path=record,
                    output_path=unsafe_dir / "bundle.zip")
            safe_dir = root / "safe"
            safe_dir.mkdir(mode=0o700)
            output = safe_dir / "bundle.zip"
            export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                ci_report_path=ci, release_record_path=record, output_path=output)
            with self.assertRaises(FileExistsError):
                export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                    ci_report_path=ci, release_record_path=record, output_path=output)

    def test_restore_rejects_tampered_content_and_extra_members(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt, artifact, ci, record = self._inputs(root)
            private = root / "private"
            private.mkdir(mode=0o700)
            bundle_path = private / "bundle.zip"
            export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                ci_report_path=ci, release_record_path=record, output_path=bundle_path)
            with zipfile.ZipFile(bundle_path) as original:
                members = {name: original.read(name) for name in original.namelist()}
            changed = dict(members)
            changed["receipt.json"] = changed["receipt.json"] + b" "
            tampered = root / "tampered.zip"
            with zipfile.ZipFile(tampered, "w", compression=zipfile.ZIP_STORED) as archive:
                for name, data in changed.items():
                    archive.writestr(name, data)
            with self.assertRaises(BundleError):
                verify_bundle(tampered)
            extra = root / "extra.zip"
            with zipfile.ZipFile(extra, "w", compression=zipfile.ZIP_STORED) as archive:
                for name, data in members.items():
                    archive.writestr(name, data)
                archive.writestr("../escape", b"unsafe")
            with self.assertRaises(BundleError):
                verify_bundle(extra)

    def test_export_rejects_released_or_mismatched_source_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt, artifact, ci, record = self._inputs(root)
            altered = json.loads(record.read_text())
            altered["decision"] = "PASS"
            record.write_text(json.dumps(altered))
            private = root / "private"
            private.mkdir(mode=0o700)
            with self.assertRaises(BundleError):
                export_bundle(receipt_path=receipt, artifact_report_path=artifact,
                    ci_report_path=ci, release_record_path=record,
                    output_path=private / "bundle.zip")


if __name__ == "__main__":
    unittest.main(verbosity=2)
