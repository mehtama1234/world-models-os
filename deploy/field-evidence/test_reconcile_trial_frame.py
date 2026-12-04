import hashlib
import json
from pathlib import Path
import tempfile
from contextlib import redirect_stderr, redirect_stdout
import io
import unittest

from reconcile_trial_frame import main, reconcile


class ReconcileTrialFrameTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.frame = self.base / "frame.json"
        self.assignments = self.base / "assignments.json"
        self.ledger = self.base / "ledger.json"
        self.write_inputs()

    def tearDown(self):
        self.temp.cleanup()

    def write_inputs(self, *, trials=None, target=2):
        frame = {
            "schema": "worldos-field-evidence-trial-frame/v1",
            "study_ref": "opaque-study-001",
            "protocol_sha256": "a" * 64,
            "strata": [
                {"stratum_ref": "site-a-pick", "target_evaluable_trials": target},
                {"stratum_ref": "site-b-pick", "target_evaluable_trials": 1},
            ],
        }
        frame_bytes = json.dumps(frame, separators=(",", ":")).encode()
        assignments = {
            "schema": "worldos-field-evidence-trial-assignments/v1",
            "study_ref": frame["study_ref"],
            "protocol_sha256": frame["protocol_sha256"],
            "frame_sha256": hashlib.sha256(frame_bytes).hexdigest(),
            "assignments": [
                {"trial_ref": "trial-001", "stratum_ref": "site-a-pick"},
                {"trial_ref": "trial-002", "stratum_ref": "site-a-pick"},
                {"trial_ref": "trial-003", "stratum_ref": "site-a-pick"},
                {"trial_ref": "trial-004", "stratum_ref": "site-b-pick"},
            ],
        }
        assignments_bytes = json.dumps(assignments, separators=(",", ":")).encode()
        ledger = {
            "schema": "worldos-field-evidence-trial-ledger/v1",
            "study_ref": frame["study_ref"],
            "protocol_sha256": frame["protocol_sha256"],
            "assignments_sha256": hashlib.sha256(assignments_bytes).hexdigest(),
            "trials": trials if trials is not None else [
                {"trial_ref": "trial-001", "status": "COMPLETED"},
                {"trial_ref": "trial-002", "status": "FAILED"},
                {"trial_ref": "trial-003", "status": "ABORTED"},
                {"trial_ref": "trial-004", "status": "COMPLETED"},
            ],
        }
        self.frame.write_bytes(frame_bytes)
        self.assignments.write_bytes(assignments_bytes)
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")

    def test_reconciles_each_stratum_and_counts_failure_as_evaluable(self):
        report = reconcile(self.frame, self.assignments, self.ledger)
        self.assertEqual(report["decision"], "TARGET_COUNT_MET")
        self.assertEqual(report["strata"][0]["evaluable_trials"], 2)
        self.assertEqual(report["strata"][0]["ledger_status_counts"]["FAILED"], 1)
        self.assertEqual(report["strata"][0]["ledger_status_counts"]["ABORTED"], 1)
        self.assertNotIn("PASS", report["decision"])

    def test_reports_target_gap_without_dropping_trial(self):
        self.write_inputs(trials=[
            {"trial_ref": "trial-001", "status": "COMPLETED"},
            {"trial_ref": "trial-002", "status": "ABORTED"},
            {"trial_ref": "trial-003", "status": "MISSING"},
            {"trial_ref": "trial-004", "status": "COMPLETED"},
        ])
        report = reconcile(self.frame, self.assignments, self.ledger)
        self.assertEqual(report["decision"], "TARGET_COUNT_GAP")
        self.assertEqual(report["assigned_trial_count"], 4)
        self.assertFalse(report["all_stratum_targets_met"])

    def test_reports_unaccounted_assignment(self):
        self.write_inputs(trials=[{"trial_ref": "trial-001", "status": "COMPLETED"}])
        report = reconcile(self.frame, self.assignments, self.ledger)
        self.assertEqual(report["decision"], "INCOMPLETE_LEDGER")
        self.assertEqual(report["unaccounted_trial_refs"], ["trial-002", "trial-003", "trial-004"])

    def test_ledger_must_bind_to_exact_assignment_bytes(self):
        self.assignments.write_text(self.assignments.read_text().replace("trial-001", "trial-101"))
        with self.assertRaisesRegex(ValueError, "exact frozen assignment"):
            reconcile(self.frame, self.assignments, self.ledger)

    def test_frame_change_invalidates_assignment_binding(self):
        self.frame.write_text(self.frame.read_text().replace("site-a-pick", "site-z-pick", 1))
        with self.assertRaisesRegex(ValueError, "exact frozen frame"):
            reconcile(self.frame, self.assignments, self.ledger)

    def test_duplicate_assignment_id_is_rejected(self):
        value = json.loads(self.assignments.read_text())
        value["assignments"][1]["trial_ref"] = "trial-001"
        self.assignments.write_text(json.dumps(value))
        ledger = json.loads(self.ledger.read_text())
        ledger["assignments_sha256"] = hashlib.sha256(self.assignments.read_bytes()).hexdigest()
        self.ledger.write_text(json.dumps(ledger))
        with self.assertRaisesRegex(ValueError, "duplicate assigned trial"):
            reconcile(self.frame, self.assignments, self.ledger)

    def test_duplicate_ledger_status_rows_are_rejected(self):
        self.write_inputs(trials=[
            {"trial_ref": "trial-001", "status": "COMPLETED"},
            {"trial_ref": "trial-001", "status": "FAILED"},
        ])
        with self.assertRaisesRegex(ValueError, "duplicate ledger trial"):
            reconcile(self.frame, self.assignments, self.ledger)

    def test_unknown_ledger_trial_is_rejected(self):
        self.write_inputs(trials=[{"trial_ref": "trial-999", "status": "COMPLETED"}])
        with self.assertRaisesRegex(ValueError, "unassigned trial"):
            reconcile(self.frame, self.assignments, self.ledger)

    def test_assignment_below_target_is_rejected_before_trial_statuses(self):
        self.write_inputs(target=4)
        with self.assertRaisesRegex(ValueError, "below target"):
            reconcile(self.frame, self.assignments, self.ledger)

    def test_unknown_status_is_rejected(self):
        self.write_inputs(trials=[{"trial_ref": "trial-001", "status": []}])
        with self.assertRaisesRegex(ValueError, "status must be one of"):
            reconcile(self.frame, self.assignments, self.ledger)

    def test_cli_create_verify_and_refuse_overwrite(self):
        report = self.base / "report.json"
        args = ["--frame", str(self.frame), "--assignments", str(self.assignments), "--ledger", str(self.ledger)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--create", str(report), *args]), 0)
            self.assertEqual(main(["--verify", str(report), *args]), 0)
            self.assertEqual(main(["--create", str(report), *args]), 1)
        self.ledger.write_text(self.ledger.read_text().replace("COMPLETED", "MISSING"))
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--verify", str(report), *args]), 1)

    def test_duplicate_json_keys_fail_closed(self):
        self.frame.write_text('{"schema":"worldos-field-evidence-trial-frame/v1","study_ref":"x","study_ref":"y"}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            reconcile(self.frame, self.assignments, self.ledger)


if __name__ == "__main__":
    unittest.main()
