import json
import hashlib
import tempfile
import unittest
from pathlib import Path

from pin_evidence import pin_file
from verify_evidence import verify_pin
from validate_record import _unique_object, validate_record


TEMPLATE = Path(__file__).with_name("record.template.json")


class ReleaseRecordTests(unittest.TestCase):
    def setUp(self):
        self.record = json.loads(TEMPLATE.read_text(encoding="utf-8"))

    def test_template_is_valid_and_not_run(self):
        self.assertEqual(validate_record(self.record), [])
        self.assertEqual(self.record["decision"], "NOT_RUN")

    def test_pass_requires_all_checks_and_evidence(self):
        self.record["decision"] = "PASS"
        self.record.update({
            "release_id": "release-2026-12-04-01",
            "source_commit": "a" * 40,
            "image_digest": "sha256:" + "b" * 64,
            "window_start_utc": "2026-12-04T10:00:00Z",
            "window_end_utc": "2026-12-04T11:00:00+00:00",
            "scope": {"sites": ["site-a"], "task_strata": ["pick"], "hardware": ["robot-a"],
                      "candidate_revision": "candidate-1", "incumbent_revision": "incumbent-1"},
            "ci": {"run_id": 123, "source_commit": "a" * 40,
                   "jobs": {name: "success" for name in
                            ("platform-acceptance", "postgres-backup-integration", "zero-gpu-labs")}},
        })
        for check in self.record["checks"].values():
            check.update(status="PASS", evidence=[{"ref": "evidence://release/item", "sha256": "c" * 64}])
        self.assertEqual(validate_record(self.record), [])

    def test_pass_with_unresolved_check_is_rejected(self):
        self.record["decision"] = "PASS"
        self.assertTrue(any("cannot be PASS" in error for error in validate_record(self.record)))

    def test_pass_without_evidence_is_rejected(self):
        self.record["checks"]["exact_commit_ci"] = {"status": "PASS", "evidence": []}
        self.assertTrue(any("SHA-256-pinned evidence reference" in error for error in validate_record(self.record)))

    def test_pass_with_unpinned_or_malformed_evidence_is_rejected(self):
        self.record["checks"]["exact_commit_ci"] = {
            "status": "PASS", "evidence": [{"ref": "evidence://ci/run", "sha256": "latest"}]
        }
        self.assertTrue(any("64-character lowercase SHA-256" in error for error in validate_record(self.record)))

    def test_unknown_and_missing_checks_are_not_silent(self):
        del self.record["checks"]["rollback_and_event_chain"]
        self.record["checks"]["unreviewed_shortcut"] = {"status": "PASS", "evidence": ["x"]}
        errors = validate_record(self.record)
        self.assertTrue(any("rollback_and_event_chain" in error for error in errors))
        self.assertTrue(any("unreviewed_shortcut" in error for error in errors))

    def test_pass_requires_full_commit_image_and_ordered_utc_window(self):
        self.record["decision"] = "PASS"
        self.record.update({"release_id": "r", "source_commit": "abc", "image_digest": "latest",
                            "window_start_utc": "2026-12-04T11:00:00Z",
                            "window_end_utc": "2026-12-04T10:00:00Z"})
        self.assertTrue(any("full 40-character" in error for error in validate_record(self.record)))
        self.assertTrue(any("sha256:" in error for error in validate_record(self.record)))
        self.assertTrue(any("later than" in error for error in validate_record(self.record)))

    def test_duplicate_json_keys_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            _unique_object([("decision", "PASS"), ("decision", "NOT_RUN")])

    def test_evidence_pin_hashes_binary_files_without_exposing_content(self):
        content = bytes(range(256)) * 9000
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            path.write_bytes(content)
            result = pin_file(path, "evidence://release/record-17")
        self.assertEqual(result, {
            "ref": "evidence://release/record-17",
            "sha256": hashlib.sha256(content).hexdigest(),
        })
        self.assertNotIn("content", result)
        self.assertNotIn(str(path), result.values())

    def test_evidence_pin_rejects_empty_governed_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            path.write_bytes(b"evidence")
            with self.assertRaisesRegex(ValueError, "must not be empty"):
                pin_file(path, " ")

    def test_evidence_verification_accepts_matching_bytes_and_rejects_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.bin"
            path.write_bytes(b"frozen receipt")
            pin = pin_file(path, "evidence://release/receipt")
            self.assertEqual(verify_pin(path, pin), pin["ref"])
            path.write_bytes(b"changed receipt")
            with self.assertRaisesRegex(ValueError, "does not match"):
                verify_pin(path, pin)

    def test_pass_requires_successful_ci_for_same_commit(self):
        self.test_pass_requires_all_checks_and_evidence()
        self.record["ci"]["source_commit"] = "c" * 40
        self.record["ci"]["jobs"]["platform-acceptance"] = "failure"
        errors = validate_record(self.record)
        self.assertTrue(any("must match source_commit" in error for error in errors))
        self.assertTrue(any("must conclude success" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
