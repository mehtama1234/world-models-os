import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from reviewer_authorization import RetentionError
from verify_reviewer_status_chain import verify_status_chain


class ReviewerStatusChainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.policy = self.root / "authority-signers"
        self.policy.write_text("qualification authority policy\n")
        self.policy_sha256 = hashlib.sha256(self.policy.read_bytes()).hexdigest()
        self.entries = []
        self.prior = None

    def tearDown(self):
        self.temp.cleanup()

    def add_status(self, status_id, sequence, *, prior="prior", revocations=None):
        if prior == "prior":
            prior = self.prior
        status = {
            "schema_version": 1, "status_id": status_id, "sequence": sequence,
            "previous_status_sha256": prior, "issued_utc": f"2026-12-05T00:0{sequence-1}:00Z",
            "valid_until_utc": f"2026-12-05T23:0{sequence-1}:00Z",
            "revoked_credentials": revocations or [],
        }
        path = self.root / f"{status_id}.json"
        raw = (json.dumps(status, sort_keys=True, indent=2) + "\n").encode()
        path.write_bytes(raw)
        signature = self.root / f"{status_id}.sig"
        signature.write_bytes(b"status signature")
        digest = hashlib.sha256(raw).hexdigest()
        self.entries.append({
            "status": path.name, "signature": signature.name, "allowed_signers": self.policy.name,
            "principal": "qualification-authority", "allowed_signers_sha256": self.policy_sha256,
            "expected_sha256": digest,
        })
        self.prior = digest

    def manifest(self):
        path = self.root / "status-history.json"
        path.write_text(json.dumps({
            "schema_version": 1, "history_id": "reviewer-status-history",
            "qualification_authority_principal": "qualification-authority", "statuses": self.entries,
        }, sort_keys=True, indent=2))
        return path

    @staticmethod
    def good_signature(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout=b"Good", stderr=b"")

    def verify(self, manifest, runner=None):
        return verify_status_chain(manifest, hashlib.sha256(manifest.read_bytes()).hexdigest(),
                                   runner=runner or self.good_signature)

    def test_verifies_linked_increasing_snapshots_and_cumulative_revocation(self):
        revocations = [{"credential_id": "old-reviewer-credential", "revoked_utc": "2026-12-04T12:00:00Z"}]
        self.add_status("status-1", 1, revocations=revocations)
        self.add_status("status-2", 2, revocations=revocations)
        report = self.verify(self.manifest())
        self.assertEqual(report["status_count"], 2)
        self.assertTrue(report["status_chain_integrity_verified"])
        self.assertEqual(report["status_history"][1]["previous_status_sha256"],
                         report["status_history"][0]["status_sha256"])
        self.assertFalse(report["authority_latest_sequence_verified"])

    def test_rejects_broken_predecessor_link(self):
        self.add_status("status-1", 1)
        self.add_status("status-2", 2, prior="0" * 64)
        with self.assertRaisesRegex(RetentionError, "does not link"):
            self.verify(self.manifest())

    def test_rejects_nonincreasing_sequence(self):
        self.add_status("status-1", 2)
        self.add_status("status-2", 2)
        with self.assertRaisesRegex(RetentionError, "strictly increasing"):
            self.verify(self.manifest())

    def test_rejects_removing_a_prior_revocation(self):
        revoked = [{"credential_id": "old-credential", "revoked_utc": "2026-12-04T12:00:00Z"}]
        self.add_status("status-1", 1, revocations=revoked)
        self.add_status("status-2", 2, revocations=[])
        with self.assertRaisesRegex(RetentionError, "removes or rewrites"):
            self.verify(self.manifest())

    def test_rejects_bad_signature(self):
        self.add_status("status-1", 1)
        def bad_signature(*args, **kwargs):
            return subprocess.CompletedProcess(args[0], 1, stdout=b"", stderr=b"bad")
        manifest = self.manifest()
        with self.assertRaisesRegex(RetentionError, "signature verification failed"):
            self.verify(manifest, runner=bad_signature)

    def test_rejects_changed_manifest_pin(self):
        self.add_status("status-1", 1)
        manifest = self.manifest()
        with self.assertRaisesRegex(RetentionError, "manifest does not match"):
            verify_status_chain(manifest, "0" * 64, runner=self.good_signature)


if __name__ == "__main__":
    unittest.main()
