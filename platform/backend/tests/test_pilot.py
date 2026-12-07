from datetime import UTC, datetime
import json
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from app import db
from app.routers.pilots import registry

FIELD_EVIDENCE_PATH = Path(__file__).resolve().parents[3] / "deploy" / "field-evidence"
sys.path.insert(0, str(FIELD_EVIDENCE_PATH))
from export_pilot_field_ledger import export as export_pilot_field_ledger
from pilot_frame_attestation import create_attestation


def post(api, path, payload):
    response = api.post(path, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def reseal_pilot_receipt(value):
    keys = ("pilot", "jobs", "collection_complete", "scores", "hours_reduction",
            "baseline_comparisons", "target_status")
    core = {key: value[key] for key in keys if key in value}
    report_sha = db.digest(core)
    report = {**core, "sha256": report_sha}
    artifact_sha = db.digest({"kind": "pilot_report", "inputs": {"report": report_sha}, "outputs": report})
    return {**report, "receipt_id": f"pilot_report_{artifact_sha}", "sha256": artifact_sha}


def reseal_pilot_observation(observation, pilot_id):
    measurement_fields = {
        "reset_seconds", "operator_seconds", "inference_usd", "pick_succeeded", "physical_run_ref",
        "episode_manifest_id", "operator", "measured_at", "items_lifted", "cycle_seconds", "intervened",
    }
    payload = {key: observation[key] for key in measurement_fields
               if key in observation and observation[key] is not None}
    outputs = {key: value for key, value in observation.items()
               if key not in ("observation_id", "sha256", "review_status", "claims_allowed")}
    sha = db.digest({"kind": "field_obs", "inputs": {"pilot_id": pilot_id, **payload}, "outputs": outputs})
    observation["sha256"] = sha
    observation["observation_id"] = "field_obs_" + sha


def protocol(api, jobs=("bad", "good"), conditions=1, population=1, hours_target=.30):
    batches = []
    for job in jobs:
        template = post(api, "picking/studies", {
            "study_key": job, "cell": "test cell", "gripper": "parallel jaws",
            "incumbent": "v1", "candidate": "v2", "forecast_source": "test predictor",
            "conditions": [{"setup": f"bin {i}", "incumbent_probability": .1,
                            "candidate_probability": .3, "minutes_per_trial": 1}
                           for i in range(conditions)],
            "release_rule": {"allowed_failed_pairs": 0, "miss_cost": 10, "unnecessary_hold_cost": 1},
        })
        batches.append({"template_id": template["study"]["study_id"],
                        "field_frame": [f"field-{job}-{i}" for i in range(population)]})
    return {"pilot_key": "test pilot", "site": "test-site", "task_family": "bin-picking",
            "agreement_ref": "test agreement only",
            "consent_record_ref": "operator consent record ref",
            "privacy_review_ref": "operator privacy review ref",
            "retention_policy_ref": "operator retention policy ref",
            "frame_source": "test manifest", "batches": batches, "sample_size": 1,
            "max_field_failure_rate": .2, "max_miss_rate": .1, "hours_reduction_target": hours_target,
            "pair_cap": conditions, "max_test_seconds_per_arm": 100}


def measurement(ref, items=1, cycle=10):
    return {"physical_run_ref": ref, "operator": "test operator", "items_lifted": items,
            "intervened": False, "cycle_seconds": cycle, "reset_seconds": 2,
            "measured_at": datetime.now(UTC).isoformat()}


def run_arm(api, study_id, fails=False, cycle=10):
    path = f"picking/studies/{study_id}"
    board = api.get(path).json()
    while board["next_trial"]:
        trial = board["next_trial"]
        fails_here = fails and trial["revision"] == "v2"
        payload = measurement(trial["trial_id"], 2 if fails_here else 1, cycle)
        board = post(api, f"{path}/trials/{trial['trial_id']}/observation", payload)
    return board


@pytest.mark.parametrize("miss,frozen_gap_cycle,hours_target,expected", [
    (False, 10, .30, "MET_IN_PILOT"),
    (True, 10, .30, "NOT_MET_IN_PILOT"),
    (False, 6, .30, "NOT_MET_IN_PILOT"),
    (False, 10, .50, "NOT_MET_IN_PILOT"),
])
def test_compare_against_independent_census(api, miss, frozen_gap_cycle, hours_target, expected):
    spec = protocol(api, hours_target=hours_target)
    missing_privacy = {**spec}
    missing_privacy.pop("privacy_review_ref")
    assert api.post("picking/pilots", json=missing_privacy).status_code == 422
    pilot = post(api, "picking/pilots", spec)
    assert pilot["hours_reduction_target"] == hours_target
    assert pilot["protocol"]["hours_reduction_target"] == hours_target
    assert pilot["data_handling"]["consent_status"] == "OPERATOR_REPORTED_UNVERIFIED"
    assert pilot["data_handling"]["retention_enforced_by_worldos"] is False
    assert "raw media is not accepted" in pilot["data_handling"]["stored_scope"]
    path = "picking/pilots/" + pilot["pilot_id"]
    assert post(api, "picking/pilots", spec) == pilot
    assert api.post("picking/pilots", json={**spec, "agreement_ref": "changed"}).status_code == 409
    assert api.post("picking/pilots", json={**spec, "hours_reduction_target": .6}).status_code == 409
    assert api.post("picking/pilots", json={**spec, "pilot_key": "redraw"}).status_code == 409
    rows = api.get("picking/studies").json()
    assert len(rows) == 8 and sum(r["release_template"] for r in rows) == 2
    early = post(api, path + "/receipts", {})
    assert early["target_status"] == "INSUFFICIENT_EVIDENCE"
    assert api.post(path + "/field", json=measurement("field-bad-0")).status_code == 409
    assert api.post(path + "/field", json=measurement("unregistered")).status_code == 422
    for job in pilot["jobs"]:
        for name, study_id in job["arms"].items():
            board = api.get("picking/studies/" + study_id).json()
            trial = board["next_trial"]["trial_id"]
            url = f"picking/studies/{study_id}/trials/{trial}/observation"
            assert api.post(url, json=measurement(job["sample"][0])).status_code == 409
            bad = job["job"] == "bad" and not (miss and name == "WorldOS")
            cycle = 6 if name == "WorldOS" else frozen_gap_cycle if name == "Frozen gap" else 10
            run_arm(api, study_id, bad, cycle)
    for job in pilot["jobs"]:
        data = measurement(job["sample"][0], 2 if job["job"] == "bad" else 1)
        report = post(api, path + "/field", data)
        assert post(api, path + "/field", data)["sha256"] == report["sha256"]
        assert api.post(path + "/field", json={**data, "operator": "other"}).status_code == 409
    assert report["target_status"] == expected
    assert report["hours_reduction"] == pytest.approx(1 / 3)
    assert report["baseline_comparisons"]["Checklist"]["hours_reduction"] == pytest.approx(1 / 3)
    expected_gap_reduction = (1 / 3) if frozen_gap_cycle == 10 else 0
    assert report["baseline_comparisons"]["Frozen gap"]["hours_reduction"] == pytest.approx(expected_gap_reduction)
    assert report["baseline_comparisons"]["Frozen gap"]["eligible"] is (not miss)
    assert report["baseline_comparisons"]["Checklist"]["eligible"] is (not miss)
    score = report["scores"]["WorldOS"]
    assert (score["miss_denominator"], score["hold_denominator"]) == (1, 1)
    assert score["loss"] == 10 * miss and score["miss_rate"] == int(miss)
    assert score["operator_seconds"] is None and score["inference_usd"] is None
    assert all(r["decision_delay_seconds"] >= 0 for j in report["jobs"] for r in j["results"].values())
    assert api.get(path + "/receipts/" + early["receipt_id"]).json() == early
    final = post(api, path + "/receipts", {})
    assert final["receipt_id"] != early["receipt_id"]


def test_budget_order_chronology_and_incomplete_field_support(api):
    spec = protocol(api, jobs=("one",), conditions=3, population=4)
    spec["max_test_seconds_per_arm"] = 15
    pilot = post(api, "picking/pilots", spec)
    path = "picking/pilots/" + pilot["pilot_id"]
    job = pilot["jobs"][0]
    for study_id in job["arms"].values():
        prefix = "picking/studies/" + study_id
        board = api.get(prefix).json()
        trial = board["next_trial"]["trial_id"]
        wrong = next(t["trial_id"] for t in board["trials"] if t["trial_id"] != trial)
        assert api.post(f"{prefix}/trials/{wrong}/observation", json=measurement("wrong")).status_code == 409
        url = f"{prefix}/trials/{trial}/observation"
        data = measurement(trial)
        assert api.post(url, json={**data, "reset_seconds": None}).status_code == 422
        second = post(api, url, data)["next_trial"]["trial_id"]
        assert api.post(f"{prefix}/trials/{second}/observation",
                        json={**data, "physical_run_ref": second}).status_code == 422
        board = run_arm(api, study_id)
        assert board["release_decision"]["state"] == "PENDING"
        assert board["release_decision"]["pilot_action"] == "HOLD"
        assert board["release_decision"]["completed_pairs"] == 1
    report = post(api, path + "/field", measurement(job["sample"][0]))
    audit = report["jobs"][0]["audit"]
    assert audit["field_rate_bounds"] == [0, .75]
    assert audit["estimated_field_rate"] == 0 and audit["verdict"] == "UNKNOWN"
    assert report["target_status"] == "INSUFFICIENT_EVIDENCE"
    assert report["baseline_comparisons"]["Checklist"]["eligible"] is None
    assert all(r["time_overrun"] for r in report["jobs"][0]["results"].values())


def test_default_target_preserves_legacy_idempotency_and_is_frozen(api):
    spec = protocol(api, jobs=("legacy-default",))
    spec.pop("hours_reduction_target")
    pilot = post(api, "picking/pilots", spec)
    assert pilot["hours_reduction_target"] == .30
    assert pilot["protocol"]["hours_reduction_target"] == .30
    # Simulate the protocol digest written by versions before the target was explicit.
    legacy_protocol = dict(pilot["protocol"])
    legacy_protocol.pop("hours_reduction_target")
    with db.engine.begin() as conn:
        conn.execute(registry.update().where(registry.c.pilot_key == spec["pilot_key"])
                     .values(protocol=db.digest(legacy_protocol)))
    assert post(api, "picking/pilots", spec) == pilot
    assert api.post("picking/pilots", json={**spec, "hours_reduction_target": .40}).status_code == 409


def test_batch_sample_overrides_preserve_separate_frame_denominators(api):
    spec = protocol(api, jobs=("narrow-job", "wide-job"), population=5)
    spec["batches"][0]["sample_size"] = 2
    spec["batches"][1]["sample_size"] = 4
    pilot = post(api, "picking/pilots", spec)
    assert [job["sample_size"] for job in pilot["jobs"]] == [2, 4]
    assert pilot["version"] == 2
    assert [len(job["sample"]) for job in pilot["jobs"]] == [2, 4]
    sampling = pilot["sampling"]
    assert sampling["randomness_source_independently_verified"] is False
    assert sampling["frame_completeness_verified"] is False
    assert len(sampling["seed_hex"]) == 64
    assert [draw["selected_indices"] for draw in sampling["draws"]] == [
        [spec["batches"][i]["field_frame"].index(ref) for ref in job["sample"]]
        for i, job in enumerate(pilot["jobs"])]

    too_large = {**spec, "pilot_key": "oversized-sample"}
    too_large["batches"] = [dict(spec["batches"][0], sample_size=6), spec["batches"][1]]
    assert api.post("picking/pilots", json=too_large).status_code == 422

    path = "picking/pilots/" + pilot["pilot_id"]
    for job in pilot["jobs"]:
        for study_id in job["arms"].values():
            run_arm(api, study_id)
    for job, count in zip(pilot["jobs"], (1, 2), strict=True):
        for ref in job["sample"][:count]:
            post(api, path + "/field", measurement(ref))
    report = api.get(path).json()
    audits = report["jobs"]
    assert [row["audit"]["received"] for row in audits] == [1, 2]
    assert [row["audit"]["field_rate_bounds"] for row in audits] == [[0, .8], [0, .6]]
    assert [row["audit"]["verdict"] for row in audits] == ["UNKNOWN", "UNKNOWN"]


def test_signed_frame_scope_matches_normalized_api_protocol(api, tmp_path):
    spec = protocol(api, jobs=("attested-frame",))
    key = tmp_path / "frame-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                   check=True, capture_output=True)
    public = Path(str(key) + ".pub").read_text(encoding="utf-8").split()
    principal = "test-pilot-frame-custodian"
    policy = tmp_path / "frame-allowed-signers"
    policy.write_text(f"{principal} {public[0]} {public[1]}\n", encoding="utf-8")
    policy_sha256 = hashlib.sha256(policy.read_bytes()).hexdigest()
    attestation = create_attestation(spec, key, principal, policy_sha256)

    pilot = post(api, "picking/pilots", spec)
    receipt = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    ledger = export_pilot_field_ledger(json.dumps(receipt).encode(), receipt,
                                       attestation, policy, principal, policy_sha256)
    assert ledger["frame_attestation"]["status"] == "CONFIGURED_KEY_SIGNATURE_VERIFIED_SCOPE_MATCHED"
    assert ledger["frame_attestation"]["freeze_time_authenticated"] is False


def test_version_two_pilot_receipt_cannot_drop_sampling_provenance(api):
    spec = protocol(api, jobs=("sampling-required",))
    pilot = post(api, "picking/pilots", spec)
    receipt = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    assert receipt["pilot"]["version"] == 2
    del receipt["pilot"]["sampling"]
    receipt = reseal_pilot_receipt(receipt)
    with pytest.raises(ValueError, match="version and sampling provenance disagree"):
        export_pilot_field_ledger(json.dumps(receipt).encode(), receipt)


def test_batch_site_and_task_overrides_bind_episode_manifests(api):
    spec = protocol(api, jobs=("north-job", "south-job"))
    spec["batches"][0].update(site="north-cell", task_family="bin-picking")
    spec["batches"][1].update(site="south-cell", task_family="shelf-picking")
    pilot = post(api, "picking/pilots", spec)
    assert [(job["site"], job["task_family"]) for job in pilot["jobs"]] == [
        ("north-cell", "bin-picking"), ("south-cell", "shelf-picking")]
    for job in pilot["jobs"]:
        for study_id in job["arms"].values():
            board = api.get("picking/studies/" + study_id).json()
            assert (board["study"]["site"], board["study"]["task_family"]) == (
                job["site"], job["task_family"])
            run_arm(api, study_id)

    job = pilot["jobs"][0]
    ref = job["sample"][0]
    recorded_at = datetime.now(UTC).isoformat()
    manifest = {
        "site": "wrong-cell", "task_family": "bin-picking", "episode_id": "wrong-stratum",
        "source_episode_sha256": "a" * 64, "physical_run_ref": ref, "policy_revision": "v2",
        "setup_id": "bin 0", "sampling_frame_ref": "frame-north", "recorded_at": recorded_at,
        "consent_record_ref": "consent-north", "privacy_review_ref": "privacy-north",
        "retention_policy_ref": "retention-north", "study_ref": pilot["pilot_id"], "trial_ref": ref,
    }
    wrong = post(api, "episodes", manifest)
    path = "picking/pilots/" + pilot["pilot_id"] + "/field"
    assert api.post(path, json={**measurement(ref), "episode_manifest_id": wrong["episode_manifest_id"]}).status_code == 422

    manifest.update(site="north-cell", episode_id="right-stratum", source_episode_sha256="b" * 64)
    correct = post(api, "episodes", manifest)
    report = post(api, path, {**measurement(ref), "episode_manifest_id": correct["episode_manifest_id"]})
    saved = report["jobs"][0]["audit"]["observations"][ref]
    assert saved["episode_manifest_binding_status"] == "REFERENCE_MATCHED_SOURCE_UNVERIFIED"


def test_orders_choose_distinct_trials_under_identical_costs(api):
    spec = protocol(api, jobs=("template",), conditions=3)
    old = api.get("picking/studies/" + spec["batches"][0]["template_id"]).json()["study"]
    choices = [
        {"setup": setup, "incumbent_probability": incumbent,
         "candidate_probability": candidate, "minutes_per_trial": 1}
        for setup, incumbent, candidate in [("tray", .05, .25), ("shelf", .95, .1), ("bin", .8, .9)]
    ]
    frozen = post(api, "picking/studies", {
        **{k: old[k] for k in ("cell", "gripper", "incumbent", "candidate", "forecast_source", "release_rule")},
        "study_key": "ordered job", "conditions": choices,
    })
    spec["batches"][0]["template_id"] = frozen["study"]["study_id"]
    pilot = post(api, "picking/pilots", spec)
    first = {"Checklist": "tray", "Frozen gap": "shelf", "WorldOS": "bin"}
    for name, sid in pilot["jobs"][0]["arms"].items():
        path = "picking/studies/" + sid
        board = api.get(path).json()
        assert board["next_trial"]["setup"] == first[name]
        if name != "WorldOS":
            assert board["release_decision"]["plan"] is None
        while trial := board["next_trial"]:
            fails = trial["setup"] == "bin" and trial["revision"] == "v2"
            board = post(api, f"{path}/trials/{trial['trial_id']}/observation",
                         measurement(trial["trial_id"], 2 if fails else 1))
        assert board["release_decision"]["pilot_action"] == "HOLD"
    report = api.get("picking/pilots/" + pilot["pilot_id"]).json()
    assert {k: v["pairs"] for k, v in report["scores"].items()} == {"WorldOS": 1, "Frozen gap": 3, "Checklist": 3}
    assert report["hours_reduction"] == pytest.approx(2 / 3)
    assert report["target_status"] == "INSUFFICIENT_EVIDENCE"


def test_pilot_frame_cannot_reuse_a_failed_picking_run(api):
    spec = protocol(api, jobs=("target",))
    ref = "field-run-already-failed"
    spec["batches"][0]["field_frame"] = [ref]
    board = post(api, "picking/studies", {
        "study_key": "failed-run-source",
        "cell": "test cell",
        "gripper": "parallel jaws",
        "incumbent": "v1",
        "candidate": "v2",
        "forecast_source": "test predictor",
        "site": "test-site",
        "task_family": "bin-picking",
        "conditions": [{
            "setup": "bin 1", "incumbent_probability": .1,
            "candidate_probability": .3, "minutes_per_trial": 1,
        }],
    })
    study_id = board["study"]["study_id"]
    trial = board["next_trial"]
    episode = post(api, "episodes", {
        "site": "test-site", "task_family": "bin-picking",
        "episode_id": "field-run-already-failed-episode",
        "source_episode_sha256": "a" * 64,
        "physical_run_ref": ref,
        "policy_revision": trial["revision"], "setup_id": trial["setup"],
        "sampling_frame_ref": "frame-test",
        "recorded_at": datetime.now(UTC).isoformat(),
        "consent_record_ref": "consent-test", "privacy_review_ref": "privacy-test",
        "retention_policy_ref": "retention-test", "study_ref": study_id,
        "trial_ref": trial["trial_id"],
    })
    result = api.post(
        f"picking/studies/{study_id}/trials/{trial['trial_id']}/disposition",
        json={
            "status": "FAILED", "reason": "Physical fault recorded",
            "operator": "test operator", "recorded_at": datetime.now(UTC).isoformat(),
            "physical_run_ref": ref, "episode_manifest_id": episode["episode_manifest_id"],
        },
    )
    assert result.status_code == 200, result.text

    conflict = api.post("picking/pilots", json=spec)
    assert conflict.status_code == 409
    assert "already used" in conflict.json()["detail"]
    assert api.get("picking/pilots").json() == []


def test_pooled_miss_rate_cannot_hide_failing_site_task_stratum(api):
    jobs = ("risky", *(f"safe-{i}" for i in range(10)), "good")
    spec = protocol(api, jobs=jobs, hours_target=0)
    for batch, job in zip(spec["batches"], jobs, strict=True):
        batch.update(site="risky-site" if job == "risky" else "safe-site",
                     task_family="risky-task" if job == "risky" else "safe-task")
    pilot = post(api, "picking/pilots", spec)
    path = "picking/pilots/" + pilot["pilot_id"]
    for job in pilot["jobs"]:
        for name, study_id in job["arms"].items():
            if job["job"] == "risky":
                fails = name != "WorldOS"
            elif job["job"] == "good":
                fails = False
            else:
                fails = True
            run_arm(api, study_id, fails)
    for job in pilot["jobs"]:
        post(api, path + "/field", measurement(job["sample"][0], 2 if job["job"] != "good" else 1))

    report = api.get(path).json()
    comparison = report["baseline_comparisons"]["Checklist"]
    assert report["scores"]["WorldOS"]["miss_rate"] == pytest.approx(1 / 11)
    assert comparison["worldos_within_miss_tolerance"] is True
    assert comparison["eligible"] is False
    risky = next(row for row in comparison["strata"] if row["site"] == "risky-site")
    safe = next(row for row in comparison["strata"] if row["site"] == "safe-site")
    assert risky["worldos_misses"] == 1 and risky["worldos_miss_denominator"] == 1
    assert risky["worldos_miss_rate"] == 1 and risky["eligible"] is False
    assert safe["worldos_misses"] == 0 and safe["worldos_miss_denominator"] == 10
    assert safe["eligible"] is True

    # Exercise offline score, savings, eligibility, and target recomputation on
    # a fully adjudicated report as well as the incomplete-receipt regressions.
    receipt = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    ledger = export_pilot_field_ledger(json.dumps(receipt).encode(), receipt)
    assert ledger["pilot_ref"] == pilot["pilot_id"]
    assert ledger["selection_replay"]["status"] == "DETERMINISTIC_DRAW_REPRODUCED_RANDOMNESS_UNVERIFIED"

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    forged["pilot"]["sampling"]["draws"][0]["selected_indices"] = [999]
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="does not replay"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    observation = next(iter(forged["jobs"][0]["audit"]["observations"].values()))
    observation["operator"] = "different-operator"
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="observation artifact digest disagrees"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    observation = next(iter(forged["jobs"][0]["audit"]["observations"].values()))
    observation["candidate"] = "different-revision"
    reseal_pilot_observation(observation, pilot["pilot_id"])
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="frozen pilot binding"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    forged["jobs"][0]["audit"]["verdict"] = "RELEASE"
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="field audit verdict disagrees"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    risky_job = next(job for job in forged["jobs"] if job["job"] == "risky")
    observation = next(iter(risky_job["audit"]["observations"].values()))
    observation["failed"] = False
    reseal_pilot_observation(observation, pilot["pilot_id"])
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="field failure disagrees"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    observation = next(iter(forged["jobs"][0]["audit"]["observations"].values()))
    observation["unverified_override"] = "release"
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="observation has unknown fields"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    forged["jobs"][0]["audit"]["operator_override"] = "release"
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="field audit has unexpected fields"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    forged["collection_complete"] = False
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="collection-complete flag disagrees"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)


