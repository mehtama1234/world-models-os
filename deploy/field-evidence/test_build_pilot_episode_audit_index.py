from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from build_pilot_episode_audit_index import build_index
from export_pilot_field_ledger import export
from test_export_pilot_field_ledger import receipt
from test_episode_audit_attestation import TestAuditor


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def ledger_with_rows(rows):
    core = {"schema": "worldos-field-evidence-pilot-ledger/v1", "decision": "EXPORTED_UNVERIFIED",
            "pilot_ref": "pilot_fixture", "receipt_ref": "pilot_report_fixture", "receipt_file_sha256": "b" * 64,
            "pilot_report_sha256": "c" * 64, "protocol_sha256": "d" * 64,
            "jobs": [{"job_ref": "job-a", "sample_size": len(rows), "opportunities": rows}], "scope": "synthetic"}
    return {**core, "ledger_sha256": digest(core)}


def linked_row(ref="run-a", episode="episode_manifest_a", source="a" * 64):
    return {"physical_run_ref": ref, "status": "COMPLETED", "observation_sha256": "e" * 64,
            "episode_manifest_id": episode, "episode_manifest_sha256": "f" * 64,
            "study_ref": "pilot_fixture", "trial_ref": ref, "source_episode_sha256": source}


def audit(ref="run-a", episode="episode_manifest_a", source="a" * 64):
    return {"schema": "worldos-episode-source-receipt-audit/v3", "decision": "PASS",
            "source_manifest_binding_verified": True, "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
            "receipt_content_status": "LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY",
            "receipt_signature_verified": True, "receipt_signer_identity_verified": False,
            "receipt_signer_principal": "partner-source-verifier",
            "receipt_sha256": "b" * 64, "receipt_signature_sha256": "d" * 64,
            "receipt_allowed_signers_sha256": "e" * 64,
            "study_ref": "pilot_fixture", "trial_ref": ref, "episode_manifest_id": episode,
            "episode_manifest_sha256": "f" * 64, "source_sha256": source}


class PilotEpisodeAuditIndexTests(unittest.TestCase):
    def build(self, rows, reports, *, sign=True):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            auditor = TestAuditor(root)
            ledger_path = root / "ledger.json"
            audit_root = root / "audits"
            audit_root.mkdir()
            ledger_path.write_text(json.dumps(ledger_with_rows(rows)))
            for index, report in enumerate(reports):
                value = auditor.sign(report) if sign else report
                (audit_root / f"audit-{index}.json").write_text(json.dumps(value))
            return build_index(ledger_path, audit_root, *auditor.verifier_args)

    def test_end_to_end_ledger_links_matching_audit_and_preserves_unresolved_rows(self):
        raw, saved = receipt(sample=("run-a", "run-b"), observed=("run-a", "run-b"))
        saved["jobs"][0]["audit"]["observations"]["run-a"]["source_episode_sha256"] = "a" * 64
        raw, saved = self._reseal(saved)
        ledger = export(raw, saved)
        rows = ledger["jobs"][0]["opportunities"]
        rows[1]["episode_manifest_id"] = None
        rows[1]["episode_manifest_sha256"] = None
        rows[1]["study_ref"] = None
        rows[1]["trial_ref"] = None
        rows[1]["source_episode_sha256"] = None
        core = {key: value for key, value in ledger.items() if key != "ledger_sha256"}
        ledger["ledger_sha256"] = digest(core)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            auditor = TestAuditor(root)
            ledger_path, audit_root = root / "ledger.json", root / "audits"
            ledger_path.write_text(json.dumps(ledger))
            audit_root.mkdir()
            (audit_root / "run-a.json").write_text(json.dumps(auditor.sign(audit(episode="episode_manifest_1") | {
                "episode_manifest_sha256": "a" * 64})))
            index = build_index(ledger_path, audit_root, *auditor.verifier_args)
        self.assertEqual(index["decision"], "INCOMPLETE")
        self.assertEqual([x["audit_status"] for x in index["audits"]],
                         ["MATCHED_LOCAL_SOURCE_AUDIT", "UNRESOLVED_UNLINKED"])
        self.assertIn("does not authenticate", index["scope"])

    def _reseal(self, saved):
        keys = ("pilot", "jobs", "collection_complete", "scores", "hours_reduction", "target_status")
        core = {key: saved[key] for key in keys}
        report_sha = digest(core)
        report = {**core, "sha256": report_sha}
        artifact_sha = digest({"kind": "pilot_report", "inputs": {"report": report_sha}, "outputs": report})
        result = {**report, "review_status": "draft_awaiting_meaning_review", "claims_allowed": False,
                  "receipt_id": f"pilot_report_{artifact_sha}", "sha256": artifact_sha}
        return (json.dumps(result, sort_keys=True, indent=2) + "\n").encode(), result

    def test_all_linked_rows_pass_and_linked_without_audit_fails(self):
        result = self.build([linked_row()], [audit()])
        self.assertEqual(result["decision"], "PASS")
        with self.assertRaisesRegex(ValueError, "missing local source audits"):
            self.build([linked_row()], [])

    def test_rejects_unbound_episode_audit(self):
        report = audit() | {"source_manifest_binding_verified": False}
        with self.assertRaisesRegex(ValueError, "lacks verified source-manifest binding"):
            self.build([linked_row()], [report], sign=False)

    def test_rejects_episode_audit_without_verified_receipt_signature(self):
        report = audit() | {"receipt_signature_verified": False}
        with self.assertRaisesRegex(ValueError, "signature scope is invalid"):
            self.build([linked_row()], [report], sign=False)

    def test_rejects_forged_pass_report_without_auditor_attestation(self):
        report = audit()
        with self.assertRaisesRegex(ValueError, "missing a supported auditor attestation"):
            self.build([linked_row()], [report], sign=False)

    def test_rejects_mismatched_manifest_source_and_unlinked_audit(self):
        with self.assertRaisesRegex(ValueError, "different manifest"):
            self.build([linked_row()], [audit(episode="episode_manifest_other")])
        with self.assertRaisesRegex(ValueError, "manifest digest"):
            self.build([linked_row()], [audit() | {"episode_manifest_sha256": "9" * 64}])
        with self.assertRaisesRegex(ValueError, "source digest"):
            self.build([linked_row()], [audit(source="9" * 64)])
        rows = [{"physical_run_ref": "run-a", "status": "MISSING", "episode_manifest_id": None}]
        with self.assertRaisesRegex(ValueError, "unlinked, missing, or unknown"):
            self.build(rows, [audit()])

    def test_rejects_tampered_ledger_duplicate_audits_and_duplicate_refs(self):
        row = linked_row()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            auditor = TestAuditor(root)
            ledger_path, audit_root = root / "ledger.json", root / "audits"
            tampered = ledger_with_rows([row])
            tampered["ledger_sha256"] = "0" * 64
            ledger_path.write_text(json.dumps(tampered))
            audit_root.mkdir()
            (audit_root / "run-a.json").write_text(json.dumps(auditor.sign(audit())))
            with self.assertRaisesRegex(ValueError, "ledger digest"):
                build_index(ledger_path, audit_root, *auditor.verifier_args)
        with self.assertRaisesRegex(ValueError, "multiple episode audit reports"):
            self.build([row], [audit(), audit()])
        with self.assertRaisesRegex(ValueError, "duplicate pilot sample"):
            self.build([row, row], [audit()])


if __name__ == "__main__":
    unittest.main()
