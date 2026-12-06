from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import update
from app import db
from app.routers.episodes import manifest_binding


def manifest(**updates):
    values = {
        "site": "site-a",
        "task_family": "bin-picking",
        "episode_id": "episode-001",
        "source_episode_sha256": "a" * 64,
        "physical_run_ref": "run-001",
        "policy_revision": "policy-r7",
        "setup_id": "cell-2-gripper-4",
        "sampling_frame_ref": "frame-2026-q4",
        "recorded_at": datetime.now(UTC).isoformat(),
        "consent_record_ref": "consent-log-12",
        "privacy_review_ref": "privacy-review-3",
        "retention_policy_ref": "retention-policy-2",
    }
    return {**values, **updates}


def test_episode_manifest_is_metadata_only_and_idempotent(api):
    payload = manifest()
    first = api.post("episodes", json=payload)
    assert first.status_code == 200, first.text
    receipt = first.json()
    assert receipt["source_hash_status"] == "OPERATOR_SUPPLIED_UNVERIFIED"
    assert receipt["consent_status"] == "OPERATOR_REPORTED_UNVERIFIED"
    assert receipt["privacy_review_status"] == "OPERATOR_REPORTED_UNVERIFIED"
    assert receipt["retention_status"] == "OPERATOR_REPORTED_UNVERIFIED"
    assert receipt["raw_media_accepted"] is False
    assert receipt["retention_enforced_by_worldos"] is False
    assert receipt["field_validation_status"] == "NOT_ESTABLISHED_BY_MANIFEST"
    assert receipt["source_verification_receipt_link_status"] == "NOT_PROVIDED"
    assert receipt["source_verification_receipt_content_status"] == "NOT_FETCHED"
    assert len(receipt["manifest_sha256"]) == 64
    for field in ("site", "task_family", "episode_id", "physical_run_ref", "policy_revision", "setup_id", "sampling_frame_ref", "recorded_at"):
        assert receipt[field] == payload[field]
    assert api.post("episodes", json=payload).json() == receipt
    assert api.get("episodes").status_code == 405


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_hash_status", "VERIFIED"),
        ("consent_status", "CONSENTED"),
        ("privacy_review_status", "APPROVED"),
        ("retention_status", "ENFORCED"),
        ("field_validation_status", "ESTABLISHED"),
        ("raw_media_accepted", True),
        ("retention_enforced_by_worldos", True),
        ("source_verification_receipt_link_status", "VERIFIED"),
        ("source_verification_receipt_content_status", "FETCHED_AND_VERIFIED"),
    ],
)
def test_episode_manifest_rejects_caller_supplied_evidence_statuses(api, field, value):
    response = api.post("episodes", json=manifest(**{field: value}))

    assert response.status_code == 422


def test_episode_manifest_rejects_raw_media_and_source_hash_rebinding(api):
    payload = manifest()
    media = api.post("episodes", json={**payload, "raw_media_uri": "s3://bucket/private/video.mp4"})
    assert media.status_code == 422
    media_location = api.post("episodes", json={**payload, "physical_run_ref": "https://media.example/video.mp4"})
    assert media_location.status_code == 422

    bad_hash = api.post("episodes", json={**payload, "source_episode_sha256": "not-a-digest"})
    assert bad_hash.status_code == 422
    naive_time = api.post("episodes", json={**payload, "recorded_at": "2026-12-03T12:00:00"})
    assert naive_time.status_code == 422

    assert api.post("episodes", json=payload).status_code == 200
    changed = api.post("episodes", json={**payload, "policy_revision": "policy-r8"})
    assert changed.status_code == 409
    source_reused = api.post("episodes", json={**payload, "episode_id": "episode-002"})
    assert source_reused.status_code == 409
    episode_rebound = api.post("episodes", json={**payload, "source_episode_sha256": "b" * 64})
    assert episode_rebound.status_code == 409


def test_episode_manifest_records_external_receipt_link_without_verifying_it(api):
    source_hash = "a" * 64
    payload = manifest(
        source_episode_sha256=source_hash,
        source_verification_receipt_ref="governed-receipt-001",
        source_verification_receipt_sha256="b" * 64,
        source_verification_claimed_source_sha256=source_hash,
    )
    response = api.post("episodes", json=payload)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["source_episode_sha256"] == source_hash
    assert receipt["source_hash_status"] == "OPERATOR_SUPPLIED_UNVERIFIED"
    assert receipt["source_verification_receipt_ref"] == "governed-receipt-001"
    assert receipt["source_verification_receipt_sha256"] == "b" * 64
    assert receipt["source_verification_claimed_source_sha256"] == source_hash
    assert receipt["source_verification_receipt_link_status"] == "REFERENCE_RECORDED_UNVERIFIED"
    assert receipt["source_verification_receipt_content_status"] == "NOT_FETCHED"


