import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("latency_freeze", ROOT / "latency_freeze.py")
module = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules[spec.name] = module
spec.loader.exec_module(module)


class LatencyFreezeTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = self.root / "freeze.key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        public = self.key.with_suffix(".key.pub").read_text(encoding="utf-8").split()
        self.signers = self.root / "freeze.allowed_signers"
        self.signers.write_text(f"latency-preparer {public[0]} {public[1]}\n", encoding="utf-8")
        self.policy_sha = hashlib.sha256(self.signers.read_bytes()).hexdigest()
        self.record = {
            "schema_version": 1,
            "measurement_id": "measurement-a",
            "deployment_id": "deployment-a",
            "source_commit": "a" * 40,
            "policy_revision": "policy-a",
            "site": "site-a",
            "task_family": "pick",
            "verified_setup_id": "setup-a",
            "start_utc": "2026-01-01T00:00:00Z",
            "end_utc": "2026-01-01T01:00:00Z",
            "frozen_utc": "2025-12-31T23:00:00Z",
            "targets": {"end_to_end_p95_max_ms": 100, "end_to_end_p99_max_ms": 150,
                         "queue_p95_max_ms": 20},
            "planned_sample_ids": ["sample-a", "sample-b"],
        }
        self.freeze = module.prepare_bytes(json.dumps(self.record).encode())
        self.freeze_path = self.root / "latency-freeze.json"
        self.freeze_path.write_bytes(self.freeze)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(self.key), "-n",
                        module.NAMESPACE, str(self.freeze_path)], check=True, capture_output=True)
        self.signature = Path(str(self.freeze_path) + ".sig")

    def test_signed_freeze_verifies_exact_scope_and_unverified_time(self):
        report = module.verify_freeze(self.freeze, self.signature, self.signers,
                                      self.policy_sha, "latency-preparer")
        self.assertEqual(report["decision"], "SIGNED_LATENCY_FREEZE_BOUND")
        self.assertEqual(report["planned_sample_count"], 2)
        self.assertFalse(report["signer_identity_verified"])
        self.assertFalse(report["freeze_time_authenticated"])

    def test_changed_freeze_bytes_and_wrong_policy_pin_are_rejected(self):
        changed = self.freeze.replace(b"sample-a", b"sample-c")
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            module.verify_freeze(changed, self.signature, self.signers, self.policy_sha, "latency-preparer")
        with self.assertRaisesRegex(ValueError, "does not match"):
            module.verify_freeze(self.freeze, self.signature, self.signers, "0" * 64, "latency-preparer")

    def test_rejects_freeze_time_after_measurement_start(self):
        self.record["frozen_utc"] = self.record["start_utc"]
        with self.assertRaisesRegex(ValueError, "must precede"):
            module.prepare_bytes(json.dumps(self.record).encode())

    def test_rejects_duplicate_or_empty_sample_plan(self):
        self.record["planned_sample_ids"] = ["same", "same"]
        with self.assertRaisesRegex(ValueError, "unique"):
            module.prepare_bytes(json.dumps(self.record).encode())
        self.record["planned_sample_ids"] = []
        with self.assertRaisesRegex(ValueError, "planned_sample_ids"):
            module.prepare_bytes(json.dumps(self.record).encode())

    def test_prepare_cli_writes_private_canonical_bytes_and_refuses_overwrite(self):
        source = self.root / "input.json"
        source.write_text(json.dumps(self.record), encoding="utf-8")
        output = self.root / "prepared.json"
        command = [sys.executable, str(ROOT / "latency_freeze.py"), "prepare", str(source),
                   "--freeze-out", str(output)]
        first = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(output.read_bytes(), module.prepare_bytes(source.read_bytes()))
        second = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(second.returncode, 2)
        self.assertIn("already exists", second.stderr)


if __name__ == "__main__":
    unittest.main()
