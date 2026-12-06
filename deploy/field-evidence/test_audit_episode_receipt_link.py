import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path
import tempfile
import unittest

from audit_episode_receipt_link import audit_link, main, _load_object, _serialize, _write_private_exclusive
from episode_audit_attestation import sign_report, verify_report
from verify_source_files import verify_sources


class AuditEpisodeReceiptLinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "approved-store"
        self.root.mkdir()
        self.source = self.root / "runs" / "run-001.bin"
        self.source.parent.mkdir()
        self.source.write_bytes(b"opaque physical evidence fixture\x00\x01")
        self.source_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.manifest = self.base / "manifest.json"
        self.manifest.write_text(json.dumps({
            "schema": "worldos-field-evidence-source-manifest/v2",
            "episode_binding": {
                "site": "site-a", "task_family": "bin-picking", "episode_id": "episode-001",
                "physical_run_ref": "run-001", "policy_revision": "policy-r7", "setup_id": "setup-1",
                "sampling_frame_ref": "frame-1", "recorded_at": "2026-12-06T00:00:00+00:00",
                "study_ref": "opaque-study-001", "trial_ref": "opaque-trial-001",
            },
            "files": [{"reference": "opaque-run-001", "path": "runs/run-001.bin", "sha256": self.source_hash}],
        }), encoding="utf-8")
        self.receipt = self.base / "receipt.json"
        self.receipt_bytes = _serialize(verify_sources(self.manifest, self.root))
        self.receipt.write_bytes(self.receipt_bytes)
        self.signing_key = self.base / "source-receipt-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.signing_key)],
                       check=True, capture_output=True)
        public = Path(str(self.signing_key) + ".pub").read_text().split()
        self.allowed_signers = self.base / "source-receipt-allowed-signers"
        self.allowed_signers.write_text(f"partner-source-verifier {public[0]} {public[1]}\n")
        self.allowed_signers_sha256 = hashlib.sha256(self.allowed_signers.read_bytes()).hexdigest()
        self.auditor_policy_sha256 = self.allowed_signers_sha256
        self.signature = Path(str(self.receipt) + ".sig")
        self.sign_receipt()
        self.episode = self.base / "episode.json"
        self.write_episode()

    def tearDown(self):
        self.temp.cleanup()

    def sign_receipt(self):
        self.signature.unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(self.signing_key), "-n",
                        "worldos-field-evidence-source-verification-v1", str(self.receipt)],
                       check=True, capture_output=True)

    def write_episode(self, **updates):
        value = {
            "episode_manifest_id": "episode_manifest_0123456789abcdef",
            "manifest_sha256": "a" * 64,
            "site": "site-a", "task_family": "bin-picking", "episode_id": "episode-001",
            "physical_run_ref": "run-001", "policy_revision": "policy-r7", "setup_id": "setup-1",
            "sampling_frame_ref": "frame-1", "recorded_at": "2026-12-06T00:00:00+00:00",
            "study_ref": "opaque-study-001",
            "trial_ref": "opaque-trial-001",
            "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
            "source_episode_sha256": self.source_hash,
            "source_verification_receipt_ref": "partner-receipt-001",
            "source_verification_receipt_sha256": hashlib.sha256(self.receipt_bytes).hexdigest(),
            "source_verification_claimed_source_sha256": self.source_hash,
            "source_verification_receipt_link_status": "REFERENCE_RECORDED_UNVERIFIED",
            "source_verification_receipt_content_status": "NOT_FETCHED",
        }
        value.update(updates)
        self.episode.write_text(json.dumps(value), encoding="utf-8")

    def audit(self):
        return audit_link(self.episode, self.receipt, self.manifest, self.root, self.signature,
                          self.allowed_signers, "partner-source-verifier", self.allowed_signers_sha256,
                          self.signing_key, "partner-source-verifier", self.auditor_policy_sha256,
                          self.allowed_signers)

    def test_valid_inputs_produce_bounded_path_free_report(self):
        report = self.audit()
        self.assertEqual(report["schema"], "worldos-episode-source-receipt-audit/v3")
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["study_ref"], "opaque-study-001")
        self.assertEqual(report["trial_ref"], "opaque-trial-001")
        self.assertEqual(report["receipt_content_status"], "LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY")
        self.assertTrue(report["receipt_signature_verified"])
        self.assertTrue(report["source_manifest_binding_verified"])
        self.assertFalse(report["receipt_signer_identity_verified"])
        self.assertEqual(report["auditor_attestation"]["principal"], "partner-source-verifier")
        self.assertEqual(report["source_reference_in_receipt"], "opaque-run-001")
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertNotIn("runs/run-001.bin", json.dumps(report))

    def test_episode_metadata_must_match_signed_source_manifest_binding(self):
        self.write_episode(physical_run_ref="other-run")
        with self.assertRaisesRegex(ValueError, "binding does not match"):
            self.audit()

    def test_receipt_digest_must_match_episode_link(self):
        self.receipt.write_bytes(self.receipt_bytes + b" ")
        with self.assertRaisesRegex(ValueError, "receipt bytes do not match"):
            self.audit()

    def test_receipt_signature_requires_configured_principal_and_policy_pin(self):
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            audit_link(self.episode, self.receipt, self.manifest, self.root, self.signature,
                       self.allowed_signers, "different-principal", self.allowed_signers_sha256,
                       self.signing_key, "partner-source-verifier", self.auditor_policy_sha256,
                       self.allowed_signers)
        with self.assertRaisesRegex(ValueError, "does not match its pinned digest"):
            audit_link(self.episode, self.receipt, self.manifest, self.root, self.signature,
                       self.allowed_signers, "partner-source-verifier", "f" * 64,
                       self.signing_key, "partner-source-verifier", self.auditor_policy_sha256,
                       self.allowed_signers)

    def test_tampered_signature_fails_closed(self):
        self.signature.write_bytes(b"not a valid OpenSSH signature")
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            self.audit()

    def test_source_bytes_are_recomputed(self):
        self.source.write_bytes(b"changed source")
        with self.assertRaisesRegex(ValueError, "source hash mismatch"):
            self.audit()

    def test_episode_source_and_receipt_claim_must_agree(self):
        self.write_episode(source_verification_claimed_source_sha256="b" * 64)
        with self.assertRaisesRegex(ValueError, "claimed source digest"):
            self.audit()

    def test_auditor_attestation_binds_report_and_pinned_policy(self):
        report = self.audit()
        verify_report(report, self.allowed_signers, "partner-source-verifier", self.auditor_policy_sha256)
        changed = dict(report)
        changed["trial_ref"] = "different-trial"
        with self.assertRaisesRegex(ValueError, "report digest"):
            verify_report(changed, self.allowed_signers, "partner-source-verifier", self.auditor_policy_sha256)
        with self.assertRaisesRegex(ValueError, "principal"):
            verify_report(report, self.allowed_signers, "different-principal", self.auditor_policy_sha256)
        with self.assertRaisesRegex(ValueError, "configured pin"):
            verify_report(report, self.allowed_signers, "partner-source-verifier", "f" * 64)

    def test_auditor_private_key_must_be_private_regular_and_not_a_symlink(self):
        original_mode = stat.S_IMODE(self.signing_key.stat().st_mode)
        self.signing_key.chmod(0o644)
        try:
            with self.assertRaisesRegex(ValueError, "owned regular file with private permissions"):
                self.audit()
        finally:
            self.signing_key.chmod(original_mode)
        key_link = self.base / "auditor-key-link"
        key_link.symlink_to(self.signing_key)
        with self.assertRaisesRegex(ValueError, "cannot safely read auditor signing key"):
            sign_report({"schema": "test"}, key_link, "partner-source-verifier", self.auditor_policy_sha256)

    def test_report_creation_rejects_key_outside_the_pinned_auditor_policy(self):
        other_key = self.base / "unlisted-auditor-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(other_key)],
                       check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            audit_link(self.episode, self.receipt, self.manifest, self.root, self.signature,
                       self.allowed_signers, "partner-source-verifier", self.allowed_signers_sha256,
                       other_key, "partner-source-verifier", self.auditor_policy_sha256,
                       self.allowed_signers)

    def test_cli_verifies_saved_report_without_auditor_private_key(self):
        self.write_episode(source_verification_receipt_ref="partner-receipt-µ")
        output = self.base / "episode-audit.json"
        common = ["--episode", str(self.episode), "--receipt", str(self.receipt),
                  "--manifest", str(self.manifest), "--root", str(self.root),
                  "--signature", str(self.signature), "--allowed-signers", str(self.allowed_signers),
                  "--principal", "partner-source-verifier", "--allowed-signers-sha256", self.allowed_signers_sha256,
                  "--auditor-principal", "partner-source-verifier",
                  "--auditor-allowed-signers-sha256", self.auditor_policy_sha256,
                  "--auditor-allowed-signers", str(self.allowed_signers)]
        self.assertEqual(main(["--create", str(output), *common,
                               "--auditor-signing-key", str(self.signing_key)]), 0)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        original = output.read_bytes()
        self.assertEqual(main(["--create", str(output), *common,
                               "--auditor-signing-key", str(self.signing_key)]), 1)
        self.assertEqual(output.read_bytes(), original)
        self.signing_key.unlink()
        self.assertEqual(main(["--verify", str(output), *common]), 0)

    def test_create_rejects_symlink_output_and_non_private_directory(self):
        target = self.base / "target.json"
        target.write_text("preserve", encoding="utf-8")
        link = self.base / "link.json"
        link.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "already exists"):
            _write_private_exclusive(link, b"replace")
        self.assertEqual(target.read_text(encoding="utf-8"), "preserve")
        public_dir = self.base / "public"
        public_dir.mkdir(mode=0o755)
        public_dir.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "private mode-0700"):
            _write_private_exclusive(public_dir / "audit.json", b"report")

    def test_create_rejects_symlinked_parent_directory(self):
        private_dir = self.base / "real-private"
        private_dir.mkdir(mode=0o700)
        private_dir.chmod(0o700)
        alias = self.base / "private-alias"
        alias.symlink_to(private_dir, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinked directories"):
            _write_private_exclusive(alias / "audit.json", b"report")
        self.assertFalse((private_dir / "audit.json").exists())

    def test_only_explicit_unverified_link_status_is_accepted(self):
        self.write_episode(source_verification_receipt_content_status="FETCHED")
        with self.assertRaisesRegex(ValueError, "NOT_FETCHED"):
            self.audit()

    def test_duplicate_episode_json_keys_fail_closed(self):
        self.episode.write_text('{"manifest_sha256":"' + "a" * 64 + '","manifest_sha256":"' + "b" * 64 + '"}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            self.audit()

    def test_json_input_loader_rejects_symlinks_and_special_files(self):
        linked_episode = self.base / "linked-episode.json"
        linked_episode.symlink_to(self.episode)
        with self.assertRaisesRegex(ValueError, "without symlink traversal"):
            _load_object(linked_episode, 1024, "episode response")
        fifo = self.base / "episode.pipe"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ValueError, "regular file"):
            _load_object(fifo, 1024, "episode response")

    def test_duplicate_matching_source_digest_is_ambiguous(self):
        value = json.loads(self.manifest.read_text())
        item = dict(value["files"][0], reference="opaque-run-002")
        item["path"] = "runs/run-002.bin"
        (self.root / item["path"]).write_bytes(self.source.read_bytes())
        value["files"].append(item)
        self.manifest.write_text(json.dumps(value), encoding="utf-8")
        self.receipt.write_bytes(_serialize(verify_sources(self.manifest, self.root)))
        self.receipt_bytes = self.receipt.read_bytes()
        self.sign_receipt()
        self.write_episode(source_verification_receipt_sha256=hashlib.sha256(self.receipt_bytes).hexdigest())
        with self.assertRaisesRegex(ValueError, "exactly one verified source"):
            self.audit()


if __name__ == "__main__":
    unittest.main()