def test_episode_manifest_requires_study_and_trial_refs_together(api):
    assert api.post("episodes", json=manifest(study_ref="study-1")).status_code == 422
    assert api.post("episodes", json=manifest(trial_ref="trial-1")).status_code == 422


@pytest.mark.parametrize(
    "partial_link",
    [
        {"source_verification_receipt_ref": "receipt-1"},
        {"source_verification_receipt_sha256": "b" * 64},
        {"source_verification_claimed_source_sha256": "a" * 64},
        {
            "source_verification_receipt_ref": "receipt-1",
            "source_verification_receipt_sha256": "b" * 64,
        },
    ],
)
def test_episode_manifest_rejects_incomplete_receipt_links(api, partial_link):
    response = api.post("episodes", json=manifest(**partial_link))
    assert response.status_code == 422


def test_episode_manifest_rejects_receipt_claim_for_different_source_hash(api):
    response = api.post("episodes", json=manifest(
        source_verification_receipt_ref="receipt-1",
        source_verification_receipt_sha256="b" * 64,
        source_verification_claimed_source_sha256="c" * 64,
    ))
    assert response.status_code == 422


def test_episode_manifest_rejects_malformed_receipt_digest(api):
    response = api.post("episodes", json=manifest(
        source_verification_receipt_ref="receipt-1",
        source_verification_receipt_sha256="not-a-sha256",
        source_verification_claimed_source_sha256="a" * 64,
    ))
    assert response.status_code == 422


@pytest.mark.parametrize("record_part", ["inputs", "result", "receipt_result"])
def test_manifest_binding_rejects_persisted_artifact_tampering(api, record_part):
    created = api.post("episodes", json=manifest())
    assert created.status_code == 200, created.text
    receipt = created.json()
    with db.engine.begin() as conn:
        column = db.records.c.inputs if record_part == "inputs" else db.records.c.result
        stored = conn.scalar(
            db.select(column).where(db.records.c.id == receipt["episode_manifest_id"])
        )
        if record_part == "inputs":
            tampered = {**stored, "policy_revision": "tampered-revision"}
        elif record_part == "receipt_result":
            tampered = {**stored, "source_verification_receipt_link_status": "VERIFIED"}
        else:
            tampered = {**stored, "consent_status": "ACCEPTED"}
        conn.execute(
            update(db.records)
            .where(db.records.c.id == receipt["episode_manifest_id"])
            .values({column.name: tampered})
        )
        with pytest.raises(HTTPException, match="Episode manifest integrity verification failed") as error:
            manifest_binding(
                conn,
                manifest_id=receipt["episode_manifest_id"],
                physical_run_ref="run-001",
                site="site-a",
                task_family="bin-picking",
                policy_revision="policy-r7",
            )
        assert error.value.status_code == 409


