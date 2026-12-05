import hashlib
import io
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import protected_backup as protected


class FakeAge:
    def __init__(self):
        self.commands = []

    def __call__(self, command, *, check, capture_output, timeout):
        self.commands.append(command)
        output = Path(command[command.index("--output") + 1])
        if "--encrypt" in command:
            archive = Path(command[-1]).read_bytes()
            output.write_bytes(b"AGE1" + archive[::-1])
            return subprocess.CompletedProcess(command, 0, b"", b"")
        encrypted = Path(command[-1]).read_bytes()
        if not encrypted.startswith(b"AGE1"):
            return subprocess.CompletedProcess(command, 1, b"", b"private error")
        output.write_bytes(encrypted[4:][::-1])
        return subprocess.CompletedProcess(command, 0, b"", b"")


class FakeSSHKeygen:
    def __init__(self):
        self.commands = []

    def __call__(self, command, *, check, capture_output, timeout, input=None):
        self.commands.append((command, input))
        if command[2] == "sign":
            Path(f"{command[-1]}.sig").write_bytes(b"SSH-SIGNATURE")
        return subprocess.CompletedProcess(command, 0, b"Good signature", b"")


def _write_tar(path: Path, members: dict[str, bytes]):
    with tarfile.open(path, "w") as archive:
        for name, data in members.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))


class ProtectedBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.dump = self.root / "worldos.dump"
        self.dump.write_bytes(b"sensitive postgres dump bytes")
        self.sidecar = Path(f"{self.dump}.sha256")
        self.sidecar.write_text(hashlib.sha256(self.dump.read_bytes()).hexdigest() + "\n")
        self.identity = self.root / "age-identity.txt"
        self.identity.write_text("AGE-SECRET-IDENTITY-MOCK")
        self.identity.chmod(0o600)
        self.age = FakeAge()
        self.ssh_keygen = FakeSSHKeygen()
        self.inspect_patcher = patch.object(protected, "inspect_backup", side_effect=self.inspect)
        self.inspect_patcher.start()
        self.addCleanup(self.inspect_patcher.stop)
        self.addCleanup(self.temp.cleanup)

    def inspect(self, backup):
        backup = Path(backup)
        sidecar = Path(f"{backup}.sha256")
        digest = hashlib.sha256(backup.read_bytes()).hexdigest()
        if sidecar.read_text().strip() != digest:
            raise ValueError("PostgreSQL backup SHA-256 does not match its sidecar.")
        return {"format": "pg_dump_custom", "sha256": digest, "size_bytes": backup.stat().st_size}

    def encrypt(self, encrypted=None):
        target = encrypted or self.root / "worldos.dump.tar.age"
        result = protected.encrypt_backup(self.dump, target, recipient="age1publicrecipient",
                                          runner=self.age)
        return target, result

    def test_encrypts_verified_dump_without_overwriting(self):
        destination, report = self.encrypt()
        self.assertEqual(report["format"], "worldos_age_tar_v1")
        self.assertEqual(report["ciphertext_sha256"], hashlib.sha256(destination.read_bytes()).hexdigest())
        self.assertNotIn(self.dump.read_bytes(), destination.read_bytes())
        self.assertEqual(self.age.commands[0][2:4], ["--recipient", "age1publicrecipient"])
        self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_encrypt_refuses_to_replace_existing_ciphertext(self):
        destination = self.root / "keep.age"
        destination.write_bytes(b"keep this ciphertext")
        with self.assertRaises(FileExistsError):
            self.encrypt(destination)
        self.assertEqual(destination.read_bytes(), b"keep this ciphertext")

    def test_encrypt_rejects_symlinked_plaintext_or_destination(self):
        backup_link = self.root / "backup-link.dump"
        backup_link.symlink_to(self.dump)
        with self.assertRaisesRegex(ValueError, "must not be symlinks"):
            protected.encrypt_backup(backup_link, self.root / "backup.age",
                                     recipient="age1publicrecipient", runner=self.age)
        destination_link = self.root / "destination.age"
        destination_link.symlink_to(self.root / "missing.age")
        with self.assertRaisesRegex(ValueError, "destination must not be a symlink"):
            protected.encrypt_backup(self.dump, destination_link,
                                     recipient="age1publicrecipient", runner=self.age)

    def test_verify_decrypts_bundle_and_checks_dump_sidecar(self):
        destination, _ = self.encrypt()
        result = protected.verify_encrypted_backup(destination, identity_file=self.identity, runner=self.age)
        self.assertTrue(result["verified"])
        self.assertEqual(result["plaintext_dump_sha256"], hashlib.sha256(self.dump.read_bytes()).hexdigest())
        self.assertIn("origin and off-host retention not verified", result["verification_scope"])

    def test_verify_rejects_changed_ciphertext(self):
        destination, _ = self.encrypt()
        destination.write_bytes(b"tampered")
        with self.assertRaisesRegex(RuntimeError, "age operation failed"):
            protected.verify_encrypted_backup(destination, identity_file=self.identity, runner=self.age)

    def test_verify_rejects_mismatched_inner_checksum(self):
        archive_path = self.root / "bad.tar"
        _write_tar(archive_path, {"worldos.dump": b"dump", "worldos.dump.sha256": b"0" * 64})
        encrypted = self.root / "bad.age"
        encrypted.write_bytes(b"AGE1" + archive_path.read_bytes()[::-1])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            protected.verify_encrypted_backup(encrypted, identity_file=self.identity, runner=self.age)

    def test_decrypt_rejects_path_traversal_archive_member(self):
        archive_path = self.root / "traversal.tar"
        _write_tar(archive_path, {"../escape": b"owned", "worldos.dump.sha256": b"0" * 64})
        encrypted = self.root / "traversal.age"
        encrypted.write_bytes(b"AGE1" + archive_path.read_bytes()[::-1])
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "exactly the dump and checksum"):
                protected._decrypt_bundle(encrypted, Path(directory), identity_file=self.identity,
                                          age="age", runner=self.age)
        self.assertFalse((self.root.parent / "escape").exists())

    def test_decrypt_rejects_unexpected_archive_members(self):
        archive_path = self.root / "extra.tar"
        _write_tar(archive_path, {"worldos.dump": b"dump", "worldos.dump.sha256": b"0" * 64,
                                  "extra": b"not part of the bundle"})
        encrypted = self.root / "extra.age"
        encrypted.write_bytes(b"AGE1" + archive_path.read_bytes()[::-1])
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "too many members"):
                protected._decrypt_bundle(encrypted, Path(directory), identity_file=self.identity,
                                          age="age", runner=self.age)

    def test_decrypt_rejects_unprotected_identity_file_permissions(self):
        destination, _ = self.encrypt()
        self.identity.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "permissions must exclude"):
            protected.verify_encrypted_backup(destination, identity_file=self.identity, runner=self.age)

    def test_decrypt_rejects_symlinked_identity(self):
        destination, _ = self.encrypt()
        identity_link = self.root / "identity-link"
        identity_link.symlink_to(self.identity)
        with self.assertRaisesRegex(ValueError, "identity file must not be a symlink"):
            protected.verify_encrypted_backup(destination, identity_file=identity_link, runner=self.age)

    def test_restore_decrypts_into_private_temp_and_calls_postgres_restore(self):
        encrypted, _ = self.encrypt()
        captured = {}

        def restore(dump, target_env):
            dump = Path(dump)
            captured["dump"] = dump
            captured["bytes"] = dump.read_bytes()
            captured["checksum"] = Path(f"{dump}.sha256").read_text().strip()
            captured["target_env"] = target_env
            return {"restored_to_database": "worldos_restore", "sha256": hashlib.sha256(dump.read_bytes()).hexdigest()}

        with patch.object(protected, "restore_backup", side_effect=restore):
            result = protected.restore_encrypted_backup(encrypted, "WORLDOS_RESTORE_URL",
                identity_file=self.identity, runner=self.age)
        self.assertEqual(captured["bytes"], self.dump.read_bytes())
        self.assertEqual(captured["target_env"], "WORLDOS_RESTORE_URL")
        self.assertEqual(captured["checksum"], hashlib.sha256(self.dump.read_bytes()).hexdigest())
        self.assertFalse(captured["dump"].exists())
        self.assertEqual(result["restored_to_database"], "worldos_restore")

    def test_signs_ciphertext_manifest_and_verifies_allowlisted_principal(self):
        encrypted, _ = self.encrypt()
        signing_key = self.root / "backup-signing-key"
        signing_key.write_text("mock private key")
        signing_key.chmod(0o600)
        allowed_signers = self.root / "allowed_signers"
        allowed_signers.write_text("worldos-backup ssh-ed25519 AAAA-mock\n")
        manifest = self.root / "backup.manifest.json"
        signature = self.root / "backup.manifest.json.sig"

        report = protected.sign_encrypted_backup(
            encrypted, manifest, signature, signing_key=signing_key,
            principal="worldos-backup", runner=self.ssh_keygen,
        )
        verified = protected.verify_encrypted_backup_signature(
            encrypted, manifest, signature, allowed_signers,
            principal="worldos-backup", runner=self.ssh_keygen,
        )

        self.assertTrue(report["signature_created"])
        self.assertTrue(verified["signature_verified"])
        self.assertEqual(verified["ciphertext_sha256"], hashlib.sha256(encrypted.read_bytes()).hexdigest())
        self.assertEqual(self.ssh_keygen.commands[-1][1], manifest.read_bytes())
        self.assertIn("key custody and operator identity are deployment-owned",
                      verified["verification_scope"])

    def test_signature_verification_rejects_changed_ciphertext_before_public_key_check(self):
        encrypted, _ = self.encrypt()
        signing_key = self.root / "backup-signing-key"
        signing_key.write_text("mock private key")
        signing_key.chmod(0o600)
        allowed_signers = self.root / "allowed_signers"
        allowed_signers.write_text("worldos-backup ssh-ed25519 AAAA-mock\n")
        manifest = self.root / "backup.manifest.json"
        signature = self.root / "backup.manifest.json.sig"
        protected.sign_encrypted_backup(encrypted, manifest, signature,
                                        signing_key=signing_key, principal="worldos-backup",
                                        runner=self.ssh_keygen)
        encrypted.write_bytes(b"changed ciphertext")
        calls_before = len(self.ssh_keygen.commands)
        with self.assertRaisesRegex(ValueError, "does not bind the exact encrypted"):
            protected.verify_encrypted_backup_signature(
                encrypted, manifest, signature, allowed_signers,
                principal="worldos-backup", runner=self.ssh_keygen,
            )
        self.assertEqual(len(self.ssh_keygen.commands), calls_before)

    def test_signature_verification_rejects_wrong_principal_and_duplicate_manifest_keys(self):
        encrypted, _ = self.encrypt()
        signing_key = self.root / "backup-signing-key"
        signing_key.write_text("mock private key")
        signing_key.chmod(0o600)
        allowed_signers = self.root / "allowed_signers"
        allowed_signers.write_text("worldos-backup ssh-ed25519 AAAA-mock\n")
        manifest = self.root / "backup.manifest.json"
        signature = self.root / "backup.manifest.json.sig"
        protected.sign_encrypted_backup(encrypted, manifest, signature,
                                        signing_key=signing_key, principal="worldos-backup",
                                        runner=self.ssh_keygen)
        with self.assertRaisesRegex(ValueError, "invalid or unexpected values"):
            protected.verify_encrypted_backup_signature(
                encrypted, manifest, signature, allowed_signers,
                principal="other-principal", runner=self.ssh_keygen,
            )
        manifest.write_text('{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            protected.verify_encrypted_backup_signature(
                encrypted, manifest, signature, allowed_signers,
                principal="worldos-backup", runner=self.ssh_keygen,
            )

    def test_sign_refuses_weak_key_permissions_and_never_overwrites_outputs(self):
        encrypted, _ = self.encrypt()
        signing_key = self.root / "backup-signing-key"
        signing_key.write_text("mock private key")
        signing_key.chmod(0o644)
        manifest = self.root / "backup.manifest.json"
        signature = self.root / "backup.manifest.json.sig"
        with self.assertRaisesRegex(ValueError, "permissions must exclude"):
            protected.sign_encrypted_backup(encrypted, manifest, signature,
                                            signing_key=signing_key, principal="worldos-backup",
                                            runner=self.ssh_keygen)
        signing_key.chmod(0o600)
        manifest.write_text("keep")
        with self.assertRaises(FileExistsError):
            protected.sign_encrypted_backup(encrypted, manifest, signature,
                                            signing_key=signing_key, principal="worldos-backup",
                                            runner=self.ssh_keygen)
        self.assertEqual(manifest.read_text(), "keep")

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client is unavailable")
    def test_real_openssh_key_signs_and_verifies_exact_ciphertext_manifest(self):
        encrypted, _ = self.encrypt()
        signing_key = self.root / "backup-signing-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(signing_key)],
                       check=True, capture_output=True, timeout=30)
        allowed_signers = self.root / "allowed_signers"
        key_type, key_data, *_ = Path(f"{signing_key}.pub").read_text().split()
        allowed_signers.write_text(f"worldos-backup {key_type} {key_data}\n")
        manifest = self.root / "backup.manifest.json"
        signature = self.root / "backup.manifest.json.sig"

        protected.sign_encrypted_backup(encrypted, manifest, signature,
                                        signing_key=signing_key, principal="worldos-backup")
        verified = protected.verify_encrypted_backup_signature(
            encrypted, manifest, signature, allowed_signers, principal="worldos-backup",
        )
        self.assertTrue(verified["signature_verified"])
        encrypted.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "does not bind the exact encrypted"):
            protected.verify_encrypted_backup_signature(
                encrypted, manifest, signature, allowed_signers, principal="worldos-backup",
            )

    def test_signed_restore_requires_a_complete_signature_policy_and_verifies_before_restore(self):
        encrypted, _ = self.encrypt()
        with self.assertRaisesRegex(ValueError, "must be provided together"):
            protected.restore_encrypted_backup(
                encrypted, "WORLDOS_RESTORE_URL", identity_file=self.identity,
                manifest=self.root / "manifest.json",
            )
        with patch.object(protected, "verify_encrypted_backup_signature",
                          side_effect=ValueError("signature rejected")) as verify_signature, \
                patch.object(protected, "restore_backup") as restore:
            with self.assertRaisesRegex(ValueError, "signature rejected"):
                protected.restore_encrypted_backup(
                    encrypted, "WORLDOS_RESTORE_URL", identity_file=self.identity,
                    manifest=self.root / "manifest.json", signature=self.root / "manifest.sig",
                    allowed_signers=self.root / "allowed_signers", principal="worldos-backup",
                    runner=self.age,
                )
        verify_signature.assert_called_once()
        restore.assert_not_called()


if __name__ == "__main__":
    unittest.main()
