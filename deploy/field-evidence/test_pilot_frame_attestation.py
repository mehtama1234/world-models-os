import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from pilot_frame_attestation import create_attestation, verify_attestation


def protocol():
    return {
        "pilot_key": "pilot-1",
        "frame_source": "partner register",
        "agreement_ref": "agreement",
        "consent_record_ref": "consent",
        "privacy_review_ref": "privacy",
        "retention_policy_ref": "retention",
        "site": "site-a",
        "task_family": "pick",
        "max_field_failure_rate": 0.2,
        "max_miss_rate": 0.1,
        "pair_cap": 2,
        "max_test_seconds_per_arm": 100.0,
        "sample_size": 1,
        "batches": [
            {"template_id": "template-a", "field_frame": ["run-a", "run-b"]},
            {"template_id": "template-b", "field_frame": ["run-c", "run-d"], "sample_size": 2},
        ],
    }


def trust(root: Path):
    key = root / "frame-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                   check=True, capture_output=True)
    public = Path(str(key) + ".pub").read_text(encoding="utf-8").split()
    principal = "frame-custodian"
    policy = root / "allowed_signers"
    policy.write_text(f"{principal} {public[0]} {public[1]}\n", encoding="utf-8")
    return key, principal, policy, hashlib.sha256(policy.read_bytes()).hexdigest()


class PilotFrameAttestationTests(unittest.TestCase):
    def test_signed_frame_scope_verifies_against_pinned_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key, principal, policy, policy_sha256 = trust(root)
            scope = protocol()
            attestation = create_attestation(scope, key, principal, policy_sha256)
            verify_attestation(attestation, scope, policy, principal, policy_sha256)
            self.assertEqual(attestation["batches"][0]["frame_size"], 2)
            self.assertEqual(attestation["batches"][1]["sample_size"], 2)

    def test_signature_binds_exact_frame_order_sample_size_and_batch_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key, principal, policy, policy_sha256 = trust(root)
            scope = protocol()
            attestation = create_attestation(scope, key, principal, policy_sha256)
            scope["batches"][0]["field_frame"].reverse()
            with self.assertRaisesRegex(ValueError, "content does not match"):
                verify_attestation(attestation, scope, policy, principal, policy_sha256)

    def test_scope_normalizes_api_labels_and_rejects_duplicates_or_extra_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key, principal, policy, policy_sha256 = trust(root)
            original = protocol()
            original["pilot_key"] = " pilot-1 "
            original["batches"][0]["template_id"] = " template-a "
            original["batches"][0]["field_frame"][0] = " run-a "
            attestation = create_attestation(original, key, principal, policy_sha256)
            verify_attestation(attestation, protocol(), policy, principal, policy_sha256)

            duplicate = protocol()
            duplicate["batches"][1]["field_frame"][0] = "run-a"
            with self.assertRaisesRegex(ValueError, "invalid frame inputs"):
                create_attestation(duplicate, key, principal, policy_sha256)

            extra = protocol()
            extra["operator_override"] = "release"
            with self.assertRaisesRegex(ValueError, "unknown fields"):
                create_attestation(extra, key, principal, policy_sha256)
