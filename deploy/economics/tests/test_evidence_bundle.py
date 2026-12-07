import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from io import BytesIO
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("economics_bundle", ROOT / "evidence_bundle.py")
bundle_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle_module)


class EconomicsBundleTests(unittest.TestCase):
    def setUp(self):
        self.packet_case = importlib.import_module("test_verify_packet").EconomicsPacketTests()
        self.packet_case.setUp()
        self.addCleanup(self.packet_case.doCleanups)
        self.assertion_bytes, self.assertion_path, self.review_signature = self.packet_case._review()
        self.bundle_path = self.packet_case.root / "economics-evidence.zip"
        self.preparer_policy_sha256 = hashlib.sha256(self.packet_case.preparer_signers.read_bytes()).hexdigest()
        self.reviewer_policy_sha256 = hashlib.sha256(self.packet_case.reviewer_signers.read_bytes()).hexdigest()

    def _export(self, output):
        case = self.packet_case
        return bundle_module.export_bundle(
            packet_path=case.packet_path,
            measurement_path=self._measurement_path(),
            evidence_root=case.evidence,
            packet_signature_path=case.packet_signature,
            preparer_allowed_signers_path=case.preparer_signers,
            preparer_allowed_signers_sha256=self.preparer_policy_sha256,
            review_assertion_path=self.assertion_path,
            review_signature_path=self.review_signature,
            reviewer_allowed_signers_path=case.reviewer_signers,
            reviewer_allowed_signers_sha256=self.reviewer_policy_sha256,
            output_path=output,
        )

    def _measurement_path(self):
        path = self.packet_case.root / "bundle-measurement.json"
        path.write_bytes(self.packet_case.measurement_bytes)
        return path

    def _verify(self, path):
        return bundle_module.verify_bundle(
            path,
            preparer_allowed_signers_sha256=self.preparer_policy_sha256,
            reviewer_allowed_signers_sha256=self.reviewer_policy_sha256,
        )

    def test_export_and_restore_reverify_the_complete_packet(self):
        digest, manifest = self._export(self.bundle_path)
        report = self._verify(self.bundle_path)
        self.assertEqual(report["decision"], "VERIFIED_PORTABLE_ECONOMICS_EVIDENCE_BUNDLE")
        self.assertEqual(report["bundle_sha256"], digest)
        self.assertEqual(report["bundle_size_bytes"], len(self.bundle_path.read_bytes()))
        self.assertEqual(report["measurement_status"], "SYNTHETIC_EXAMPLE")
        self.assertEqual(report["source_artifact_count"], 3)
        self.assertEqual(report["cost_source_reconciliation"][0]["allocation_method"], "DIRECT")
        self.assertFalse(report["source_authenticity_verified"])
        self.assertFalse(report["reviewer_identity_verified"])
        self.assertFalse(report["reviewer_qualification_verified"])
        self.assertFalse(report["offhost_retention_verified"])
        self.assertEqual(manifest["decision"], "PORTABLE_ECONOMICS_EVIDENCE_BUNDLE")
        self.assertEqual(stat.S_IMODE(self.bundle_path.stat().st_mode), 0o600)

    def test_shared_cost_basis_survives_portable_bundle_replay(self):
        case = self.packet_case
        row = case.measurement["cost_records"][0]
        row.update({"allocation_mode": "SHARED", "amount_usd": "6.00",
                    "allocation_basis_ref": "governed://example/allocation-1"})
        basis = {
            "schema_version": 1, "measurement_id": "SYNTHETIC-ONLY-001",
            "cost_source_ref": row["source_ref"], "method": "usage_share",
            "basis_unit": "worker-seconds", "basis_description": "One half share.",
            "numerator": "1", "denominator": "2",
            "period_start_utc": row["period_start_utc"],
            "period_end_utc": row["period_end_utc"],
        }
        allocation_path = case.evidence / "allocation.json"
        allocation_path.write_text(json.dumps(basis), encoding="utf-8")
        row["allocation_basis_sha256"] = hashlib.sha256(allocation_path.read_bytes()).hexdigest()
        case.measurement_bytes = case._json_bytes(case.measurement)
        manifest = {"schema_version": 1, "source_artifacts": [
            {"source_ref": "governed://example/invoice-1", "path": "invoice.json"},
            {"source_ref": "governed://example/allocation-1", "path": "allocation.json"},
            {"source_ref": "governed://example/passport-1", "path": "passport-a.json"},
            {"source_ref": "governed://example/passport-2", "path": "passport-b.json"},
        ]}
        case.packet_bytes, _, _ = bundle_module.verify_packet.build_packet(
            case.measurement_bytes, case._json_bytes(manifest), case.evidence, "cost-preparer",
        )
        case.packet_path.write_bytes(case.packet_bytes)
        case.packet_signature = case._sign(
            case.packet_bytes, case.preparer_key, bundle_module.verify_packet.PACKET_NAMESPACE, "shared-cost-bundle",
        )
        Path(str(case.root / "review.signed") + ".sig").unlink(missing_ok=True)
        case.assertion_bytes, case.assertion_path, case.review_signature = case._review()
        case._verify(case.assertion_bytes, case.review_signature)
        self._export(self.bundle_path)
        report = self._verify(self.bundle_path)
        self.assertEqual(report["source_artifact_count"], 4)
        self.assertEqual(report["cost_source_reconciliation"][0]["computed_amount_usd"], "6.000000")
        self.assertEqual(report["cost_source_reconciliation"][0]["allocation_method"], "usage_share")

    def test_latency_source_survives_signed_portable_bundle_replay(self):
        case = self.packet_case
        case._add_latency_source()
        (case.root / "review.signed.sig").unlink(missing_ok=True)
        self.assertion_bytes, self.assertion_path, self.review_signature = case._review()
        self._export(self.bundle_path)
        report = self._verify(self.bundle_path)
        self.assertEqual(report["source_artifact_count"], 7)
        self.assertEqual(report["latency_decision"], "MEETS_PREDECLARED_TARGETS")
        self.assertEqual(report["latency_source_reconciliation"][0]["end_to_end_ms"]["p95"], "20.000")
        self.assertFalse(report["latency_source_reconciliation"][0]["source_authenticity_verified"])

    def test_timestamp_and_crl_survive_signed_portable_bundle_replay(self):
        case = self.packet_case
        case._add_latency_source()
        tsa_fixture = importlib.import_module("test_latency_timestamp").LatencyTimestampTests
        tsa_fixture.setUpClass()
        self.addCleanup(tsa_fixture.tearDownClass)
        fixture = tsa_fixture("test_pinned_crl_is_checked_at_timestamp_time")
        freeze_bytes = (case.evidence / "latency-freeze.json").read_bytes()
        request_bytes = fixture.make_request(freeze_bytes)
        token_bytes = fixture.make_token(freeze_bytes, request_bytes)
        artifacts = {
            "timestamp_ref": ("governed://example/latency-timestamp", "latency.tsr", token_bytes),
            "request_ref": ("governed://example/latency-timestamp-request", "latency.tsq", request_bytes),
            "trust_ref": ("governed://example/tsa-trust", "tsa-root.pem", tsa_fixture.cert_bytes),
            "crl_ref": ("governed://example/tsa-crl", "tsa.crl", tsa_fixture.crl_bytes),
            "signer_ref": ("governed://example/tsa-signer", "tsa-signer.pem", tsa_fixture.tsa_cert.read_bytes()),
        }
        row = case.measurement["latency_records"][0]
        row.update({
            "timestamp_token_ref": artifacts["timestamp_ref"][0],
            "timestamp_token_sha256": hashlib.sha256(token_bytes).hexdigest(),
            "timestamp_request_ref": artifacts["request_ref"][0],
            "timestamp_request_sha256": hashlib.sha256(request_bytes).hexdigest(),
            "tsa_certificate_ref": artifacts["trust_ref"][0],
            "tsa_certificate_sha256": hashlib.sha256(tsa_fixture.cert_bytes).hexdigest(),
            "tsa_crl_ref": artifacts["crl_ref"][0],
            "tsa_crl_sha256": hashlib.sha256(tsa_fixture.crl_bytes).hexdigest(),
            "tsa_signer_certificate_ref": artifacts["signer_ref"][0],
            "tsa_signer_certificate_sha256": hashlib.sha256(artifacts["signer_ref"][2]).hexdigest(),
        })
        manifest_entries = list(case.latency_manifest_entries)
        for ref, path, data in artifacts.values():
            (case.evidence / path).write_bytes(data)
            manifest_entries.append({"source_ref": ref, "path": path})
        case.measurement_bytes = case._json_bytes(case.measurement)
        packet, _, _ = bundle_module.verify_packet.build_packet(
            case.measurement_bytes,
            case._json_bytes({"schema_version": 1, "source_artifacts": manifest_entries}),
            case.evidence,
            "cost-preparer",
        )
        case.packet_bytes = packet
        case.packet_path.write_bytes(packet)
        case.packet_signature = case._sign(
            packet, case.preparer_key, bundle_module.verify_packet.PACKET_NAMESPACE, "timestamp-crl-bundle",
        )
        (case.root / "review.signed.sig").unlink(missing_ok=True)
        self.assertion_bytes, self.assertion_path, self.review_signature = case._review()
        self._export(self.bundle_path)
        report = self._verify(self.bundle_path)
        timestamp = report["latency_source_reconciliation"][0]["timestamp_report"]
        self.assertTrue(timestamp["timestamp_signature_verified"])
        self.assertTrue(timestamp["message_imprint_matches_freeze"])
        self.assertTrue(timestamp["request_nonce_verified"])
        self.assertEqual("CHECKED_NOT_REVOKED_AT_TOKEN_TIME", timestamp["revocation_status"])
        self.assertEqual(12, report["source_artifact_count"])

    def test_cli_exports_and_restores_the_portable_archive(self):
        case = self.packet_case
        measurement = self._measurement_path()
        command = [sys.executable, str(ROOT / "evidence_bundle.py"), "export",
                   "--packet", str(case.packet_path), "--measurement", str(measurement),
                   "--evidence-root", str(case.evidence), "--packet-signature", str(case.packet_signature),
                   "--preparer-allowed-signers", str(case.preparer_signers),
                   "--preparer-allowed-signers-sha256", self.preparer_policy_sha256,
                   "--review-assertion", str(self.assertion_path), "--review-signature", str(self.review_signature),
                   "--reviewer-allowed-signers", str(case.reviewer_signers),
                   "--reviewer-allowed-signers-sha256", self.reviewer_policy_sha256,
                   "--output", str(self.bundle_path)]
        exported = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        report_path = case.root / "bundle-cli-verification.json"
        restored = subprocess.run([
            sys.executable, str(ROOT / "evidence_bundle.py"), "verify",
            "--bundle", str(self.bundle_path),
            "--preparer-allowed-signers-sha256", self.preparer_policy_sha256,
            "--reviewer-allowed-signers-sha256", self.reviewer_policy_sha256,
            "--report-out", str(report_path),
        ], text=True, capture_output=True)
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(json.loads(report_path.read_text(encoding="utf-8"))["decision"],
                         "VERIFIED_PORTABLE_ECONOMICS_EVIDENCE_BUNDLE")
        self.assertEqual(stat.S_IMODE(report_path.stat().st_mode), 0o600)

    def test_export_is_deterministic_and_refuses_overwrite(self):
        first_digest, _ = self._export(self.bundle_path)
        second_path = self.packet_case.root / "economics-evidence-copy.zip"
        second_digest, _ = self._export(second_path)
        self.assertEqual(first_digest, second_digest)
        self.assertEqual(self.bundle_path.read_bytes(), second_path.read_bytes())
        with self.assertRaisesRegex(bundle_module.BundleError, "new, non-symlink"):
            self._export(self.bundle_path)

    def test_bundle_restoration_requires_out_of_band_policy_pins(self):
        self._export(self.bundle_path)
        with self.assertRaisesRegex(bundle_module.BundleError, "allowed-signers policy"):
            bundle_module.verify_bundle(
                self.bundle_path,
                preparer_allowed_signers_sha256="0" * 64,
                reviewer_allowed_signers_sha256=self.reviewer_policy_sha256,
            )

    def test_changed_source_bytes_prevent_bundle_export(self):
        (self.packet_case.evidence / "invoice.json").write_bytes(b"changed invoice\n")
        with self.assertRaisesRegex(bundle_module.BundleError, "did not verify"):
            self._export(self.bundle_path)
        self.assertFalse(self.bundle_path.exists())

    def test_restore_rejects_member_digest_mismatch(self):
        self._export(self.bundle_path)
        tampered = self.packet_case.root / "tampered.zip"
        with zipfile.ZipFile(self.bundle_path, "r") as source:
            with zipfile.ZipFile(tampered, "w", compression=zipfile.ZIP_STORED) as target:
                for info in source.infolist():
                    data = source.read(info.filename)
                    if info.filename == "sources/invoice.json":
                        data = b"changed invoice\n"
                    target.writestr(info, data)
        tampered.chmod(0o600)
        with self.assertRaisesRegex(bundle_module.BundleError, "hashes or source list"):
            self._verify(tampered)

    def test_restore_rejects_traversal_and_missing_members(self):
        traversal = self.packet_case.root / "traversal.zip"
        with zipfile.ZipFile(traversal, "w", compression=zipfile.ZIP_STORED) as archive:
            info = zipfile.ZipInfo("../outside.json")
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(info, b"{}")
        traversal.chmod(0o600)
        with self.assertRaisesRegex(bundle_module.BundleError, "unsafe archive path"):
            self._verify(traversal)

        missing = self.packet_case.root / "missing.zip"
        with zipfile.ZipFile(missing, "w", compression=zipfile.ZIP_STORED):
            pass
        missing.chmod(0o600)
        with self.assertRaisesRegex(bundle_module.BundleError, "missing a required"):
            self._verify(missing)

    def test_restore_rejects_duplicate_and_unexpected_members(self):
        self._export(self.bundle_path)
        duplicate = self.packet_case.root / "duplicate.zip"
        with zipfile.ZipFile(self.bundle_path, "r") as source:
            with zipfile.ZipFile(duplicate, "w", compression=zipfile.ZIP_STORED) as target:
                entries = [(info, source.read(info.filename)) for info in source.infolist()]
                for info, data in entries:
                    target.writestr(info, data)
                target.writestr(entries[0][0], entries[0][1])
        duplicate.chmod(0o600)
        with self.assertRaisesRegex(bundle_module.BundleError, "duplicate paths"):
            self._verify(duplicate)

        extra = self.packet_case.root / "extra.zip"
        with zipfile.ZipFile(self.bundle_path, "r") as source:
            with zipfile.ZipFile(extra, "w", compression=zipfile.ZIP_STORED) as target:
                for info in source.infolist():
                    target.writestr(info, source.read(info.filename))
                extra_info = zipfile.ZipInfo("unexpected.json")
                extra_info.create_system = 3
                extra_info.external_attr = (stat.S_IFREG | 0o600) << 16
                target.writestr(extra_info, b"{}")
        extra.chmod(0o600)
        with self.assertRaisesRegex(bundle_module.BundleError, "unexpected, or not in deterministic order"):
            self._verify(extra)

    def test_restore_rejects_symlink_and_compressed_members(self):
        self._export(self.bundle_path)
        symlink = self.packet_case.root / "symlink-member.zip"
        with zipfile.ZipFile(self.bundle_path, "r") as source:
            with zipfile.ZipFile(symlink, "w", compression=zipfile.ZIP_STORED) as target:
                for info in source.infolist():
                    copied = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    copied.create_system = 3
                    copied.compress_type = zipfile.ZIP_STORED
                    copied.external_attr = ((stat.S_IFLNK | 0o777) << 16) if info.filename == "sources/invoice.json" else info.external_attr
                    target.writestr(copied, source.read(info.filename))
        symlink.chmod(0o600)
        with self.assertRaisesRegex(bundle_module.BundleError, "symlink, non-regular"):
            self._verify(symlink)

        compressed = self.packet_case.root / "compressed.zip"
        with zipfile.ZipFile(self.bundle_path, "r") as source:
            with zipfile.ZipFile(compressed, "w", compression=zipfile.ZIP_DEFLATED) as target:
                for info in source.infolist():
                    target.writestr(info.filename, source.read(info.filename))
        compressed.chmod(0o600)
        with self.assertRaisesRegex(bundle_module.BundleError, "symlink, non-regular, compressed"):
            self._verify(compressed)

    def test_restore_refuses_non_private_or_symlink_bundle(self):
        self._export(self.bundle_path)
        public = self.packet_case.root / "public.zip"
        public.write_bytes(self.bundle_path.read_bytes())
        public.chmod(0o644)
        with self.assertRaisesRegex(bundle_module.BundleError, "no group or world access"):
            self._verify(public)
        link = self.packet_case.root / "linked.zip"
        link.symlink_to(self.bundle_path)
        with self.assertRaisesRegex(bundle_module.BundleError, "regular non-symlink"):
            self._verify(link)


if __name__ == "__main__":
    unittest.main()
