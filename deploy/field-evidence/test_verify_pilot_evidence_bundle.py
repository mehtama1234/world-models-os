from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from build_pilot_episode_audit_index import build_index
from export_pilot_field_ledger import _serialize as serialize_ledger
from export_pilot_field_ledger import export
from reconcile_trial_frame import _serialize as serialize_index
from test_export_pilot_field_ledger import receipt
from test_episode_audit_attestation import TestAuditor
from verify_pilot_evidence_bundle import (
    _serialize,
    create_seal_manifest,
    main,
    sign_bundle,
    verify_bundle,
    verify_bundle_signature,
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def reseal(saved):
    keys = ("pilot", "jobs", "collection_complete", "scores", "hours_reduction", "target_status")
    core = {key: saved[key] for key in keys}
    report_sha = digest(core)
    report = {**core, "sha256": report_sha}
    artifact_sha = digest({"kind": "pilot_report", "inputs": {"report": report_sha}, "outputs": report})
    result = {**report, "review_status": "draft_awaiting_meaning_review", "claims_allowed": False,
              "receipt_id": f"pilot_report_{artifact_sha}", "sha256": artifact_sha}
    return (json.dumps(result, sort_keys=True, indent=2) + "\n").encode(), result


def make_bundle(root, linked=True):
    auditor = TestAuditor(root)
    sample = ("run-a",) if linked else ("run-a", "run-b")
    raw, saved = receipt(sample=sample, observed=sample if linked else ("run-a",))
    if linked:
        saved["jobs"][0]["audit"]["observations"]["run-a"]["source_episode_sha256"] = "a" * 64
        raw, saved = reseal(saved)
    else:
        observation = saved["jobs"][0]["audit"]["observations"]["run-a"]
        for field in ("episode_manifest_id", "episode_manifest_sha256", "study_ref", "trial_ref"):
            observation[field] = None
        observation.pop("source_hash_status", None)
        observation.pop("source_episode_sha256", None)
        raw, saved = reseal(saved)
    receipt_path, ledger_path, index_path = root / "receipt.json", root / "ledger.json", root / "index.json"
    audit_root = root / "audits"
    audit_root.mkdir()
    receipt_path.write_bytes(raw)
    ledger = export(raw, saved)
    ledger_path.write_bytes(serialize_ledger(ledger))
    if linked:
        audit_report = {"schema": "worldos-episode-source-receipt-audit/v3", "decision": "PASS",
                        "source_manifest_binding_verified": True,
                        "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
                        "receipt_content_status": "LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY",
                        "receipt_signature_verified": True, "receipt_signer_identity_verified": False,
                        "receipt_signer_principal": "partner-source-verifier",
                        "receipt_sha256": "b" * 64, "receipt_signature_sha256": "d" * 64,
                        "receipt_allowed_signers_sha256": "e" * 64,
                        "study_ref": "pilot_fixture", "trial_ref": "run-a",
                        "episode_manifest_id": "episode_manifest_1", "episode_manifest_sha256": "a" * 64,
                        "source_sha256": "a" * 64}
        (audit_root / "run-a.json").write_text(json.dumps(auditor.sign(audit_report)))
    index_path.write_bytes(serialize_index(build_index(ledger_path, audit_root, *auditor.verifier_args)))
    return receipt_path, ledger_path, index_path, audit_root, *auditor.verifier_args


class PilotEvidenceBundleTests(unittest.TestCase):
    def test_passes_exact_receipt_ledger_index_and_local_audit_chain(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = make_bundle(Path(temp))
            report = verify_bundle(*paths)
        self.assertEqual(report["decision"], "PASS")
        self.assertEqual(report["sample_count"], 1)
        self.assertEqual(report["unresolved_count"], 0)

    def test_reports_incomplete_when_sample_is_missing_or_unlinked(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = make_bundle(Path(temp), linked=False)
            report = verify_bundle(*paths)
            self.assertEqual(report["decision"], "INCOMPLETE")
            self.assertEqual(report["sample_count"], 2)
            self.assertEqual(report["unresolved_count"], 2)
            args = ["--receipt", str(paths[0]), "--ledger", str(paths[1]), "--index", str(paths[2]),
                    "--audit-root", str(paths[3]), "--auditor-allowed-signers", str(paths[4]),
                    "--auditor-principal", paths[5], "--auditor-allowed-signers-sha256", paths[6]]
            self.assertEqual(main(args), 2)

    def test_rejects_tampered_ledger_and_stale_index(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = make_bundle(Path(temp))
            paths[1].write_text("{}")
            with self.assertRaisesRegex(ValueError, "does not exactly match"):
                verify_bundle(*paths)
        with tempfile.TemporaryDirectory() as temp:
            paths = make_bundle(Path(temp))
            audit_path = paths[3] / "run-a.json"
            audit_path.write_text(audit_path.read_text().replace("a" * 64, "9" * 64))
            with self.assertRaisesRegex(ValueError, "attestation report digest|different manifest|manifest digest|source digest"):
                verify_bundle(*paths)

    def test_signs_and_verifies_exact_bundle_manifest_with_openssh(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = make_bundle(root)
            report = verify_bundle(*paths)
            index = json.loads(paths[2].read_text())
            manifest_bytes = _serialize(create_seal_manifest(report, index, "partner-evidence"))
            key = root / "signing-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            key.chmod(0o600)
            manifest, signature = root / "seal.json", root / "seal.json.sig"
            sign_bundle(manifest_bytes, manifest, signature, key, "partner-evidence")
            public = key.with_suffix(".pub").read_text().split()
            allowed = root / "allowed_signers"
            allowed.write_text(f"partner-evidence {public[0]} {public[1]}\n")
            verify_bundle_signature(manifest_bytes, manifest, signature, allowed, "partner-evidence")
            with self.assertRaisesRegex(ValueError, "exact current bundle bytes"):
                verify_bundle_signature(manifest_bytes + b" ", manifest, signature, allowed, "partner-evidence")
            with self.assertRaises(ValueError):
                verify_bundle_signature(manifest_bytes, manifest, signature, allowed, "different-principal")
            with self.assertRaisesRegex(ValueError, "must be new"):
                sign_bundle(manifest_bytes, manifest, signature, key, "partner-evidence")

    def test_cli_seals_bundle_and_verifies_without_upgrading_internal_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = make_bundle(root)
            key = root / "key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            key.chmod(0o600)
            public = key.with_suffix(".pub").read_text().split()
            allowed = root / "allowed_signers"
            allowed.write_text(f"partner-evidence {public[0]} {public[1]}\n")
            manifest, signature = root / "seal.json", root / "seal.json.sig"
            common = ["--receipt", str(paths[0]), "--ledger", str(paths[1]), "--index", str(paths[2]),
                      "--audit-root", str(paths[3]), "--auditor-allowed-signers", str(paths[4]),
                      "--auditor-principal", paths[5], "--auditor-allowed-signers-sha256", paths[6]]
            self.assertEqual(main(common + ["--principal", "partner-evidence", "--signing-key", str(key),
                                           "--seal-manifest-out", str(manifest), "--signature-out", str(signature)]), 0)
            self.assertEqual(main(common + ["--principal", "partner-evidence", "--seal-manifest", str(manifest),
                                           "--signature", str(signature), "--allowed-signers", str(allowed)]), 0)

    def test_signature_preserves_incomplete_bundle_decision(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = make_bundle(root, linked=False)
            report = verify_bundle(*paths)
            index = json.loads(paths[2].read_text())
            manifest_bytes = _serialize(create_seal_manifest(report, index, "partner-evidence"))
            key = root / "signing-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            key.chmod(0o600)
            manifest, signature = root / "seal.json", root / "seal.json.sig"
            sign_bundle(manifest_bytes, manifest, signature, key, "partner-evidence")
            self.assertEqual(verify_bundle(*paths)["decision"], "INCOMPLETE")


if __name__ == "__main__":
    unittest.main()
