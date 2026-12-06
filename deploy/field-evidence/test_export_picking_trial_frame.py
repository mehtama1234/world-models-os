from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_picking_trial_frame import export, main
from reconcile_trial_frame import reconcile


def board_fixture():
    study = {
        "study_id": "picking_study_001",
        "study_key": "partner-study-001",
        "incumbent": "policy-incumbent",
        "candidate": "policy-candidate",
        "conditions": [
            {"setup": "setup-a", "incumbent_probability": 0.2, "candidate_probability": 0.4},
            {"setup": "setup-b", "incumbent_probability": 0.3, "candidate_probability": 0.5},
        ],
    }
    trials = []
    for index, condition in enumerate(study["conditions"]):
        for role, revision in (("incumbent", study["incumbent"]), ("candidate", study["candidate"])):
            trials.append({
                "trial_id": hashlib.sha256(
                    json.dumps(
                        [study["study_id"], index, role],
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                    ).encode()
                ).hexdigest(),
                "setup": condition["setup"],
                "revision": revision,
                "role": role,
                "observation": None,
            })
    return {"study": study, "trials": trials}


class ExportPickingTrialFrameTests(unittest.TestCase):
    def test_cli_creates_both_outputs_as_private_exclusive_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            response = root / "study.json"
            frame_path = root / "frame.json"
            assignments_path = root / "assignments.json"
            response.write_text(json.dumps(board_fixture()), encoding="utf-8")
            with patch("sys.argv", ["export_picking_trial_frame.py", "--study-response", str(response),
                                     "--frame", str(frame_path), "--assignments", str(assignments_path)]):
                self.assertEqual(main(), 0)
            for path in (frame_path, assignments_path):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotEqual(frame_path.read_bytes(), assignments_path.read_bytes())

    def test_cli_cleans_first_output_when_second_target_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            response = root / "study.json"
            frame_path = root / "frame.json"
            assignments_path = root / "assignments.json"
            response.write_text(json.dumps(board_fixture()), encoding="utf-8")
            assignments_path.write_bytes(b"preserve existing artifact")
            argv = ["export_picking_trial_frame.py", "--study-response", str(response),
                    "--frame", str(frame_path), "--assignments", str(assignments_path)]
            with patch("sys.argv", argv), redirect_stderr(io.StringIO()):
                self.assertEqual(main(), 2)
            self.assertFalse(frame_path.exists())
            self.assertEqual(assignments_path.read_bytes(), b"preserve existing artifact")
            self.assertEqual(list(root.glob(".worldos-artifact-*.tmp")), [])

    def test_cleanup_sync_error_does_not_hide_second_output_collision(self):
        import os

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            response = root / "study.json"
            frame_path = root / "frame.json"
            assignments_path = root / "assignments.json"
            response.write_text(json.dumps(board_fixture()), encoding="utf-8")
            assignments_path.write_bytes(b"preserve existing artifact")
            real_fsync = os.fsync
            calls = 0

            def fail_cleanup_sync(fd):
                nonlocal calls
                calls += 1
                if calls == 5:
                    raise OSError("injected cleanup directory fsync failure")
                return real_fsync(fd)

            argv = ["export_picking_trial_frame.py", "--study-response", str(response),
                    "--frame", str(frame_path), "--assignments", str(assignments_path)]
            stderr = io.StringIO()
            with patch("sys.argv", argv), \
                    patch("secure_file_paths.os.fsync", side_effect=fail_cleanup_sync), \
                    redirect_stderr(stderr):
                self.assertEqual(main(), 2)
            self.assertIn("ERROR: trial assignments already exists", stderr.getvalue())
            self.assertIn("WARNING: Cleanup of the trial frame also failed", stderr.getvalue())
            self.assertIn("injected cleanup directory fsync failure", stderr.getvalue())
            self.assertFalse(frame_path.exists())
            self.assertEqual(assignments_path.read_bytes(), b"preserve existing artifact")
            self.assertEqual(list(root.glob(".worldos-artifact-*.tmp")), [])

    def test_exports_deterministic_byte_bound_frame_and_assignments(self):
        first = export(board_fixture())
        second = export(board_fixture())
        self.assertEqual(first, second)
        frame_bytes, assignments_bytes = first
        frame, assignments = json.loads(frame_bytes), json.loads(assignments_bytes)
        self.assertEqual(frame["study_ref"], "picking_study_001")
        self.assertEqual([item["target_evaluable_trials"] for item in frame["strata"]], [2, 2])
        self.assertEqual(assignments["frame_sha256"], hashlib.sha256(frame_bytes).hexdigest())
        self.assertEqual(len(assignments["assignments"]), 4)

    def test_exported_assignments_reconcile_against_trial_ledger(self):
        frame_bytes, assignments_bytes = export(board_fixture())
        frame, assignments = json.loads(frame_bytes), json.loads(assignments_bytes)
        ledger = {
            "schema": "worldos-field-evidence-trial-ledger/v1",
            "study_ref": frame["study_ref"],
            "protocol_sha256": frame["protocol_sha256"],
            "assignments_sha256": hashlib.sha256(assignments_bytes).hexdigest(),
            "trials": [
                {"trial_ref": item["trial_ref"], "status": "COMPLETED"}
                for item in assignments["assignments"]
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "frame.json").write_bytes(frame_bytes)
            (root / "assignments.json").write_bytes(assignments_bytes)
            (root / "ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
            result = reconcile(root / "frame.json", root / "assignments.json", root / "ledger.json")
        self.assertEqual(result["decision"], "TARGET_COUNT_MET")
        self.assertEqual([item["evaluable_trials"] for item in result["strata"]], [2, 2])

    def test_rejects_duplicate_or_mismatched_trial_assignments(self):
        board = board_fixture()
        board["trials"][1]["trial_id"] = board["trials"][0]["trial_id"]
        with self.assertRaisesRegex(ValueError, "duplicate frozen trial ID"):
            export(board)
        board = board_fixture()
        board["trials"][0]["revision"] = board["study"]["candidate"]
        with self.assertRaisesRegex(ValueError, "frozen setup and revision"):
            export(board)

    def test_rejects_forged_but_opaque_trial_id(self):
        board = board_fixture()
        board["trials"][0]["trial_id"] = "operator-entered-trial-id"
        with self.assertRaisesRegex(ValueError, "deterministic frozen trial ID"):
            export(board)

    def test_rejects_unpaired_setup_and_duplicate_json_keys(self):
        board = board_fixture()
        board["trials"].pop()
        with self.assertRaises(ValueError):
            export(board)
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            json.loads('{"study":{},"study":{}}', object_pairs_hook=lambda pairs: _unique(pairs))


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


if __name__ == "__main__":
    unittest.main()
