from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import sys

from export_pilot_field_ledger import export

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "platform" / "backend"))
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from app import db
from app.main import app


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def receipt(sample=("run-a", "run-b"), observed=("run-a",)):
    pilot_id = "pilot_fixture"
    pilot = {"pilot_id": pilot_id, "protocol": {"sample_size": len(sample), "batches": [
        {"template_id": "template-a", "field_frame": list(sample)}]},
        "jobs": [{"job": "site-a", "template_id": "template-a", "sample": list(sample),
                  "sample_size": len(sample), "frame_size": len(sample)}]}
    observations = {
        ref: {"pilot_id": pilot_id, "physical_run_ref": ref, "episode_manifest_id": "episode_manifest_1",
              "episode_manifest_sha256": "a" * 64, "study_ref": pilot_id, "trial_ref": ref,
              "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED"}
        for ref in observed
    }
    core = {"pilot": pilot, "jobs": [{"job": "site-a", "audit": {
        "observations": observations, "received": len(observations)}}],
        "collection_complete": False, "scores": {}, "hours_reduction": None,
        "baseline_comparisons": {"Checklist": {"eligible": None, "strata": []},
                                 "Frozen gap": {"eligible": None, "strata": []}},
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
        self.assertEqual(ledger["schema"], "worldos-field-evidence-pilot-ledger/v1")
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

    def test_baseline_comparison_summary_is_bound_by_report_digest(self):
        raw, saved = receipt()
        saved["baseline_comparisons"]["Checklist"]["eligible"] = True
        with self.assertRaisesRegex(ValueError, "digest"):
            export(raw, saved)

    def test_legacy_receipts_without_baseline_comparisons_still_export(self):
        raw, saved = receipt()
        saved.pop("baseline_comparisons")
        raw, saved = reseal(saved)
        self.assertEqual(export(raw, saved)["decision"], "EXPORTED_UNVERIFIED")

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


def test_api_sealed_pilot_receipt_exports_with_comparison_summary_bound(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "worldos.db"))
    monkeypatch.setattr(db, "engine", engine)
    with TestClient(app, base_url="http://testserver/api/v1/") as api:
        response = api.post("picking/studies", json={
            "study_key": "receipt-contract", "cell": "test", "gripper": "test",
            "incumbent": "v1", "candidate": "v2", "forecast_source": "fixture",
            "release_rule": {"allowed_failed_pairs": 0},
            "conditions": [{"setup": "bin", "incumbent_probability": .1,
                            "candidate_probability": .2, "minutes_per_trial": 1}],
        })
        assert response.status_code == 200, response.text
        study = response.json()
        pilot_response = api.post("picking/pilots", json={
            "pilot_key": "receipt-contract", "site": "test-site", "task_family": "bin-picking",
            "agreement_ref": "fixture", "consent_record_ref": "fixture",
            "privacy_review_ref": "fixture", "retention_policy_ref": "fixture",
            "frame_source": "fixture", "batches": [{"template_id": study["study"]["study_id"],
                                                               "field_frame": ["run-1"]}],
            "sample_size": 1, "max_field_failure_rate": .2, "max_miss_rate": .1,
            "hours_reduction_target": .3, "pair_cap": 1, "max_test_seconds_per_arm": 120,
        })
        assert pilot_response.status_code == 200, pilot_response.text
        pilot = pilot_response.json()
        receipt_response = api.post(f"picking/pilots/{pilot['pilot_id']}/receipts", json={})
        assert receipt_response.status_code == 200, receipt_response.text
        receipt = receipt_response.json()
        assert "baseline_comparisons" in receipt

        ledger = export(receipt_response.content, receipt)
        assert ledger["pilot_report_sha256"] == digest({
            key: receipt[key] for key in (
                "pilot", "jobs", "collection_complete", "scores", "hours_reduction",
                "baseline_comparisons", "target_status",
            )
        })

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
