"""Local-network integration coverage for the federated worker route and fallback."""

import json
import socket
import threading
import time

import uvicorn

from app.engines.cosmo_wam_adapter import CosmoSmallWAMAdapter
from app.workers.cosmo_http_worker import create_worker_app


def test_loopback_worker_routes_over_authenticated_http_then_falls_back_after_outage(
    api, monkeypatch
):
    monkeypatch.setenv(
        "WORLDOS_WORKER_AUTH_TOKENS",
        json.dumps({"loopback-edge": "mesh-secret"}),
    )
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", "operator-secret")
    adapter = CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]

    server = uvicorn.Server(uvicorn.Config(
        create_worker_app(adapter, bearer_token="mesh-secret"), host="127.0.0.1", port=port,
        log_level="critical", lifespan="off",
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started, "loopback worker failed to start"

        registered = api.post(
            "workers/register",
            json={
                "worker_id": "loopback-edge", "adapter": adapter.name,
                "revision": adapter.revision, "endpoint": f"http://127.0.0.1:{port}",
                "hardware": "edge_cpu", "operations": ["action"],
                "cost_usd_per_call": 0.0,
            },
            headers={"Authorization": "Bearer operator-secret"},
        )
        assert registered.status_code == 200, registered.text
        heartbeat = api.post(
            "workers/loopback-edge/heartbeat",
            json={"ready": True, "latency_ms": 12},
            headers={"Authorization": "Bearer mesh-secret"},
        )
        assert heartbeat.status_code == 200, heartbeat.text

        request = {
            "operation": "action", "adapter": adapter.name,
            "revision": adapter.revision, "hardware": "edge_cpu",
            "payload": {
                "observed_position": 0.25, "target_position": 1.0,
                "estimated_gain": 1.0, "mode": "fast_direct_wam",
            },
        }
        routed = api.post("workers/route", json=request)
        assert routed.status_code == 200, routed.text
        assert routed.json()["selected_worker"] == "loopback-edge"
        assert routed.json()["hardware"] == "edge_cpu"
        assert routed.json()["result"]["action"] > 0
        registered_worker = api.get("workers").json()["registered"][0]
        assert registered_worker["auth_configured"] is True
        assert "mesh-secret" not in str(registered_worker)

        server.should_exit = True
        thread.join(timeout=5)
        assert not thread.is_alive(), "loopback worker failed to stop"

        recovered = api.post("workers/route", json=request)
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["selected_worker"] == adapter.name
        assert recovered.json()["hardware"] == "zero_gpu_cpu"
        worker = api.get("workers").json()["registered"][0]
        assert worker["failures"] == 1
        assert worker["breaker"] == "CLOSED"
    finally:
        if thread.is_alive():
            server.should_exit = True
            thread.join(timeout=5)
