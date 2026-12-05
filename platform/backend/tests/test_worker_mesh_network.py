"""Local-network coverage for authenticated worker routing and failover."""

import json
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import uvicorn

from app.workers.cosmo_http_worker import create_worker_app


def _start_worker(adapter, token, port=None):
    if port is None:
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(
        create_worker_app(adapter, bearer_token=token),
        host="127.0.0.1", port=port, log_level="critical", lifespan="off",
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started, f"loopback worker {adapter.name} failed to start"
    return port, server, thread


class ProbeWorkerAdapter:
    """Small non-actuating adapter for cross-process transport acceptance."""

    name = "World_On_Rails_Sim"
    revision = "probe-r1"
    operations = frozenset({"probe"})
    checkpoint_loaded = False

    def has_local_checkpoint(self):
        return False

    def invoke(self, operation, payload):
        assert operation == "probe"
        assert payload == {"axis": "control_purity", "command": "MOVE_FWD"}
        return {"visual_proxy": 12.0, "observations": [12.0]}


def test_authenticated_loopback_mesh_fails_over_immediately_and_recovers(api, monkeypatch):
    worker_ids = ("loopback-edge-a", "loopback-edge-b")
    monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", json.dumps({
        worker_id: f"token-{worker_id}" for worker_id in worker_ids
    }))
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", "operator-secret")
    primary_adapter = ProbeWorkerAdapter()
    secondary_adapter = ProbeWorkerAdapter()
    primary = _start_worker(primary_adapter, "token-loopback-edge-a")
    secondary = _start_worker(secondary_adapter, "token-loopback-edge-b")
    workers = {
        "loopback-edge-a": {
            "port": primary[0], "server": primary[1], "thread": primary[2], "cost": 0.01,
        },
        "loopback-edge-b": {
            "port": secondary[0], "server": secondary[1], "thread": secondary[2], "cost": 0.02,
        },
    }
    try:
        for worker_id, worker in workers.items():
            registered = api.post(
                "workers/register",
                json={"protocol_version": 2,
                    "worker_id": worker_id,
                    "adapter": primary_adapter.name,
                    "revision": primary_adapter.revision,
                    "endpoint": f"http://127.0.0.1:{worker['port']}",
                    "hardware": "edge_cpu",
                    "operations": ["probe"],
                    "cost_usd_per_call": worker["cost"],
                },
                headers={"Authorization": "Bearer operator-secret"},
            )
            assert registered.status_code == 200, registered.text
            heartbeat = api.post(
                f"workers/{worker_id}/heartbeat",
                json={"ready": True, "latency_ms": 12},
                headers={"Authorization": f"Bearer token-{worker_id}"},
            )
            assert heartbeat.status_code == 200, heartbeat.text

        request = {
            "operation": "probe", "adapter": primary_adapter.name,
            "revision": primary_adapter.revision, "hardware": "edge_cpu",
            "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
        }
        routed = api.post("workers/route", json=request)
        assert routed.status_code == 200, routed.text
        assert routed.json()["selected_worker"] == "loopback-edge-a"
        assert routed.json()["hardware"] == "edge_cpu"
        assert routed.json()["result"]["visual_proxy"] == 12.0
        assert routed.json()["reported_latency_ms"] is None
        assert routed.json()["observed_worker_latency_ms"] >= 0
        assert routed.json()["observed_route_latency_ms"] >= routed.json()["observed_worker_latency_ms"]

        listed = api.get("workers").json()["registered"]
        assert all(worker["auth_configured"] for worker in listed)
        assert "token-loopback-edge-a" not in str(listed)
        assert "token-loopback-edge-b" not in str(listed)

        workers["loopback-edge-a"]["server"].should_exit = True
        workers["loopback-edge-a"]["thread"].join(timeout=5)
        assert not workers["loopback-edge-a"]["thread"].is_alive()

        # The router tries one compatible remote backup in the same request. It
        # must preserve edge_cpu and never substitute the zero_gpu_cpu local adapter.
        for _ in range(3):
            recovered = api.post("workers/route", json=request)
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["attempted_worker"] == "loopback-edge-a"
            assert recovered.json()["attempted_workers"] == [
                "loopback-edge-a", "loopback-edge-b",
            ]
            assert recovered.json()["selected_worker"] == "loopback-edge-b"
            assert recovered.json()["hardware"] == "edge_cpu"
            assert recovered.json()["fallback_reason"] == "remote_worker_failover"
            assert recovered.json()["estimated_cost_usd"] == 0.02
            assert recovered.json()["estimated_route_cost_usd"] == 0.03
            assert recovered.json()["worker_attempts"][0]["estimated_cost_usd"] == 0.01
            assert recovered.json()["worker_attempts"][1]["estimated_cost_usd"] == 0.02
            assert recovered.json()["worker_attempts"][0]["error_type"] == "ConnectError"
            assert recovered.json()["worker_attempts"][1]["error_type"] is None
        primary_state = next(w for w in api.get("workers").json()["registered"]
                             if w["worker_id"] == "loopback-edge-a")
        assert primary_state["failures"] == 3
        assert primary_state["breaker"] == "OPEN"

        # Advance the persisted breaker timestamp without sleeping. A failed probe
        # after the cooldown must reopen the breaker and keep routing safe.
        from app.routers import workers as worker_router
        with worker_router.db.engine.begin() as conn:
            primary_state = worker_router._read(conn, "loopback-edge-a")
            primary_state["breaker_opened_at"] = (
                datetime.now(timezone.utc) - timedelta(seconds=31)
            ).isoformat()
            worker_router._put(conn, "loopback-edge-a", primary_state)
        half_open = next(w for w in api.get("workers").json()["registered"]
                         if w["worker_id"] == "loopback-edge-a")
        assert half_open["breaker"] == "HALF_OPEN"
        probe = api.post("workers/route", json=request)
        assert probe.status_code == 200, probe.text
        assert probe.json()["attempted_workers"] == [
            "loopback-edge-a", "loopback-edge-b",
        ]
        assert probe.json()["selected_worker"] == "loopback-edge-b"
        assert probe.json()["fallback_reason"] == "remote_worker_failover"
        reopened = next(w for w in api.get("workers").json()["registered"]
                        if w["worker_id"] == "loopback-edge-a")
        assert reopened["failures"] == 4
        assert reopened["breaker"] == "OPEN"

        failover = api.post("workers/route", json=request)
        assert failover.status_code == 200, failover.text
        assert failover.json()["selected_worker"] == "loopback-edge-b"
        assert failover.json()["hardware"] == "edge_cpu"
        assert failover.json()["attempted_worker"] == "loopback-edge-b"
        assert failover.json()["attempted_workers"] == ["loopback-edge-b"]
        assert failover.json()["fallback_reason"] is None

        restarted = _start_worker(
            primary_adapter, "token-loopback-edge-a", port=workers["loopback-edge-a"]["port"]
        )
        workers["loopback-edge-a"].update({"server": restarted[1], "thread": restarted[2]})
        with worker_router.db.engine.begin() as conn:
            primary_state = worker_router._read(conn, "loopback-edge-a")
            primary_state["breaker_opened_at"] = (
                datetime.now(timezone.utc) - timedelta(seconds=31)
            ).isoformat()
            worker_router._put(conn, "loopback-edge-a", primary_state)
        recovered = api.post("workers/route", json=request)
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["attempted_worker"] == "loopback-edge-a"
        assert recovered.json()["selected_worker"] == "loopback-edge-a"
        assert recovered.json()["fallback_reason"] is None
        primary_state = next(w for w in api.get("workers").json()["registered"]
                             if w["worker_id"] == "loopback-edge-a")
        assert primary_state["failures"] == 0
        assert primary_state["breaker"] == "CLOSED"
    finally:
        for worker in workers.values():
            if worker["thread"].is_alive():
                worker["server"].should_exit = True
                worker["thread"].join(timeout=5)