def test_api_sealed_pilot_receipt_exports_with_comparison_summary_bound(api):
    spec = protocol(api, jobs=("receipt-contract",))
    pilot = post(api, "picking/pilots", spec)
    receipt = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    assert "baseline_comparisons" in receipt

    ledger = export_pilot_field_ledger(json.dumps(receipt).encode(), receipt)
    report_core = {key: receipt[key] for key in (
        "pilot", "jobs", "collection_complete", "scores", "hours_reduction",
        "baseline_comparisons", "target_status",
    )}
    assert ledger["pilot_report_sha256"] == db.digest(report_core)

    receipt["baseline_comparisons"]["Checklist"]["eligible"] = True
    with pytest.raises(ValueError, match="receipt ID or digest"):
        export_pilot_field_ledger(json.dumps(receipt).encode(), receipt)

    # A party able to reseal a modified receipt must still not be able to make
    # the offline exporter accept eligibility that contradicts the saved jobs.
    forged = reseal_pilot_receipt(receipt)
    with pytest.raises(ValueError, match="eligibility disagrees"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    forged["hours_reduction"] = .5
    forged["baseline_comparisons"]["Checklist"]["hours_reduction"] = .5
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="hours reduction disagrees"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    forged["target_status"] = "MET_IN_PILOT"
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="target status disagrees"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    score_tampering = (
        (lambda scores: scores["WorldOS"].update(cycle_seconds=99), "cost totals disagree"),
        (lambda scores: scores["WorldOS"].update(pairs=scores["WorldOS"]["pairs"] + 1),
         "pair count disagrees"),
        (lambda scores: scores["WorldOS"].update(unnecessary_holds=1), "unnecessary-hold score disagrees"),
        (lambda scores: scores["WorldOS"].update(hold_denominator=1), "unnecessary-hold score disagrees"),
        (lambda scores: scores["WorldOS"].update(unnecessary_hold_rate=.5),
         "unnecessary-hold score disagrees"),
        (lambda scores: scores["WorldOS"].update(loss=1), "score loss disagrees"),
        (lambda scores: scores["WorldOS"].update(unvalidated_metric=0), "unexpected score fields"),
    )
    for tamper, error in score_tampering:
        forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
        tamper(forged["scores"])
        forged = reseal_pilot_receipt(forged)
        with pytest.raises(ValueError, match=error):
            export_pilot_field_ledger(json.dumps(forged).encode(), forged)

    forged = post(api, f"picking/pilots/{pilot['pilot_id']}/receipts", {})
    forged["baseline_comparisons"]["Checklist"]["unvalidated_metric"] = 0
    forged = reseal_pilot_receipt(forged)
    with pytest.raises(ValueError, match="unexpected fields"):
        export_pilot_field_ledger(json.dumps(forged).encode(), forged)
