import hashlib
import json
import shutil
import subprocess
import sys
import unittest
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_acceptance_record import (
    CHECK_IDS, _read_bounded_regular_file, _read_record, validate_record,
    verify_review_assertion,
)


class AcceptanceRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "gateway.txt").write_text("synthetic operator evidence\n", encoding="utf-8")
        self.digest = hashlib.sha256((self.root / "gateway.txt").read_bytes()).hexdigest()

    def record(self):
        record = json.loads(Path(__file__).with_name("acceptance-record.template.json").read_text())
        record["record_id"] = "mesh-acceptance-001"
        for check_id in CHECK_IDS:
            record["checks"][check_id] = {
                "status": "PASS",
                "evidence": [{"path": "gateway.txt", "sha256": self.digest}],
            }
        record["decision"] = "READY_FOR_INDEPENDENT_REVIEW"
        record["scope"] = {
            "window_start_utc": "2026-01-01T00:00:00Z",
            "window_end_utc": "2026-01-01T01:00:00Z",
            "gateway_deployment_ref": "deployment-ref",
            "gateway_config_sha256": "a" * 64,
            "load_profile_ref": "load-profile-ref",
            "workers": [
                {"worker_id": "edge-a", "deployment_ref": "deployment-a",
                 "host_owner_ref": "owner-a", "network_path_ref": "path-a",
                 "adapter": "probe-adapter", "revision": "r1", "hardware": "edge",
                 "operations": ["probe"]},
                {"worker_id": "edge-b", "deployment_ref": "deployment-b",
                 "host_owner_ref": "owner-b", "network_path_ref": "path-b",
                 "adapter": "probe-adapter", "revision": "r1", "hardware": "edge",
                 "operations": ["probe"]},
            ],
        }
        return record

    def test_cli_report_is_private_deterministic_and_never_overwritten(self):
        template = Path(__file__).with_name("acceptance-record.template.json")
        record_path = self.root / "template.json"
        record = json.loads(template.read_text())
        record["record_id"] = "mesh-template-001"
        record_path.write_text(json.dumps(record), encoding="utf-8")
        verifier = Path(__file__).with_name("verify_acceptance_record.py")
        outputs = [self.root / "report-one.json", self.root / "report-two.json"]
        result_hashes = []
        for output in outputs:
            result = subprocess.run(
                [sys.executable, str(verifier), str(record_path), "--evidence-root", str(self.root),
                 "--report-out", str(output)],
                check=True, capture_output=True, text=True, timeout=30,
            )
            summary = json.loads(result.stdout)
            report_hash = hashlib.sha256(output.read_bytes()).hexdigest()
            report = json.loads(output.read_bytes())
            self.assertEqual(summary["report_sha256"], report_hash)
            self.assertEqual(report["record_sha256"], hashlib.sha256(record_path.read_bytes()).hexdigest())
            self.assertEqual(report["verifier_sha256"], hashlib.sha256(verifier.read_bytes()).hexdigest())
            result_hashes.append(summary["report_sha256"])
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(result_hashes[0], result_hashes[1])
        original = outputs[0].read_bytes()
        refused = subprocess.run(
            [sys.executable, str(verifier), str(record_path), "--evidence-root", str(self.root),
             "--report-out", str(outputs[0])],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(refused.returncode, 2)
        self.assertIn("refusing overwrite", refused.stderr)
        self.assertEqual(outputs[0].read_bytes(), original)

    def test_template_is_not_run_and_preserves_unverified_boundary(self):
        template = json.loads(Path(__file__).with_name("acceptance-record.template.json").read_text())
        template["record_id"] = "mesh-template-001"
        report = validate_record(template, self.root)
        self.assertEqual(report["decision"], "NOT_RUN")
        self.assertFalse(report["assertions_authenticated"])
        self.assertEqual(report["operator_facts_status"], "OPERATOR_REPORTED_UNVERIFIED")

    def test_complete_packet_is_ready_for_review_but_not_a_pass(self):
        report = validate_record(self.record(), self.root)
        self.assertEqual(report["decision"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertEqual(report["review_status"], "NOT_RUN")
        self.assertFalse(report["assertions_authenticated"])
        self.assertEqual(len(report["verified_evidence_files"]), len(CHECK_IDS))

    def test_evidence_byte_change_is_rejected(self):
        record = self.record()
        (self.root / "gateway.txt").write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            validate_record(record, self.root)

    def test_unsafe_evidence_paths_are_rejected(self):
        for path in ("../outside.txt", "/etc/passwd", "bad\\path"):
            with self.subTest(path=path):
                record = self.record()
                record["checks"][CHECK_IDS[0]]["evidence"][0]["path"] = path
                with self.assertRaisesRegex(ValueError, "evidence file invalid"):
                    validate_record(record, self.root)

    def test_symlink_evidence_is_rejected(self):
        record = self.record()
        link = self.root / "linked.txt"
        link.symlink_to(self.root / "gateway.txt")
        record["checks"][CHECK_IDS[0]]["evidence"][0]["path"] = link.name
        with self.assertRaisesRegex(ValueError, "symlinks"):
            validate_record(record, self.root)

    def test_directory_cannot_be_hashed_as_evidence(self):
        record = self.record()
        (self.root / "evidence-dir").mkdir()
        record["checks"][CHECK_IDS[0]]["evidence"][0]["path"] = "evidence-dir"
        with self.assertRaisesRegex(ValueError, "regular file"):
            validate_record(record, self.root)

    def test_two_worker_claims_with_same_owner_are_not_review_ready(self):
        record = self.record()
        record["scope"]["workers"][1]["host_owner_ref"] = "owner-a"
        with self.assertRaisesRegex(ValueError, "distinct reported host-owner"):
            validate_record(record, self.root)

    def test_review_readiness_requires_independent_deployments_and_paths(self):
        mutations = (
            ("deployment_ref", "deployment-a", "distinct reported worker deployments"),
            ("network_path_ref", "path-a", "distinct reported worker network paths"),
            ("deployment_ref", "gateway-deployment", "distinct from the gateway deployment"),
        )
        for field, value, message in mutations:
            with self.subTest(field=field, value=value):
                record = self.record()
                if value == "gateway-deployment":
                    record["scope"]["gateway_deployment_ref"] = record["scope"]["workers"][0]["deployment_ref"]
                else:
                    record["scope"]["workers"][1][field] = value
                with self.assertRaisesRegex(ValueError, message):
                    validate_record(record, self.root)

    def test_failures_derive_hold_and_incomplete_stays_not_run(self):
        record = self.record()
        record["checks"]["fault_recovery"] = {"status": "FAIL", "evidence": []}
        record["decision"] = "HOLD"
        self.assertEqual(validate_record(record, self.root)["decision"], "HOLD")
        record["checks"]["fault_recovery"] = {"status": "UNKNOWN", "evidence": []}
        record["decision"] = "NOT_RUN"
        self.assertEqual(validate_record(record, self.root)["decision"], "NOT_RUN")

    def test_malformed_decision_and_status_do_not_crash(self):
        record = self.record()
        record["decision"] = []
        with self.assertRaisesRegex(ValueError, "decision is invalid"):
            validate_record(record, self.root)
        record = self.record()
        record["checks"][CHECK_IDS[0]]["status"] = []
        with self.assertRaisesRegex(ValueError, "status is invalid"):
            validate_record(record, self.root)
        record = self.record()
        record["review"]["review_status"] = []
        with self.assertRaisesRegex(ValueError, "review_status must remain"):
            validate_record(record, self.root)

    def test_duplicate_record_keys_are_rejected(self):
        path = self.root / "record.json"
        path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            _read_record(path)

    def test_bounded_inputs_reject_symlinks_nonfiles_and_oversize_bytes(self):
        link = self.root / "linked-input.json"
        link.symlink_to(self.root / "gateway.txt")
        with self.assertRaisesRegex(ValueError, "regular non-symlink file"):
            _read_bounded_regular_file(link, "review assertion", 100)
        with self.assertRaisesRegex(ValueError, "regular non-symlink file"):
            _read_bounded_regular_file(self.root, "review assertion", 100)
        with self.assertRaisesRegex(ValueError, "exceeds the 4 byte limit"):
            _read_bounded_regular_file(self.root / "gateway.txt", "review assertion", 4)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_cli_verifies_signed_review_assertion_bound_to_exact_packet(self):
        record = self.record()
        record["review"].update({
            "operator_principal": "mesh-operator",
            "independent_reviewer_principal": "mesh-independent-reviewer",
        })
        packet_bytes = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        packet_path = self.root / "acceptance-record.json"
        packet_path.write_bytes(packet_bytes)
        signing_key = self.root / "review-key"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(signing_key)],
            check=True, capture_output=True, timeout=30,
        )
        key_type, key_data, *_ = Path(f"{signing_key}.pub").read_text().split()
        principal = "mesh-independent-reviewer"
        allowed_signers = self.root / "allowed_signers"
        allowed_signers.write_text(
            f'{principal} namespaces="worldos-worker-mesh-review-v1" {key_type} {key_data}\n',
            encoding="utf-8",
        )
        assertion = {
            "schema_version": 1,
            "packet_sha256": hashlib.sha256(packet_bytes).hexdigest(),
            "reviewer_principal": principal,
            "reviewed_utc": "2026-01-01T02:00:00Z",
            "outcome": "ACCEPT",
        }
        assertion_bytes = json.dumps(assertion, sort_keys=True, separators=(",", ":")).encode()
        assertion_path = self.root / "review-assertion.json"
        assertion_path.write_bytes(assertion_bytes)
        subprocess.run(
            ["ssh-keygen", "-Y", "sign", "-f", str(signing_key),
             "-n", "worldos-worker-mesh-review-v1", str(assertion_path)],
            check=True, capture_output=True, timeout=30,
        )
        verifier = Path(__file__).with_name("verify_acceptance_record.py")
        result = subprocess.run(
            [sys.executable, str(verifier), str(packet_path), "--evidence-root", str(self.root),
             "--review-assertion", str(assertion_path), "--review-signature",
             f"{assertion_path}.sig", "--allowed-signers", str(allowed_signers),
             "--allowed-signers-sha256", hashlib.sha256(allowed_signers.read_bytes()).hexdigest()],
            check=True, capture_output=True, text=True, timeout=30,
        )
        report = json.loads(result.stdout)
        self.assertTrue(report["review_signature_verified"])
        self.assertEqual(report["record_sha256"], hashlib.sha256(packet_bytes).hexdigest())
        self.assertEqual(report["review_assertion_sha256"], hashlib.sha256(assertion_bytes).hexdigest())
        self.assertEqual(report["review_signature_sha256"], hashlib.sha256(Path(f"{assertion_path}.sig").read_bytes()).hexdigest())
        self.assertEqual(report["allowed_signers_sha256"], hashlib.sha256(allowed_signers.read_bytes()).hexdigest())
        self.assertEqual(report["review_asserted_outcome"], "ACCEPT")
        self.assertTrue(report["reviewer_principal_differs_from_operator_claim"])
        self.assertFalse(report["reviewer_identity_qualified"])
        self.assertFalse(report["acceptance_decision_issued"])
        self.assertFalse(report["assertions_authenticated"])
        self_review = {**assertion, "reviewer_principal": "mesh-operator"}
        self_review_path = self.root / "self-review-assertion.json"
        self_review_path.write_text(json.dumps(self_review, sort_keys=True, separators=(",", ":")))
        self_review_result = subprocess.run(
            [sys.executable, str(verifier), str(packet_path), "--evidence-root", str(self.root),
             "--review-assertion", str(self_review_path), "--review-signature",
             f"{assertion_path}.sig", "--allowed-signers", str(allowed_signers),
             "--allowed-signers-sha256", hashlib.sha256(allowed_signers.read_bytes()).hexdigest()],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(self_review_result.returncode, 2)
        self.assertIn("must differ from the packet operator_principal", self_review_result.stderr)
        mismatched_reviewer = {**assertion, "reviewer_principal": "other-reviewer"}
        mismatch_path = self.root / "mismatched-reviewer-assertion.json"
        mismatch_path.write_text(json.dumps(mismatched_reviewer, sort_keys=True, separators=(",", ":")))
        mismatch_result = subprocess.run(
            [sys.executable, str(verifier), str(packet_path), "--evidence-root", str(self.root),
             "--review-assertion", str(mismatch_path), "--review-signature",
             f"{assertion_path}.sig", "--allowed-signers", str(allowed_signers),
             "--allowed-signers-sha256", hashlib.sha256(allowed_signers.read_bytes()).hexdigest()],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(mismatch_result.returncode, 2)
        self.assertIn("does not match the packet's reported independent reviewer", mismatch_result.stderr)
        bad_allowlist_pin = subprocess.run(
            [sys.executable, str(verifier), str(packet_path), "--evidence-root", str(self.root),
             "--review-assertion", str(assertion_path), "--review-signature",
             f"{assertion_path}.sig", "--allowed-signers", str(allowed_signers),
             "--allowed-signers-sha256", "0" * 64],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(bad_allowlist_pin.returncode, 2)
        self.assertIn("allowed-signers file digest", bad_allowlist_pin.stderr)

        incomplete = json.loads(packet_bytes)
        incomplete["decision"] = "NOT_RUN"
        incomplete["checks"][CHECK_IDS[0]] = {"status": "UNKNOWN", "evidence": []}
        incomplete_bytes = json.dumps(incomplete, sort_keys=True, separators=(",", ":")).encode()
        packet_path.write_bytes(incomplete_bytes)
        assertion["packet_sha256"] = hashlib.sha256(incomplete_bytes).hexdigest()
        assertion_path.write_text(json.dumps(assertion, sort_keys=True, separators=(",", ":")))
        Path(f"{assertion_path}.sig").unlink()
        subprocess.run(
            ["ssh-keygen", "-Y", "sign", "-f", str(signing_key),
             "-n", "worldos-worker-mesh-review-v1", str(assertion_path)],
            check=True, capture_output=True, timeout=30,
        )
        incomplete_accept = subprocess.run(
            [sys.executable, str(verifier), str(packet_path), "--evidence-root", str(self.root),
             "--review-assertion", str(assertion_path), "--review-signature",
             f"{assertion_path}.sig", "--allowed-signers", str(allowed_signers),
             "--allowed-signers-sha256", hashlib.sha256(allowed_signers.read_bytes()).hexdigest()],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(incomplete_accept.returncode, 2)
        self.assertIn("requires a packet ready", incomplete_accept.stderr)

        packet_path.write_bytes(packet_bytes + b" ")
        tampered = subprocess.run(
            [sys.executable, str(verifier), str(packet_path), "--evidence-root", str(self.root),
             "--review-assertion", str(assertion_path), "--review-signature",
             f"{assertion_path}.sig", "--allowed-signers", str(allowed_signers),
             "--allowed-signers-sha256", hashlib.sha256(allowed_signers.read_bytes()).hexdigest()],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(tampered.returncode, 2)
        self.assertIn("not bound to these exact packet bytes", tampered.stderr)

    def test_record_rejects_claimed_review_status_before_review(self):
        record = self.record()
        record["review"].update({
            "review_status": "OPERATOR_REPORTED_UNVERIFIED",
            "operator_principal": "op",
            "independent_reviewer_principal": "reviewer",
            "reviewed_utc": "2026-01-01T02:00:00Z",
        })
        with self.assertRaisesRegex(ValueError, "pre-review packet"):
            validate_record(record, self.root)

    def test_review_assertion_cannot_precede_acceptance_window_end(self):
        record = self.record()
        record["review"]["operator_principal"] = "mesh-operator"
        packet_bytes = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        assertion = {
            "schema_version": 1,
            "packet_sha256": hashlib.sha256(packet_bytes).hexdigest(),
            "reviewer_principal": "mesh-reviewer",
            "reviewed_utc": "2025-12-31T23:59:59Z",
            "outcome": "ACCEPT",
        }
        assertion_bytes = json.dumps(assertion, sort_keys=True, separators=(",", ":")).encode()
        with self.assertRaisesRegex(ValueError, "must not precede the packet's acceptance window end"):
            verify_review_assertion(
                packet_bytes, assertion_bytes, self.root / "signature", self.root / "signers",
                expected_allowed_signers_sha256="0" * 64,
            )


if __name__ == "__main__":
    unittest.main()
