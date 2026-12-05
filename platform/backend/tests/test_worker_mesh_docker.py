"""Docker-network worker failover, credential rotation, and recovery acceptance.

This simulates separate network namespaces on one Docker host. It is not
independent-host, organizational, production-security, or field evidence.
"""

import json
import os
import socket
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest


IMAGE = os.getenv("WORLDOS_MESH_TEST_IMAGE")
pytestmark = pytest.mark.skipif(not IMAGE, reason="run scripts/verify_worker_mesh_docker.sh")


def _port():
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        return candidate.getsockname()[1]


def _docker(*args, check=True):
    return subprocess.run(
        ["docker", *args], check=check, capture_output=True, text=True, timeout=30,
    )


def _wait_healthy(port, container):
    deadline = time.monotonic() + 20
    last_error = "no response"
    while time.monotonic() < deadline:
        result = _docker("inspect", "--format", "{{.State.Running}}", container, check=False)
        if result.returncode or result.stdout.strip() != "true":
            raise AssertionError(f"worker container stopped during startup: {container}")
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.3)
            if response.status_code == 200:
                assert response.json()["revision"] == "docker-mesh-r1"
                return
            last_error = f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            last_error = type(exc).__name__
        time.sleep(0.1)
    raise AssertionError(f"worker did not become healthy on port {port}: {last_error}")


def _counter(metrics_text, name, label):
    prefix = f'{name}{{{label}}} '
    line = next(line for line in metrics_text.splitlines() if line.startswith(prefix))
    return int(line[len(prefix):])


def _start_worker(network, name, worker, previous_token=None, previous_expires_at=None):
    args = [
        "run", "--detach", "--name", name, "--network", network,
        "--publish", f"127.0.0.1:{worker['port']}:8000",
        "--env", "WORLDOS_ENVIRONMENT=test",
        "--env", "WORLDOS_REQUIRE_WORKER_AUTH=true",
        "--env", f"COSMO_WORKER_TOKEN={worker['token']}",
        "--env", f"WORLDOS_MESH_WORKER_ID={worker['id']}",
    ]
    if previous_token is not None:
        args += [
            "--env", f"COSMO_WORKER_PREVIOUS_TOKEN={previous_token}",
            "--env", f"COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT={previous_expires_at}",
        ]
    _docker(*args, IMAGE)
    _wait_healthy(worker["port"], name)


