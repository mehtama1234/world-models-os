from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from export_pilot_field_ledger import _ledger_matches, export
from pilot_frame_attestation import create_attestation


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def receipt(sample=("run-a", "run-b"), observed=("run-a",)):
    pilot_id = "pilot_fixture"
    protocol = {"pilot_key": "pilot-key", "frame_source": "partner schedule",
                "sample_size": len(sample), "max_field_failure_rate": .2,
                "max_miss_rate": .1, "hours_reduction_target": .3,
                "agreement_ref": "agreement", "consent_record_ref": "consent",
                "privacy_review_ref": "privacy", "retention_policy_ref": "retention",
                "pair_cap": 1, "max_test_seconds_per_arm": 100,
                "site": "site-a", "task_family": "bin-picking", "batches": [
        {"template_id": "template-a", "field_frame": list(sample),
         "site": "site-a", "task_family": "bin-picking"}]}
    pilot = {"pilot_id": pilot_id, "protocol": protocol, "metric": "double_pick", "miss_cost": 10,
        "unnecessary_hold_cost": 1, "hours_reduction_target": .3,
        "jobs": [{"job": "site-a", "template_id": "template-a", "sample": list(sample),
                  "sample_size": len(sample), "frame_size": len(sample),
                  "site": "site-a", "task_family": "bin-picking"}]}
    observations = {
        ref: {"pilot_id": pilot_id, "physical_run_ref": ref, "episode_manifest_id": "episode_manifest_1",
              "episode_manifest_sha256": "a" * 64, "study_ref": pilot_id, "trial_ref": ref,
              "source_episode_sha256": "c" * 64,
              "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED", "failed": False,
              "items_lifted": 1, "intervened": False}
        for ref in observed
    }
    received = len(observations)
    field_complete = received == len(sample)
    lower = 0 / len(sample)
    upper = (len(sample) - received) / len(sample)
    verdict = "RELEASE" if field_complete and upper <= .2 else "UNKNOWN"
    strategies = ("WorldOS", "Checklist", "Frozen gap")
    results = {name: {"action": "PENDING", "pairs": 0, "time_overrun": False,
                      "costs": {field: {"total": None} for field in
                                ("cycle_seconds", "reset_seconds", "operator_seconds", "inference_usd")}}
               for name in strategies}
    scores = {name: {"physical_hours": None, "cycle_seconds": None, "reset_seconds": None,
                     "operator_seconds": None, "inference_usd": None, "pairs": 0, "misses": None,
                     "miss_denominator": 0, "unnecessary_holds": None,
                     "hold_denominator": 1 if field_complete else 0,
                     "unnecessary_hold_rate": None, "miss_rate": None, "loss": None}
              for name in strategies}
    core = {"pilot": pilot, "jobs": [{"job": "site-a", "site": "site-a", "task_family": "bin-picking",
                                       "sample": list(sample), "frame_size": len(sample),
                                       "results": results, "audit": {"verdict": verdict,
                                       "observations": observations, "failures": 0,
                                       "received": received,
                                       "estimated_field_rate": 0 / received if field_complete else None,
                                       "field_rate_bounds": [lower, upper]}}],
        "collection_complete": False, "scores": scores, "hours_reduction": None,
        "target_status": "INSUFFICIENT_EVIDENCE"}
    report_sha = digest(core)
    report = {**core, "sha256": report_sha}
    artifact_sha = digest({"kind": "pilot_report", "inputs": {"report": report_sha}, "outputs": report})
    result = {**report, "review_status": "draft_awaiting_meaning_review", "claims_allowed": False,
              "receipt_id": f"pilot_report_{artifact_sha}", "sha256": artifact_sha}
    raw = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
    return raw, result