def test_production_gateway_separates_api_admin_and_worker_credentials(api, monkeypatch):
    api_token = "a" * 32
    admin_token = "b" * 32
    worker_token = "c" * 32
    worker_id = "production-loopback-edge"
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "false")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", admin_token)
    monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", json.dumps({worker_id: worker_token}))

    adapter = ProbeWorkerAdapter()
    port, server, thread = _start_worker(adapter, worker_token)
    api_headers = {"Authorization": f"Bearer {api_token}"}
    try:
        registration = api.post(
            "workers/register",
            json={"protocol_version": 2,
                "worker_id": worker_id,
                "adapter": adapter.name,
                "revision": adapter.revision,
                "endpoint": f"http://127.0.0.1:{port}",
                "hardware": "edge_cpu",
                "operations": ["probe"],
            },
            headers={
                **api_headers,
                "X-WorldOS-Worker-Admin-Token": f"Bearer {admin_token}",
            },
        )
        assert registration.status_code == 200, registration.text
        heartbeat = api.post(
            f"workers/{worker_id}/heartbeat",
            json={"ready": True, "latency_ms": 1},
            headers={
                **api_headers,
                "X-WorldOS-Worker-Token": f"Bearer {worker_token}",
            },
        )
        assert heartbeat.status_code == 200, heartbeat.text
        routed = api.post(
            "workers/route",
            json={
                "operation": "probe",
                "adapter": adapter.name,
                "revision": adapter.revision,
                "hardware": "edge_cpu",
                "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
            },
            headers=api_headers,
        )
        assert routed.status_code == 200, routed.text
        assert routed.json()["selected_worker"] == worker_id
        assert routed.json()["result"]["visual_proxy"] == 12.0
        assert api.get("workers").json()["registered"][0]["auth_configured"] is True
    finally:
        server.should_exit = True
        thread.join(timeout=2)
