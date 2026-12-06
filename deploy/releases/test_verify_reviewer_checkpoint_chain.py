import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from verify_reviewer_checkpoint_chain import RetentionError, verify_chain
from reviewer_authorization import verify_status_checkpoint_binding


class CheckpointChainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.policy = self.root / "approvers"
        self.policy.write_text("checkpoint approver policy\n")
        self.authority_digest = "a" * 64
        self.policy_digest = hashlib.sha256(self.policy.read_bytes()).hexdigest()
        self.entries = []
        self.prior = None

    def tearDown(self):
        self.temp.cleanup()

    def add_checkpoint(self, checkpoint_id, floor, *, predecessor="prior", issued="2026-12-05T00:00:00Z"):
        predecessor = self.prior if predecessor == "prior" else predecessor
        checkpoint = {
            "schema_version": 1, "checkpoint_id": checkpoint_id, "minimum_sequence": floor,
            "previous_checkpoint_sha256": predecessor,
            "authority_allowed_signers_sha256": self.authority_digest,
            "status_history_manifest_sha256": "b" * 64,
            "status_tip_sha256": "c" * 64,
            "status_tip_sequence": floor,
            "issued_utc": issued, "valid_until_utc": "2026-12-05T23:59:59Z",
        }
        checkpoint_path = self.root / f"{checkpoint_id}.json"
        raw = (json.dumps(checkpoint, sort_keys=True, indent=2) + "\n").encode()
        checkpoint_path.write_bytes(raw)
        signature = self.root / f"{checkpoint_id}.sig"
        signature.write_bytes(b"test signature")
        digest = hashlib.sha256(raw).hexdigest()
        self.entries.append({
            "checkpoint": checkpoint_path.name, "signature": signature.name, "allowed_signers": self.policy.name,
            "principal": "checkpoint-approver", "allowed_signers_sha256": self.policy_digest,
            "authority_allowed_signers_sha256": self.authority_digest, "expected_sha256": digest,
        })
        self.prior = digest

    def write_manifest(self):
        path = self.root / "history.json"
        path.write_text(json.dumps({
            "schema_version": 1, "history_id": "reviewer-status-history",
            "qualification_authority_principal": "qualification-authority", "checkpoints": self.entries,
        }, sort_keys=True, indent=2))
        return path

    @staticmethod
    def accepted_signature(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout=b"Good", stderr=b"")

    def test_verifies_two_linked_checkpoints_with_monotonic_floor(self):
        self.add_checkpoint("cp-1", 3, predecessor=None)
        self.add_checkpoint("cp-2", 4)
        manifest = self.write_manifest()
        report = verify_chain(manifest, hashlib.sha256(manifest.read_bytes()).hexdigest(), runner=self.accepted_signature)
        self.assertTrue(report["chain_integrity_verified"])
        self.assertEqual([3, 4], [x["minimum_sequence"] for x in report["checkpoint_history"]])
        self.assertEqual(self.entries[0]["expected_sha256"], report["checkpoint_history"][1]["previous_checkpoint_sha256"])
        self.assertFalse(report["authority_latest_sequence_verified"])

    def test_rejects_unlinked_checkpoint(self):
        self.add_checkpoint("cp-1", 3, predecessor=None)
        self.add_checkpoint("cp-2", 4, predecessor="0" * 64)
        with self.assertRaisesRegex(RetentionError, "does not link"):
            manifest = self.write_manifest()
            verify_chain(manifest, hashlib.sha256(manifest.read_bytes()).hexdigest(), runner=self.accepted_signature)

    def test_rejects_lowered_floor(self):
        self.add_checkpoint("cp-1", 4, predecessor=None)
        self.add_checkpoint("cp-2", 3)
        with self.assertRaisesRegex(RetentionError, "lowers"):
            manifest = self.write_manifest()
            verify_chain(manifest, hashlib.sha256(manifest.read_bytes()).hexdigest(), runner=self.accepted_signature)

    def test_rejects_lowered_anchored_status_sequence(self):
        self.add_checkpoint("cp-1", 3)
        self.add_checkpoint("cp-2", 4)
        checkpoint_path = self.root / "cp-2.json"
        checkpoint = json.loads(checkpoint_path.read_text())
        checkpoint["status_tip_sequence"] = 2
        checkpoint_path.write_text(json.dumps(checkpoint, sort_keys=True, indent=2) + "\n")
        digest = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
        self.entries[1]["expected_sha256"] = digest
        self.prior = digest
        manifest = self.write_manifest()
        with self.assertRaisesRegex(RetentionError, "lowers the anchored"):
            verify_chain(manifest, hashlib.sha256(manifest.read_bytes()).hexdigest(), runner=self.accepted_signature)

    def test_rejects_invalid_signature(self):
        self.add_checkpoint("cp-1", 3, predecessor=None)
        def rejected(*args, **kwargs):
            return subprocess.CompletedProcess(args[0], 1, stdout=b"", stderr=b"bad signature")
        with self.assertRaisesRegex(RetentionError, "signature verification failed"):
            manifest = self.write_manifest()
            verify_chain(manifest, hashlib.sha256(manifest.read_bytes()).hexdigest(), runner=rejected)

    def test_rejects_manifest_that_does_not_match_governed_digest(self):
        self.add_checkpoint("cp-1", 3, predecessor=None)
        manifest = self.write_manifest()
        with self.assertRaisesRegex(RetentionError, "manifest does not match"):
            verify_chain(manifest, "0" * 64, runner=self.accepted_signature)

    def test_checkpoint_must_bind_exact_status_history_manifest_and_tip(self):
        checkpoint = {"checkpoint_status_history_manifest_sha256": "b" * 64,
                      "checkpoint_status_tip_sha256": "c" * 64,
                      "checkpoint_status_tip_sequence": "7"}
        history = {"manifest_sha256": "b" * 64}
        tip = {"status_sha256": "c" * 64, "sequence": 7}
        verify_status_checkpoint_binding(checkpoint, history, tip)
        with self.assertRaisesRegex(ValueError, "does not bind"):
            verify_status_checkpoint_binding(checkpoint, {"manifest_sha256": "d" * 64}, tip)
        with self.assertRaisesRegex(ValueError, "does not bind"):
            verify_status_checkpoint_binding(checkpoint, history, {"status_sha256": "e" * 64, "sequence": 7})


if __name__ == "__main__":
    unittest.main()
