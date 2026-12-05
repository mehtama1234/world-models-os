from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import httpx
import pytest
from app import db
from app.engines.adapters import HTTPAdapter
from app.routers import sim, wam
from app.schemas import Wam


def test_wam_runtime_stops_without_network_action_selection(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.invalid")
    worker = HTTPAdapter(
        "lab-policy", "checkpoint-8", ["action"], "https://worker.invalid"
    )
    monkeypatch.setitem(sim.workers, worker.name, worker)

    @contextmanager
    def forbidden_remote_action(*args, **kwargs):
        raise AssertionError("the WAM action path must not contact a network adapter")
        yield

    monkeypatch.setattr(httpx, "stream", forbidden_remote_action)
    tick = (
        api.post("wam/step", json={"session_id": "remote-cell", "adapter": worker.name})
        .raise_for_status()
        .json()
    )
    assert tick["safety_state"] == "SAFE_STOP_RECOVERY"
    assert tick["adapter_revision"] == worker.revision
    assert not tick["sla_ok"] and tick["shield_intervened"]
    assert api.get("artifacts/" + tick["tick_id"]).json()["result"] == tick


def test_concurrent_ticks_keep_both_updates_and_ignore_late_verifier(api):
    req = Wam(session_id="shared")
    with ThreadPoolExecutor(max_workers=2) as executor:
        ticks = list(executor.map(wam.tick_transaction, [req, req]))
    ordered = sorted(ticks, key=lambda t: t["sequence"])
    assert [t["sequence"] for t in ordered] == [1, 2]
    wam.verify_sample(req.model_copy(update={"inject_ood_hallucination": True}), 2)
    wam.verify_sample(req, 1)
    tick = wam.tick_transaction(req)
    assert tick["sequence"] == 3 and tick["async_verifier"]["ood_alert"]
    record = api.get("artifacts/" + tick["tick_id"]).json()
    assert record["inputs"]["previous"] == ordered[-1]["tick_id"]


def test_worker_rejects_invalid_revision_and_incomplete_frames(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.invalid")
    worker = HTTPAdapter("renderer", "rev2", ["rollout"], "https://worker.invalid")
    monkeypatch.setitem(sim.workers, worker.name, worker)
    for revision, payload in [("rev1", {}), ("rev2", {"frames": [], "metrics": {}})]:

        @contextmanager
        def response(method, url, **kwargs):
            yield httpx.Response(
                200,
                request=httpx.Request(method, url),
                json={"version": 2, "request_id": kwargs["json"]["request_id"],
                      "revision": revision, "result": payload},
            )

        monkeypatch.setattr(httpx, "stream", response)
        assert (
            api.post("sim/counterfactuals", json={"adapter": worker.name}).status_code
            == 502
        )
    with db.engine.connect() as conn:
        assert not db.recent(conn, "sim")


@pytest.mark.parametrize(
    "axis", ["control_purity", "loop_closure_score", "closed_loop_utility"]
)
def test_remediation_matches_selected_axis(api, axis):
    report = api.post("truthbench/runs", json={}).json()
    request = {
        "run_id": report["run_id"],
        "adapter": "Renderer_2D_Glossy",
        "axis": axis,
    }
    chain = api.post("flywheel/remediate", json=request).raise_for_status().json()
    assert chain["case"]["axis"] == axis
    assert chain["proposed_margin"] < 0
    # At the larger deficits, even maximum braking cannot restore feasibility.
    feasible = axis == "control_purity"
    assert chain["passed"] is feasible
    assert (chain["applied_margin"] >= 0) is feasible
    replay = api.get("artifacts/" + chain["shielded_run_id"]).json()["result"]
    assert replay["safe_to_execute"] is feasible
    scene = api.get("artifacts/" + chain["sim_job_id"]).json()
    assert scene["inputs"]["seed"] == chain["seed"]
    assert scene["result"]["stress_case"]["p_max"] == pytest.approx(
        4 - scene["result"]["metrics"]["geometry_clearance_m"]
    )
    assert scene["inputs"]["world_name"] == chain["case"]["command"]