def test_production_physical_observation_requires_matching_episode_manifest(api, monkeypatch):
    api_token = "t" * 40
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    headers = {"Authorization": f"Bearer {api_token}"}
    board = api.post("picking/studies", json={
        "study_key": "manifest-bound-study",
        "cell": "test-cell",
        "site": "site-a",
        "task_family": "bin-picking",
        "gripper": "test-gripper",
        "incumbent": "rev-a",
        "candidate": "rev-b",
        "forecast_source": "test fixture",
        "conditions": [{
            "setup": "setup-one",
            "incumbent_probability": 0.1,
            "candidate_probability": 0.2,
            "minutes_per_trial": 3,
        }],
    }, headers=headers)
    assert board.status_code == 200, board.text
    trial = board.json()["next_trial"]
    run_ref = "run-manifest-bound"
    evidence = api.post("episodes", json=manifest(
        physical_run_ref=run_ref,
        policy_revision=trial["revision"],
        setup_id=trial["setup"],
        source_verification_receipt_ref="governed-receipt-episode-1",
        source_verification_receipt_sha256="c" * 64,
        source_verification_claimed_source_sha256="a" * 64,
        study_ref=board.json()["study"]["study_id"],
        trial_ref=trial["trial_id"],
    ), headers=headers)
    assert evidence.status_code == 200, evidence.text
    manifest_id = evidence.json()["episode_manifest_id"]
    path = f"picking/studies/{board.json()['study']['study_id']}/trials/{trial['trial_id']}/observation"
    measurement = {
        "physical_run_ref": run_ref,
        "operator": "test operator",
        "measured_at": datetime.now(UTC).isoformat(),
        "items_lifted": 1,
        "cycle_seconds": 2,
        "intervened": False,
    }
    assert api.post(path, json=measurement, headers=headers).status_code == 422
    mismatch = api.post(path, json={**measurement, "episode_manifest_id": manifest_id,
        "physical_run_ref": "another-run"}, headers=headers)
    assert mismatch.status_code == 422
    wrong_binding = api.post("episodes", json=manifest(
        episode_id="wrong-trial-manifest", source_episode_sha256="b" * 64,
        physical_run_ref=run_ref, policy_revision=trial["revision"], setup_id=trial["setup"],
        study_ref=board.json()["study"]["study_id"], trial_ref="another-trial",
    ), headers=headers)
    assert wrong_binding.status_code == 200, wrong_binding.text
    mismatch_trial = api.post(path, json={**measurement,
        "episode_manifest_id": wrong_binding.json()["episode_manifest_id"]}, headers=headers)
    assert mismatch_trial.status_code == 422
    wrong_study = api.post("episodes", json=manifest(
        episode_id="wrong-study-manifest", source_episode_sha256="d" * 64,
        physical_run_ref=run_ref, policy_revision=trial["revision"], setup_id=trial["setup"],
        study_ref="another-study", trial_ref=trial["trial_id"],
    ), headers=headers)
    assert wrong_study.status_code == 200, wrong_study.text
    mismatch_study = api.post(path, json={**measurement,
        "episode_manifest_id": wrong_study.json()["episode_manifest_id"]}, headers=headers)
    assert mismatch_study.status_code == 422
    recorded = api.post(path, json={**measurement, "episode_manifest_id": manifest_id}, headers=headers)
    assert recorded.status_code == 200, recorded.text
    observation = recorded.json()["trials"][0]["observation"]
    assert observation["episode_manifest_id"] == manifest_id
    assert observation["study_ref"] == board.json()["study"]["study_id"]
    assert observation["trial_ref"] == trial["trial_id"]
    assert observation["episode_manifest_binding_status"] == "REFERENCE_MATCHED_SOURCE_UNVERIFIED"

    remaining = recorded.json()["next_trial"]
    failed_run = "run-manifest-bound-failed"
    failed_evidence = api.post("episodes", json=manifest(
        episode_id="failed-trial-manifest", source_episode_sha256="e" * 64,
        physical_run_ref=failed_run, policy_revision=remaining["revision"], setup_id=remaining["setup"],
        study_ref=board.json()["study"]["study_id"], trial_ref=remaining["trial_id"],
    ), headers=headers)
    assert failed_evidence.status_code == 200, failed_evidence.text
    failed = api.post(
        f"picking/studies/{board.json()['study']['study_id']}/trials/{remaining['trial_id']}/disposition",
        json={
            "status": "FAILED", "reason": "Recorded hardware fault", "operator": "test operator",
            "recorded_at": datetime.now(UTC).isoformat(), "physical_run_ref": failed_run,
            "episode_manifest_id": failed_evidence.json()["episode_manifest_id"],
        }, headers=headers,
    )
    assert failed.status_code == 200, failed.text
    failed_row = next(t for t in failed.json()["trials"] if t["trial_id"] == remaining["trial_id"])
    assert failed_row["disposition"]["status"] == "FAILED"
    assert failed_row["disposition"]["trial_ref"] == remaining["trial_id"]
    assert observation["source_hash_status"] == "OPERATOR_SUPPLIED_UNVERIFIED"
    assert observation["source_verification_receipt_ref"] == "governed-receipt-episode-1"
    assert observation["source_verification_receipt_sha256"] == "c" * 64
    assert observation["source_verification_receipt_link_status"] == "REFERENCE_RECORDED_UNVERIFIED"
    assert observation["source_verification_receipt_content_status"] == "NOT_FETCHED"
    assert observation["consent_status"] == "OPERATOR_REPORTED_UNVERIFIED"


