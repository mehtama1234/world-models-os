import json
import hashlib
import io
import subprocess
import sys
import stat
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch
from pathlib import Path

from pin_evidence import pin_file
from verify_evidence import verify_pin
from validate_record import (ALERTMANAGER_ALLOWLIST_STATUS, ALERTMANAGER_POLICY_SOURCES, ALERTMANAGER_REFERENCE_RECEIVER,
                             PRODUCTION_CONFIG_SCOPE, WORKER_TLS_ALERT_NAMES, WORKER_TLS_MONITORED_BUNDLES,
                             WORKER_TLS_MONITORING_SOURCES, _unique_object, main as validate_record_main, validate_record,
                             verify_pass_ci, verify_runtime_report, verify_pass_provenance,
                             verify_pass_recovery, verify_production_config_report)
from validate_record import (verify_pass_monitoring_tls, verify_pass_runtime_collection,
                             verify_pass_monitoring_semantics)
from validate_record import verify_pass_worker_acceptance
from validate_record import verify_pass_alert_delivery, verify_pass_monitoring_attestation
from validate_record import verify_pass_runtime_monitoring_observation
from verify_ci import REQUIRED_JOBS, WORKFLOW_NAME, WORKFLOW_PATH, serialize_report, verify_run


TEMPLATE = Path(__file__).with_name("record.template.json")


