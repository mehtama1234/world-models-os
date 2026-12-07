import hashlib
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from recovery_record_bundle import create_bundle, verify_bundle
from verify_recovery_record import CHECK_IDS, sign_record_bytes


TEMPLATE = Path(__file__).with_name("recovery-record.template.json")


class RecoveryRecordBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence = self.root / "evidence"
        self.evidence.mkdir()
        self.record_path = self.root / "recovery-record.json"
        self.record = json.loads(TEMPLATE.read_text())
        self.record_path.write_text(json.dumps(self.record, sort_keys=True, indent=2) + "\n")

    def _pass_record(self):
        record = self.record
        record["decision"] = "PASS"
        record["scope"] = {"source_deployment_ref": "deployment:source-1",
            "source_backup_utc": "2026-12-05T09:55:00Z", "encrypted_backup_ref": "object://recovery/bundle-1",
            "encrypted_backup_sha256": "a" * 64, "restore_target_ref": "deployment:isolated-restore-1",
            "recovery_started_utc": "2026-12-05T10:00:00Z", "recovery_completed_utc": "2026-12-05T10:01:00Z"}
        record["objectives"] = {"rpo_limit_seconds": 600, "rpo_actual_seconds": 300,
            "rto_limit_seconds": 120, "rto_actual_seconds": 60}
        record["review"] = {"operator_principal": "recovery-operator",
            "independent_reviewer_principal": "recovery-reviewer", "reviewed_utc": "2026-12-05T10:10:00Z",
            "review_status": "OPERATOR_REPORTED_UNVERIFIED"}
        for check_id in CHECK_IDS:
            path = self.evidence / "checks" / f"{check_id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            raw = json.dumps({"evidence": check_id}, sort_keys=True).encode()
            path.write_bytes(raw)
            record["checks"][check_id] = {"status": "PASS", "evidence": [
                {"path": f"checks/{check_id}.json", "sha256": hashlib.sha256(raw).hexdigest()}]}
        receipt = {"schema_version": 1, "receipt_id": "RETENTION-001", "observed_utc": "2026-12-05T09:00:00Z",
            "object": {"provider_ref": "provider:prod", "object_ref": "object://recovery/bundle-1",
                "version_id": "version-1", "sha256": "a" * 64, "size_bytes": 1024},
            "protection": {"server_side_encrypted": True, "versioning_enabled": True,
                "lock_mode": "COMPLIANCE", "retain_until_utc": "2027-12-05T09:00:00Z"},
            "policy": {"minimum_retention_days": 365, "access_policy_ref": "policy:recovery-read"}}
        receipt_raw = json.dumps(receipt, sort_keys=True).encode()
        (self.evidence / "offhost-retention-receipt.json").write_bytes(receipt_raw)
        provider_raw = b'{"capture":"operator-staged provider response"}'
        (self.evidence / "provider-retention-capture.json").write_bytes(provider_raw)
        record["checks"]["offhost_retention"]["evidence"] = [
            {"path": "offhost-retention-receipt.json", "sha256": hashlib.sha256(receipt_raw).hexdigest()},
            {"path": "provider-retention-capture.json", "sha256": hashlib.sha256(provider_raw).hexdigest()}]
        self.record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
        return record

    def _signed(self):
        self._pass_record()
        key = self.root / "reviewer-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
            check=True, capture_output=True, timeout=30)
        key_type, key_data, *_ = Path(f"{key}.pub").read_text().split()
        policy = self.root / "allowed_signers"
        policy.write_text(f"recovery-reviewer {key_type} {key_data}\n")
        signature = self.root / "recovery-record.json.sig"
        raw = self.record_path.read_bytes()
        sign_record_bytes(raw, signature, signing_key=key, principal="recovery-reviewer")
        return signature, policy, hashlib.sha256(policy.read_bytes()).hexdigest()

    def test_unsigned_not_run_bundle_is_deterministic_and_replays(self):
        first = self.root / "first.zip"
        second = self.root / "second.zip"
        created = create_bundle(record_path=self.record_path, evidence_root=self.evidence, output_path=first)
        create_bundle(record_path=self.record_path, evidence_root=self.evidence, output_path=second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(created["decision"], "NOT_RUN")
        result = verify_bundle(bundle_path=first)
        self.assertEqual(result["decision"], "NOT_RUN")
        self.assertFalse(result["assertions_authenticated"])
        with self.assertRaises(FileExistsError):
            create_bundle(record_path=self.record_path, evidence_root=self.evidence, output_path=first)

    def test_rejects_unsafe_archive_member_paths(self):
        bundle = self.root / "safe.zip"
        create_bundle(record_path=self.record_path, evidence_root=self.evidence, output_path=bundle)
        changed = self.root / "traversal.zip"
        with zipfile.ZipFile(bundle) as source, zipfile.ZipFile(changed, "w", zipfile.ZIP_STORED) as target:
            for info in source.infolist():
                target.writestr(info, source.read(info.filename))
            info = zipfile.ZipInfo("../escape", date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            target.writestr(info, b"unsafe")
        with self.assertRaisesRegex(ValueError, "unsafe member path"):
            verify_bundle(bundle_path=changed)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_signed_pass_bundle_replays_exact_evidence_and_review(self):
        signature, policy, pin = self._signed()
        bundle = self.root / "signed.zip"
        repeated = self.root / "signed-repeat.zip"
        created = create_bundle(record_path=self.record_path, evidence_root=self.evidence,
            output_path=bundle, signature_path=signature, allowed_signers_path=policy,
            allowed_signers_sha256=pin, principal="recovery-reviewer")
        create_bundle(record_path=self.record_path, evidence_root=self.evidence,
            output_path=repeated, signature_path=signature, allowed_signers_path=policy,
            allowed_signers_sha256=pin, principal="recovery-reviewer")
        self.assertEqual(bundle.read_bytes(), repeated.read_bytes())
        self.assertEqual(created["decision"], "PASS")
        result = verify_bundle(bundle_path=bundle, allowed_signers_sha256=pin,
            principal="recovery-reviewer")
        self.assertEqual(result["decision"], "PASS")
        self.assertTrue(result["signature_verified"])
        self.assertFalse(result["assertions_authenticated"])
        with self.assertRaisesRegex(ValueError, "caller-pinned digest"):
            verify_bundle(bundle_path=bundle, allowed_signers_sha256="0" * 64,
                principal="recovery-reviewer")

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_cli_creates_and_verifies_signed_packet(self):
        signature, policy, pin = self._signed()
        bundle = self.root / "cli.zip"
        cli = Path(__file__).with_name("recovery_record_bundle.py")
        created = subprocess.run([sys.executable, str(cli), "create", "--record", str(self.record_path),
            "--evidence-root", str(self.evidence), "--output", str(bundle), "--signature", str(signature),
            "--allowed-signers", str(policy), "--allowed-signers-sha256", pin, "--principal", "recovery-reviewer"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(created.returncode, 0, created.stderr)
        verified = subprocess.run([sys.executable, str(cli), "verify", "--bundle", str(bundle),
            "--allowed-signers-sha256", pin, "--principal", "recovery-reviewer"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(json.loads(verified.stdout)["decision"], "PASS")

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_resealed_bundle_with_bad_signature_is_rejected(self):
        signature, policy, pin = self._signed()
        bundle = self.root / "signed.zip"
        create_bundle(record_path=self.record_path, evidence_root=self.evidence, output_path=bundle,
            signature_path=signature, allowed_signers_path=policy, allowed_signers_sha256=pin,
            principal="recovery-reviewer")
        changed = self.root / "changed.zip"
        with zipfile.ZipFile(bundle) as source:
            manifest = json.loads(source.read("manifest.json"))
            members = {info.filename: source.read(info.filename) for info in source.infolist()
                if info.filename != "manifest.json"}
        members["recovery-record.json.sig"] = b"invalid signature\n"
        for entry in manifest["members"]:
            if entry["path"] == "recovery-record.json.sig":
                raw = members[entry["path"]]
                entry["sha256"] = hashlib.sha256(raw).hexdigest()
                entry["size_bytes"] = len(raw)
        with zipfile.ZipFile(changed, "w", zipfile.ZIP_STORED) as target:
            for name, raw in sorted(members.items()):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o600) << 16
                target.writestr(info, raw)
            info = zipfile.ZipInfo("manifest.json", date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            target.writestr(info, json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        with self.assertRaisesRegex(ValueError, "OpenSSH signature operation failed"):
            verify_bundle(bundle_path=changed, allowed_signers_sha256=pin,
                principal="recovery-reviewer")

    def test_pass_record_requires_signature(self):
        self._pass_record()
        with self.assertRaisesRegex(ValueError, "require a signed reviewer packet"):
            create_bundle(record_path=self.record_path, evidence_root=self.evidence,
                output_path=self.root / "unsigned-pass.zip")


if __name__ == "__main__":
    unittest.main()
