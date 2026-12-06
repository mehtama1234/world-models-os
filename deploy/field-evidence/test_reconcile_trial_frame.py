import hashlib
import json
from pathlib import Path
import tempfile
from contextlib import redirect_stderr, redirect_stdout
import io
import unittest

from reconcile_trial_frame import _serialize, main, reconcile
from build_trial_episode_audit_index import build_index
from test_episode_audit_attestation import TestAuditor


class ReconcileTrialFrameTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.frame = self.base / "frame.json"
        self.assignments = self.base / "assignments.json"
        self.ledger = self.base / "ledger.json"
        self.auditor = TestAuditor(self.base)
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

    def prepare_episode_audit_links(self, *, include_second=True):
        self.audit_root = self.base / "episode-audits"
        self.audit_root.mkdir(exist_ok=True)
        entries = []
        audits = [("trial-001", "episode_manifest_0001"), ("trial-002", "episode_manifest_0002"), ("trial-004", "episode_manifest_0004")]
        if not include_second:
            audits = audits[:1]
        for trial, episode_id in audits:
            value = {
                "schema": "worldos-episode-source-receipt-audit/v3",
                "decision": "PASS",
                "episode_manifest_id": episode_id,
                "episode_manifest_sha256": "a" * 64,
                "study_ref": "opaque-study-001",
                "trial_ref": trial,
                "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
                "receipt_sha256": "b" * 64,
                "receipt_content_status": "LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY",
                "receipt_signature_verified": True,
                "receipt_signature_sha256": "d" * 64,
                "receipt_signer_principal": "partner-source-verifier",
                "receipt_allowed_signers_sha256": "e" * 64,
                "receipt_signer_identity_verified": False,
                "source_manifest_binding_verified": True,
                "source_sha256": "c" * 64,
            }
            raw = _serialize(self.auditor.sign(value))
            report_path = f"{trial}.json"
            (self.audit_root / report_path).write_bytes(raw)
            entries.append({
                "trial_ref": trial,
                "episode_manifest_id": episode_id,
                "audit_report_path": report_path,
                "audit_report_sha256": hashlib.sha256(raw).hexdigest(),
            })
        index = {
            "schema": "worldos-field-evidence-trial-episode-audit-index/v1",
            "ledger_sha256": hashlib.sha256(self.ledger.read_bytes()).hexdigest(),
            "audits": entries,
        }
        self.audit_index = self.base / "episode-audit-index.json"
        self.audit_index.write_text(json.dumps(index), encoding="utf-8")

    def test_links_every_evaluable_trial_to_a_signed_episode_audit(self):
        self.prepare_episode_audit_links()
        report = reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)
        links = report["episode_audit_links"]
        self.assertEqual(links["status"], "ALL_EVALUABLE_TRIALS_LINKED_TO_SIGNED_LOCAL_AUDITS")
        self.assertEqual(links["evaluable_trial_count"], 3)
        self.assertEqual(links["study_ref"], "opaque-study-001")
        self.assertEqual([item["trial_ref"] for item in links["bindings"]], ["trial-001", "trial-002", "trial-004"])
        self.assertNotIn(str(self.audit_root), json.dumps(report))

    def test_generated_audit_index_reconciles_end_to_end(self):
        self.prepare_episode_audit_links()
        generated = build_index(self.ledger, self.audit_root, *self.auditor.verifier_args)
        self.audit_index = self.base / "generated-episode-audit-index.json"
        self.audit_index.write_bytes(_serialize(generated))
        report = reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)
        self.assertEqual(report["episode_audit_links"]["linked_evaluable_trial_count"], 3)
        self.assertEqual(
            [entry["trial_ref"] for entry in report["episode_audit_links"]["bindings"]],
            ["trial-001", "trial-002", "trial-004"],
        )

    def test_requires_audit_binding_for_every_evaluable_trial(self):
        self.prepare_episode_audit_links(include_second=False)
        with self.assertRaisesRegex(ValueError, "missing episode audit bindings"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_rejects_index_entry_for_non_evaluable_trial(self):
        self.prepare_episode_audit_links()
        index = json.loads(self.audit_index.read_text())
        index["audits"].append({
            "trial_ref": "trial-003", "episode_manifest_id": "episode_manifest_0003",
            "audit_report_path": "trial-001.json", "audit_report_sha256": hashlib.sha256((self.audit_root / "trial-001.json").read_bytes()).hexdigest(),
        })
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "non-evaluable or unknown"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_exact_audit_report_digest_is_required(self):
        self.prepare_episode_audit_links()
        (self.audit_root / "trial-001.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "bytes do not match"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_episode_manifest_id_must_match_local_audit(self):
        self.prepare_episode_audit_links()
        index = json.loads(self.audit_index.read_text())
        index["audits"][0]["episode_manifest_id"] = "episode_manifest_wrong"
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "manifest ID does not match"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_audit_report_must_match_trial_and_study_references(self):
        self.prepare_episode_audit_links()
        index = json.loads(self.audit_index.read_text())
        path = self.audit_root / "trial-001.json"
        report = json.loads(path.read_text())
        report["trial_ref"] = "trial-other"
        raw = _serialize(report)
        path.write_bytes(raw)
        index["audits"][0]["audit_report_sha256"] = hashlib.sha256(raw).hexdigest()
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "attestation report digest|trial reference does not match"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

        report["trial_ref"] = "trial-001"
        report["study_ref"] = "study-other"
        raw = _serialize(report)
        path.write_bytes(raw)
        index["audits"][0]["audit_report_sha256"] = hashlib.sha256(raw).hexdigest()
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "attestation report digest|study reference does not match"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_rejects_legacy_unbound_audit_schema(self):
        self.prepare_episode_audit_links()
        path = self.audit_root / "trial-001.json"
        audit = json.loads(path.read_text())
        audit["schema"] = "worldos-episode-source-receipt-audit/v1"
        raw = _serialize(audit)
        path.write_bytes(raw)
        index = json.loads(self.audit_index.read_text())
        index["audits"][0]["audit_report_sha256"] = hashlib.sha256(raw).hexdigest()
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "not a passing local source-receipt audit"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_requires_episode_bound_source_manifest_audit(self):
        self.prepare_episode_audit_links()
        path = self.audit_root / "trial-001.json"
        audit = json.loads(path.read_text())
        audit["source_manifest_binding_verified"] = False
        raw = _serialize(audit)
        path.write_bytes(raw)
        index = json.loads(self.audit_index.read_text())
        index["audits"][0]["audit_report_sha256"] = hashlib.sha256(raw).hexdigest()
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "lacks verified source-manifest binding"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_keeps_source_verification_status_unverified(self):
        self.prepare_episode_audit_links()
        path = self.audit_root / "trial-001.json"
        audit = json.loads(path.read_text())
        audit["source_hash_status"] = "VERIFIED"
        raw = _serialize(audit)
        path.write_bytes(raw)
        index = json.loads(self.audit_index.read_text())
        index["audits"][0]["audit_report_sha256"] = hashlib.sha256(raw).hexdigest()
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "source trust status is unexpected"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_one_episode_manifest_cannot_be_reused_for_multiple_trials(self):
        self.prepare_episode_audit_links()
        index = json.loads(self.audit_index.read_text())
        index["audits"][1]["episode_manifest_id"] = index["audits"][0]["episode_manifest_id"]
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "linked to more than one trial"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_episode_manifest_reference_must_have_api_prefix(self):
        self.prepare_episode_audit_links()
        index = json.loads(self.audit_index.read_text())
        index["audits"][0]["episode_manifest_id"] = "wrong-prefix"
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "unexpected prefix"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_refuses_symlink_audit_report(self):
        self.prepare_episode_audit_links()
        target = self.base / "outside-audit.json"
        target.write_bytes((self.audit_root / "trial-001.json").read_bytes())
        (self.audit_root / "link.json").symlink_to(target)
        index = json.loads(self.audit_index.read_text())
        index["audits"][0]["audit_report_path"] = "link.json"
        index["audits"][0]["audit_report_sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "cannot safely open"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_rejects_traversal_in_audit_report_path(self):
        self.prepare_episode_audit_links()
        index = json.loads(self.audit_index.read_text())
        index["audits"][0]["audit_report_path"] = "../trial-001.json"
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "relative POSIX path"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_requires_index_and_root_as_a_pair(self):
        self.prepare_episode_audit_links()
        with self.assertRaisesRegex(ValueError, "required together"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, None)

    def test_duplicate_episode_audit_binding_is_rejected(self):
        self.prepare_episode_audit_links()
        index = json.loads(self.audit_index.read_text())
        index["audits"].append(dict(index["audits"][0]))
        self.audit_index.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "duplicate episode audit binding"):
            reconcile(self.frame, self.assignments, self.ledger, self.audit_index, self.audit_root, *self.auditor.verifier_args)

    def test_cli_roundtrips_report_with_episode_audits_and_rechecks_sources(self):
        self.prepare_episode_audit_links()
        output = self.base / "integrated-report.json"
        common = [
            "--frame", str(self.frame), "--assignments", str(self.assignments), "--ledger", str(self.ledger),
            "--episode-audit-index", str(self.audit_index), "--audit-root", str(self.audit_root),
            "--auditor-allowed-signers", str(self.auditor.policy), "--auditor-principal", self.auditor.principal,
            "--auditor-allowed-signers-sha256", self.auditor.policy_sha256,
        ]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--create", str(output), *common]), 0)
            self.assertEqual(main(["--verify", str(output), *common]), 0)
            (self.audit_root / "trial-001.json").write_text("{}")
            self.assertEqual(main(["--verify", str(output), *common]), 1)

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
