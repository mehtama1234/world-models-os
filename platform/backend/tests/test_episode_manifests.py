from datetime import UTC, datetime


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
    assert len(receipt["manifest_sha256"]) == 64
    assert api.post("episodes", json=payload).json() == receipt
    assert api.get("episodes").status_code == 405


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
