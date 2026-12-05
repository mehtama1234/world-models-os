from contextlib import contextmanager
from app.engines.adapters import HTTPAdapter
from app.routers.sim import workers
import httpx


def test_inversion_and_reports(api):
    report = api.post("truthbench/runs", json={}).json()
    assert (
        report["proxy_inversion_detected"]
        and report["proxy_selection_utility_loss_pts"] == 61
    )
    assert len(report["results"]) == 4
    assert report["results"][-1]["certified"] and not report["results"][0]["certified"]
    assert api.get("truthbench/runs").json() == [report]
    assert (
        api.post("truthbench/runs", json={"adapters": ["unknown"]}).status_code == 422
    )


def test_external_worker(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.invalid")
    worker = HTTPAdapter("custom", "rev1", ["probe"], "https://worker.invalid")
    monkeypatch.setitem(workers, worker.name, worker)

    @contextmanager
    def respond(method, url, json, timeout, headers=None):
        assert json["revision"] == "rev1" and json["payload"]["command"]
        yield httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={
                "version": 2,
                "request_id": json["request_id"],
                "revision": "rev1",
                "result": {"visual_proxy": 40, "observations": [1, 1, 1]},
            },
        )

    monkeypatch.setattr(httpx, "stream", respond)
    r = api.post("truthbench/runs", json={"adapters": ["custom"]}).json()
    assert r["results"][0]["certified"]
    @contextmanager
    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("deadline")
        yield

    monkeypatch.setattr(httpx, "stream", timeout)
    assert api.post("truthbench/runs", json={"adapters": ["custom"]}).status_code == 502


def test_catalog_and_budget(api):
    p = api.get(
        "papers", params={"q": "fast-wam", "institution_type": "industrial_lab"}
    ).json()
    assert (
        len(p["papers"]) == 1
        and p["claims_allowed"] is False
        and len(p["sha256"]) == 64
    )
    a = api.get("economics?hourly=2").json()["rows"]
    b = api.get("economics?hourly=4").json()["rows"]
    assert len(a) == 4 and a[0]["cost_per_1000"] > a[1]["cost_per_1000"]
    assert b[0]["cost_per_1000"] == 2 * a[0]["cost_per_1000"]
