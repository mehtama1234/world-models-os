import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from verify_source_files import verify_sources
from secure_file_paths import (
    read_bounded_regular_file,
    read_owned_private_regular_file,
    unlink_private_file,
    write_private_file_exclusive,
)


SCHEMA = "worldos-field-evidence-source-manifest/v1"


class VerifySourceFilesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "approved-store"
        self.root.mkdir()
        self.source = self.root / "runs" / "run-001.bin"
        self.source.parent.mkdir()
        self.source.write_bytes(b"opaque physical evidence fixture\x00\x01")
        self.manifest = self.base / "source-manifest.json"
        self.write_manifest()

    def tearDown(self):
        self.temp.cleanup()

    def write_manifest(self, **updates):
        value = {
            "schema": SCHEMA,
            "files": [{
                "reference": "opaque-run-001",
                "path": "runs/run-001.bin",
                "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
            }],
        }
        value.update(updates)
        self.manifest.write_text(json.dumps(value), encoding="utf-8")
        return value

    def test_receipt_matches_exact_bytes_without_echoing_paths(self):
        first = verify_sources(self.manifest, self.root)
        second = verify_sources(self.manifest, self.root)
        self.assertEqual(first, second)
        self.assertEqual(first["decision"], "PASS")
        self.assertEqual(first["verified_file_count"], 1)
        self.assertEqual(first["files"][0]["status"], "BYTES_MATCHED")
        self.assertEqual(first["files"][0]["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertNotIn("runs/run-001.bin", json.dumps(first))
        self.assertNotIn(str(self.root), json.dumps(first))

    def test_modified_source_fails_hash_check(self):
        self.source.write_bytes(b"changed source")
        with self.assertRaisesRegex(ValueError, "source hash mismatch"):
            verify_sources(self.manifest, self.root)

    def test_path_traversal_and_absolute_paths_are_rejected(self):
        for unsafe in ("../secret", "/etc/passwd", "runs/../../secret", "runs\\secret"):
            with self.subTest(path=unsafe):
                self.write_manifest(files=[{
                    "reference": "opaque-run-001", "path": unsafe, "sha256": "a" * 64,
                }])
                with self.assertRaisesRegex(ValueError, "stay below the evidence root|relative POSIX path"):
                    verify_sources(self.manifest, self.root)

    def test_symlink_file_is_rejected(self):
        link = self.root / "runs" / "link.bin"
        link.symlink_to(self.source)
        self.write_manifest(files=[{
            "reference": "opaque-run-001", "path": "runs/link.bin",
            "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
        }])
        with self.assertRaisesRegex(ValueError, "safely open"):
            verify_sources(self.manifest, self.root)

    def test_symlink_directory_is_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "run.bin").write_bytes(self.source.read_bytes())
        (self.root / "redirect").symlink_to(outside, target_is_directory=True)
        self.write_manifest(files=[{
            "reference": "opaque-run-001", "path": "redirect/run.bin",
            "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
        }])
        with self.assertRaisesRegex(ValueError, "safely open"):
            verify_sources(self.manifest, self.root)

    def test_non_regular_fifo_is_rejected_without_waiting_for_a_writer(self):
        fifo = self.root / "runs" / "stream.fifo"
        os.mkfifo(fifo)
        self.write_manifest(files=[{
            "reference": "opaque-run-001", "path": "runs/stream.fifo", "sha256": "a" * 64,
        }])
        with self.assertRaisesRegex(ValueError, "regular file"):
            verify_sources(self.manifest, self.root)

    def test_symlink_evidence_root_is_rejected(self):
        alias = self.base / "root-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "real directory"):
            verify_sources(self.manifest, alias)

    def test_duplicate_json_keys_fail_closed(self):
        self.manifest.write_text(
            '{"schema":"worldos-field-evidence-source-manifest/v1",'
            '"files":[{"reference":"opaque-run-001","reference":"other",'
            '"path":"runs/run-001.bin","sha256":"' + "a" * 64 + '"}]}',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            verify_sources(self.manifest, self.root)

    def test_duplicate_reference_and_path_are_rejected(self):
        expected = hashlib.sha256(self.source.read_bytes()).hexdigest()
        item = {"reference": "opaque-run-001", "path": "runs/run-001.bin", "sha256": expected}
        for files, error in (
            ([item, {**item, "path": "runs/other.bin"}], "duplicate source reference"),
            ([item, {**item, "reference": "opaque-run-002"}], "duplicate source path"),
        ):
            with self.subTest(error=error):
                self.write_manifest(files=files)
                with self.assertRaisesRegex(ValueError, error):
                    verify_sources(self.manifest, self.root)

    def test_unknown_manifest_fields_are_rejected(self):
        self.write_manifest(consent_status="ACCEPTED")
        with self.assertRaisesRegex(ValueError, "exactly schema and files"):
            verify_sources(self.manifest, self.root)

    def test_empty_manifest_is_rejected(self):
        self.write_manifest(files=[])
        with self.assertRaisesRegex(ValueError, "nonempty array"):
            verify_sources(self.manifest, self.root)

    def test_oversized_manifest_is_rejected(self):
        self.manifest.write_bytes(b" " * (16 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "exceeds 16777216 bytes"):
            verify_sources(self.manifest, self.root)

    def test_manifest_symlink_parent_and_fifo_are_rejected(self):
        link = self.base / "manifest-link.json"
        link.symlink_to(self.manifest)
        with self.assertRaisesRegex(ValueError, "without symlink traversal"):
            verify_sources(link, self.root)
        alias = self.base / "manifest-dir-alias"
        real_dir = self.base / "manifest-dir"
        real_dir.mkdir()
        alias.symlink_to(real_dir, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinked directories"):
            read_bounded_regular_file(alias / "manifest.json", 1024, "manifest")
        fifo = self.base / "manifest.fifo"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ValueError, "regular file"):
            verify_sources(fifo, self.root)

    def test_manifest_read_rejects_changes_during_capture(self):
        real_read = os.read
        changed = False

        def mutate_then_read(fd, size):
            nonlocal changed
            if not changed:
                changed = True
                self.manifest.write_bytes(b"{}")
            return real_read(fd, size)

        with patch("secure_file_paths.os.read", side_effect=mutate_then_read):
            with self.assertRaisesRegex(ValueError, "changed while being read"):
                read_bounded_regular_file(self.manifest, 16 * 1024 * 1024, "manifest")

    def test_private_output_is_mode_0600_exclusive_and_path_anchored(self):
        output = self.base / "receipt.json"
        with patch("secure_file_paths.os.fsync", wraps=os.fsync) as fsync:
            write_private_file_exclusive(output, b"receipt")
        self.assertEqual(fsync.call_count, 2)
        self.assertEqual(output.read_bytes(), b"receipt")
        self.assertEqual(os.stat(output).st_mode & 0o777, 0o600)
        self.assertEqual(list(self.base.glob(".worldos-artifact-*.tmp")), [])
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            write_private_file_exclusive(output, b"replacement")
        self.assertEqual(output.read_bytes(), b"receipt")

        real = self.base / "real-output"
        real.mkdir(mode=0o700)
        alias = self.base / "output-alias"
        alias.symlink_to(real, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinked directories"):
            write_private_file_exclusive(alias / "receipt.json", b"receipt")

        with patch("secure_file_paths.os.fsync", wraps=os.fsync) as fsync:
            unlink_private_file(output)
        self.assertEqual(fsync.call_count, 1)
        self.assertFalse(output.exists())

    def test_private_output_sync_failures_remove_only_new_partial_artifact(self):
        real_fsync = os.fsync
        for failing_call in (1, 2):
            with self.subTest(failing_call=failing_call):
                output = self.base / f"sync-failure-{failing_call}.json"
                calls = 0

                def fail_once(fd):
                    nonlocal calls
                    calls += 1
                    if calls == failing_call:
                        raise OSError("injected fsync failure")
                    return real_fsync(fd)

                with patch("secure_file_paths.os.fsync", side_effect=fail_once):
                    with self.assertRaisesRegex(OSError, "injected fsync failure"):
                        write_private_file_exclusive(output, b"partial receipt")
                self.assertFalse(output.exists())
                self.assertEqual(calls, failing_call + 1)
                self.assertEqual(list(self.base.glob(".worldos-artifact-*.tmp")), [])

        output = self.base / "sync-failure-replaced.json"
        calls = 0

        def replace_then_fail(fd):
            nonlocal calls
            calls += 1
            if calls == 1:
                output.write_bytes(b"replacement")
                raise OSError("injected fsync failure")
            return real_fsync(fd)

        with patch("secure_file_paths.os.fsync", side_effect=replace_then_fail):
            with self.assertRaisesRegex(OSError, "injected fsync failure"):
                write_private_file_exclusive(output, b"partial receipt")
        self.assertEqual(output.read_bytes(), b"replacement")
        self.assertEqual(list(self.base.glob(".worldos-artifact-*.tmp")), [])

    def test_private_key_reader_rejects_permissive_and_changing_files(self):
        key = self.base / "auditor-key"
        key.write_bytes(b"private-key")
        key.chmod(0o600)
        self.assertEqual(read_owned_private_regular_file(key, 1024, "auditor key"), b"private-key")
        key.chmod(0o640)
        with self.assertRaisesRegex(ValueError, "private permissions"):
            read_owned_private_regular_file(key, 1024, "auditor key")
        key.chmod(0o600)

        real_read = os.read
        changed = False

        def mutate_then_read(fd, size):
            nonlocal changed
            if not changed:
                changed = True
                key.write_bytes(b"changed-key")
            return real_read(fd, size)

        with patch("secure_file_paths.os.read", side_effect=mutate_then_read):
            with self.assertRaisesRegex(ValueError, "changed while being read"):
                read_owned_private_regular_file(key, 1024, "auditor key")


if __name__ == "__main__":
    unittest.main()