def test_authenticated_workers_fail_over_during_container_network_partition_and_recover(
    api, monkeypatch,
):
    if not IMAGE:
        pytest.skip("run scripts/verify_worker_mesh_docker.sh")

    suffix = uuid.uuid4().hex[:12]
    network = f"worldos-mesh-{suffix}"
    workers = [
        {"id": f"mesh-primary-{suffix}", "port": _port(), "token": f"worker-primary-{suffix}"},
        {"id": f"mesh-backup-{suffix}", "port": _port(), "token": f"worker-backup-{suffix}"},
    ]
    names = {worker["id"]: f"worldos-{worker['id']}" for worker in workers}
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "test")
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", f"admin-{suffix}")
    monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", json.dumps({
        worker["id"]: worker["token"] for worker in workers
    }))

    _docker("network", "create", network)
    try:
        for worker in workers:
            name = names[worker["id"]]
            _start_worker(network, name, worker)

            registered = api.post("workers/register", json={"protocol_version": 2,
                "worker_id": worker["id"],
                "adapter": "Docker_Mesh_Probe",
                "revision": "docker-mesh-r1",
                "endpoint": f"http://127.0.0.1:{worker['port']}",
                "hardware": "edge_cpu",
                "operations": ["probe"],
                "cost_usd_per_call": 0.01 if worker is workers[0] else 0.02,
            }, headers={"Authorization": f"Bearer admin-{suffix}"})
            assert registered.status_code == 200, registered.text
            heartbeat = api.post(
                f"workers/{worker['id']}/heartbeat",
                json={"ready": True},
                headers={"Authorization": f"Bearer {worker['token']}"},
            )
            assert heartbeat.status_code == 200, heartbeat.text

        request = {
            "operation": "probe",
            "adapter": "Docker_Mesh_Probe",
            "revision": "docker-mesh-r1",
            "hardware": "edge_cpu",
            "payload": {"probe": "non-actuating"},
        }
        routed = api.post("workers/route", json=request)
        assert routed.status_code == 200, routed.text
        assert routed.json()["selected_worker"] == workers[0]["id"]
        assert routed.json()["result"]["container_hostname"]

        # Stage the new worker key while the old key remains accepted. The gateway
        # still sends its old current key until its own credential config changes.
        old_token = workers[0]["token"]
        new_token = f"worker-primary-rotated-{suffix}"
        overlap_expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        primary_name = names[workers[0]["id"]]
        _docker("rm", "--force", primary_name)
        workers[0]["token"] = new_token
        _start_worker(network, primary_name, workers[0], old_token, overlap_expiry)
        staged = api.post("workers/route", json=request)
        assert staged.status_code == 200, staged.text
        assert staged.json()["selected_worker"] == workers[0]["id"]

        # Switch the gateway's outbound current key while retaining the bounded
        # old-key overlap for in-flight/old worker heartbeat traffic.
        credentials = json.loads(os.environ["WORLDOS_WORKER_AUTH_TOKENS"])
        credentials[workers[0]["id"]] = {
            "current": new_token,
            "previous": {"token": old_token, "expires_at": overlap_expiry},
        }
        monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", json.dumps(credentials))
        old_heartbeat = api.post(
            f"workers/{workers[0]['id']}/heartbeat", json={"ready": True},
            headers={"Authorization": f"Bearer {old_token}"},
        )
        assert old_heartbeat.status_code == 200, old_heartbeat.text
        new_heartbeat = api.post(
            f"workers/{workers[0]['id']}/heartbeat", json={"ready": True},
            headers={"Authorization": f"Bearer {new_token}"},
        )
        assert new_heartbeat.status_code == 200, new_heartbeat.text
        rotated = api.post("workers/route", json=request)
        assert rotated.status_code == 200, rotated.text
        assert rotated.json()["selected_worker"] == workers[0]["id"]

        # Expire the same overlap on both peers without waiting in wall-clock time.
        expired_at = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        credentials[workers[0]["id"]]["previous"]["expires_at"] = expired_at
        monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", json.dumps(credentials))
        _docker("rm", "--force", primary_name)
        _start_worker(network, primary_name, workers[0], old_token, expired_at)
        expired_heartbeat = api.post(
            f"workers/{workers[0]['id']}/heartbeat", json={"ready": True},
            headers={"Authorization": f"Bearer {old_token}"},
        )
        assert expired_heartbeat.status_code == 401
        old_invoke = httpx.post(
            f"http://127.0.0.1:{workers[0]['port']}/invoke",
            headers={"Authorization": f"Bearer {old_token}"},
            json={"version": 2, "request_id": "a" * 32, "revision": "docker-mesh-r1",
                  "operation": "probe", "payload": {}},
            timeout=2,
        )
        assert old_invoke.status_code == 401
        after_expiry = api.post("workers/route", json=request)
        assert after_expiry.status_code == 200, after_expiry.text
        assert after_expiry.json()["selected_worker"] == workers[0]["id"]

        before_fallback_scrape = api.get("metrics")
        assert before_fallback_scrape.status_code == 200
        fallbacks_before = _counter(
            before_fallback_scrape.text,
            "worldos_worker_routes_total", 'outcome="fallback"',
        )
        errors_before = _counter(
            before_fallback_scrape.text,
            "worldos_worker_route_attempts_total", 'result="error"',
        )
        successes_before = _counter(
            before_fallback_scrape.text,
            "worldos_worker_route_attempts_total", 'result="success"',
        )
        primary_name = names[workers[0]["id"]]
        _docker("network", "disconnect", network, primary_name)
        partitioned = api.post("workers/route", json=request)
        assert partitioned.status_code == 200, partitioned.text
        receipt = partitioned.json()
        assert receipt["attempted_workers"] == [workers[0]["id"], workers[1]["id"]]
        assert receipt["selected_worker"] == workers[1]["id"]
        assert receipt["fallback_reason"] == "remote_worker_failover"
        assert receipt["worker_attempts"][0]["error_type"] == "ConnectError"
        fallback_scrape = api.get("metrics")
        assert _counter(
            fallback_scrape.text, "worldos_worker_routes_total", 'outcome="fallback"',
        ) == fallbacks_before + 1
        assert _counter(
            fallback_scrape.text, "worldos_worker_route_attempts_total", 'result="error"',
        ) == errors_before + 1
        assert _counter(
            fallback_scrape.text, "worldos_worker_route_attempts_total", 'result="success"',
        ) == successes_before + 1

        backup_name = names[workers[1]["id"]]
        _docker("network", "disconnect", network, backup_name)
        before_scrape = api.get("metrics")
        assert before_scrape.status_code == 200, before_scrape.text
        failed_before = _counter(
            before_scrape.text, "worldos_worker_routes_total", 'outcome="failed"',
        )
        errors_before = _counter(
            before_scrape.text, "worldos_worker_route_attempts_total", 'result="error"',
        )
        unavailable = api.post("workers/route", json=request)
        assert unavailable.status_code == 502, unavailable.text
        failure = unavailable.json()["detail"]
        assert failure["message"] == "All attempted workers failed; no result was selected"
        route_id = failure["route_id"]
        persisted = api.get("workers/routes", params={"limit": 200})
        assert persisted.status_code == 200, persisted.text
        failed_receipt = next(row for row in persisted.json() if row["route_id"] == route_id)
        assert failed_receipt["attempted_workers"] == [workers[0]["id"], workers[1]["id"]]
        assert failed_receipt["selected_worker"] is None
        assert failed_receipt["fallback_reason"] == "all_attempted_workers_failed"
        assert [attempt["error_type"] for attempt in failed_receipt["worker_attempts"]] == [
            "ConnectError", "ConnectError",
        ]
        metrics = api.get("workers/route-metrics", params={"limit": 200})
        assert metrics.status_code == 200, metrics.text
        assert metrics.json()["failed_route_count"] >= 1
        assert metrics.json()["cost_per_1000_certified_decisions"] == "UNKNOWN"
        after_scrape = api.get("metrics")
        assert _counter(
            after_scrape.text, "worldos_worker_routes_total", 'outcome="failed"',
        ) == failed_before + 1
        assert _counter(
            after_scrape.text, "worldos_worker_route_attempts_total", 'result="error"',
        ) == errors_before + 2

        _docker("network", "connect", network, backup_name)
        _docker("network", "connect", network, primary_name)
        recovered = api.post("workers/route", json=request)
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["attempted_workers"] == [workers[0]["id"]]
        assert recovered.json()["selected_worker"] == workers[0]["id"]
        assert recovered.json()["result"]["worker_id"] == workers[0]["id"]

        _docker("restart", primary_name)
        _wait_healthy(workers[0]["port"], primary_name)
        restarted = api.post("workers/route", json=request)
        assert restarted.status_code == 200, restarted.text
        assert restarted.json()["selected_worker"] == workers[0]["id"]
    finally:
        for name in names.values():
            _docker("rm", "--force", name, check=False)
        _docker("network", "rm", network, check=False)
