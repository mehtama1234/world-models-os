import hashlib
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from verify_alert_delivery import (
    SIGNATURE_NAMESPACE, main, validate_packet, verify_packet,
)


class AlertDeliveryPacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.evidence = self.root / "receipts"
        self.evidence.mkdir()
        self.operator_key = self.root / "operator"
        self.reviewer_key = self.root / "reviewer"
        for key in (self.operator_key, self.reviewer_key):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        self.allowed = self.root / "allowed_signers"
        self.allowed.write_text(
            f"ops {self.operator_key.with_suffix('.pub').read_text().split()[0]} {self.operator_key.with_suffix('.pub').read_text().split()[1]}\n"
            f"reviewer {self.reviewer_key.with_suffix('.pub').read_text().split()[0]} {self.reviewer_key.with_suffix('.pub').read_text().split()[1]}\n"
        )
        self.packet = {
            "schema_version": 1, "record_id": "ALERT-DELIVERY-001", "decision": "PASS",
            "observed_utc": "2026-12-06T12:00:00Z", "environment": "production",
            "deployment": {"deployment_ref": "prod-eu-7", "source_commit": "a" * 40,
                            "image_digest": "sha256:" + "b" * 64,
                            "prometheus_config_sha256": "d" * 64,
                            "alert_rules_sha256": "e" * 64,
                            "alertmanager_config_sha256": "f" * 64,
                            "monitoring_attestation_packet_sha256": "9" * 64},
            "destination": {"destination_ref": "pager://operations/primary",
                            "authorization_policy_ref": "policy://prod/alerts-v3"},
            "retention": {"policy_ref": "policy://evidence/90d",
                          "evidence_store_ref": "vault://production/alerts",
                          "retain_until_utc": "2027-03-06T12:00:00Z",
                          "telemetry_packet_sha256": "c" * 64,
                          "telemetry_object_version_ref": "telemetry-version-001"},
            "window": {"start_utc": "2026-12-06T11:00:00Z", "end_utc": "2026-12-06T11:30:00Z"},
            "deliveries": [],
            "review": {"operator_principal": "ops", "independent_reviewer_principal": "reviewer",
                       "reviewed_utc": "2026-12-06T11:45:00Z",
                       "review_status": "OPERATOR_REPORTED_UNVERIFIED"},
        }
        for index, (name, status, when) in enumerate((
            ("WorldOSWorkerTLSMaterialChanged", "firing", "2026-12-06T11:01:00Z"),
            ("WorldOSWorkerTLSMaterialChanged", "resolved", "2026-12-06T11:10:00Z"),
        )):
            event_id = f"delivery-{index + 1}"
            receipt = {
                "schema_version": 1, "event_id": event_id, "alert_name": name, "status": status,
                "destination_ref": self.packet["destination"]["destination_ref"],
                "deployment_ref": self.packet["deployment"]["deployment_ref"],
                "source_commit": self.packet["deployment"]["source_commit"],
                "prometheus_config_sha256": self.packet["deployment"]["prometheus_config_sha256"],
                "alert_rules_sha256": self.packet["deployment"]["alert_rules_sha256"],
                "alertmanager_config_sha256": self.packet["deployment"]["alertmanager_config_sha256"],
                "rule_name": name, "rule_evaluation_ref": f"evidence://prometheus/evaluations/{event_id}",
                "evaluated_utc": "2026-12-06T11:00:30Z",
                "delivered_utc": when, "delivery_result": "accepted",
            }
            raw = (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode()
            rel = f"receipts/{event_id}.json"
            (self.root / rel).write_bytes(raw)
            self.packet["deliveries"].append({
                "event_id": event_id, "alert_name": name, "status": status,
                "evaluated_utc": "2026-12-06T11:00:30Z",
                "rule_evaluation_ref": f"evidence://prometheus/evaluations/{event_id}",
                "delivered_utc": when, "receipt_path": rel,
                "receipt_sha256": hashlib.sha256(raw).hexdigest(),
            })
        self.packet_path = self.root / "packet.json"
        self.write_packet()

    def tearDown(self):
        self.tmp.cleanup()

    def write_packet(self):
        self.packet_path.write_text(json.dumps(self.packet, sort_keys=True, indent=2) + "\n")

    def sign(self, key: Path, namespace: str):
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", namespace,
                        str(self.packet_path)], check=True, capture_output=True)
        return Path(str(self.packet_path) + ".sig")

    def test_dual_signatures_and_exact_receipts_verify_without_authenticating_assertions(self):
        operator_sig = self.sign(self.operator_key, SIGNATURE_NAMESPACE + "-operator")
        operator_sig.rename(self.root / "operator.sig")
        reviewer_sig = self.sign(self.reviewer_key, SIGNATURE_NAMESPACE + "-reviewer")
        reviewer_sig.rename(self.root / "reviewer.sig")
        report, digest = verify_packet(self.packet_path, self.root, self.root / "operator.sig",
                                       self.root / "reviewer.sig", self.allowed)
        self.assertEqual(report["decision"], "PASS")
        self.assertTrue(report["signature_verified"])
        self.assertEqual(report["signer_principals"], ["ops", "reviewer"])
        self.assertFalse(report["assertions_authenticated"])
        self.assertFalse(report["rule_evaluation_assertions_authenticated"])
        self.assertEqual(report["packet_sha256"], digest)
        self.assertEqual(report["delivery_count"], 2)
        self.assertEqual(report["rule_evaluation_refs_verified"], 2)

    def test_changed_packet_after_signing_is_rejected(self):
        operator_sig = self.sign(self.operator_key, SIGNATURE_NAMESPACE + "-operator")
        operator_sig.rename(self.root / "operator.sig")
        reviewer_sig = self.sign(self.reviewer_key, SIGNATURE_NAMESPACE + "-reviewer")
        reviewer_sig.rename(self.root / "reviewer.sig")
        self.packet["destination"]["destination_ref"] = "pager://other"
        for item in self.packet["deliveries"]:
            path = self.root / item["receipt_path"]
            receipt = json.loads(path.read_text())
            receipt["destination_ref"] = "pager://other"
            raw = (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode()
            path.write_bytes(raw)
            item["receipt_sha256"] = hashlib.sha256(raw).hexdigest()
        self.write_packet()
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            verify_packet(self.packet_path, self.root, self.root / "operator.sig",
                          self.root / "reviewer.sig", self.allowed)

    def test_rejects_receipt_secret_fields_or_mismatched_digest(self):
        receipt_path = self.root / self.packet["deliveries"][0]["receipt_path"]
        receipt = json.loads(receipt_path.read_text())
        receipt["token"] = "secret"
        raw = json.dumps(receipt).encode()
        receipt_path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            validate_packet(self.packet, self.root)
        self.packet["deliveries"][0]["receipt_sha256"] = hashlib.sha256(raw).hexdigest()
        with self.assertRaisesRegex(ValueError, "receipt fields"):
            validate_packet(self.packet, self.root)

    def test_rejects_synthetic_scope_duplicate_event_and_out_of_window(self):
        self.packet["environment"] = "synthetic"
        with self.assertRaisesRegex(ValueError, "declared production"):
            validate_packet(self.packet, self.root)
        self.packet["environment"] = "production"
        self.packet["deliveries"][1]["event_id"] = self.packet["deliveries"][0]["event_id"]
        with self.assertRaisesRegex(ValueError, "unique"):
            validate_packet(self.packet, self.root)

    def test_not_run_template_never_asserts_production_delivery(self):
        self.packet["decision"] = "NOT_RUN"
        report = validate_packet(self.packet, self.root)
        self.assertFalse(report["signature_verified"])
        self.assertFalse(report["assertions_authenticated"])
        self.assertEqual(report["evidence_files_verified"], 0)

    def test_rule_evaluation_is_bound_to_deployed_config_and_precedes_delivery(self):
        item = self.packet["deliveries"][0]
        receipt_path = self.root / item["receipt_path"]
        receipt = json.loads(receipt_path.read_text())
        receipt["alert_rules_sha256"] = "0" * 64
        raw = (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode()
        receipt_path.write_bytes(raw)
        item["receipt_sha256"] = hashlib.sha256(raw).hexdigest()
        with self.assertRaisesRegex(ValueError, "does not match normalized event"):
            validate_packet(self.packet, self.root)
        receipt["alert_rules_sha256"] = self.packet["deployment"]["alert_rules_sha256"]
        receipt["evaluated_utc"] = "2026-12-06T11:02:00Z"
        raw = (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode()
        receipt_path.write_bytes(raw)
        item["receipt_sha256"] = hashlib.sha256(raw).hexdigest()
        item["evaluated_utc"] = receipt["evaluated_utc"]
        with self.assertRaisesRegex(ValueError, "must precede delivery"):
            validate_packet(self.packet, self.root)

    def test_cli_writes_mode_0600_report_exclusively(self):
        operator_sig = self.sign(self.operator_key, SIGNATURE_NAMESPACE + "-operator")
        operator_sig.rename(self.root / "operator.sig")
        reviewer_sig = self.sign(self.reviewer_key, SIGNATURE_NAMESPACE + "-reviewer")
        reviewer_sig.rename(self.root / "reviewer.sig")
        output = self.root / "verified.json"
        args = [str(self.packet_path), "--evidence-root", str(self.root),
                "--operator-signature", str(self.root / "operator.sig"),
                "--reviewer-signature", str(self.root / "reviewer.sig"),
                "--allowed-signers", str(self.allowed), "--report-out", str(output)]
        self.assertEqual(main(args), 0)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(main(args), 1)


if __name__ == "__main__":
    unittest.main()
