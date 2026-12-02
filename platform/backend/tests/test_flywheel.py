from app import db
from app.routers import flywheel
from fastapi import HTTPException


def test_archived_physical_failure_keeps_shadow_and_hardware_evidence(api):
    cases = api.get("truthbench/picking-cases").raise_for_status().json()
    case = cases[0]
    path = "flywheel/picking/" + case["trial"]
    chain = api.post(path).raise_for_status().json()
    assert chain == api.post(path).raise_for_status().json()
    assert chain == api.get("flywheel/picking/chains/" + chain["chain_id"]).json()
    assert chain["case"]["candidate_observation"]["success"] == 0
    assert chain["case"]["source_url"].endswith(case["trial"] + "/metadata.yaml")
    assert chain["job_regression"]["measured"] == {"success": False}
    assert chain["job_regression"]["failed_on_observation"] and chain["job_regression"]["passed_on_nominal_control"]
    assert not chain["hardware_repair_verified"]
    with db.engine.connect() as conn:
        motion = chain["motion"]
        for key, kind in (("tick_id", "tick"), ("sim_job_id", "sim"), ("shielded_run_id", "sandbox")):
            assert db.get(conn, motion[key], kind)["sha256"]
        before = db.get(conn, motion["unshielded_run_id"], "sandbox")
        after = db.get(conn, motion["shielded_run_id"], "sandbox")
        tick = db.get(conn, motion["tick_id"], "tick")
        assert motion["passed"] == (not before["safe_to_execute"] and after["safe_to_execute"] and tick["shield_intervened"])
    assert api.post("flywheel/picking/nonexistent").status_code == 404


def test_physical_chain_rolls_back_when_job_rule_cannot_run(api, monkeypatch):
    case = api.get("truthbench/picking-cases").json()[0]

    def fail(conn, evidence):
        raise HTTPException(422, "Job replay unavailable")

    monkeypatch.setattr(flywheel, "job_regression", fail)
    assert api.post("flywheel/picking/" + case["trial"]).status_code == 422
    with db.engine.connect() as conn:
        for kind in ("picking_case", "sim", "tick", "model", "sandbox", "picking_chain"):
            assert db.recent(conn, kind) == []


def test_full_chain_and_retry(api):
    truth = api.post("truthbench/runs", json={}).json()
    req = {
        "run_id": truth["run_id"],
        "adapter": "Renderer_2D_Glossy",
        "axis": "physics_conservation",
    }
    chain = api.post("flywheel/remediate", json=req).raise_for_status().json()
    assert chain["passed"] and chain["applied_margin"] >= 0 > chain["proposed_margin"]
    assert chain == api.post("flywheel/remediate", json=req).json()
    with db.engine.connect() as conn:
        assert not db.get(conn, chain["unshielded_run_id"], "sandbox")[
            "safe_to_execute"
        ]
        assert db.get(conn, chain["shielded_run_id"], "sandbox")["safe_to_execute"]
        assert (
            db.get(conn, chain["tick_id"], "tick")["safety_state"]
            == chain["safety_state"]
        )
        assert len(db.recent(conn, "sim")) == 1
    assert (
        api.post(
            "flywheel/remediate", json={**req, "adapter": "Hybrid_3D_WAM"}
        ).status_code
        == 422
    )
    assert (
        api.post("flywheel/remediate", json={**req, "run_id": "missing"}).status_code
        == 404
    )


def test_atomic_failure(api, monkeypatch):
    truth = api.post("truthbench/runs", json={}).json()

    def fail(*args):
        raise HTTPException(422, "regression execution failed")

    monkeypatch.setattr(flywheel, "dry_run", fail)
    r = api.post(
        "flywheel/remediate",
        json={
            "run_id": truth["run_id"],
            "adapter": "Renderer_2D_Glossy",
            "axis": "control_purity",
        },
    )
    assert r.status_code == 422
    with db.engine.connect() as conn:
        assert all(not db.recent(conn, k) for k in ("sim", "tick", "model", "flywheel"))
