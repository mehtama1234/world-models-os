import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from build_trial_episode_audit_index import build_index


class BuildTrialEpisodeAuditIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.audit_root = self.root / "audits"
        self.audit_root.mkdir()
        self.ledger = self.root / "ledger.json"
        self.ledger_bytes = json.dumps({
            "schema": "worldos-field-evidence-trial-ledger/v1",
            "study_ref": "study-1",
            "protocol_sha256": "a" * 64,
            "assignments_sha256": "b" * 64,
            "trials": [
                {"trial_ref": "trial-1", "status": "COMPLETED"},
                {"trial_ref": "trial-2", "status": "FAILED"},
                {"trial_ref": "trial-3", "status": "ABORTED"},
            ],
        }, separators=(",", ":")).encode()
        self.ledger.write_bytes(self.ledger_bytes)
        self.write_audit("trial-1", "episode_manifest_1", "a.json")
        self.write_audit("trial-2", "episode_manifest_2", "nested/b.json")

    def tearDown(self):
        self.temp.cleanup()

    def write_audit(self, trial, episode, relative):
        path = self.audit_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schema": "worldos-episode-source-receipt-audit/v2",
            "decision": "PASS",
            "study_ref": "study-1",
            "trial_ref": trial,
            "episode_manifest_id": episode,
        }), encoding="utf-8")
        return path

    def test_builds_sorted_byte_bound_index_for_evaluable_trials_only(self):
        index = build_index(self.ledger, self.audit_root)
        self.assertEqual(index["ledger_sha256"], hashlib.sha256(self.ledger_bytes).hexdigest())
        self.assertEqual([item["trial_ref"] for item in index["audits"]], ["trial-1", "trial-2"])
        for item in index["audits"]:
            report = self.audit_root / item["audit_report_path"]
            self.assertEqual(item["audit_report_sha256"], hashlib.sha256(report.read_bytes()).hexdigest())

    def test_missing_evaluable_audit_fails(self):
        (self.audit_root / "nested/b.json").unlink()
        with self.assertRaisesRegex(ValueError, "missing episode audit reports: trial-2"):
            build_index(self.ledger, self.audit_root)

    def test_duplicate_trial_audit_fails(self):
        self.write_audit("trial-1", "episode_manifest_1b", "duplicate.json")
        with self.assertRaisesRegex(ValueError, "multiple episode audit reports"):
            build_index(self.ledger, self.audit_root)

    def test_audit_for_unknown_evaluable_trial_fails(self):
        self.write_audit("trial-unknown", "episode_manifest_x", "unknown.json")
        with self.assertRaisesRegex(ValueError, "non-evaluable or unknown trial"):
            build_index(self.ledger, self.audit_root)

    def test_symlink_in_audit_tree_fails_closed(self):
        outside = self.root / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        (self.audit_root / "linked.json").symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "contains a symlink"):
            build_index(self.ledger, self.audit_root)

    def test_duplicate_json_keys_fail_closed(self):
        (self.audit_root / "a.json").write_text('{"study_ref":"study-1","study_ref":"other"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            build_index(self.ledger, self.audit_root)


if __name__ == "__main__":
    unittest.main()
