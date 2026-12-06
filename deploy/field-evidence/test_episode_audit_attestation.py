"""Shared ephemeral auditor keys for deterministic evidence-pipeline tests."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from episode_audit_attestation import sign_report


class TestAuditor:
    def __init__(self, root: Path):
        self.key = root / "test-auditor-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       check=True, capture_output=True)
        public = Path(str(self.key) + ".pub").read_text(encoding="utf-8").split()
        self.principal = "test-episode-auditor"
        self.policy = root / "test-auditor-allowed-signers"
        self.policy.write_text(f"{self.principal} {public[0]} {public[1]}\n", encoding="utf-8")
        self.policy_sha256 = hashlib.sha256(self.policy.read_bytes()).hexdigest()

    def sign(self, report):
        return sign_report(report, self.key, self.principal, self.policy_sha256)

    @property
    def verifier_args(self):
        return self.policy, self.principal, self.policy_sha256