def test_production_pilot_arm_and_field_outcomes_keep_manifest_links(api, monkeypatch):
    api_token = "p" * 40
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    headers = {"Authorization": f"Bearer {api_token}"}
    template_response = api.post("picking/studies", json={
        "study_key": "manifest-pilot-template",
        "cell": "test-cell",
        "gripper": "test-gripper",
        "incumbent": "rev-a",
        "candidate": "rev-b",
        "forecast_source": "test fixture",
        "release_rule": {"allowed_failed_pairs": 0},
        "conditions": [{
            "setup": "setup-one",
            "incumbent_probability": 0.1,
            "candidate_probability": 0.2,
            "minutes_per_trial": 3,
        }],
    }, headers=headers)
    assert template_response.status_code == 200, template_response.text
    template_id = template_response.json()["study"]["study_id"]
    pilot_response = api.post("picking/pilots", json={
        "pilot_key": "manifest-linked-pilot",
        "site": "site-a",
        "task_family": "bin-picking",
        "agreement_ref": "agreement-1",
        "consent_record_ref": "consent-1",
        "privacy_review_ref": "privacy-1",
        "retention_policy_ref": "retention-1",
        "frame_source": "frame-1",
        "max_field_failure_rate": 0.5,
        "max_miss_rate": 0.5,
        "pair_cap": 1,
        "max_test_seconds_per_arm": 120,
        "sample_size": 1,
        "batches": [{"template_id": template_id, "field_frame": ["field-run-1"]}],
    }, headers=headers)
    assert pilot_response.status_code == 200, pilot_response.text
    pilot = pilot_response.json()
    manifest_index = 0
    for study_id in pilot["jobs"][0]["arms"].values():
        board = api.get(f"picking/studies/{study_id}").json()
        while board["next_trial"]:
            trial = board["next_trial"]
            run_ref = f"arm-run-{manifest_index}"
            source_hash = f"{manifest_index + 1:064x}"
            manifest_response = api.post("episodes", json=manifest(
                site="site-a", task_family="bin-picking", episode_id=f"arm-episode-{manifest_index}",
                source_episode_sha256=source_hash, physical_run_ref=run_ref,
                policy_revision=trial["revision"], setup_id=trial["setup"],
                study_ref=study_id, trial_ref=trial["trial_id"],
            ), headers=headers)
            assert manifest_response.status_code == 200, manifest_response.text
            observation = api.post(
                f"picking/studies/{study_id}/trials/{trial['trial_id']}/observation",
                json={
                    "episode_manifest_id": manifest_response.json()["episode_manifest_id"],
                    "physical_run_ref": run_ref,
                    "operator": "test operator",
                    "measured_at": datetime.now(UTC).isoformat(),
                    "items_lifted": 1,
                    "cycle_seconds": 2,
                    "reset_seconds": 1,
                    "intervened": False,
                },
                headers=headers,
            )
            assert observation.status_code == 200, observation.text
            board = observation.json()
            manifest_index += 1

    field_manifest = api.post("episodes", json=manifest(
        episode_id="field-episode-1", physical_run_ref="field-run-1",
        policy_revision="rev-b", setup_id="field-setup",
        source_verification_receipt_ref="governed-pilot-receipt-1",
        source_verification_receipt_sha256="d" * 64,
        source_verification_claimed_source_sha256="a" * 64,
        study_ref=pilot["pilot_id"], trial_ref="field-run-1",
    ), headers=headers)
    assert field_manifest.status_code == 200, field_manifest.text
    field_observation = api.post(f"picking/pilots/{pilot['pilot_id']}/field", json={
        "episode_manifest_id": field_manifest.json()["episode_manifest_id"],
        "physical_run_ref": "field-run-1",
        "operator": "test operator",
        "measured_at": datetime.now(UTC).isoformat(),
        "items_lifted": 1,
        "cycle_seconds": 2,
        "intervened": False,
    }, headers=headers)
    assert field_observation.status_code == 200, field_observation.text
    audit_reading = field_observation.json()["jobs"][0]["audit"]["observations"]["field-run-1"]
    assert audit_reading["episode_manifest_id"] == field_manifest.json()["episode_manifest_id"]
    assert audit_reading["study_ref"] == pilot["pilot_id"]
    assert audit_reading["trial_ref"] == "field-run-1"
    assert audit_reading["episode_manifest_binding_status"] == "REFERENCE_MATCHED_SOURCE_UNVERIFIED"
    assert audit_reading["source_verification_receipt_ref"] == "governed-pilot-receipt-1"
    assert audit_reading["source_verification_receipt_link_status"] == "REFERENCE_RECORDED_UNVERIFIED"
    assert audit_reading["source_verification_receipt_content_status"] == "NOT_FETCHED"
