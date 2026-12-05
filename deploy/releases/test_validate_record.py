import json
import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch
from pathlib import Path

from pin_evidence import pin_file
from verify_evidence import verify_pin
from validate_record import (_unique_object, main as validate_record_main, validate_record,
                             verify_pass_ci, verify_runtime_report, verify_pass_provenance,
                             verify_pass_recovery, verify_production_config_report)
from verify_ci import REQUIRED_JOBS, WORKFLOW_NAME, WORKFLOW_PATH, serialize_report, verify_run


TEMPLATE = Path(__file__).with_name("record.template.json")


class ReleaseRecordTests(unittest.TestCase):
    def setUp(self):
        self.record = json.loads(TEMPLATE.read_text(encoding="utf-8"))

    def test_template_is_valid_and_not_run(self):
        self.assertEqual(validate_record(self.record), [])
        self.assertEqual(self.record["schema_version"], 5)
        self.assertEqual(self.record["decision"], "NOT_RUN")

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
            "schema_version": 1, "decision": "PASS", "checked_at": "2026-12-05T00:00:00Z",
            "scope": "local secret and endpoint configuration, Docker network existence, and resolved Compose topology; does not verify image signatures, Docker host identity, OIDC provider behavior, or destination allowlists",
            "images": {name: {"reference": f"registry.example/{name}@sha256:{'a' * 64}", "digest_pinned": True} for name in image_names},
            "secret_files": {name: {"permission_check": "PASS", "file_mode": "0644"} for name in secret_names},
            "reviewer_oidc": {"issuer_https": True, "introspection_https": True},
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
                "schema_version": 1, "decision": "PASS", "production_config_report_sha256": hashlib.sha256(raw).hexdigest(),
                "scope": "validated redacted local production preflight report; host identity, provider behavior, image signatures, and destination allowlists are not authenticated",
                "destination_allowlists": "UNKNOWN", "digest_pinned_images": 4,
                "protected_secret_files": 7, "https_browser_origins": 1, "external_egress_networks": 2,
                "resolved_compose_model_sha256": "b" * 64,
            }
            digest = hashlib.sha256((json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
            self.record["checks"]["production_identity_and_worker_security"]["evidence"] = [
                {"ref": "evidence://release/production-config-verification", "sha256": digest}
            ]
            self.assertEqual(verify_production_config_report(self.record, report_path, output_path), digest)
            self.assertEqual(json.loads(output_path.read_text()), summary)
            report["destination_allowlists"] = "PASS"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "preserve destination allowlists"):
                verify_production_config_report(self.record, report_path, root / "invalid-summary.json")
            report["destination_allowlists"] = "UNKNOWN"
            report["secret_files"]["api_token"]["file_mode"] = "0666"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "protected secret files"):
                verify_production_config_report(self.record, report_path, root / "invalid-mode-summary.json")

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
