from datetime import UTC, datetime, timedelta


def study():
    return {
        "study_key": "fixture",
        "cell": "test-cell",
        "gripper": "test-gripper",
        "incumbent": "rev-a",
        "candidate": "rev-b",
        "forecast_source": "test fixture",
        "conditions": [
            {
                "setup": "single carton",
                "incumbent_probability": 0.1,
                "candidate_probability": 0.2,
                "minutes_per_trial": 3,
            },
            {
                "setup": "nested cartons",
                "incumbent_probability": 0.2,
                "candidate_probability": 0.7,
                "minutes_per_trial": 2,
            },
        ],
    }


def measurement(ref):
    return {
        "operator": "test fixture",
        "physical_run_ref": ref,
        "measured_at": datetime.now(UTC).isoformat(),
        "items_lifted": 2,
        "cycle_seconds": 3.2,
        "intervened": False,
    }


def test_prospective_pair_and_selection(api):
    s = study()
    assert api.get("picking/studies").json() == []
    board = api.post("picking/studies", json=s).raise_for_status().json()
    assert api.post("picking/studies", json=s).json() == board
    assert (
        api.post("picking/studies", json={**s, "candidate": "rev-c"}).status_code == 409
    )
    path = "picking/studies/" + board["study"]["study_id"]
    assert board["next_trial"]["setup"] == "nested cartons"
    for i in range(4):
        trial = board["next_trial"]
        url = path + "/trials/" + trial["trial_id"] + "/observation"
        obs = measurement("fixture-" + str(i))
        assert (
            api.post(
                url,
                json={
                    **obs,
                    "measured_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
                },
            ).status_code
            == 422
        )
        if i:
            assert (
                api.post(url, json={**obs, "physical_run_ref": "fixture-0"}).status_code
                == 409
            )
        board = api.post(url, json=obs).raise_for_status().json()
        assert api.post(url, json=obs).json() == board
        assert api.post(url, json={**obs, "items_lifted": 1}).status_code == 409
        if i == 0:
            assert board["next_trial"]["setup"] == trial["setup"]
            assert board["next_trial"]["revision"] != trial["revision"]
            assert board["next_trial"]["reason"] == "Complete the matched pair"
    assert board["next_trial"] is None
    assert all(t["observation"]["double_pick"] for t in board["trials"])
    assert api.get(path).json() == board


def test_invalid_protocol(api):
    s = study()
    for patch in [
        {"candidate": s["incumbent"]},
        {"conditions": []},
        {"conditions": s["conditions"] * 2},
        {"conditions": [{**s["conditions"][0], "candidate_probability": 1.1}]},
    ]:
        assert api.post("picking/studies", json={**s, **patch}).status_code == 422


def test_terminal_trial_dispositions_are_persisted_and_immutable(api):
    board = api.post("picking/studies", json=study()).raise_for_status().json()
    study_id = board["study"]["study_id"]
    trial = board["next_trial"]
    path = f"picking/studies/{study_id}/trials/{trial['trial_id']}"
    body = {
        "status": "ABORTED",
        "reason": "Safety stop before a complete measurement",
        "operator": "test fixture",
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    saved = api.post(path + "/disposition", json=body).raise_for_status().json()
    row = next(item for item in saved["trials"] if item["trial_id"] == trial["trial_id"])
    assert row["observation"] is None
    assert row["disposition"]["status"] == "ABORTED"
    assert row["disposition"]["reason"] == body["reason"]
    assert saved["next_trial"]["trial_id"] != trial["trial_id"]
    assert api.get(f"picking/studies/{study_id}").json() == saved
    assert api.post(path + "/observation", json=measurement("late-run")).status_code == 409
    assert api.post(path + "/disposition", json=body).json() == saved
    assert api.post(path + "/disposition", json={**body, "status": "EXCLUDED"}).status_code == 409


def test_failed_disposition_requires_physical_evidence_reference(api):
    board = api.post("picking/studies", json=study()).raise_for_status().json()
    trial = board["next_trial"]
    path = f"picking/studies/{board['study']['study_id']}/trials/{trial['trial_id']}/disposition"
    body = {
        "status": "FAILED", "reason": "Recorded hardware fault", "operator": "test fixture",
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    assert api.post(path, json=body).status_code == 422


def test_release_study_keeps_terminal_trials_out_of_the_next_action(api):
    s = study()
    s["release_rule"] = {"allowed_failed_pairs": 0}
    board = api.post("picking/studies", json=s).raise_for_status().json()
    study_id = board["study"]["study_id"]
    for _ in range(2):
        trial = board["next_trial"]
        body = {
            "status": "ABORTED", "reason": "Safety stop", "operator": "fixture",
            "recorded_at": datetime.now(UTC).isoformat(),
        }
        path = f"picking/studies/{study_id}/trials/{trial['trial_id']}/disposition"
        board = api.post(path, json=body).raise_for_status().json()
        assert all(t["trial_id"] != trial["trial_id"] for t in [board["next_trial"]] if t)
    assert board["release_decision"]["state"] == "PENDING"
    assert board["release_decision"]["plan"] is None or board["next_trial"] is not None


def test_published_pairs_and_prospective_replication(api):
    ref = api.get("picking/reference").raise_for_status().json()
    standing = ref["rows"][2]
    assert standing["pose"] == ref["next_pose"] == "standing"
    assert (standing["incumbent_forecast"], standing["candidate_forecast"]) == (
        0.71,
        0.48,
    )
    assert (standing["incumbent_observed"], standing["candidate_observed"]) == (
        0.72,
        0.80,
    )
    assert standing["delta_error"] == 0.31
    board = (
        api.post("picking/reference/replicate", json={"study_key": "public-test"})
        .raise_for_status()
        .json()
    )
    assert ref["forecast_sha256"] in board["study"]["forecast_source"]
    assert all(t["observation"] is None for t in board["trials"])
    assert board["next_trial"]["revision"] == ref["next_revision"]
    url = (
        "picking/studies/"
        + board["study"]["study_id"]
        + "/trials/"
        + board["next_trial"]["trial_id"]
        + "/observation"
    )
    obs = measurement("fixture-real-ref")
    assert api.post(url, json=obs).status_code == 422
    paired = (
        api.post(url, json={**obs, "pick_succeeded": False}).raise_for_status().json()
    )
    assert paired["trials"][0]["observation"]["forecast_error"] == -0.71
    assert paired["next_trial"]["revision"] == ref["candidate"]
