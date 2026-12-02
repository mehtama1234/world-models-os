import pytest
from app import db


def test_lab_reproduction_and_provenance(api, contracts):
    req = contracts["product_a_counterfactual_sim"]["request"]
    job = api.post("sim/counterfactuals", json=req).raise_for_status().json()
    m = job["metrics"]
    assert m["error_reduction_factor"] > 10
    assert m["3d_persistent_loop_closure_px"] == pytest.approx(1.02, abs=0.01)
    assert m["self_forcing_step50_drift"] < m["teacher_forcing_step50_drift"]
    assert len(job["frames"]) == 37
    assert api.get("sim/counterfactuals/" + job["job_id"]).json() == job
    assert api.post("sim/counterfactuals", json=req).json()["sha256"] == job["sha256"]
    with db.engine.connect() as conn:
        inputs = (
            conn.execute(db.records.select().where(db.records.c.id == job["job_id"]))
            .mappings()
            .one()["inputs"]
        )
    outputs = {
        k: v
        for k, v in job.items()
        if k not in ("job_id", "sha256", "claims_allowed", "review_status")
    }
    assert job["sha256"] == db.digest(
        {"kind": "sim", "inputs": inputs, "outputs": outputs}
    )
    assert (
        api.post("sim/counterfactuals", json={**req, "seed": 10}).json()["sha256"]
        != job["sha256"]
    )


def test_world_and_patch(api):
    world = api.post(
        "worlds", json={"name": "bench", "points": [[0, 0, 4], [1, 1, 5]]}
    ).json()
    job = api.post(
        "sim/counterfactuals",
        json={
            "world_id": world["world_id"],
            "yaw_deg": 180,
            "forcing_mode": "teacher_forcing",
            "noise_2d_px": 0,
            "noise_3d_m": 0,
        },
    ).json()
    assert job["points"] == world["points"]
    assert job["frames"][-1]["yaw_deg"] == 180
    assert job["metrics"]["2d_rollout_loop_closure_px"] == 0
    assert api.get("worlds").json() == [world]
    assert api.post("sim/counterfactuals", json={"n_frames": 100000}).status_code == 422
