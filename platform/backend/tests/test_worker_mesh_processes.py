"""Process-isolated loopback coverage for the federated worker protocol."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx


WORKER_SOURCE = r'''
import os
import sys
import uvicorn
from app.workers.cosmo_http_worker import create_worker_app

class ProcessAdapter:
    name = "Process_Check"
    revision = "process-r1"
    operations = frozenset(("probe",))
    checkpoint_loaded = False

    def has_local_checkpoint(self):
        return False

    def invoke(self, operation, payload):
        if os.environ["WORLDOS_PROCESS_WORKER_MODE"] == "fail":
            raise RuntimeError("intentional process worker failure")
        return {"worker_pid": os.getpid(), "accepted": operation == "probe"}

uvicorn.run(
    create_worker_app(ProcessAdapter()),
    host="127.0.0.1",
    port=int(sys.argv[1]),
    log_level="critical",
)
'''


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start_process_worker(port, mode, backend_root):
    environment = {
        **os.environ,
        "PYTHONPATH": str(backend_root),
        "WORLDOS_PROCESS_WORKER_MODE": mode,
        "WORLDOS_ENVIRONMENT": "test",
        "WORLDOS_REQUIRE_WORKER_AUTH": "false",
    }
    process = subprocess.Popen(
        [sys.executable, "-c", WORKER_SOURCE, str(port)],
        cwd=backend_root,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(100):
        if process.poll() is not None:
            raise AssertionError(f"worker process exited during startup: {process.returncode}")
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.1)
            if response.status_code == 200:
                return process
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    process.terminate()
    process.wait(timeout=5)
    raise AssertionError("worker process did not become healthy")


def test_route_fails_over_across_worker_processes(api):
    backend_root = Path(__file__).resolve().parents[1]
    primary_port = _free_port()
    backup_port = _free_port()
    primary_process = _start_process_worker(primary_port, "succeed", backend_root)
    backup_process = _start_process_worker(backup_port, "succeed", backend_root)
    restarted_primary = None

    try:
        for worker_id, port, cost in (
            ("process-primary", primary_port, 0.01),
            ("process-backup", backup_port, 0.02),
        ):
            registration = api.post("workers/register", json={"protocol_version": 2,
                "worker_id": worker_id,
                "adapter": "Process_Check",
                "revision": "process-r1",
                "endpoint": f"http://127.0.0.1:{port}",
                "hardware": "process_cpu",
                "operations": ["probe"],
                "cost_usd_per_call": cost,
            })
            assert registration.status_code == 200, registration.text
            heartbeat = api.post(
                f"workers/{worker_id}/heartbeat", json={"ready": True},
            )
            assert heartbeat.status_code == 200, heartbeat.text

        primary_process.terminate()
        primary_process.wait(timeout=5)

        routed = api.post("workers/route", json={
            "operation": "probe",
            "adapter": "Process_Check",
            "hardware": "process_cpu",
            "payload": {},
        })

        assert routed.status_code == 200, routed.text
        receipt = routed.json()
        assert receipt["attempted_workers"] == ["process-primary", "process-backup"]
        assert receipt["selected_worker"] == "process-backup"
        assert receipt["fallback_reason"] == "remote_worker_failover"
        assert receipt["result"] == {
            "worker_pid": backup_process.pid,
            "accepted": True,
        }
        assert receipt["result"]["worker_pid"] != os.getpid()
        assert primary_process.pid != backup_process.pid

        restarted_primary = _start_process_worker(primary_port, "succeed", backend_root)
        recovered = api.post("workers/route", json={
            "operation": "probe",
            "adapter": "Process_Check",
            "hardware": "process_cpu",
            "payload": {},
        })
        assert recovered.status_code == 200, recovered.text
        recovered_receipt = recovered.json()
        assert recovered_receipt["attempted_workers"] == ["process-primary"]
        assert recovered_receipt["selected_worker"] == "process-primary"
        assert recovered_receipt["result"]["worker_pid"] == restarted_primary.pid
        assert recovered_receipt["result"]["worker_pid"] != primary_process.pid
    finally:
        for process in (primary_process, backup_process, restarted_primary):
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