class ReleaseRecordTests(unittest.TestCase):
    def setUp(self):
        self.record = json.loads(TEMPLATE.read_text(encoding="utf-8"))

    def monitoring_tls_report(self, deployment_ref="prod-eu-7"):
        root = Path(__file__).resolve().parents[2]
        files = {
            "reviewed_compose_overlay_sha256": "deploy/production/compose.monitoring-mtls.yaml.example",
            "prometheus_web_config": "deploy/production/prometheus-web.yml.example",
            "prometheus_mtls_config": "deploy/production/prometheus.mtls.yml.example",
            "alertmanager_web_config": "deploy/production/alertmanager-web.yml.example",
        }
        return {
            "schema_version": 2, "decision": "PASS", "runtime_identity": "UNKNOWN",
            "assertions_authenticated": False,
            "deployment": {"deployment_ref": deployment_ref, "source_commit": self.record["source_commit"],
                           "image_digest": self.record["image_digest"]},
            "reviewed_compose_overlay_sha256": hashlib.sha256((root / files["reviewed_compose_overlay_sha256"]).read_bytes()).hexdigest(),
            "reviewed_config_sha256": {
                name: hashlib.sha256((root / path).read_bytes()).hexdigest()
                for name, path in files.items() if name != "reviewed_compose_overlay_sha256"
            },
            "services": {name: {"server_name": name, "client_certificate_required": True,
                                "server_certificate_sha256": fingerprint}
                         for name, fingerprint in (("prometheus", "d" * 64), ("alertmanager", "e" * 64))},
            "client_ca_bundle_sha256": "a" * 64, "server_ca_bundle_sha256": "b" * 64,
            "prometheus_alertmanager_client_certificate_sha256": "c" * 64,
        }

    def runtime_collection_report(self, tls_path):
        tls_raw = tls_path.read_bytes()
        return {
            "schema_version": 1, "decision": "PASS", "runtime_identity": "UNKNOWN",
            "assertions_authenticated": False,
            "checked_from_utc": "2026-12-04T10:10:00Z", "checked_until_utc": "2026-12-04T10:10:30Z",
            "deployment": {"deployment_ref": "prod-eu-7", "source_commit": self.record["source_commit"],
                           "image_digest": self.record["image_digest"]},
            "tls_preflight_report_sha256": hashlib.sha256(tls_raw).hexdigest(),
            "services": {
                "prometheus": [
                    {"path": "/api/v1/status/config", "http_status": 200, "response_bytes": 100,
                     "response_sha256": "f" * 64, "peer_certificate_sha256": "d" * 64,
                     "loaded_config_sha256": "a" * 64},
                    {"path": "/api/v1/rules", "http_status": 200, "response_bytes": 100,
                     "response_sha256": "e" * 64, "peer_certificate_sha256": "d" * 64,
                     "loaded_config_sha256": "b" * 64},
                    {"path": "/api/v1/status/runtimeinfo", "http_status": 200, "response_bytes": 100,
                     "response_sha256": "c" * 64, "peer_certificate_sha256": "d" * 64},
                ],
                "alertmanager": [
                    {"path": "/api/v2/status", "http_status": 200, "response_bytes": 100,
                     "response_sha256": "b" * 64, "peer_certificate_sha256": "e" * 64,
                     "loaded_config_sha256": "c" * 64},
                ],
            },
        }

    def test_monitoring_tls_preflight_report_binds_reviewed_sources_and_release(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = self.monitoring_tls_report()
            report_path = root / "tls.json"
            raw = json.dumps(report, sort_keys=True).encode()
            report_path.write_bytes(raw)
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://deployment/monitoring-tls", "sha256": hashlib.sha256(raw).hexdigest()}
            ]
            self.assertEqual(verify_pass_monitoring_tls(self.record, report_path), hashlib.sha256(raw).hexdigest())
            report["reviewed_compose_overlay_sha256"] = "0" * 64
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "reviewed Compose overlay"):
                verify_pass_monitoring_tls(self.record, report_path)

    def test_runtime_collection_binds_preflight_release_window_and_peer_identity(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tls_path = root / "tls.json"
            tls_path.write_text(json.dumps(self.monitoring_tls_report()), encoding="utf-8")
            report = self.runtime_collection_report(tls_path)
            report_path = root / "collection.json"
            raw = json.dumps(report, sort_keys=True).encode()
            report_path.write_bytes(raw)
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://monitoring/collection", "sha256": hashlib.sha256(raw).hexdigest()}
            ]
            self.assertEqual(verify_pass_runtime_collection(self.record, report_path, tls_path),
                             hashlib.sha256(raw).hexdigest())
            report["checked_from_utc"] = "2026-12-04T10:10:00"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must include UTC offsets"):
                verify_pass_runtime_collection(self.record, report_path, tls_path)
            report = self.runtime_collection_report(tls_path)
            report["services"]["prometheus"][0]["peer_certificate_sha256"] = "0" * 64
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid or unbound prometheus API result"):
                verify_pass_runtime_collection(self.record, report_path, tls_path)

    def test_monitoring_semantics_report_binds_sources_collection_and_release(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            attestation = {
                "decision": "PASS", "signature_verified": True, "assertions_authenticated": False,
                "record_sha256": "a" * 64, "deployment_ref": "prod-eu-7",
                "source_commit": self.record["source_commit"], "image_digest": self.record["image_digest"],
                "prometheus_config_sha256": "b" * 64, "alert_rules_sha256": "c" * 64,
                "alertmanager_config_sha256": "d" * 64,
            }
            attestation_path = root / "attestation.json"
            attestation_path.write_text(json.dumps(attestation), encoding="utf-8")
            collection = {"decision": "PASS", "runtime_identity": "UNKNOWN", "assertions_authenticated": False,
                          "deployment": {"deployment_ref": "prod-eu-7"},
                          "tls_preflight_report_sha256": "e" * 64}
            collection_path = root / "collection.json"
            collection_path.write_text(json.dumps(collection), encoding="utf-8")
            semantics = {
                "schema_version": 1, "decision": "PASS", "components_reconciled": 3,
                "assertions_authenticated": False, "deployment_ref": "prod-eu-7",
                "source_commit": self.record["source_commit"], "image_digest": self.record["image_digest"],
                "monitoring_attestation_sha256": "a" * 64,
                "monitoring_attestation_report_sha256": hashlib.sha256(attestation_path.read_bytes()).hexdigest(),
                "runtime_collection_report_sha256": hashlib.sha256(collection_path.read_bytes()).hexdigest(),
                "tls_preflight_report_sha256": "e" * 64,
                "components": {
                    name: {"source_bytes_sha256": byte_digest, "source_semantic_sha256": semantic,
                           "loaded_semantic_sha256": semantic, "semantic_match": True}
                    for name, byte_digest, semantic in (("prometheus_config", "b" * 64, "f" * 64),
                                                        ("alert_rules", "c" * 64, "1" * 64),
                                                        ("alertmanager_config", "d" * 64, "2" * 64))
                },
            }
            semantics_path = root / "semantics.json"
            raw = (json.dumps(semantics, sort_keys=True) + "\n").encode()
            semantics_path.write_bytes(raw)
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://monitoring/semantics", "sha256": hashlib.sha256(raw).hexdigest()}
            ]
            self.assertEqual(verify_pass_monitoring_semantics(
                self.record, semantics_path, attestation_path, collection_path,
            ), hashlib.sha256(raw).hexdigest())
            semantics["components"]["alert_rules"]["semantic_match"] = False
            semantics_path.write_text(json.dumps(semantics), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "alert_rules is invalid or mismatched"):
                verify_pass_monitoring_semantics(self.record, semantics_path, attestation_path, collection_path)

    def test_template_is_valid_and_not_run(self):
        self.assertEqual(validate_record(self.record), [])
        self.assertEqual(self.record["schema_version"], 6)
        self.assertEqual(self.record["decision"], "NOT_RUN")

    def make_signed_worker_packet(self, root, *, outcome="ACCEPT", worker_start="2026-12-04T10:15:00Z",
                                  worker_end="2026-12-04T10:45:00Z", hardware="robot-a"):
        evidence_root = root / "worker-evidence"
        evidence_root.mkdir()
        checks = {}
        for check_id in ("deployment_scope", "identity_transport", "worker_registry", "fault_recovery",
                         "token_rotation", "load_observability", "economics"):
            name = f"{check_id}.json"
            raw = (json.dumps({"criterion": check_id}, sort_keys=True) + "\n").encode()
            (evidence_root / name).write_bytes(raw)
            checks[check_id] = {"status": "PASS", "evidence": [{
                "path": name, "sha256": hashlib.sha256(raw).hexdigest(),
            }]}
        packet = {
            "schema_version": 1,
            "record_id": "mesh-acceptance-release-001",
            "decision": "READY_FOR_INDEPENDENT_REVIEW",
            "scope": {
                "window_start_utc": worker_start,
                "window_end_utc": worker_end,
                "gateway_deployment_ref": "deployment://gateway/1",
                "gateway_config_sha256": "a" * 64,
                "workers": [
                    {"worker_id": "worker-a", "deployment_ref": "deployment://worker/a",
                     "host_owner_ref": "operator://a", "network_path_ref": "network://a",
                     "adapter": "World_On_Rails_Sim", "revision": "rev-a", "hardware": hardware,
                     "operations": ["probe"]},
                    {"worker_id": "worker-b", "deployment_ref": "deployment://worker/b",
                     "host_owner_ref": "operator://b", "network_path_ref": "network://b",
                     "adapter": "World_On_Rails_Sim", "revision": "rev-b", "hardware": hardware,
                     "operations": ["probe"]},
                ],
                "load_profile_ref": "evidence://load/profile",
            },
            "checks": checks,
            "review": {"operator_principal": "worker-operator",
                       "independent_reviewer_principal": "worker-reviewer",
                       "reviewed_utc": None, "review_status": "NOT_RUN"},
        }
        packet_path = root / "worker-acceptance.json"
        packet_raw = (json.dumps(packet, sort_keys=True, separators=(",", ":")) + "\n").encode()
        packet_path.write_bytes(packet_raw)

        key_path = root / "worker-review-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_path)],
                       check=True, capture_output=True)
        public_key = key_path.with_suffix(".pub").read_text(encoding="ascii").split()
        allowed_signers = root / "allowed_signers"
        allowed_signers.write_text(f"worker-reviewer {public_key[0]} {public_key[1]}\n", encoding="ascii")
        assertion_path = root / "review-assertion.json"
        assertion = {"schema_version": 1, "packet_sha256": hashlib.sha256(packet_raw).hexdigest(),
                     "reviewer_principal": "worker-reviewer", "reviewed_utc": "2026-12-04T10:50:00Z",
                     "outcome": outcome}
        assertion_path.write_text(json.dumps(assertion, sort_keys=True, separators=(",", ":")) + "\n",
                                  encoding="utf-8")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key_path),
                        "-n", "worldos-worker-mesh-review-v1", str(assertion_path)],
                       check=True, capture_output=True)
        signature_path = Path(str(assertion_path) + ".sig")
        allowlist_sha = hashlib.sha256(allowed_signers.read_bytes()).hexdigest()
        initial_report = root / "initial-worker-report.json"
        verifier = Path(__file__).resolve().parents[1] / "workers" / "verify_acceptance_record.py"
        subprocess.run([sys.executable, str(verifier), str(packet_path), "--evidence-root", str(evidence_root),
                        "--report-out", str(initial_report), "--review-assertion", str(assertion_path),
                        "--review-signature", str(signature_path), "--allowed-signers", str(allowed_signers),
                        "--allowed-signers-sha256", allowlist_sha], check=True, capture_output=True, text=True)
        report_digest = hashlib.sha256(initial_report.read_bytes()).hexdigest()
        self.record["checks"]["worker_mesh_acceptance"] = {
            "status": "PASS", "evidence": [{"ref": "evidence://release/worker-acceptance-report",
                                              "sha256": report_digest}],
        }
        return packet_path, evidence_root, assertion_path, signature_path, allowed_signers, allowlist_sha

    def test_worker_acceptance_is_recomputed_and_digest_pinned(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet, evidence, assertion, signature, signers, signers_sha = self.make_signed_worker_packet(root)
            report = root / "worker-report.json"
            digest = verify_pass_worker_acceptance(
                self.record, packet, evidence, report, assertion, signature, signers, signers_sha,
            )
            self.assertEqual(hashlib.sha256(report.read_bytes()).hexdigest(), digest)
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)

    def test_worker_acceptance_report_output_is_created_exclusively(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet, evidence, assertion, signature, signers, signers_sha = self.make_signed_worker_packet(root)
            report = root / "worker-report.json"
            target = root / "report-target.json"
            target.write_text("preserve this file\n", encoding="utf-8")
            report.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "must not overwrite"):
                verify_pass_worker_acceptance(
                    self.record, packet, evidence, report, assertion, signature, signers, signers_sha,
                )
            self.assertEqual(target.read_text(encoding="utf-8"), "preserve this file\n")

    def test_worker_acceptance_rejects_unaccepted_review_and_scope_mismatch(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet, evidence, assertion, signature, signers, signers_sha = self.make_signed_worker_packet(
                root, outcome="HOLD",
            )
            with self.assertRaisesRegex(ValueError, "signed ACCEPT assertion"):
                verify_pass_worker_acceptance(
                    self.record, packet, evidence, root / "report-hold.json", assertion, signature, signers,
                    signers_sha,
                )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet, evidence, assertion, signature, signers, signers_sha = self.make_signed_worker_packet(
                root, worker_start="2026-12-04T09:00:00Z",
            )
            with self.assertRaisesRegex(ValueError, "within the release window"):
                verify_pass_worker_acceptance(
                    self.record, packet, evidence, root / "report-window.json", assertion, signature, signers,
                    signers_sha,
                )

    def test_release_alert_delivery_requires_exact_packet_and_report_pins(self):
        self.test_pass_requires_all_checks_and_evidence()
        report = {
            "schema_version": 1, "record_id": "ALERT-DELIVERY-001", "decision": "PASS",
            "signature_verified": True, "assertions_authenticated": False,
            "source_commit": self.record["source_commit"],
            "image_digest": self.record["image_digest"],
            "deployment_ref": "prod-eu-7",
            "operator_principal": "ops", "independent_reviewer_principal": "reviewer",
            "prometheus_config_sha256": "d" * 64, "alert_rules_sha256": "e" * 64,
            "alertmanager_config_sha256": "f" * 64,
            "monitoring_attestation_packet_sha256": "9" * 64,
            "window_start_utc": "2026-12-04T10:15:00Z",
            "window_end_utc": "2026-12-04T10:30:00Z",
            "retention": {"policy_ref": "policy://evidence/90d",
                          "evidence_store_ref": "vault://production/alerts",
                          "retain_until_utc": "2027-03-06T12:00:00Z",
                          "telemetry_packet_sha256": "c" * 64,
                          "telemetry_object_version_ref": "telemetry-version-001"},
        }
        packet_digest = "a" * 64
        telemetry = {
            "decision": "PASS", "signature_verified": True, "assertions_authenticated": False,
            "record_sha256": "c" * 64, "deployment_ref": "prod-eu-7",
            "source_commit": self.record["source_commit"], "image_digest": self.record["image_digest"],
            "coverage_start_utc": "2026-12-04T10:00:00Z", "coverage_end_utc": "2026-12-04T10:45:00Z",
            "access_policy_ref": "policy://evidence/90d", "object_ref": "vault://production/alerts",
            "retain_until_utc": "2027-03-06T12:00:00Z", "object_version_ref": "telemetry-version-001",
        }
        telemetry_raw = (json.dumps(telemetry, sort_keys=True, indent=2) + "\n").encode()
        monitoring = {
            "decision": "PASS", "signature_verified": True, "assertions_authenticated": False,
            "record_sha256": "9" * 64, "deployment_ref": "prod-eu-7",
            "source_commit": self.record["source_commit"], "image_digest": self.record["image_digest"],
            "prometheus_config_sha256": "d" * 64, "alert_rules_sha256": "e" * 64,
            "alertmanager_config_sha256": "f" * 64, "valid_from_utc": "2026-12-04T10:00:00Z",
            "valid_until_utc": "2026-12-04T11:00:00Z", "signer_principal": "deploy-bot",
            "signer_role_asserted": "deployment_monitoring_attestor", "config_files_verified": 3,
        }
        monitoring_raw = (json.dumps(monitoring, sort_keys=True, indent=2) + "\n").encode()
        report["retention_reconciliation"] = {
            "telemetry_packet_sha256": "c" * 64,
            "telemetry_report_sha256": hashlib.sha256(telemetry_raw).hexdigest(),
            "telemetry_object_version_ref": "telemetry-version-001",
            "delivery_window_covered": True, "assertions_authenticated": False,
        }
        report["monitoring_attestation"] = {
            "packet_sha256": "9" * 64,
            "report_sha256": hashlib.sha256(monitoring_raw).hexdigest(),
            "signer_principal": "deploy-bot", "config_files_verified": 3,
            "delivery_window_covered": True, "assertions_authenticated": False,
        }
        runtime_observation = {
            "decision": "PASS", "signature_verified": True, "assertions_authenticated": False,
            "record_sha256": "8" * 64, "monitoring_attestation_sha256": "9" * 64,
            "deployment_ref": "prod-eu-7", "source_commit": self.record["source_commit"],
            "image_digest": self.record["image_digest"], "observer_principal": "runtime-auditor",
            "observer_role_asserted": "independent_runtime_monitoring_observer",
            "observed_from_utc": "2026-12-04T10:00:00Z", "observed_until_utc": "2026-12-04T10:45:00Z",
            "components_verified": 3,
            "components": {
                "prometheus": {"loaded_config_sha256": "d" * 64},
                "alert_rules": {"loaded_config_sha256": "e" * 64},
                "alertmanager": {"loaded_config_sha256": "f" * 64},
            },
        }
        runtime_raw = (json.dumps(runtime_observation, sort_keys=True, indent=2) + "\n").encode()
        report["runtime_monitoring_observation"] = {
            "packet_sha256": "8" * 64,
            "report_sha256": hashlib.sha256(runtime_raw).hexdigest(),
            "observer_principal": "runtime-auditor", "components_verified": 3,
            "delivery_window_covered": True, "assertions_authenticated": False,
        }
        report_digest = hashlib.sha256((json.dumps(report, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
        self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
            {"ref": "evidence://alert/packet", "sha256": packet_digest},
            {"ref": "evidence://alert/report", "sha256": report_digest},
            {"ref": "evidence://telemetry/packet", "sha256": "c" * 64},
            {"ref": "evidence://telemetry/report", "sha256": hashlib.sha256(telemetry_raw).hexdigest()},
            {"ref": "evidence://monitoring/packet", "sha256": "9" * 64},
            {"ref": "evidence://monitoring/report", "sha256": hashlib.sha256(monitoring_raw).hexdigest()},
            {"ref": "evidence://runtime/packet", "sha256": "8" * 64},
            {"ref": "evidence://runtime/report", "sha256": hashlib.sha256(runtime_raw).hexdigest()},
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            signers = root / "allowed_signers"
            signers.write_text("test signer policy\n")
            telemetry_path = root / "telemetry-report.json"
            telemetry_path.write_bytes(telemetry_raw)
            monitoring_path = root / "monitoring-report.json"
            monitoring_path.write_bytes(monitoring_raw)
            runtime_path = root / "runtime-report.json"
            runtime_path.write_bytes(runtime_raw)
            tls_path = root / "monitoring-tls-report.json"
            tls_path.write_text(json.dumps({"deployment": {"deployment_ref": "prod-eu-7"}}), encoding="utf-8")
            output = root / "alert-report.json"
            policy_mismatch = json.loads(json.dumps(report))
            policy_mismatch["retention"]["policy_ref"] = "policy://wrong"
            with patch("validate_record.verify_alert_delivery_packet",
                       return_value=(policy_mismatch, packet_digest)):
                with self.assertRaisesRegex(ValueError, "retention policy do not match"):
                    verify_pass_alert_delivery(
                        self.record, root / "packet.json", root, root / "policy-mismatch.json",
                        root / "operator.sig", root / "reviewer.sig", signers,
                        hashlib.sha256(signers.read_bytes()).hexdigest(), telemetry_path, monitoring_path, runtime_path, tls_path,
                    )
            short_coverage = {**telemetry, "coverage_end_utc": "2026-12-04T10:20:00Z"}
            telemetry_path.write_text(json.dumps(short_coverage), encoding="utf-8")
            with patch("validate_record.verify_alert_delivery_packet",
                       return_value=(json.loads(json.dumps(report)), packet_digest)):
                with self.assertRaisesRegex(ValueError, "must contain the complete alert delivery window"):
                    verify_pass_alert_delivery(
                        self.record, root / "packet.json", root, root / "coverage-mismatch.json",
                        root / "operator.sig", root / "reviewer.sig", signers,
                        hashlib.sha256(signers.read_bytes()).hexdigest(), telemetry_path, monitoring_path, runtime_path, tls_path,
                    )
            telemetry_path.write_bytes(telemetry_raw)
            config_mismatch = json.loads(json.dumps(report))
            config_mismatch["alert_rules_sha256"] = "0" * 64
            with patch("validate_record.verify_alert_delivery_packet",
                       return_value=(config_mismatch, packet_digest)):
                with self.assertRaisesRegex(ValueError, "alert_rules_sha256 do not match"):
                    verify_pass_alert_delivery(
                        self.record, root / "packet.json", root, root / "config-mismatch.json",
                        root / "operator.sig", root / "reviewer.sig", signers,
                        hashlib.sha256(signers.read_bytes()).hexdigest(), telemetry_path, monitoring_path, runtime_path, tls_path,
                    )
            with patch("validate_record.verify_alert_delivery_packet", return_value=(report, packet_digest)):
                digest = verify_pass_alert_delivery(
                    self.record, root / "packet.json", root, output, root / "operator.sig",
                    root / "reviewer.sig", signers, hashlib.sha256(signers.read_bytes()).hexdigest(),
                    telemetry_path, monitoring_path, runtime_path, tls_path,
                )
            self.assertEqual(digest, report_digest)
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), report_digest)
            mismatched_tls_path = root / "monitoring-tls-mismatch.json"
            mismatched_tls_path.write_text(json.dumps({"deployment": {"deployment_ref": "other-deployment"}}), encoding="utf-8")
            with patch("validate_record.verify_alert_delivery_packet", return_value=(report, packet_digest)):
                with self.assertRaisesRegex(ValueError, "TLS preflight deployment reference"):
                    verify_pass_alert_delivery(
                        self.record, root / "packet.json", root, root / "tls-mismatch-alert.json",
                        root / "operator.sig", root / "reviewer.sig", signers,
                        hashlib.sha256(signers.read_bytes()).hexdigest(), telemetry_path, monitoring_path,
                        runtime_path, mismatched_tls_path,
                    )

    def test_release_alert_delivery_rejects_image_mismatch(self):
        self.test_pass_requires_all_checks_and_evidence()
        report = {"decision": "PASS", "signature_verified": True,
                  "source_commit": self.record["source_commit"],
                  "image_digest": "sha256:" + "c" * 64,
                  "window_start_utc": "2026-12-04T10:15:00Z",
                  "window_end_utc": "2026-12-04T10:30:00Z"}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            signers = root / "allowed_signers"
            signers.write_text("test signer policy\n")
            with patch("validate_record.verify_alert_delivery_packet", return_value=(report, "a" * 64)):
                with self.assertRaisesRegex(ValueError, "image digest"):
                    verify_pass_alert_delivery(
                        self.record, root / "packet.json", root, root / "report.json", root / "operator.sig",
                        root / "reviewer.sig", signers, hashlib.sha256(signers.read_bytes()).hexdigest(),
                        root / "telemetry-report.json", root / "monitoring-report.json",
                    )

    def test_monitoring_attestation_packet_and_report_are_digest_pinned(self):
        self.test_pass_requires_all_checks_and_evidence()
        report = {
            "decision": "PASS", "signature_verified": True, "assertions_authenticated": False,
            "record_sha256": "d" * 64, "source_commit": self.record["source_commit"],
            "image_digest": self.record["image_digest"], "signer_principal": "deploy-bot",
        }
        report_digest = hashlib.sha256((json.dumps(report, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
        self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
            {"ref": "evidence://monitoring/packet", "sha256": "d" * 64},
            {"ref": "evidence://monitoring/report", "sha256": report_digest},
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            signers = root / "allowed_signers"
            signers.write_text("test signer policy\n")
            output = root / "verified-monitoring.json"
            with patch("validate_record.verify_monitoring_attestation_packet",
                       return_value=(report, "d" * 64)):
                digest = verify_pass_monitoring_attestation(
                    self.record, root / "attestation.json", root, output, root / "attestation.sig",
                    signers, "deploy-bot", hashlib.sha256(signers.read_bytes()).hexdigest(),
                )
            self.assertEqual(digest, report_digest)
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), report_digest)

    def test_runtime_monitoring_observation_packet_and_report_are_digest_pinned(self):
        self.test_pass_requires_all_checks_and_evidence()
        report = {
            "decision": "PASS", "signature_verified": True,
            "source_commit": self.record["source_commit"],
            "image_digest": self.record["image_digest"], "record_sha256": "d" * 64,
            "assertions_authenticated": False,
        }
        report_digest = hashlib.sha256((json.dumps(report, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
        self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
            {"ref": "evidence://runtime/packet", "sha256": "d" * 64},
            {"ref": "evidence://runtime/report", "sha256": report_digest},
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            signers = root / "allowed_signers"
            signers.write_text("runtime observer policy\n")
            attestation = root / "monitoring-report.json"
            attestation.write_text("{}\n")
            output = root / "runtime-report.json"
            with patch("validate_record.verify_runtime_monitoring_observation_packet",
                       return_value=(report, "d" * 64)):
                digest = verify_pass_runtime_monitoring_observation(
                    self.record, root / "runtime.json", output, root / "runtime.sig", signers,
                    hashlib.sha256(signers.read_bytes()).hexdigest(), "runtime-observer", attestation,
                )
            self.assertEqual(digest, report_digest)
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), report_digest)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

    def test_pass_cli_requires_dual_signed_alert_delivery_packet(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = [str(TEMPLATE)]
            options = {
                "--ci-report-out": "ci.json", "--runtime-report": "runtime.json", "--sbom": "sbom.json",
                "--provenance-report-out": "provenance-report.json",
                "--provenance-response-out": "provenance-envelope.json",
                "--sbom-response-out": "sbom-envelope.json",
                "--recovery-record": "recovery.json", "--recovery-evidence-root": "recovery-evidence",
                "--recovery-report-out": "recovery-report.json", "--recovery-signature": "recovery.sig",
                "--recovery-allowed-signers": "recovery-signers", "--recovery-principal": "reviewer",
                "--production-config-report": "production-config.json",
                "--production-config-report-out": "production-config-report.json",
                "--telemetry-retention-record": "telemetry.json",
                "--telemetry-retention-evidence-root": "telemetry-evidence",
                "--telemetry-retention-report-out": "telemetry-report.json",
                "--telemetry-retention-signature": "telemetry.sig",
                "--telemetry-retention-allowed-signers": "telemetry-signers",
                "--telemetry-retention-principal": "telemetry-reviewer",
                "--telemetry-retention-allowed-signers-sha256": "a" * 64,
                "--telemetry-reviewer-credential": "telemetry-reviewer-credential.json",
                "--telemetry-reviewer-credential-signature": "telemetry-reviewer-credential.sig",
                "--telemetry-reviewer-status": "telemetry-reviewer-status.json",
                "--telemetry-reviewer-status-signature": "telemetry-reviewer-status.sig",
                "--telemetry-reviewer-status-checkpoint": "telemetry-reviewer-status-checkpoint.json",
                "--telemetry-reviewer-status-checkpoint-sha256": "e" * 64,
                "--telemetry-reviewer-status-checkpoint-signature": "telemetry-reviewer-status-checkpoint.sig",
                "--telemetry-reviewer-status-checkpoint-allowed-signers": "checkpoint-reviewer-signers",
                "--telemetry-reviewer-status-checkpoint-principal": "checkpoint-reviewer",
                "--telemetry-reviewer-status-checkpoint-allowed-signers-sha256": "f" * 64,
                "--telemetry-reviewer-status-checkpoint-history": "reviewer-checkpoint-history.json",
                "--telemetry-reviewer-status-checkpoint-history-sha256": "c" * 64,
                "--telemetry-reviewer-status-history": "reviewer-status-history.json",
                "--telemetry-reviewer-status-history-sha256": "b" * 64,
                "--telemetry-qualification-authority-allowed-signers": "qualification-authority-signers",
                "--telemetry-qualification-authority-principal": "qualification-authority",
                "--telemetry-qualification-authority-allowed-signers-sha256": "d" * 64,
                "--worker-acceptance-record": "workers.json",
                "--worker-acceptance-evidence-root": "worker-evidence",
                "--worker-acceptance-report-out": "worker-report.json",
                "--worker-review-assertion": "worker-assertion.json",
                "--worker-review-signature": "worker-review.sig",
                "--worker-allowed-signers": "worker-signers",
                "--worker-allowed-signers-sha256": "b" * 64,
            }
            for flag, name in options.items():
                args.extend((flag, str(root / name)))
            record_path = root / "pass-record.json"
            record_path.write_text(json.dumps(self.record), encoding="utf-8")
            args[0] = str(record_path)
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main(args)
            self.assertEqual(result, 1)
            self.assertIn("dual-signed alert delivery packet", error.getvalue())
            alert_options = {
                "--alert-delivery-record": "alert.json",
                "--alert-delivery-evidence-root": "alert-evidence",
                "--alert-delivery-report-out": "alert-report.json",
                "--alert-delivery-operator-signature": "alert-operator.sig",
                "--alert-delivery-reviewer-signature": "alert-reviewer.sig",
                "--alert-delivery-allowed-signers": "alert-signers",
                "--alert-delivery-allowed-signers-sha256": "c" * 64,
            }
            for flag, name in alert_options.items():
                args.extend((flag, str(root / name)))
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main(args)
            self.assertEqual(result, 1)
            self.assertIn("signed monitoring attestation", error.getvalue())
            monitoring_options = {
                "--monitoring-attestation-record": "monitoring.json",
                "--monitoring-attestation-evidence-root": "monitoring-evidence",
                "--monitoring-attestation-report-out": "monitoring-report.json",
                "--monitoring-attestation-signature": "monitoring.sig",
                "--monitoring-attestation-allowed-signers": "monitoring-signers",
                "--monitoring-attestation-principal": "attestor",
                "--monitoring-attestation-allowed-signers-sha256": "d" * 64,
            }
            for flag, name in monitoring_options.items():
                args.extend((flag, str(root / name)))
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main(args)
            self.assertEqual(result, 1)
            self.assertIn("signed runtime monitoring observation", error.getvalue())
            runtime_options = {
                "--runtime-monitoring-observation-record": "runtime.json",
                "--runtime-monitoring-observation-report-out": "runtime-report.json",
                "--runtime-monitoring-observation-signature": "runtime.sig",
                "--runtime-monitoring-observation-allowed-signers": "runtime-signers",
                "--runtime-monitoring-observation-principal": "observer",
                "--runtime-monitoring-observation-allowed-signers-sha256": "e" * 64,
            }
            for flag, name in runtime_options.items():
                args.extend((flag, str(root / name)))
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main(args)
            self.assertEqual(result, 1)
            self.assertIn("--monitoring-tls-report is required", error.getvalue())
            args.extend(("--monitoring-tls-report", str(root / "tls-report.json")))
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main(args)
            self.assertEqual(result, 1)
            self.assertIn("--runtime-monitoring-collection-report is required", error.getvalue())
            args.extend(("--runtime-monitoring-collection-report", str(root / "collection.json")))
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main(args)
            self.assertEqual(result, 1)
            self.assertIn("--monitoring-semantics-report is required", error.getvalue())

    def test_pass_requires_all_checks_and_evidence(self):
        self.record["decision"] = "PASS"
        self.record.update({
            "release_id": "release-2026-12-04-01",
            "source_commit": "a" * 40,
            "image_digest": "sha256:" + "b" * 64,
            "window_start_utc": "2026-12-04T10:00:00Z",
            "window_end_utc": "2026-12-04T11:00:00+00:00",
            "scope": {"sites": ["site-a"], "task_strata": ["pick"], "hardware": ["robot-a"],
                      "candidate_revision": "candidate-1", "incumbent_revision": "incumbent-1"},
            "ci": {"repository": "mehtama1234/world-models-os",
                   "run_id": 123, "source_commit": "a" * 40,
                   "jobs": {name: "success" for name in
                            ("platform-acceptance", "postgres-backup-integration", "zero-gpu-labs")}},
            "build_provenance": {
                "repository": "mehtama1234/world-models-os",
                "workflow": ".github/workflows/worldos-ci.yml",
                "run_id": 124,
                "source_commit": "a" * 40,
                "image_ref": "ghcr.io/example/worldos@sha256:" + "b" * 64,
                "image_digest": "sha256:" + "b" * 64,
                "sbom_digest": "sha256:" + "d" * 64,
                "attestation_ref": "evidence://release/provenance",
                "attestation_sha256": "e" * 64,
            },
            "runtime_image": {
                "container_id": "container-123",
                "image_config_id": "sha256:" + "c" * 64,
                "image_ref": "ghcr.io/example/worldos@sha256:" + "b" * 64,
                "source_commit": "a" * 40,
                "report_ref": "evidence://release/running-image",
                "report_sha256": "f" * 64,
            },
        })
        for check in self.record["checks"].values():
            check.update(status="PASS", evidence=[{"ref": "evidence://release/item", "sha256": "c" * 64}])
        self.record["checks"]["signed_build_provenance"]["evidence"] = [
            {"ref": "evidence://release/provenance", "sha256": "e" * 64}
        ]
        self.record["checks"]["running_image_identity"]["evidence"] = [
            {"ref": "evidence://release/running-image", "sha256": "f" * 64}
        ]
        self.assertEqual(validate_record(self.record), [])

    def test_pass_rejects_provenance_for_another_source_or_image(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["build_provenance"]["source_commit"] = "f" * 40
        self.record["build_provenance"]["image_digest"] = "sha256:" + "f" * 64
        errors = validate_record(self.record)
        self.assertTrue(any("build_provenance.source_commit must match" in error for error in errors))
        self.assertTrue(any("build_provenance.image_digest must match" in error for error in errors))

    def test_pass_requires_pinned_attestation_matching_provenance(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["checks"]["signed_build_provenance"]["evidence"] = [
            {"ref": "evidence://release/other", "sha256": "c" * 64}
        ]
        errors = validate_record(self.record)
        self.assertTrue(any("must pin the recorded attestation" in error for error in errors))

    def test_pass_rejects_mutable_build_image_reference(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["build_provenance"]["image_ref"] = "ghcr.io/example/worldos:latest"
        self.record["runtime_image"]["image_ref"] = "ghcr.io/example/worldos:latest"
        errors = validate_record(self.record)
        self.assertTrue(any("build_provenance.image_ref must end" in error for error in errors))

    def test_pass_requires_runtime_report_pinned_to_reviewed_image(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["runtime_image"]["image_ref"] = "ghcr.io/example/worldos@sha256:" + "d" * 64
        self.record["checks"]["running_image_identity"]["evidence"] = [
            {"ref": "evidence://release/other-runtime-report", "sha256": "f" * 64}
        ]
        errors = validate_record(self.record)
        self.assertTrue(any("runtime_image.image_ref must match" in error for error in errors))
        self.assertTrue(any("must pin the recorded runtime report" in error for error in errors))

    def test_pass_with_unresolved_check_is_rejected(self):
        self.record["decision"] = "PASS"
        self.assertTrue(any("cannot be PASS" in error for error in validate_record(self.record)))

    def test_pass_without_evidence_is_rejected(self):
        self.record["checks"]["exact_commit_ci"] = {"status": "PASS", "evidence": []}
        self.assertTrue(any("SHA-256-pinned evidence reference" in error for error in validate_record(self.record)))

    def test_pass_with_unpinned_or_malformed_evidence_is_rejected(self):
        self.record["checks"]["exact_commit_ci"] = {
            "status": "PASS", "evidence": [{"ref": "evidence://ci/run", "sha256": "latest"}]
        }
        self.assertTrue(any("64-character lowercase SHA-256" in error for error in validate_record(self.record)))

    def test_unknown_and_missing_checks_are_not_silent(self):
        del self.record["checks"]["rollback_and_event_chain"]
        self.record["checks"]["unreviewed_shortcut"] = {"status": "PASS", "evidence": ["x"]}
        errors = validate_record(self.record)
        self.assertTrue(any("rollback_and_event_chain" in error for error in errors))
        self.assertTrue(any("unreviewed_shortcut" in error for error in errors))

    def test_pass_requires_full_commit_image_and_ordered_utc_window(self):
        self.record["decision"] = "PASS"
        self.record.update({"release_id": "r", "source_commit": "abc", "image_digest": "latest",
                            "window_start_utc": "2026-12-04T11:00:00Z",
                            "window_end_utc": "2026-12-04T10:00:00Z"})
        self.assertTrue(any("full 40-character" in error for error in validate_record(self.record)))
        self.assertTrue(any("sha256:" in error for error in validate_record(self.record)))
        self.assertTrue(any("later than" in error for error in validate_record(self.record)))

    def test_duplicate_json_keys_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            _unique_object([("decision", "PASS"), ("decision", "NOT_RUN")])

    def test_evidence_pin_hashes_binary_files_without_exposing_content(self):
        content = bytes(range(256)) * 9000
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            path.write_bytes(content)
            result = pin_file(path, "evidence://release/record-17")
        self.assertEqual(result, {
            "ref": "evidence://release/record-17",
            "sha256": hashlib.sha256(content).hexdigest(),
        })
        self.assertNotIn("content", result)
        self.assertNotIn(str(path), result.values())

    def test_evidence_pin_rejects_empty_governed_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            path.write_bytes(b"evidence")
            with self.assertRaisesRegex(ValueError, "must not be empty"):
                pin_file(path, " ")

    def test_evidence_verification_accepts_matching_bytes_and_rejects_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            path.write_bytes(b"frozen receipt")
            pin = pin_file(path, "evidence://release/receipt")
            self.assertEqual(verify_pin(path, pin), pin["ref"])
            path.write_bytes(b"changed receipt")
            with self.assertRaisesRegex(ValueError, "does not match"):
                verify_pin(path, pin)

    def test_pass_requires_successful_ci_for_same_commit(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["ci"]["source_commit"] = "c" * 40
        self.record["ci"]["jobs"]["platform-acceptance"] = "failure"
        errors = validate_record(self.record)
        self.assertTrue(any("must match source_commit" in error for error in errors))
        self.assertTrue(any("must conclude success" in error for error in errors))

    def test_pass_ci_rechecks_github_and_pins_stable_report_bytes(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["ci"]["run_id"] = "123456"
        run = {"name": WORKFLOW_NAME, "path": WORKFLOW_PATH,
               "event": "push", "head_branch": "main",
               "head_repository": {"full_name": "mehtama1234/world-models-os"},
               "head_sha": "a" * 40,
               "status": "completed", "conclusion": "success"}
        jobs = {"jobs": [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in REQUIRED_JOBS.values()
        ]}

        def make_opener():
            payloads = [run, jobs]

            def opener(request, timeout):
                return io.BytesIO(json.dumps(payloads.pop(0)).encode())
            return opener

        report = verify_run(
            "mehtama1234/world-models-os", "123456", "a" * 40,
            opener=make_opener(),
        )
        report_bytes = serialize_report(report)
        digest = hashlib.sha256(report_bytes).hexdigest()
        self.record["checks"]["exact_commit_ci"]["evidence"] = [
            {"ref": "evidence://release/ci-report", "sha256": digest}
        ]
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "ci-verification.json"
            self.assertEqual(
                verify_pass_ci(self.record, report_path, opener=make_opener()), digest
            )
            self.assertEqual(report_path.read_bytes(), report_bytes)

    def test_pass_ci_rejects_unpinned_live_report(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["ci"]["run_id"] = "123456"
        run = {"name": WORKFLOW_NAME, "path": WORKFLOW_PATH,
               "event": "push", "head_branch": "main",
               "head_repository": {"full_name": "mehtama1234/world-models-os"},
               "head_sha": "a" * 40,
               "status": "completed", "conclusion": "success"}
        jobs = {"jobs": [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in REQUIRED_JOBS.values()
        ]}
        payloads = [run, jobs]

        def opener(request, timeout):
            return io.BytesIO(json.dumps(payloads.pop(0)).encode())

        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "ci-verification.json"
            with self.assertRaisesRegex(ValueError, "SHA-256 of the live verification report"):
                verify_pass_ci(self.record, report_path, opener=opener)
            self.assertTrue(report_path.is_file())

    def test_pass_provenance_verifies_sbom_and_requires_pinned_report(self):
        self.test_pass_requires_all_checks_and_evidence()
        sbom = {"bomFormat": "CycloneDX", "specVersion": "1.6", "components": []}
        with tempfile.TemporaryDirectory() as directory:
            sbom_path = Path(directory) / "sbom.json"
            sbom_path.write_text(json.dumps(sbom), encoding="utf-8")
            report = {
                "schema_version": 1, "repository": self.record["build_provenance"]["repository"],
                "workflow": self.record["build_provenance"]["workflow"],
                "run_id": self.record["build_provenance"]["run_id"],
                "source_commit": self.record["source_commit"],
                "image_ref": self.record["build_provenance"]["image_ref"],
                "image_digest": self.record["image_digest"],
                "sbom_sha256": hashlib.sha256(sbom_path.read_bytes()).hexdigest(),
                "provenance_attestation_response_sha256": hashlib.sha256(b"provenance envelope").hexdigest(),
                "sbom_attestation_response_sha256": hashlib.sha256(b"sbom envelope").hexdigest(),
                "verified": True,
            }
            self.record["build_provenance"]["attestation_sha256"] = report["provenance_attestation_response_sha256"]
            self.record["build_provenance"]["sbom_digest"] = "sha256:" + report["sbom_sha256"]
            raw_report = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
            digest = hashlib.sha256(raw_report).hexdigest()
            self.record["checks"]["signed_build_provenance"]["evidence"].extend([
                {"ref": "evidence://release/verified-sbom-envelope", "sha256": report["sbom_attestation_response_sha256"]},
                {"ref": "evidence://release/provenance-verification", "sha256": digest},
            ])
            def fake_verify(**kwargs):
                provenance_out, sbom_out = kwargs["response_paths"]
                provenance_out.write_bytes(b"provenance envelope")
                sbom_out.write_bytes(b"sbom envelope")
                return report

            with patch("validate_record.verify_build_provenance", side_effect=fake_verify):
                output = Path(directory) / "provenance-verification.json"
                provenance_out = Path(directory) / "verified-provenance-envelope.json"
                sbom_out = Path(directory) / "verified-sbom-envelope.json"
                self.assertEqual(
                    verify_pass_provenance(self.record, sbom_path, output, provenance_out, sbom_out), digest
                )
                self.assertEqual(output.read_bytes(), raw_report)
                self.assertEqual(provenance_out.read_bytes(), b"provenance envelope")
                self.assertEqual(sbom_out.read_bytes(), b"sbom envelope")

    def test_pass_provenance_rejects_a_different_attestation_envelope(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            sbom_path = Path(directory) / "sbom.json"
            sbom_path.write_text('{"bomFormat":"CycloneDX"}', encoding="utf-8")
            report = {
                "image_digest": self.record["image_digest"],
                "sbom_sha256": hashlib.sha256(sbom_path.read_bytes()).hexdigest(),
                "provenance_attestation_response_sha256": "0" * 64,
            }
            self.record["build_provenance"]["sbom_digest"] = "sha256:" + report["sbom_sha256"]
            with patch("validate_record.verify_build_provenance", return_value=report):
                with self.assertRaisesRegex(ValueError, "response digest does not match"):
                    verify_pass_provenance(self.record, sbom_path, Path(directory) / "out.json", Path(directory) / "provenance.json", Path(directory) / "sbom-response.json")

    def test_pass_provenance_requires_a_governed_sbom_envelope_pin(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            sbom_path = Path(directory) / "sbom.json"
            sbom_path.write_text('{"bomFormat":"CycloneDX"}', encoding="utf-8")
            report = {
                "image_digest": self.record["image_digest"],
                "sbom_sha256": hashlib.sha256(sbom_path.read_bytes()).hexdigest(),
                "provenance_attestation_response_sha256": "e" * 64,
                "sbom_attestation_response_sha256": "d" * 64,
            }
            self.record["build_provenance"]["sbom_digest"] = "sha256:" + report["sbom_sha256"]
            with patch("validate_record.verify_build_provenance", return_value=report):
                with self.assertRaisesRegex(ValueError, "must pin the verified SBOM envelope"):
                    verify_pass_provenance(
                        self.record, sbom_path, Path(directory) / "out.json",
                        Path(directory) / "provenance.json", Path(directory) / "sbom-response.json",
                    )

    def test_pass_provenance_report_refuses_to_overwrite(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            sbom_path = Path(directory) / "sbom.json"
            sbom_path.write_text('{"bomFormat":"CycloneDX"}', encoding="utf-8")
            report = {
                "image_digest": self.record["image_digest"],
                "sbom_sha256": hashlib.sha256(sbom_path.read_bytes()).hexdigest(),
                "provenance_attestation_response_sha256": "e" * 64,
                "sbom_attestation_response_sha256": "d" * 64,
            }
            self.record["build_provenance"]["sbom_digest"] = "sha256:" + report["sbom_sha256"]
            self.record["checks"]["signed_build_provenance"]["evidence"].append(
                {"ref": "evidence://release/sbom-envelope", "sha256": "d" * 64}
            )
            raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
            digest = hashlib.sha256(raw).hexdigest()
            self.record["checks"]["signed_build_provenance"]["evidence"].append(
                {"ref": "evidence://release/provenance-verification", "sha256": digest}
            )
            output = Path(directory) / "out.json"
            output.write_bytes(b"preserve me")
            with patch("validate_record.verify_build_provenance", return_value=report):
                with self.assertRaisesRegex(ValueError, "must not overwrite"):
                    verify_pass_provenance(self.record, sbom_path, output, Path(directory) / "provenance.json", Path(directory) / "sbom-response.json")
            self.assertEqual(output.read_bytes(), b"preserve me")

    def test_pass_provenance_rejects_changed_sbom_and_unpinned_report(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            sbom_path = Path(directory) / "sbom.json"
            sbom_path.write_text('{"bomFormat":"CycloneDX"}', encoding="utf-8")
            report = {"image_digest": self.record["image_digest"], "sbom_sha256": "0" * 64}
            with patch("validate_record.verify_build_provenance", return_value=report):
                with self.assertRaisesRegex(ValueError, "SBOM bytes do not match"):
                    verify_pass_provenance(self.record, sbom_path, Path(directory) / "out.json", Path(directory) / "provenance.json", Path(directory) / "sbom-response.json")

    def test_pass_cli_requires_live_ci_report_output(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            record_path = Path(directory) / "record.json"
            record_path.write_text(json.dumps(self.record), encoding="utf-8")
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main([str(record_path)])
        self.assertEqual(result, 1)
        self.assertIn("--ci-report-out is required", error.getvalue())

    def runtime_report_bytes(self):
        return json.dumps({
            "schema_version": 1, "container_id": "container-123",
            "container_name": "/worldos-api", "image_ref": self.record["build_provenance"]["image_ref"],
            "image_digest": self.record["image_digest"],
            "image_config_id": "sha256:" + "c" * 64,
            "source_commit": self.record["source_commit"],
            "observed_at_utc": "2026-12-05T00:00:00Z", "verified": True,
            "verification_scope": "local Docker inspection; operator supplied and not remotely authenticated",
        }, sort_keys=True, indent=2).encode() + b"\n"

    def test_runtime_report_bytes_and_fields_are_verified(self):
        self.test_pass_requires_all_checks_and_evidence()
        raw = self.runtime_report_bytes()
        self.record["runtime_image"]["report_sha256"] = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "running-image.json"
            report.write_bytes(raw)
            self.assertEqual(verify_runtime_report(self.record, report), self.record["runtime_image"]["report_sha256"])

    def test_runtime_report_rejects_changed_bytes_and_mismatched_binding(self):
        self.test_pass_requires_all_checks_and_evidence()
        raw = self.runtime_report_bytes()
        self.record["runtime_image"]["report_sha256"] = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "running-image.json"
            report.write_bytes(raw + b" ")
            with self.assertRaisesRegex(ValueError, "bytes do not match"):
                verify_runtime_report(self.record, report)
            data = json.loads(raw)
            data["image_digest"] = "sha256:" + "d" * 64
            report.write_text(json.dumps(data), encoding="utf-8")
            self.record["runtime_image"]["report_sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, "does not match image_digest"):
                verify_runtime_report(self.record, report)

    def test_pass_cli_requires_verified_attestation_envelope_outputs(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            record_path = Path(directory) / "record.json"
            record_path.write_text(json.dumps(self.record), encoding="utf-8")
            args = [str(record_path)]
            for flag, filename in (
                ("--ci-report-out", "ci.json"), ("--runtime-report", "runtime.json"),
                ("--sbom", "sbom.json"), ("--provenance-report-out", "provenance-report.json"),
                ("--sbom-response-out", "sbom-envelope.json"),
                ("--recovery-record", "recovery.json"),
                ("--recovery-evidence-root", "recovery-evidence"),
                ("--recovery-report-out", "recovery-report.json"),
                ("--recovery-signature", "recovery.json.sig"),
                ("--recovery-allowed-signers", "allowed_signers"),
                ("--recovery-principal", "recovery-operator"),
                ("--production-config-report", "production-config.json"),
                ("--production-config-report-out", "production-config-verification.json"),
            ):
                args.extend([flag, str(Path(directory) / filename)])
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main(args)
        self.assertEqual(result, 1)
        self.assertIn("--provenance-response-out is required", error.getvalue())

    def test_pass_recovery_report_must_be_pinned_and_is_written_once(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recovery = root / "recovery.json"
            evidence_root = root / "evidence"
            output = root / "recovery-report.json"
            signature = root / "recovery.json.sig"
            allowed_signers = root / "allowed_signers"
            recovery.write_text(json.dumps({"review": {
                "independent_reviewer_principal": "recovery-operator"
            }}), encoding="utf-8")
            evidence_root.mkdir()
            signature.write_text("mock signature", encoding="utf-8")
            allowed_signers.write_text("recovery-operator ssh-ed25519 AAAA\n", encoding="utf-8")
            verified = {"schema_version": 1, "record_id": "restore-001", "decision": "PASS",
                        "checks_valid": True, "evidence_files_verified": 8, "evidence_bytes_verified": 8,
                        "assertions_authenticated": False,
                        "scope": "record structure, staged evidence bytes, and declared thresholds only; deployment facts and reviewer qualification are not authenticated"}
            verified["record_sha256"] = hashlib.sha256(recovery.read_bytes()).hexdigest()
            verified["signature_verified"] = True
            verified["signer_principal"] = "recovery-operator"
            fake = type("Result", (), {"returncode": 0, "stdout": json.dumps({
                key: value for key, value in verified.items() if key != "verification_scope"
            }), "stderr": ""})()
            with patch("validate_record.subprocess.run", return_value=fake):
                with self.assertRaisesRegex(ValueError, "must pin the live verification report") as caught:
                    verify_pass_recovery(self.record, recovery, evidence_root, output,
                                         signature, allowed_signers, "recovery-operator")
                digest = caught.exception.args[0].rsplit(" ", 1)[-1]
                self.record["checks"]["database_recovery"]["evidence"] = [{"ref": "evidence://recovery/verification", "sha256": digest}]
                self.assertEqual(verify_pass_recovery(self.record, recovery, evidence_root, output,
                                                      signature, allowed_signers, "recovery-operator"), digest)
            expected_report = json.loads(output.read_text())
            self.assertFalse(expected_report["assertions_authenticated"])
            self.assertIn("not authenticated", expected_report["verification_scope"])
            with self.assertRaisesRegex(ValueError, "must match the claimed independent reviewer"):
                verify_pass_recovery(self.record, recovery, evidence_root, root / "mismatched-principal.json",
                                     signature, allowed_signers, "different-operator")
            with patch("validate_record.subprocess.run", return_value=fake), self.assertRaisesRegex(ValueError, "must not overwrite"):
                verify_pass_recovery(self.record, recovery, evidence_root, output,
                                     signature, allowed_signers, "recovery-operator")

    def test_production_config_report_is_validated_and_digest_pinned(self):
        image_names = ("api", "postgres", "prometheus", "alertmanager")
        secret_names = ("api_token", "metrics_token", "postgres_password", "reviewer_oidc_client_secret",
                        "alertmanager_config", "alertmanager_webhook_url", "alertmanager_webhook_token")
        report = {
            "schema_version": 2, "decision": "PASS", "checked_at": "2026-12-05T00:00:00Z",
            "scope": "local secret and endpoint configuration, Docker network existence, resolved Compose topology, and configured local Prometheus retention; does not verify image signatures, Docker host identity, OIDC provider behavior, off-host retention, or destination allowlists",
            "images": {name: {"reference": f"registry.example/{name}@sha256:{'a' * 64}", "digest_pinned": True} for name in image_names},
            "secret_files": {name: {"permission_check": "PASS", "file_mode": "0644"} for name in secret_names},
            "reviewer_oidc": {"issuer_https": True, "introspection_https": True},
            "metrics_retention": {"status": "CONFIGURED_UNVERIFIED", "prometheus_retention_time": "30d",
                                  "storage": "named_local_volume", "off_host_retention": "UNKNOWN"},
            "browser_origin_count": 1, "egress_networks": [{"exists": True, "internal": False} for _ in range(2)],
            "resolved_compose_model": {"sha256": "b" * 64, "security_topology_checked": True},
            "destination_allowlists": "UNKNOWN",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report_path = root / "production-config.json"
            output_path = root / "verification.json"
            raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
            report_path.write_bytes(raw)
            summary = {
                "schema_version": 2, "decision": "PASS", "production_config_report_sha256": hashlib.sha256(raw).hexdigest(),
                "scope": "validated redacted local production preflight report; host identity, provider behavior, image signatures, off-host telemetry retention, and destination allowlists are not authenticated",
                "destination_allowlists": "UNKNOWN", "digest_pinned_images": 4,
                "protected_secret_files": 7, "https_browser_origins": 1, "external_egress_networks": 2,
                "resolved_compose_model_sha256": "b" * 64,
                "prometheus_retention_time": "30d", "off_host_telemetry_retention": "UNKNOWN",
            }
            digest = hashlib.sha256((json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
            self.record["checks"]["production_identity_and_worker_security"]["evidence"] = [
                {"ref": "evidence://release/production-config-verification", "sha256": digest}
            ]
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://release/production-config-report", "sha256": hashlib.sha256(raw).hexdigest()}
            ]
            self.assertEqual(verify_production_config_report(self.record, report_path, output_path), digest)
            self.assertEqual(json.loads(output_path.read_text()), summary)
            bad_retention = {**report, "metrics_retention": {**report["metrics_retention"], "prometheus_retention_time": "14d"}}
            report_path.write_text(json.dumps(bad_retention), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "at least 15d"):
                verify_production_config_report(self.record, report_path, root / "invalid-retention.json")
            report_path.write_bytes(raw)
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = []
            with self.assertRaisesRegex(ValueError, "must pin the exact production config report"):
                verify_production_config_report(self.record, report_path, root / "unpinned-telemetry.json")
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://release/production-config-report", "sha256": hashlib.sha256(raw).hexdigest()}
            ]
            report["destination_allowlists"] = "PASS"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "preserve destination allowlists"):
                verify_production_config_report(self.record, report_path, root / "invalid-summary.json")
            report["destination_allowlists"] = "UNKNOWN"
            report["secret_files"]["api_token"]["file_mode"] = "0666"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "protected secret files"):
                verify_production_config_report(self.record, report_path, root / "invalid-mode-summary.json")

    def test_production_config_schema_three_binds_worker_tls_preflight(self):
        image_names = ("api", "postgres", "prometheus", "alertmanager")
        secret_names = ("api_token", "metrics_token", "postgres_password", "reviewer_oidc_client_secret",
                        "alertmanager_config", "alertmanager_webhook_url", "alertmanager_webhook_token")
        report = {
            "schema_version": 3, "decision": "PASS", "checked_at": "2026-12-05T00:00:00Z",
            "scope": PRODUCTION_CONFIG_SCOPE,
            "images": {name: {"reference": f"registry.example/{name}@sha256:{'a' * 64}", "digest_pinned": True} for name in image_names},
            "secret_files": {name: {"permission_check": "PASS", "file_mode": "0644"} for name in secret_names},
            "worker_tls": {"minimum_certificate_validity_seconds": 604800, "certificate_profile_check": "PASS"},
            "reviewer_oidc": {"issuer_https": True, "introspection_https": True},
            "metrics_retention": {"status": "CONFIGURED_UNVERIFIED", "prometheus_retention_time": "30d",
                                  "storage": "named_local_volume", "off_host_retention": "UNKNOWN"},
            "browser_origin_count": 1, "egress_networks": [{"exists": True, "internal": False} for _ in range(2)],
            "resolved_compose_model": {"sha256": "b" * 64, "security_topology_checked": True},
            "destination_allowlists": "UNKNOWN",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report_path = root / "production-config-v3.json"
            output_path = root / "verification-v3.json"
            raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
            report_path.write_bytes(raw)
            summary = {
                "schema_version": 3, "decision": "PASS", "production_config_report_sha256": hashlib.sha256(raw).hexdigest(),
                "scope": "validated redacted local production preflight report; host identity, provider behavior, image signatures, off-host telemetry retention, and destination allowlists are not authenticated",
                "destination_allowlists": "UNKNOWN", "digest_pinned_images": 4,
                "protected_secret_files": 7, "https_browser_origins": 1, "external_egress_networks": 2,
                "resolved_compose_model_sha256": "b" * 64,
                "prometheus_retention_time": "30d", "off_host_telemetry_retention": "UNKNOWN",
                "worker_tls": report["worker_tls"],
            }
            summary_digest = hashlib.sha256((json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
            self.record["checks"]["production_identity_and_worker_security"]["evidence"] = [
                {"ref": "evidence://release/production-config-v3-summary", "sha256": summary_digest}
            ]
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://release/production-config-v3", "sha256": hashlib.sha256(raw).hexdigest()}
            ]
            self.assertEqual(verify_production_config_report(self.record, report_path, output_path), summary_digest)
            self.assertEqual(json.loads(output_path.read_text()), summary)
            invalid = {**report, "worker_tls": {"minimum_certificate_validity_seconds": 3600,
                                                 "certificate_profile_check": "UNKNOWN"}}
            report_path.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "worker TLS profile check must PASS"):
                verify_production_config_report(self.record, report_path, root / "invalid-worker-tls.json")

    def test_production_config_schema_seven_binds_frontend_and_preserves_legacy(self):
        image_names = ("api", "frontend", "postgres", "prometheus", "alertmanager")
        secret_names = ("api_token", "metrics_token", "postgres_password", "reviewer_oidc_client_secret",
                        "alertmanager_config", "alertmanager_webhook_url", "alertmanager_webhook_token")
        repository_root = Path(__file__).resolve().parents[2]
        monitoring = {
            "configuration_status": "CONFIGURED_UNVERIFIED",
            "runtime_state": "UNKNOWN",
            **{
                field: hashlib.sha256((repository_root / source).read_bytes()).hexdigest()
                for field, source in WORKER_TLS_MONITORING_SOURCES.items()
            },
            "monitored_bundles": WORKER_TLS_MONITORED_BUNDLES,
            "alert_names": WORKER_TLS_ALERT_NAMES,
        }
        alertmanager_policy = {
            "configuration_status": "CONFIGURED_UNVERIFIED",
            "runtime_state": "UNKNOWN",
            **{
                field: hashlib.sha256((repository_root / source).read_bytes()).hexdigest()
                for field, source in ALERTMANAGER_POLICY_SOURCES.items()
            },
            "reference_receiver": ALERTMANAGER_REFERENCE_RECEIVER,
            "acceptance_delivery": "SYNTHETIC_TEST_RECEIVER",
            "allowlist_status": ALERTMANAGER_ALLOWLIST_STATUS,
            "allowlisted_host_count": 2,
            "normalized_allowlist_sha256": "c" * 64,
            "destination_state": "UNKNOWN",
        }
        report = {
            "schema_version": 7, "decision": "PASS", "checked_at": "2026-12-05T00:00:00Z",
            "scope": PRODUCTION_CONFIG_SCOPE,
            "images": {name: {"reference": f"registry.example/{name}@sha256:{'a' * 64}", "digest_pinned": True} for name in image_names},
            "secret_files": {name: {"permission_check": "PASS", "file_mode": "0644"} for name in secret_names},
            "worker_tls": {"minimum_certificate_validity_seconds": 604800, "certificate_profile_check": "PASS"},
            "worker_tls_monitoring": monitoring,
            "alertmanager_policy": alertmanager_policy,
            "reviewer_oidc": {"issuer_https": True, "introspection_https": True},
            "metrics_retention": {"status": "CONFIGURED_UNVERIFIED", "prometheus_retention_time": "30d",
                                  "storage": "named_local_volume", "off_host_retention": "UNKNOWN"},
            "browser_origin_count": 1, "external_networks": [{"exists": True, "internal": False} for _ in range(3)],
            "resolved_compose_model": {"sha256": "b" * 64, "security_topology_checked": True},
            "destination_allowlists": "UNKNOWN",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report_path, output_path = root / "production-config-v6.json", root / "verification-v6.json"
            raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
            report_path.write_bytes(raw)
            summary = {
                "schema_version": 7, "decision": "PASS", "production_config_report_sha256": hashlib.sha256(raw).hexdigest(),
                "scope": "validated redacted local production preflight report; host identity, provider behavior, image signatures, off-host telemetry retention, and destination allowlists are not authenticated",
                "destination_allowlists": "UNKNOWN", "digest_pinned_images": 5, "protected_secret_files": 7,
                "https_browser_origins": 1, "external_egress_networks": 3,
                "resolved_compose_model_sha256": "b" * 64, "prometheus_retention_time": "30d",
                "off_host_telemetry_retention": "UNKNOWN", "worker_tls": report["worker_tls"],
                "worker_tls_monitoring": monitoring,
                "alertmanager_policy": alertmanager_policy,
            }
            summary_digest = hashlib.sha256((json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
            self.record["checks"]["production_identity_and_worker_security"]["evidence"] = [
                {"ref": "evidence://release/production-config-v6-summary", "sha256": summary_digest}
            ]
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://release/production-config-v6", "sha256": hashlib.sha256(raw).hexdigest()}
            ]
            self.assertEqual(verify_production_config_report(self.record, report_path, output_path), summary_digest)
            self.assertEqual(json.loads(output_path.read_text()), summary)
            legacy_v5 = {
                **report,
                "schema_version": 5,
                "alertmanager_policy": {
                    field: value for field, value in alertmanager_policy.items()
                    if field not in {"allowlist_status", "allowlisted_host_count", "normalized_allowlist_sha256"}
                },
            }
            legacy_v5["egress_networks"] = [{"exists": True, "internal": False} for _ in range(2)]
            del legacy_v5["external_networks"]
            legacy_v5["images"] = dict(report["images"])
            del legacy_v5["images"]["frontend"]
            legacy_v5_raw = (json.dumps(legacy_v5, sort_keys=True, indent=2) + "\n").encode()
            report_path.write_bytes(legacy_v5_raw)
            legacy_v5_summary = {
                **summary,
                "schema_version": 5,
                "digest_pinned_images": 4,
                "external_egress_networks": 2,
                "production_config_report_sha256": hashlib.sha256(legacy_v5_raw).hexdigest(),
                "alertmanager_policy": legacy_v5["alertmanager_policy"],
            }
            legacy_v5_digest = hashlib.sha256(
                (json.dumps(legacy_v5_summary, sort_keys=True, indent=2) + "\n").encode()
            ).hexdigest()
            self.record["checks"]["production_identity_and_worker_security"]["evidence"] = [
                {"ref": "evidence://release/production-config-v5-summary", "sha256": legacy_v5_digest}
            ]
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://release/production-config-v5", "sha256": hashlib.sha256(legacy_v5_raw).hexdigest()}
            ]
            self.assertEqual(
                verify_production_config_report(self.record, report_path, root / "verification-v5.json"),
                legacy_v5_digest,
            )
            legacy_v4 = {**legacy_v5, "schema_version": 4}
            del legacy_v4["alertmanager_policy"]
            legacy_raw = (json.dumps(legacy_v4, sort_keys=True, indent=2) + "\n").encode()
            report_path.write_bytes(legacy_raw)
            legacy_summary = {
                **summary,
                "schema_version": 4,
                "production_config_report_sha256": hashlib.sha256(legacy_raw).hexdigest(),
                "digest_pinned_images": 4,
                "external_egress_networks": 2,
            }
            del legacy_summary["alertmanager_policy"]
            legacy_digest = hashlib.sha256(
                (json.dumps(legacy_summary, sort_keys=True, indent=2) + "\n").encode()
            ).hexdigest()
            self.record["checks"]["production_identity_and_worker_security"]["evidence"] = [
                {"ref": "evidence://release/production-config-v4-summary", "sha256": legacy_digest}
            ]
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://release/production-config-v4", "sha256": hashlib.sha256(legacy_raw).hexdigest()}
            ]
            legacy_output = root / "verification-v4.json"
            self.assertEqual(
                verify_production_config_report(self.record, report_path, legacy_output), legacy_digest
            )
            self.assertEqual(json.loads(legacy_output.read_text()), legacy_summary)
            report_path.write_bytes(raw)
            disabled_report = {
                **report,
                "schema_version": 4,
                "worker_tls": {"minimum_certificate_validity_seconds": None, "certificate_profile_check": "NOT_CONFIGURED"},
                "worker_tls_monitoring": {**monitoring, "configuration_status": "NOT_CONFIGURED"},
            }
            del disabled_report["alertmanager_policy"]
            disabled_report["egress_networks"] = [{"exists": True, "internal": False} for _ in range(2)]
            del disabled_report["external_networks"]
            del disabled_report["images"]["frontend"]
            disabled_raw = (json.dumps(disabled_report, sort_keys=True, indent=2) + "\n").encode()
            report_path.write_bytes(disabled_raw)
            disabled_summary = {
                **summary,
                "schema_version": 4,
                "production_config_report_sha256": hashlib.sha256(disabled_raw).hexdigest(),
                "worker_tls": disabled_report["worker_tls"],
                "worker_tls_monitoring": disabled_report["worker_tls_monitoring"],
                "digest_pinned_images": 4,
                "external_egress_networks": 2,
            }
            del disabled_summary["alertmanager_policy"]
            disabled_digest = hashlib.sha256(
                (json.dumps(disabled_summary, sort_keys=True, indent=2) + "\n").encode()
            ).hexdigest()
            self.record["checks"]["production_identity_and_worker_security"]["evidence"] = [
                {"ref": "evidence://release/production-config-v4-disabled-summary", "sha256": disabled_digest}
            ]
            self.record["checks"]["private_telemetry_and_alerting"]["evidence"] = [
                {"ref": "evidence://release/production-config-v4-disabled", "sha256": hashlib.sha256(disabled_raw).hexdigest()}
            ]
            self.assertEqual(
                verify_production_config_report(self.record, report_path, root / "verification-v5-disabled.json"),
                disabled_digest,
            )
            invalid = {**report, "worker_tls_monitoring": {**monitoring, "monitor_source_sha256": "0" * 64}}
            report_path.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "monitor_source_sha256 does not match this source"):
                verify_production_config_report(self.record, report_path, root / "invalid-monitor-source.json")
            invalid = {**report, "alertmanager_policy": {**alertmanager_policy, "reference_config_sha256": "0" * 64}}
            report_path.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "reference_config_sha256 does not match this source"):
                verify_production_config_report(self.record, report_path, root / "invalid-alertmanager-source.json")

    def test_pass_cli_requires_runtime_report(self):
        self.test_pass_requires_all_checks_and_evidence()
        with tempfile.TemporaryDirectory() as directory:
            record_path = Path(directory) / "record.json"
            record_path.write_text(json.dumps(self.record), encoding="utf-8")
            error = io.StringIO()
            with redirect_stderr(error):
                result = validate_record_main([str(record_path), "--ci-report-out", str(Path(directory) / "ci.json")])
        self.assertEqual(result, 1)
        self.assertIn("--runtime-report is required", error.getvalue())


if __name__ == "__main__":
    unittest.main()
