import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("economics_packet", ROOT / "verify_packet.py")
packet_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(packet_module)


class EconomicsPacketTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.evidence = self.root / "evidence"
        self.evidence.mkdir()
        invoice = {"schema_version": 1, "line_items": [{
            "line_id": "invoice-line-1", "category": "compute", "currency": "USD",
            "amount": "12.00", "period_start_utc": "2026-01-01T00:00:00Z",
            "period_end_utc": "2026-01-02T00:00:00Z",
        }]}
        (self.evidence / "invoice.json").write_text(json.dumps(invoice), encoding="utf-8")
        (self.evidence / "passport-a.json").write_bytes(b'{"id":"passport-a"}\n')
        (self.evidence / "passport-b.json").write_bytes(b'{"id":"passport-b"}\n')
        fixture = json.loads((ROOT / "fixtures/synthetic-complete.json").read_text(encoding="utf-8"))
        self.measurement = copy.deepcopy(fixture)
        self.measurement["cost_records"][0]["source_sha256"] = self._hash("invoice.json")
        self.measurement["receipts"][0]["evidence_sha256"] = self._hash("passport-a.json")
        self.measurement["receipts"][1]["evidence_sha256"] = self._hash("passport-b.json")
        self.measurement_bytes = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        self.packet_bytes, self.report_bytes, self.assertion_template = packet_module.build_packet(
            self.measurement_bytes, self._json_bytes(manifest), self.evidence, "cost-preparer",
        )
        self.packet_path = self.root / "packet.json"
        self.packet_path.write_bytes(self.packet_bytes)
        self.preparer_key, self.preparer_signers = self._make_key("cost-preparer")
        self.reviewer_key, self.reviewer_signers = self._make_key("independent-reviewer")
        self.packet_signature = self._sign(self.packet_bytes, self.preparer_key,
                                           packet_module.PACKET_NAMESPACE, "packet")

    def _json_bytes(self, obj):
        return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")

    def _hash(self, name):
        return hashlib.sha256((self.evidence / name).read_bytes()).hexdigest()

    def _make_key(self, principal):
        private_key = self.root / f"{principal}.key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(private_key)], check=True)
        public_fields = private_key.with_suffix(".key.pub").read_text(encoding="utf-8").split()
        allowed_signers = self.root / f"{principal}.allowed_signers"
        allowed_signers.write_text(f"{principal} {public_fields[0]} {public_fields[1]}\n", encoding="utf-8")
        return private_key, allowed_signers

    def _sign(self, content, private_key, namespace, name):
        source = self.root / f"{name}.signed"
        source.write_bytes(content)
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(private_key), "-n", namespace,
                        str(source)], check=True, capture_output=True)
        return Path(str(source) + ".sig")

    def _review(self, *, reviewer="independent-reviewer", outcome="ACKNOWLEDGE_SYNTHETIC", key=None):
        assertion = {
            "schema_version": 1,
            "packet_sha256": hashlib.sha256(self.packet_bytes).hexdigest(),
            "reviewer_principal": reviewer,
            "reviewed_utc": "2026-12-06T12:00:00Z",
            "outcome": outcome,
            "review_note": "Recomputed the normalized totals and checked the source-byte digests.",
        }
        raw = self._json_bytes(assertion)
        review_path = self.root / "review.json"
        review_path.write_bytes(raw)
        signature = self._sign(raw, key or self.reviewer_key, packet_module.REVIEW_NAMESPACE, "review")
        return raw, review_path, signature

    def _verify(self, assertion_bytes, signature, *, reviewer_policy=None, reviewer_digest=None,
                preparer_policy=None, preparer_digest=None):
        reviewer_policy = reviewer_policy or self.reviewer_signers
        preparer_policy = preparer_policy or self.preparer_signers
        return packet_module.verify_packet(
            self.packet_bytes, self.measurement_bytes, self.evidence,
            packet_signature=self.packet_signature,
            preparer_allowed_signers=preparer_policy,
            preparer_allowed_signers_sha256=preparer_digest or hashlib.sha256(preparer_policy.read_bytes()).hexdigest(),
            review_assertion_bytes=assertion_bytes,
            review_signature=signature,
            reviewer_allowed_signers=reviewer_policy,
            reviewer_allowed_signers_sha256=reviewer_digest or hashlib.sha256(reviewer_policy.read_bytes()).hexdigest(),
        )

    def _add_latency_source(self, *, complete=True, include_timestamp=False, include_crl=False, include_request=False):
        metadata = self.measurement["measurement"]
        planned_ids = ["latency-sample-1", "latency-sample-2"]
        targets = {"end_to_end_p95_max_ms": 25, "end_to_end_p99_max_ms": 25, "queue_p95_max_ms": 5}
        freeze_doc = {
            "schema_version": 1, "measurement_id": metadata["measurement_id"],
            "deployment_id": metadata["deployment_id"], "source_commit": metadata["source_commit"],
            "policy_revision": metadata["policy_revision"], "site": "example-site",
            "task_family": "example-task", "verified_setup_id": "example-setup",
            "start_utc": metadata["start_utc"], "end_utc": metadata["end_utc"],
            "frozen_utc": "2025-12-31T23:00:00Z", "targets": targets,
            "planned_sample_ids": planned_ids,
        }
        freeze_bytes = packet_module.latency_freeze.prepare_bytes(self._json_bytes(freeze_doc))
        (self.evidence / "latency-freeze.json").write_bytes(freeze_bytes)
        freeze_key, freeze_policy = self._make_key("latency-freeze-preparer")
        self.latency_freeze_key = freeze_key
        freeze_signature = self._sign(freeze_bytes, freeze_key, packet_module.latency_freeze.NAMESPACE,
                                      "latency-freeze")
        freeze_signature_bytes = freeze_signature.read_bytes()
        (self.evidence / "latency-freeze.sig").write_bytes(freeze_signature_bytes)
        freeze_policy_bytes = freeze_policy.read_bytes()
        (self.evidence / "latency-freeze.allowed_signers").write_bytes(freeze_policy_bytes)
        timestamp_source_entries = []
        timestamp_measurement_fields = {}
        if include_timestamp:
            tsa_key, tsa_cert = self.root / "tsa.key", self.root / "tsa.pem"
            subprocess.run([
                "openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "2",
                "-keyout", str(tsa_key), "-out", str(tsa_cert), "-subj", "/CN=WorldOS Test TSA",
                "-addext", "basicConstraints=critical,CA:FALSE", "-addext", "keyUsage=critical,digitalSignature",
                "-addext", "extendedKeyUsage=critical,timeStamping",
            ], check=True, capture_output=True)
            request, token, config, serial = (self.root / name for name in ("latency.tsq", "latency.tsr", "tsa.cnf", "tsa.serial"))
            serial.write_text("01\n")
            config.write_text(
                f"[ tsa ]\ndefault_tsa=tsa_config1\n[ tsa_config1 ]\nserial={serial}\n"
                f"crypto_device=builtin\nsigner_cert={tsa_cert}\nsigner_key={tsa_key}\n"
                "signer_digest=sha256\ndefault_policy=1.2.3.4.1\ndigests=sha256\n"
                "accuracy=secs:1\nordering=yes\ntsa_name=yes\ness_cert_id_chain=no\n"
            )
            subprocess.run(["openssl", "ts", "-query", "-data", str(self.evidence / "latency-freeze.json"),
                            "-sha256", "-cert", "-out", str(request)], check=True, capture_output=True)
            subprocess.run(["openssl", "ts", "-reply", "-queryfile", str(request), "-config", str(config),
                            "-out", str(token)], check=True, capture_output=True)
            cert_bytes, token_bytes = tsa_cert.read_bytes(), token.read_bytes()
            (self.evidence / "latency.tsr").write_bytes(token_bytes)
            (self.evidence / "tsa.pem").write_bytes(cert_bytes)
            token_ref, cert_ref = "governed://example/latency-timestamp", "governed://example/tsa-certificate"
            timestamp_measurement_fields = {
                "timestamp_token_ref": token_ref,
                "timestamp_token_sha256": hashlib.sha256(token_bytes).hexdigest(),
                "tsa_certificate_ref": cert_ref,
                "tsa_certificate_sha256": hashlib.sha256(cert_bytes).hexdigest(),
            }
            timestamp_source_entries = [
                {"source_ref": token_ref, "path": "latency.tsr"},
                {"source_ref": cert_ref, "path": "tsa.pem"},
            ]
            if include_request:
                request_bytes = request.read_bytes()
                request_ref = "governed://example/latency-timestamp-request"
                (self.evidence / "latency.tsq").write_bytes(request_bytes)
                timestamp_measurement_fields.update({
                    "timestamp_request_ref": request_ref,
                    "timestamp_request_sha256": hashlib.sha256(request_bytes).hexdigest(),
                })
                timestamp_source_entries.append({"source_ref": request_ref, "path": "latency.tsq"})
            if include_crl:
                crl_bytes = b"synthetic-crl-fixture"
                crl_ref = "governed://example/tsa-crl"
                (self.evidence / "tsa.crl").write_bytes(crl_bytes)
                timestamp_measurement_fields.update({
                    "tsa_crl_ref": crl_ref,
                    "tsa_crl_sha256": hashlib.sha256(crl_bytes).hexdigest(),
                })
                timestamp_source_entries.append({"source_ref": crl_ref, "path": "tsa.crl"})
                signer_cert_bytes = b"synthetic-signer-certificate-fixture"
                signer_cert_ref = "governed://example/tsa-signer-certificate"
                (self.evidence / "tsa-signer.pem").write_bytes(signer_cert_bytes)
                timestamp_measurement_fields.update({
                    "tsa_signer_certificate_ref": signer_cert_ref,
                    "tsa_signer_certificate_sha256": hashlib.sha256(signer_cert_bytes).hexdigest(),
                })
                timestamp_source_entries.append({"source_ref": signer_cert_ref, "path": "tsa-signer.pem"})
        document = {
            "schema_version": 1,
            "measurement_id": metadata["measurement_id"],
            "deployment_id": metadata["deployment_id"],
            "source_commit": metadata["source_commit"],
            "policy_revision": metadata["policy_revision"],
            "site": "example-site",
            "task_family": "example-task",
            "verified_setup_id": "example-setup",
            "start_utc": metadata["start_utc"],
            "end_utc": metadata["end_utc"],
            "sample_plan_frozen_utc": "2025-12-31T23:00:00Z",
            "planned_sample_ids": planned_ids,
            "telemetry_complete": complete,
            "samples": [
                {"sample_id": "latency-sample-1", "observed_utc": "2026-01-01T12:00:00Z",
                 "end_to_end_ms": 10, "queue_ms": 2, "outcome": "ISSUED", "safety_intervention": False},
                {"sample_id": "latency-sample-2", "observed_utc": "2026-01-01T13:00:00Z",
                 "end_to_end_ms": 20, "queue_ms": 4, "outcome": "FAILED", "safety_intervention": True},
            ],
        }
        raw = self._json_bytes(document)
        (self.evidence / "latency.json").write_bytes(raw)
        self.measurement["latency_records"] = [{
            "source_ref": "governed://example/latency", "source_sha256": hashlib.sha256(raw).hexdigest(),
            "site": "example-site", "task_family": "example-task", "verified_setup_id": "example-setup",
            "targets_frozen_utc": "2025-12-31T23:00:00Z",
            "targets": targets,
            "freeze_ref": "governed://example/latency-freeze",
            "freeze_sha256": hashlib.sha256(freeze_bytes).hexdigest(),
            "freeze_signature_ref": "governed://example/latency-freeze-signature",
            "freeze_signature_sha256": hashlib.sha256(freeze_signature_bytes).hexdigest(),
            "freeze_policy_ref": "governed://example/latency-freeze-policy",
            "freeze_policy_sha256": hashlib.sha256(freeze_policy_bytes).hexdigest(),
            "freeze_principal": "latency-freeze-preparer",
            **timestamp_measurement_fields,
        }]
        self.measurement_bytes = self._json_bytes(self.measurement)
        self.latency_manifest_entries = [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
            {"source_ref": "governed://example/latency", "path": "latency.json"},
            {"source_ref": "governed://example/latency-freeze", "path": "latency-freeze.json"},
            {"source_ref": "governed://example/latency-freeze-signature", "path": "latency-freeze.sig"},
            {"source_ref": "governed://example/latency-freeze-policy", "path": "latency-freeze.allowed_signers"},
        ] + timestamp_source_entries
        self.packet_bytes, self.report_bytes, self.assertion_template = packet_module.build_packet(
            self.measurement_bytes,
            self._json_bytes({"schema_version": 1, "source_artifacts": self.latency_manifest_entries}),
            self.evidence, "cost-preparer",
        )
        self.packet_path.write_bytes(self.packet_bytes)
        self.packet_signature = self._sign(self.packet_bytes, self.preparer_key,
                                           packet_module.PACKET_NAMESPACE, "packet-with-latency")

    def test_packet_binds_and_replays_latency_against_frozen_cost_scope(self):
        self._add_latency_source()
        report = json.loads(self.report_bytes)
        self.assertEqual(report["latency_status"], "READY_FOR_REVIEW")
        self.assertEqual(report["latency_decision"], "MEETS_PREDECLARED_TARGETS")
        self.assertEqual(report["latency_measurements"][0]["end_to_end_ms"]["p95"], "20.000")
        self.assertEqual(report["latency_measurements"][0]["error_count"], 1)
        assertion, _, signature = self._review()
        verified = self._verify(assertion, signature)
        self.assertEqual(verified["latency_source_reconciliation"][0]["source_ref"],
                         "governed://example/latency")
        self.assertFalse(verified["latency_source_reconciliation"][0]["source_authenticity_verified"])

    def test_packet_replays_optional_rfc3161_token_against_pinned_tsa_certificate(self):
        self._add_latency_source(include_timestamp=True)
        report = json.loads(self.report_bytes)
        timestamp = report["latency_measurements"][0]["timestamp_report"]
        self.assertTrue(timestamp["timestamp_signature_verified"])
        self.assertTrue(timestamp["message_imprint_matches_freeze"])
        assertion, _, signature = self._review()
        verified = self._verify(assertion, signature)
        replayed = verified["latency_source_reconciliation"][0]["timestamp_report"]
        self.assertEqual(timestamp, replayed)

    def test_packet_binds_and_replays_exact_timestamp_request_nonce(self):
        request_report = {
            "decision": "TIMESTAMP_NOT_PREWINDOW", "timestamp_signature_verified": True,
            "message_imprint_matches_freeze": True, "request_nonce_verified": True,
        }
        with patch.object(packet_module.latency_timestamp, "verify_timestamp_bytes", return_value=request_report) as verify_timestamp:
            self._add_latency_source(include_timestamp=True, include_request=True)
            self.assertTrue(verify_timestamp.call_args.kwargs["request_bytes"])
            report = json.loads(self.report_bytes)
            self.assertEqual(request_report, report["latency_measurements"][0]["timestamp_report"])
            assertion, _, signature = self._review()
            verified = self._verify(assertion, signature)
            self.assertEqual(request_report, verified["latency_source_reconciliation"][0]["timestamp_report"])

    def test_packet_binds_optional_crl_bytes_and_report(self):
        crl_report = {
            "decision": "TIMESTAMP_NOT_PREWINDOW", "timestamp_signature_verified": True,
            "message_imprint_matches_freeze": True, "revocation_status": "CHECKED_NOT_REVOKED_AT_TOKEN_TIME",
            "revocation_status_checked": True,
        }
        with patch.object(packet_module.latency_timestamp, "verify_timestamp_bytes", return_value=crl_report) as verify_timestamp:
            self._add_latency_source(include_timestamp=True, include_crl=True)
            self.assertEqual(b"synthetic-crl-fixture", verify_timestamp.call_args.kwargs["crl_bytes"])
            self.assertEqual(b"synthetic-signer-certificate-fixture",
                             verify_timestamp.call_args.kwargs["tsa_signer_certificate_bytes"])
            report = json.loads(self.report_bytes)
            self.assertEqual(crl_report, report["latency_measurements"][0]["timestamp_report"])
            assertion, _, signature = self._review()
            verified = self._verify(assertion, signature)
            self.assertEqual(crl_report, verified["latency_source_reconciliation"][0]["timestamp_report"])

    def test_packet_rejects_latency_scope_drift_and_mutated_source_bytes(self):
        self._add_latency_source()
        changed = json.loads((self.evidence / "latency.json").read_text(encoding="utf-8"))
        changed["policy_revision"] = "different-policy"
        (self.evidence / "latency.json").write_text(json.dumps(changed), encoding="utf-8")
        assertion, _, signature = self._review()
        with self.assertRaisesRegex(ValueError, "bytes do not match"):
            self._verify(assertion, signature)

    def test_packet_rejects_signed_freeze_for_another_site(self):
        self._add_latency_source()
        freeze_doc = json.loads((self.evidence / "latency-freeze.json").read_text(encoding="utf-8"))
        freeze_doc["site"] = "different-site"
        freeze_bytes = packet_module.latency_freeze.prepare_bytes(self._json_bytes(freeze_doc))
        (self.evidence / "latency-freeze.json").write_bytes(freeze_bytes)
        signature = self._sign(freeze_bytes, self.latency_freeze_key,
                               packet_module.latency_freeze.NAMESPACE, "latency-freeze-other-site")
        signature_bytes = signature.read_bytes()
        (self.evidence / "latency-freeze.sig").write_bytes(signature_bytes)
        row = self.measurement["latency_records"][0]
        row["freeze_sha256"] = hashlib.sha256(freeze_bytes).hexdigest()
        row["freeze_signature_sha256"] = hashlib.sha256(signature_bytes).hexdigest()
        changed = self._json_bytes(self.measurement)
        with self.assertRaisesRegex(ValueError, "signed freeze site differs"):
            packet_module.build_packet(changed, self._json_bytes({"schema_version": 1,
                "source_artifacts": self.latency_manifest_entries}), self.evidence, "cost-preparer")

    def test_accept_requires_complete_declared_latency_samples(self):
        self.measurement["evidence_mode"] = "OPERATOR_EVIDENCE"
        self._add_latency_source(complete=False)
        assertion, _, signature = self._review(outcome="ACCEPT")
        with self.assertRaisesRegex(ValueError, "not permitted"):
            self._verify(assertion, signature)
        (self.root / "review.signed.sig").unlink(missing_ok=True)
        assertion, _, signature = self._review(outcome="ACKNOWLEDGE_UNKNOWN")
        report = self._verify(assertion, signature)
        self.assertEqual(report["measurement_status"], "READY_FOR_REVIEW")
        self.assertEqual(report["latency_status"], "UNKNOWN")
        self.assertEqual(report["latency_decision"], "UNKNOWN")

    def test_latency_acceptance_must_use_predeclared_targets_and_acceptance_pass(self):
        self.measurement["evidence_mode"] = "OPERATOR_EVIDENCE"
        self._add_latency_source()
        changed = json.loads((self.evidence / "latency.json").read_text(encoding="utf-8"))
        changed["samples"][1]["end_to_end_ms"] = 30
        changed_raw = self._json_bytes(changed)
        (self.evidence / "latency.json").write_bytes(changed_raw)
        self.measurement["latency_records"][0]["source_sha256"] = hashlib.sha256(changed_raw).hexdigest()
        self.measurement_bytes = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": self.latency_manifest_entries}
        self.packet_bytes, self.report_bytes, _ = packet_module.build_packet(
            self.measurement_bytes, self._json_bytes(manifest), self.evidence, "cost-preparer",
        )
        self.packet_path.write_bytes(self.packet_bytes)
        self.packet_signature = self._sign(self.packet_bytes, self.preparer_key,
                                           packet_module.PACKET_NAMESPACE, "packet-latency-miss")
        (self.root / "review.signed.sig").unlink(missing_ok=True)
        assertion, _, signature = self._review(outcome="ACCEPT")
        with self.assertRaisesRegex(ValueError, "not permitted"):
            self._verify(assertion, signature)
        (self.root / "review.signed.sig").unlink(missing_ok=True)
        assertion, _, signature = self._review(outcome="REJECT")
        report = self._verify(assertion, signature)
        self.assertEqual(report["latency_decision"], "MISSES_PREDECLARED_TARGETS")

    def test_latency_target_freeze_after_measurement_start_is_rejected(self):
        self._add_latency_source()
        self.measurement["latency_records"][0]["targets_frozen_utc"] = "2026-01-01T00:30:00Z"
        changed = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": self.latency_manifest_entries}
        with self.assertRaisesRegex(ValueError, "must precede the measurement start"):
            packet_module.build_packet(changed, self._json_bytes(manifest), self.evidence, "cost-preparer")

    def test_build_and_verify_signed_packet_with_distinct_keys(self):
        assertion, _, signature = self._review()
        report = self._verify(assertion, signature)
        self.assertEqual(report["decision"], "SIGNED_ECONOMICS_REVIEW_PACKET_BOUND")
        self.assertEqual(report["measurement_status"], "SYNTHETIC_EXAMPLE")
        self.assertEqual(report["source_artifact_count"], 3)
        self.assertEqual(report["cost_source_reconciliation"], [{
            "source_ref": "governed://example/invoice-1", "line_count": 1,
            "source_total": "12.00", "source_currency": "USD",
            "gross_source_total_usd": "12.00", "allocation_method": "DIRECT",
            "allocation_numerator": "1", "allocation_denominator": "1",
            "computed_amount_usd": "12.000000",
        }])
        self.assertNotEqual(report["preparer"]["key_fingerprint"], report["reviewer"]["key_fingerprint"])
        self.assertTrue(report["reviewer_differs_from_preparer_claim"])
        self.assertFalse(report["source_authenticity_verified"])
        self.assertFalse(report["reviewer_identity_verified"])
        self.assertFalse(report["reviewer_qualification_verified"])
        self.assertFalse(report["economic_measurement_independently_verified"])

    def test_packet_rejects_normalized_amount_that_disagrees_with_source_lines(self):
        self.measurement["cost_records"][0]["amount_usd"] = "12.01"
        changed = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        with self.assertRaisesRegex(ValueError, "does not equal source total times FX and allocation share"):
            packet_module.build_packet(changed, self._json_bytes(manifest), self.evidence,
                                       "cost-preparer")

    def test_packet_rejects_duplicate_cost_source_line_ids(self):
        invoice_path = self.evidence / "invoice.json"
        invoice = json.loads(invoice_path.read_text(encoding="utf-8"))
        invoice["line_items"].append(invoice["line_items"][0])
        invoice_path.write_text(json.dumps(invoice), encoding="utf-8")
        self.measurement["cost_records"][0]["source_sha256"] = self._hash("invoice.json")
        changed = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        with self.assertRaisesRegex(ValueError, "line_id must be non-empty and unique"):
            packet_module.build_packet(changed, self._json_bytes(manifest), self.evidence,
                                       "cost-preparer")

    def test_packet_rejects_source_category_currency_and_period_drift(self):
        invoice_path = self.evidence / "invoice.json"
        original = json.loads(invoice_path.read_text(encoding="utf-8"))
        for field, value, message in (
            ("category", "storage", "category and currency must match"),
            ("currency", "EUR", "category and currency must match"),
            ("period_end_utc", "2026-01-03T00:00:00Z", "period must exactly match"),
        ):
            with self.subTest(field=field):
                invoice = json.loads(json.dumps(original))
                invoice["line_items"][0][field] = value
                invoice_path.write_text(json.dumps(invoice), encoding="utf-8")
                self.measurement["cost_records"][0]["source_sha256"] = self._hash("invoice.json")
                changed = self._json_bytes(self.measurement)
                manifest = {"schema_version": 1, "source_artifacts": [
                    {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
                    {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
                    {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
                ]}
                with self.assertRaisesRegex(ValueError, message):
                    packet_module.build_packet(changed, self._json_bytes(manifest), self.evidence,
                                               "cost-preparer")
        invoice_path.write_text(json.dumps(original), encoding="utf-8")

    def test_packet_reconciles_foreign_currency_and_credit_lines(self):
        row = self.measurement["cost_records"][0]
        row.update({"source_currency": "EUR", "fx_rate_to_usd": "1.2",
                    "fx_rate_date_utc": "2026-01-01T00:00:00Z", "amount_usd": "14.40"})
        invoice = {"schema_version": 1, "line_items": [
            {"line_id": "charge", "category": "compute", "currency": "EUR", "amount": "15.00",
             "period_start_utc": "2026-01-01T00:00:00Z", "period_end_utc": "2026-01-02T00:00:00Z"},
            {"line_id": "credit", "category": "compute", "currency": "EUR", "amount": "-3.00",
             "period_start_utc": "2026-01-01T00:00:00Z", "period_end_utc": "2026-01-02T00:00:00Z"},
        ]}
        (self.evidence / "invoice.json").write_text(json.dumps(invoice), encoding="utf-8")
        row["source_sha256"] = self._hash("invoice.json")
        changed = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        packet, _, _ = packet_module.build_packet(changed, self._json_bytes(manifest), self.evidence,
                                                 "cost-preparer")
        self.assertTrue(packet)

    def test_packet_recomputes_shared_cost_allocation_and_reports_the_basis(self):
        row = self.measurement["cost_records"][0]
        row["allocation_mode"] = "SHARED"
        row["amount_usd"] = "6.00"
        row["allocation_basis_ref"] = "governed://example/allocation-1"
        basis = {
            "schema_version": 1, "measurement_id": "SYNTHETIC-ONLY-001",
            "cost_source_ref": row["source_ref"], "method": "usage_share",
            "basis_unit": "worker-seconds",
            "basis_description": "This deployment used half of the billed worker-seconds.",
            "numerator": "1", "denominator": "2",
            "period_start_utc": row["period_start_utc"],
            "period_end_utc": row["period_end_utc"],
        }
        basis_path = self.evidence / "allocation.json"
        basis_path.write_text(json.dumps(basis), encoding="utf-8")
        row["allocation_basis_sha256"] = self._hash("allocation.json")
        self.measurement_bytes = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/allocation-1", "path": "allocation.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        self.packet_bytes, _, _ = packet_module.build_packet(
            self.measurement_bytes, self._json_bytes(manifest), self.evidence, "cost-preparer",
        )
        self.packet_path.write_bytes(self.packet_bytes)
        self.packet_signature = self._sign(
            self.packet_bytes, self.preparer_key, packet_module.PACKET_NAMESPACE, "shared-cost-packet",
        )
        assertion, _, signature = self._review()
        report = self._verify(assertion, signature)
        self.assertEqual(report["cost_source_reconciliation"][0]["computed_amount_usd"], "6.000000")
        self.assertEqual(report["cost_source_reconciliation"][0]["allocation_numerator"], "1")
        self.assertEqual(report["cost_source_reconciliation"][0]["allocation_denominator"], "2")

    def test_packet_rejects_shared_cost_without_valid_basis_artifact(self):
        row = self.measurement["cost_records"][0]
        row["allocation_mode"] = "SHARED"
        row["amount_usd"] = "6.00"
        row["allocation_basis_ref"] = "governed://example/allocation-1"
        row["allocation_basis_sha256"] = "a" * 64
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        with self.assertRaisesRegex(ValueError, "exactly cover cost, allocation, and receipt"):
            packet_module.build_packet(self._json_bytes(self.measurement), self._json_bytes(manifest),
                                       self.evidence, "cost-preparer")

    def test_packet_rejects_misaligned_or_invalid_allocation_basis(self):
        row = self.measurement["cost_records"][0]
        row["allocation_mode"] = "SHARED"
        row["amount_usd"] = "6.00"
        row["allocation_basis_ref"] = "governed://example/allocation-1"
        basis = {
            "schema_version": 1, "measurement_id": "SYNTHETIC-ONLY-001",
            "cost_source_ref": row["source_ref"], "method": "usage_share",
            "basis_unit": "worker-seconds", "basis_description": "A predeclared share.",
            "numerator": "1", "denominator": "2",
            "period_start_utc": row["period_start_utc"],
            "period_end_utc": row["period_end_utc"],
        }
        basis_path = self.evidence / "allocation-invalid.json"
        for changes, message in (
            ({"measurement_id": "OTHER-MEASUREMENT"}, "bind the measurement"),
            ({"cost_source_ref": "governed://example/other-invoice"}, "bind the measurement"),
            ({"numerator": "3"}, "integer shares with 0 <= numerator <= denominator"),
            ({"period_end_utc": "2026-01-03T00:00:00Z"}, "period must exactly match"),
            ({"method": "x" * 129}, "non-empty and within limits"),
        ):
            with self.subTest(changes=changes):
                invalid_basis = basis | changes
                basis_path.write_text(json.dumps(invalid_basis), encoding="utf-8")
                row["allocation_basis_sha256"] = self._hash("allocation-invalid.json")
                manifest = {"schema_version": 1, "source_artifacts": [
                    {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
                    {"source_ref": "governed://example/allocation-1", "path": "allocation-invalid.json"},
                    {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
                    {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
                ]}
                with self.assertRaisesRegex(ValueError, message):
                    packet_module.build_packet(self._json_bytes(self.measurement),
                                               self._json_bytes(manifest), self.evidence,
                                               "cost-preparer")

    def test_cli_verifier_accepts_complete_separate_signature_workflow(self):
        assertion_bytes, assertion_path, signature = self._review()
        measurement = self.root / "cli-measurement.json"
        measurement.write_bytes(self.measurement_bytes)
        report_path = self.root / "verified-packet-report.json"
        command = [sys.executable, str(ROOT / "verify_packet.py"), "verify",
                   str(self.packet_path), str(measurement), "--evidence-root", str(self.evidence),
                   "--packet-signature", str(self.packet_signature),
                   "--preparer-allowed-signers", str(self.preparer_signers),
                   "--preparer-allowed-signers-sha256", hashlib.sha256(self.preparer_signers.read_bytes()).hexdigest(),
                   "--review-assertion", str(assertion_path), "--review-signature", str(signature),
                   "--reviewer-allowed-signers", str(self.reviewer_signers),
                   "--reviewer-allowed-signers-sha256", hashlib.sha256(self.reviewer_signers.read_bytes()).hexdigest(),
                   "--report-out", str(report_path)]
        result = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["decision"], "SIGNED_ECONOMICS_REVIEW_PACKET_BOUND")
        self.assertEqual(report["review_assertion_sha256"], hashlib.sha256(assertion_bytes).hexdigest())
        self.assertEqual(stat.S_IMODE(report_path.stat().st_mode), 0o600)

    def test_builder_requires_exact_source_inventory(self):
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
        ]}
        with self.assertRaisesRegex(ValueError, "exactly cover"):
            packet_module.build_packet(self.measurement_bytes, self._json_bytes(manifest),
                                       self.evidence, "cost-preparer")

    def test_builder_and_verifier_reject_symlinked_source_artifacts(self):
        (self.evidence / "linked.json").symlink_to(self.evidence / "invoice.json")
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "linked.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        with self.assertRaisesRegex(ValueError, "without symlinks"):
            packet_module.build_packet(self.measurement_bytes, self._json_bytes(manifest),
                                       self.evidence, "cost-preparer")

    def test_builder_rejects_source_path_traversal(self):
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "../invoice.json"},
        ]}
        with self.assertRaisesRegex(ValueError, "stay beneath"):
            packet_module.build_packet(self.measurement_bytes, self._json_bytes(manifest),
                                       self.evidence, "cost-preparer")

    def test_rejects_changed_source_bytes(self):
        assertion, _, signature = self._review()
        (self.evidence / "invoice.json").write_bytes(b"tampered\n")
        with self.assertRaisesRegex(ValueError, "do not match"):
            self._verify(assertion, signature)

    def test_rejects_same_reviewer_principal(self):
        assertion, _, signature = self._review(reviewer="cost-preparer", key=self.preparer_key)
        with self.assertRaisesRegex(ValueError, "must differ"):
            self._verify(assertion, signature,
                         reviewer_policy=self.preparer_signers)

    def test_rejects_same_signing_key_under_different_principals(self):
        alias = self.root / "reviewer-alias.allowed_signers"
        public_fields = self.preparer_key.with_suffix(".key.pub").read_text(encoding="utf-8").split()
        alias.write_text(f"independent-reviewer {public_fields[0]} {public_fields[1]}\n", encoding="utf-8")
        assertion, _, signature = self._review(key=self.preparer_key)
        with self.assertRaisesRegex(ValueError, "distinct public keys"):
            self._verify(assertion, signature, reviewer_policy=alias)

    def test_rejects_accepted_outcome_for_unknown_metric(self):
        self.measurement["cost_sources_complete"] = False
        self.measurement_bytes = self._json_bytes(self.measurement)
        self.packet_bytes, self.report_bytes, _ = packet_module.build_packet(
            self.measurement_bytes,
            self._json_bytes({"schema_version": 1, "source_artifacts": [
                {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
                {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
                {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
            ]}), self.evidence, "cost-preparer",
        )
        self.packet_signature = self._sign(self.packet_bytes, self.preparer_key,
                                           packet_module.PACKET_NAMESPACE, "unknown-packet")
        assertion, _, signature = self._review(outcome="ACCEPT")
        with self.assertRaisesRegex(ValueError, "not permitted for measurement status UNKNOWN"):
            self._verify(assertion, signature)

    def test_accept_review_is_limited_to_ready_operator_evidence(self):
        self.measurement["evidence_mode"] = "OPERATOR_EVIDENCE"
        self.measurement_bytes = self._json_bytes(self.measurement)
        manifest = {"schema_version": 1, "source_artifacts": [
                {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        self.packet_bytes, _, _ = packet_module.build_packet(
            self.measurement_bytes, self._json_bytes(manifest), self.evidence, "cost-preparer",
        )
        self.packet_signature = self._sign(self.packet_bytes, self.preparer_key,
                                           packet_module.PACKET_NAMESPACE, "operator-packet")
        assertion, _, signature = self._review(outcome="ACCEPT")
        report = self._verify(assertion, signature)
        self.assertEqual(report["measurement_status"], "READY_FOR_REVIEW")
        self.assertEqual(report["review_outcome"], "ACCEPT")
        self.assertFalse(report["economic_measurement_independently_verified"])

    def test_cli_build_outputs_are_private_and_never_overwritten(self):
        measurement = self.root / "measurement.json"
        measurement.write_bytes(self.measurement_bytes)
        manifest = self.root / "source-manifest.json"
        manifest.write_bytes(self._json_bytes({"schema_version": 1, "source_artifacts": [
                {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}))
        packet = self.root / "built-packet.json"
        report = self.root / "built-report.json"
        review = self.root / "built-review.json"
        command = [sys.executable, str(ROOT / "verify_packet.py"), "build",
                   str(measurement), str(manifest), "--evidence-root", str(self.evidence),
                   "--preparer-principal", "cost-preparer", "--packet-out", str(packet),
                   "--report-out", str(report), "--review-assertion-template-out", str(review)]
        first = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(stat.S_IMODE(packet.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(report.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(review.stat().st_mode), 0o600)
        original = packet.read_bytes()
        second = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(second.returncode, 2)
        self.assertEqual(packet.read_bytes(), original)

    def test_cli_build_preflights_all_outputs_before_writing(self):
        measurement = self.root / "measurement-preflight.json"
        measurement.write_bytes(self.measurement_bytes)
        manifest = self.root / "source-manifest-preflight.json"
        manifest.write_bytes(self._json_bytes({"schema_version": 1, "source_artifacts": [
                {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}))
        packet = self.root / "preflight-packet.json"
        report = self.root / "preflight-report.json"
        review = self.root / "preflight-review.json"
        review.write_text("preserve", encoding="utf-8")
        command = [sys.executable, str(ROOT / "verify_packet.py"), "build",
                   str(measurement), str(manifest), "--evidence-root", str(self.evidence),
                   "--preparer-principal", "cost-preparer", "--packet-out", str(packet),
                   "--report-out", str(report), "--review-assertion-template-out", str(review)]
        result = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(packet.exists())
        self.assertFalse(report.exists())
        self.assertEqual(review.read_text(encoding="utf-8"), "preserve")


if __name__ == "__main__":
    unittest.main()
