import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from export_picking_trial_frame import export as export_frame
from export_picking_trial_ledger import export
from reconcile_trial_frame import reconcile


def fixtures():
    assignments = {
        "schema": "worldos-field-evidence-trial-assignments/v1",
        "study_ref": "study-1",
        "protocol_sha256": "a" * 64,
        "frame_sha256": "b" * 64,
        "assignments": [
            {"trial_ref": "trial-1", "stratum_ref": "setup-a"},
            {"trial_ref": "trial-2", "stratum_ref": "setup-a"},
            {"trial_ref": "trial-3", "stratum_ref": "setup-b"},
            {"trial_ref": "trial-4", "stratum_ref": "setup-b"},
        ],
    }
    raw = json.dumps(assignments, separators=(",", ":")).encode()
    board = {
        "study": {"study_id": "study-1"},
        "trials": [
            {"trial_id": "trial-1", "observation": {"double_pick": False}, "disposition": None},
            {"trial_id": "trial-2", "observation": None, "disposition": {
                "status": "ABORTED", "reason": "Safety stop", "operator": "fixture", "recorded_at": "2026-01-01T00:00:00Z",
            }},
            {"trial_id": "trial-3", "observation": None, "disposition": {
                "status": "EXCLUDED", "reason": "Outside frame", "operator": "fixture", "recorded_at": "2026-01-01T00:00:00Z",
            }},
            {"trial_id": "trial-4", "observation": None, "disposition": None},
        ],
    }
    return board, raw


class ExportPickingTrialLedgerTests(unittest.TestCase):
    def test_exports_measurements_and_explicit_dispositions_exactly(self):
        board, assignments = fixtures()
        ledger = json.loads(export(board, assignments))
        self.assertEqual(ledger["schema"], "worldos-field-evidence-trial-ledger/v1")
        self.assertEqual(ledger["study_ref"], "study-1")
        self.assertEqual(ledger["protocol_sha256"], "a" * 64)
        self.assertEqual(ledger["assignments_sha256"], hashlib.sha256(assignments).hexdigest())
        self.assertEqual(ledger["trials"], [
            {"trial_ref": "trial-1", "status": "COMPLETED"},
            {"trial_ref": "trial-2", "status": "ABORTED"},
            {"trial_ref": "trial-3", "status": "EXCLUDED"},
        ])

    def test_unaccounted_assignment_stays_out_of_ledger(self):
        board, assignments = fixtures()
        ledger = json.loads(export(board, assignments))
        self.assertNotIn("trial-4", {item["trial_ref"] for item in ledger["trials"]})

    def test_rejects_a_trial_with_both_measurement_and_disposition(self):
        board, assignments = fixtures()
        board["trials"][0]["disposition"] = {"status": "ABORTED"}
        with self.assertRaisesRegex(ValueError, "both an observation and a terminal disposition"):
            export(board, assignments)

    def test_rejects_duplicate_or_unassigned_trials(self):
        board, assignments = fixtures()
        board["trials"].append(dict(board["trials"][0]))
        with self.assertRaisesRegex(ValueError, "every frozen assigned trial exactly once"):
            export(board, assignments)
        board, assignments = fixtures()
        board["trials"][0]["trial_id"] = "trial-unknown"
        with self.assertRaisesRegex(ValueError, "unassigned trial"):
            export(board, assignments)

    def test_failed_disposition_requires_evidence_references(self):
        board, assignments = fixtures()
        board["trials"][1]["disposition"] = {
            "status": "FAILED", "reason": "Hardware fault", "operator": "fixture", "recorded_at": "2026-01-01T00:00:00Z",
        }
        with self.assertRaisesRegex(ValueError, "missing its physical run or episode manifest"):
            export(board, assignments)

    def test_duplicate_assignment_json_keys_fail_closed(self):
        board, _ = fixtures()
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            export(board, b'{"study_ref":"study-1","study_ref":"other"}')

    def test_frame_assignment_board_and_ledger_reconcile_end_to_end(self):
        study = {
            "study_id": "study-1", "incumbent": "rev-a", "candidate": "rev-b",
            "conditions": [{"setup": "setup-a", "incumbent_probability": 0.2,
                            "candidate_probability": 0.1, "minutes_per_trial": 1}],
        }
        incumbent = hashlib.sha256(json.dumps(["study-1", 0, "incumbent"], separators=(",", ":"), sort_keys=True).encode()).hexdigest()
        candidate = hashlib.sha256(json.dumps(["study-1", 0, "candidate"], separators=(",", ":"), sort_keys=True).encode()).hexdigest()
        board = {
            "study": study,
            "trials": [
                {"trial_id": incumbent, "setup": "setup-a", "revision": "rev-a", "role": "incumbent",
                 "observation": {"double_pick": False}, "disposition": None},
                {"trial_id": candidate, "setup": "setup-a", "revision": "rev-b", "role": "candidate",
                 "observation": None, "disposition": {"status": "ABORTED", "reason": "Safety stop",
                 "operator": "fixture", "recorded_at": "2026-01-01T00:00:00Z"}},
            ],
        }
        frame_bytes, assignment_bytes = export_frame(board)
        ledger_bytes = export(board, assignment_bytes)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            frame, assignments, ledger = root / "frame.json", root / "assignments.json", root / "ledger.json"
            frame.write_bytes(frame_bytes)
            assignments.write_bytes(assignment_bytes)
            ledger.write_bytes(ledger_bytes)
            report = reconcile(frame, assignments, ledger)
        self.assertEqual(report["decision"], "TARGET_COUNT_GAP")
        self.assertEqual(report["unaccounted_trial_count"], 0)
        self.assertEqual(report["strata"][0]["ledger_status_counts"]["COMPLETED"], 1)
        self.assertEqual(report["strata"][0]["ledger_status_counts"]["ABORTED"], 1)


if __name__ == "__main__":
    unittest.main()
