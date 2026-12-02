from app import db
from app.routers import flywheel
from fastapi import HTTPException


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