def reseal(saved):
    keys = ("pilot", "jobs", "collection_complete", "scores", "hours_reduction")
    if "baseline_comparisons" in saved:
        keys += ("baseline_comparisons",)
    keys += ("target_status",)
    core = {key: saved[key] for key in keys}
    report_sha = digest(core)
    report = {**core, "sha256": report_sha}
    artifact_sha = digest({"kind": "pilot_report", "inputs": {"report": report_sha}, "outputs": report})
    result = {**report, "review_status": "draft_awaiting_meaning_review", "claims_allowed": False,
              "receipt_id": f"pilot_report_{artifact_sha}", "sha256": artifact_sha}
    return (json.dumps(result, sort_keys=True, indent=2) + "\n").encode(), result


class PilotFieldLedgerTests(unittest.TestCase):
    def test_exports_frozen_sample_as_observed_or_missing(self):
        raw, saved = receipt()
        ledger = export(raw, saved)
        self.assertEqual(ledger["schema"], "worldos-field-evidence-pilot-ledger/v2")
        self.assertEqual([row["status"] for row in ledger["jobs"][0]["opportunities"]], ["COMPLETED", "MISSING"])
        self.assertEqual(ledger["jobs"][0]["opportunities"][0]["episode_manifest_id"], "episode_manifest_1")
        core = {key: value for key, value in ledger.items() if key != "ledger_sha256"}
        self.assertEqual(ledger["ledger_sha256"], digest(core))
        self.assertIn("does not authenticate", ledger["scope"])

    def test_rejects_tampered_report_and_artifact_digest(self):
        raw, saved = receipt()
        saved["target_status"] = "MET_IN_PILOT"
        with self.assertRaisesRegex(ValueError, "digest"):
            export(raw, saved)
        raw, saved = receipt()
        saved["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "receipt ID or digest"):
            export(raw, saved)

    def test_legacy_receipts_without_baseline_comparisons_still_export(self):
        raw, saved = receipt()
        self.assertEqual(export(raw, saved)["decision"], "EXPORTED_UNVERIFIED")
        saved["scores"]["WorldOS"]["pairs"] = 1
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "pair count disagrees"):
            export(raw, saved)
        raw, saved = receipt()
        saved["target_status"] = "MET_IN_PILOT"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "target status disagrees"):
            export(raw, saved)

    def test_signed_pilot_frame_scope_is_checked_and_keeps_truth_limits_false(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key = root / "frame-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                           check=True, capture_output=True)
            public = Path(str(key) + ".pub").read_text(encoding="utf-8").split()
            principal = "pilot-frame-custodian"
            policy = root / "allowed_signers"
            policy.write_text(f"{principal} {public[0]} {public[1]}\n", encoding="utf-8")
            policy_sha256 = hashlib.sha256(policy.read_bytes()).hexdigest()
            raw, saved = receipt()
            attestation = create_attestation(saved["pilot"]["protocol"], key, principal, policy_sha256)
            ledger = export(raw, saved, attestation, policy, principal, policy_sha256)
            self.assertEqual(ledger["frame_attestation"]["status"],
                             "CONFIGURED_KEY_SIGNATURE_VERIFIED_SCOPE_MATCHED")
            self.assertEqual(ledger["frame_attestation"]["attestation_sha256"], digest(attestation))
            self.assertEqual(ledger["frame_attestation"]["allowed_signers_sha256"], policy_sha256)
            self.assertFalse(ledger["frame_attestation"]["signer_identity_verified"])
            self.assertFalse(ledger["frame_attestation"]["freeze_time_authenticated"])
            self.assertFalse(ledger["frame_attestation"]["frame_completeness_verified"])
            self.assertFalse(ledger["frame_attestation"]["representativeness_verified"])
            saved["pilot"]["protocol"]["batches"][0]["field_frame"].append("run-c")
            raw, saved = reseal(saved)
            with self.assertRaisesRegex(ValueError, "content does not match"):
                export(raw, saved, attestation, policy, principal, policy_sha256)

    def test_timestamped_attestation_uses_v3_and_compares_only_to_reported_freeze_time(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw, saved = receipt()
            saved["pilot"]["frozen_at"] = "2026-12-07T13:00:00Z"
            raw, saved = reseal(saved)
            key = root / "frame-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                           check=True, capture_output=True)
            public = Path(str(key) + ".pub").read_text().split()
            policy = root / "allowed_signers"
            policy.write_text(f"frame-custodian {public[0]} {public[1]}\n")
            policy_sha = hashlib.sha256(policy.read_bytes()).hexdigest()
            attestation = create_attestation(saved["pilot"]["protocol"], key, "frame-custodian", policy_sha)
            frame_bytes = (json.dumps(attestation, sort_keys=True, indent=2) + "\n").encode()
            evidence = {"generation_time_utc": "2026-12-07T12:00:00Z", "timestamp_signature_verified": True,
                        "request_nonce_verified": True, "tsa_identity_independently_verified": False,
                        "tsa_clock_independently_verified": False}
            ledger = export(raw, saved, attestation, policy, "frame-custodian", policy_sha,
                            frame_bytes, evidence)
            self.assertEqual(ledger["schema"], "worldos-field-evidence-pilot-ledger/v3")
            self.assertTrue(ledger["frame_attestation_timestamp"]["timestamp_precedes_reported_pilot_frozen_at"])
            self.assertFalse(ledger["frame_attestation"]["freeze_time_authenticated"])


    def test_frame_attestation_arguments_must_be_complete(self):
        raw, saved = receipt()
        with self.assertRaisesRegex(ValueError, "must be provided together"):
            export(raw, saved, {}, None, "frame-custodian", "a" * 64)

    def test_old_v1_ledgers_remain_verifiable_without_attestation(self):
        raw, saved = receipt()
        expected = export(raw, saved)
        for omitted in ({"frame_attestation"}, {"frame_attestation", "selection_replay"}):
            core = {key: value for key, value in expected.items()
                    if key not in omitted and key != "ledger_sha256"}
            core["schema"] = "worldos-field-evidence-pilot-ledger/v1"
            legacy = {**core, "ledger_sha256": digest(core)}
            self.assertTrue(_ledger_matches(legacy, expected))
            self.assertFalse(_ledger_matches(legacy, expected, require_v2=True))

    def test_rejects_observation_outside_sample_and_duplicate_sample(self):
        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["jobs"][0]["audit"]["observations"]["other"] = {
            "pilot_id": "pilot_fixture", "physical_run_ref": "other"}
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "outside its frozen sample"):
            export(raw, saved)
        raw, saved = receipt(sample=("run-a", "run-a"), observed=("run-a",))
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "invalid frozen sample"):
            export(raw, saved)

    def test_rejects_sample_outside_frame_and_wrong_episode_binding(self):
        raw, saved = receipt()
        saved["pilot"]["protocol"]["batches"][0]["field_frame"] = ["run-a"]
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "frozen field frame"):
            export(raw, saved)
        raw, saved = receipt()
        saved["jobs"][0]["audit"]["observations"]["run-a"]["trial_ref"] = "other-run"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "episode manifest binding"):
            export(raw, saved)

    def test_rejects_unrecognized_observation_fields(self):
        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["jobs"][0]["audit"]["observations"]["run-a"]["unverified_override"] = "release"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "observation has unknown fields"):
            export(raw, saved)

    def test_rejects_observation_statuses_that_upgrade_unverified_evidence(self):
        status_fields = (
            "source_hash_status", "source_verification_receipt_link_status",
            "source_verification_receipt_content_status", "consent_status", "privacy_review_status",
            "retention_status", "episode_manifest_binding_status", "field_validation_status",
        )
        for field in status_fields:
            with self.subTest(field=field):
                raw, saved = receipt(sample=("run-a",), observed=("run-a",))
                saved["jobs"][0]["audit"]["observations"]["run-a"][field] = "VERIFIED"
                raw, saved = reseal(saved)
                with self.assertRaisesRegex(ValueError, f"unrecognized {field}"):
                    export(raw, saved)

    def test_rejects_unverified_statuses_without_matching_references(self):
        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        observation = saved["jobs"][0]["audit"]["observations"]["run-a"]
        observation["source_verification_receipt_link_status"] = "REFERENCE_RECORDED_UNVERIFIED"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "receipt-link status lacks"):
            export(raw, saved)

        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        observation = saved["jobs"][0]["audit"]["observations"]["run-a"]
        observation["source_verification_receipt_link_status"] = "NOT_PROVIDED"
        observation["source_verification_receipt_ref"] = "receipt-1"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "missing-receipt status conflicts"):
            export(raw, saved)

        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        observation = saved["jobs"][0]["audit"]["observations"]["run-a"]
        observation["episode_manifest_binding_status"] = "UNLINKED_RUN_REFERENCE_ONLY"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "unlinked observation carries"):
            export(raw, saved)

        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        observation = saved["jobs"][0]["audit"]["observations"]["run-a"]
        observation["episode_manifest_binding_status"] = "REFERENCE_MATCHED_SOURCE_UNVERIFIED"
        observation["field_validation_status"] = "NOT_ESTABLISHED"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "field-validation status conflicts"):
            export(raw, saved)

    def test_rejects_unrecognized_field_audit_fields(self):
        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["jobs"][0]["audit"]["operator_override"] = "release"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "field audit has unexpected fields"):
            export(raw, saved)

    def test_rejects_unrecognized_job_and_arm_result_fields(self):
        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["jobs"][0]["operator_override"] = "release"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "pilot job 0 has unexpected fields"):
            export(raw, saved)

        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["jobs"][0]["results"]["WorldOS"]["operator_override"] = "release"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "arm result with unexpected fields"):
            export(raw, saved)

    def test_rejects_unknown_arm_strategy(self):
        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["jobs"][0]["results"]["Experimental"] = saved["jobs"][0]["results"]["WorldOS"]
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "unexpected result strategy set"):
            export(raw, saved)



    def test_accepts_and_binds_a_batch_specific_sample_size(self):
        raw, saved = receipt(sample=("run-a", "run-b"), observed=("run-a",))
        saved["pilot"]["protocol"]["sample_size"] = 1
        saved["pilot"]["protocol"]["batches"][0].update(
            sample_size=2, site="site-a", task_family="bin-picking")
        saved["pilot"]["jobs"][0].update(sample_size=2, site="site-a", task_family="bin-picking")
        raw, saved = reseal(saved)
        ledger = export(raw, saved)
        self.assertEqual(ledger["jobs"][0]["sample_size"], 2)
        self.assertEqual(ledger["jobs"][0]["site"], "site-a")

        saved["pilot"]["jobs"][0]["sample_size"] = 1
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "frozen field frame"):
            export(raw, saved)

        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["pilot"]["protocol"]["batches"][0]["sample_size"] = True
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "frozen field frame"):
            export(raw, saved)

        raw, saved = receipt(sample=("run-a",), observed=("run-a",))
        saved["pilot"]["protocol"]["site"] = "north"
        saved["pilot"]["protocol"]["task_family"] = "bin"
        saved["pilot"]["protocol"]["batches"][0].update(site="south", task_family="shelf")
        saved["pilot"]["jobs"][0].update(site="south", task_family="shelf")
        raw, saved = reseal(saved)
        self.assertEqual(export(raw, saved)["jobs"][0]["site"], "south")
        saved["pilot"]["jobs"][0]["site"] = "north"
        raw, saved = reseal(saved)
        with self.assertRaisesRegex(ValueError, "frozen field frame"):
            export(raw, saved)

    def test_cli_create_verify_and_no_overwrite(self):
        from export_pilot_field_ledger import main

        raw, _ = receipt()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            receipt_path, ledger_path = root / "receipt.json", root / "ledger.json"
            receipt_path.write_bytes(raw)
            self.assertEqual(main(["--create", "--receipt", str(receipt_path), "--output", str(ledger_path)]), 0)
            self.assertEqual(main(["--verify", str(ledger_path), "--receipt", str(receipt_path)]), 0)
            self.assertEqual(main(["--create", "--receipt", str(receipt_path), "--output", str(ledger_path)]), 1)


if __name__ == "__main__":
    unittest.main()
