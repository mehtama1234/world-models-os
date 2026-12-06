"""Focused v5 worker routing and human Meaning Review coverage."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event, Lock
from time import sleep

import httpx
import pytest
from sqlalchemy import update

from app import db


def test_local_worker_route_is_persisted_and_cost_stays_unknown(api):
    local_worker = api.get("workers").json()["local"][0]
    assert local_worker["cost_usd_per_call"] is None
    response = api.post("workers/route", json={
        "operation": "probe", "adapter": "World_On_Rails_Sim",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    })
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["selected_worker"] == "World_On_Rails_Sim"
    assert receipt["estimated_cost_usd"] is None
    assert receipt["estimated_route_cost_usd"] == "UNKNOWN"
    assert receipt["cost_per_1000_certified_decisions"] == "UNKNOWN"
    recent = api.get("workers/routes")
    assert recent.status_code == 200
    assert recent.json()[0]["route_id"] == receipt["route_id"]
    assert recent.json()[0]["selected_worker"] == "World_On_Rails_Sim"
    assert recent.json()[0]["operation"] == "probe"
    assert recent.json()[0]["adapter"] == "World_On_Rails_Sim"
    assert recent.json()[0]["created_at"].endswith("+00:00")
    assert api.get("workers/routes?limit=0").status_code == 422
    assert api.get("workers/routes?limit=201").status_code == 422
    metrics = api.get("workers/route-metrics").json()
    assert metrics["route_count"] >= 1
    assert metrics["latency_sample_count"] >= 1
    assert metrics["route_latency_ms"]["p95"] >= metrics["route_latency_ms"]["p50"]
    assert metrics["cost_per_1000_certified_decisions"] == "UNKNOWN"
    assert "not representative" in metrics["evidence_scope"]


def test_local_worker_does_not_satisfy_unmeasured_explicit_cost_cap(api):
    response = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "max_cost_usd": 0,
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    })
    assert response.status_code == 503
    assert "No healthy worker matches" in response.text


def test_worker_route_returns_retryable_overload_when_local_capacity_is_full(api):
    from app.routers import workers as worker_router

    metrics_before = api.get("metrics")
    assert metrics_before.status_code == 200
    overloaded_before = next(
        int(line.rsplit(" ", 1)[1])
        for line in metrics_before.text.splitlines()
        if line.startswith('worldos_worker_routes_total{outcome="overloaded"} ')
    )
    acquired = []
    try:
        for _ in range(worker_router.WORKER_ROUTE_MAX_IN_FLIGHT):
            assert worker_router._worker_route_slots.acquire(blocking=False)
            acquired.append(True)

        overloaded = api.post("workers/route", json={
            "operation": "probe",
            "adapter": "World_On_Rails_Sim",
            "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
        })

        assert overloaded.status_code == 429
        assert overloaded.headers["retry-after"] == "1"
    finally:
        for _ in acquired:
            worker_router._worker_route_slots.release()

    metrics_after = api.get("metrics")
    overloaded_after = next(
        int(line.rsplit(" ", 1)[1])
        for line in metrics_after.text.splitlines()
        if line.startswith('worldos_worker_routes_total{outcome="overloaded"} ')
    )
    assert overloaded_after == overloaded_before + 1

    recovered = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    })
    assert recovered.status_code == 200, recovered.text


def test_explicit_worker_budgets_reject_unknown_cost_and_latency(api):
    cases = [
        ("latency-unknown", 0.01, None, {"max_latency_ms": 20}),
        ("cost-unknown", None, 5.0, {"max_cost_usd": 0.1}),
    ]
    for worker_id, cost, latency, budget in cases:
        registered = api.post("workers/register", json={"protocol_version": 2,
            "worker_id": worker_id,
            "adapter": worker_id,
            "revision": "r1",
            "endpoint": "http://127.0.0.1:1",
            "hardware": "edge_gpu",
            "operations": ["probe"],
            "cost_usd_per_call": cost,
        })
        assert registered.status_code == 200, registered.text
        heartbeat = api.post(
            f"workers/{worker_id}/heartbeat",
            json={"ready": True, "latency_ms": latency},
        )
        assert heartbeat.status_code == 200
        response = api.post("workers/route", json={
            "operation": "probe",
            "adapter": worker_id,
            "hardware": "edge_gpu",
            "payload": {},
            **budget,
        })
        assert response.status_code == 503

    no_candidate = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "missing-worker-adapter",
        "hardware": "edge_gpu",
        "payload": {},
    })
    assert no_candidate.status_code == 503
    route_metrics = api.get("metrics")
    no_candidate_count = next(
        int(line.rsplit(" ", 1)[1])
        for line in route_metrics.text.splitlines()
        if line.startswith('worldos_worker_routes_total{outcome="no_candidate"} ')
    )
    assert no_candidate_count >= 1

    local = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "hardware": "zero_gpu_cpu",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
        "max_latency_ms": 1,
        "max_cost_usd": 0,
    })
    assert local.status_code == 503

    local_without_latency_budget = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "hardware": "zero_gpu_cpu",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
        "max_cost_usd": 0,
    })
    assert local_without_latency_budget.status_code == 503, local_without_latency_budget.text


def test_worker_heartbeat_freshness_and_revision_pinning(api):
    registered = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "edge-a", "adapter": "Cosmo_Small_WAM",
        "revision": "r42", "endpoint": "http://127.0.0.1:1",
        "hardware": "edge_gpu", "operations": ["probe"],
    })
    assert registered.status_code == 200
    assert registered.json()["protocol_version"] == 2
    response = api.post("workers/edge-a/heartbeat", json={"ready": True, "latency_ms": 120})
    assert response.status_code == 200
    workers = api.get("workers").json()["registered"]
    assert workers[0]["healthy"] is True
    mismatch = api.post("workers/route", json={"operation": "probe", "adapter": "Cosmo_Small_WAM",
        "revision": "wrong-revision", "hardware": "edge_gpu", "payload": {}})
    assert mismatch.status_code == 503


def test_legacy_worker_registration_without_protocol_is_not_routable(api):
    from app import db
    from app.routers import workers as worker_router

    registered = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "legacy-worker", "adapter": "Legacy_Probe",
        "revision": "r1", "endpoint": "http://127.0.0.1:1",
        "hardware": "edge", "operations": ["probe"],
    })
    assert registered.status_code == 200
    with db.engine.begin() as conn:
        state = worker_router._read(conn, "legacy-worker")
        state.pop("protocol_version")
        worker_router._put(conn, "legacy-worker", state)

    legacy = next(item for item in api.get("workers").json()["registered"]
                  if item["worker_id"] == "legacy-worker")
    assert legacy["protocol_version"] is None
    assert legacy["healthy"] is False
    route = api.post("workers/route", json={
        "operation": "probe", "adapter": "Legacy_Probe", "payload": {},
    })
    assert route.status_code == 503


def test_worker_registration_rejects_remote_action_and_action_routes_stay_local(api, monkeypatch):
    from app.routers import workers as worker_router

    from app.main import app as worldos_app

    registration_schema = worldos_app.openapi()["components"]["schemas"]["RegisterWorker"]
    assert registration_schema["properties"]["protocol_version"]["const"] == 2
    assert "protocol_version" in registration_schema["required"]
    assert registration_schema["properties"]["operations"]["items"]["enum"] == [
        "rollout",
        "probe",
    ]
    incompatible = api.post("workers/register", json={
        "worker_id": "legacy-v1", "protocol_version": 1,
        "adapter": "Cosmo_Small_WAM", "revision": "r1",
        "endpoint": "http://127.0.0.1:1", "operations": ["probe"],
    })
    assert incompatible.status_code == 422
    missing_protocol = api.post("workers/register", json={
        "worker_id": "unspecified-protocol", "adapter": "Cosmo_Small_WAM",
        "revision": "r1", "endpoint": "http://127.0.0.1:1", "operations": ["probe"],
    })
    assert missing_protocol.status_code == 422

    class LocalActionAdapter:
        revision = "local-r1"
        operations = frozenset({"action"})

        def invoke(self, operation, payload):
            assert operation == "action"
            assert payload == {"state": [0.0]}
            return {"action": 0.25, "latency_ms": 1.0}

    monkeypatch.setattr(
        worker_router, "local_registry", lambda: {"Cosmo_Small_WAM": LocalActionAdapter()}
    )
    registered = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "remote-action", "adapter": "Cosmo_Small_WAM",
        "revision": "remote-r2", "endpoint": "http://127.0.0.1:1",
        "hardware": "edge_gpu", "operations": ["action"],
    })
    assert registered.status_code == 422
    assert "action" in registered.text
    assert all(
        worker["worker_id"] != "remote-action"
        for worker in api.get("workers").json()["registered"]
    )

    local = api.post("workers/route", json={
        "operation": "action", "adapter": "Cosmo_Small_WAM",
        "payload": {"state": [0.0]},
    })
    assert local.status_code == 200, local.text
    assert local.json()["selected_worker"] == "Cosmo_Small_WAM"

    remote_only = api.post("workers/route", json={
        "operation": "action", "adapter": "Cosmo_Small_WAM",
        "hardware": "edge_gpu", "payload": {"state": [0.0]},
    })
    assert remote_only.status_code == 503

    from app.engines.adapters import HTTPAdapter
    configured_remote = HTTPAdapter(
        "Cosmo_Small_WAM", "configured-r1", ["action"], "http://127.0.0.1:1"
    )
    monkeypatch.setattr(
        worker_router, "local_registry", lambda: {"Cosmo_Small_WAM": configured_remote}
    )
    configured_remote_only = api.post("workers/route", json={
        "operation": "action", "adapter": "Cosmo_Small_WAM",
        "payload": {"state": [0.0]},
    })
    assert configured_remote_only.status_code == 503


def test_remote_worker_circuit_opens_and_uses_compatible_local_fallback(api, monkeypatch):
    from app.routers import workers as worker_router

    monkeypatch.setattr(worker_router.HTTPAdapter, "invoke",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(httpx.ConnectError("offline")))
    api.post("workers/register", json={"protocol_version": 2, "worker_id": "0-edge", "adapter": "World_On_Rails_Sim",
        "revision": "remote-r1", "endpoint": "http://127.0.0.1:1", "hardware": "edge_gpu",
        "operations": ["probe"], "cost_usd_per_call": 0})
    api.post("workers/0-edge/heartbeat", json={"ready": True, "latency_ms": 4})
    payload = {"operation": "probe", "adapter": "World_On_Rails_Sim",
               "payload": {"axis": "control_purity", "command": "MOVE_FWD"}}
    for _ in range(3):
        response = api.post("workers/route", json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["hardware"] == "zero_gpu_cpu"
        assert response.json()["attempted_worker"] == "0-edge"
        assert response.json()["fallback_reason"] == "remote_worker_request_failed"
        assert response.json()["worker_error_type"] == "ConnectError"
    worker = api.get("workers").json()["registered"][0]
    assert worker["breaker"] == "OPEN"


@pytest.mark.parametrize("constraint", [
    {"max_latency_ms": 20},
    {"hardware": "edge_gpu"},
])
def test_remote_worker_failure_does_not_bypass_explicit_route_constraints(
    api, monkeypatch, constraint
):
    from app.routers import workers as worker_router

    monkeypatch.setattr(
        worker_router.HTTPAdapter,
        "invoke",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(httpx.ConnectError("offline")),
    )
    registered = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "bounded-fallback-edge",
        "adapter": "World_On_Rails_Sim",
        "revision": "remote-r1",
        "endpoint": "http://127.0.0.1:1",
        "hardware": "edge_gpu",
        "operations": ["probe"],
        "cost_usd_per_call": 0.01,
    })
    assert registered.status_code == 200, registered.text
    heartbeat = api.post(
        "workers/bounded-fallback-edge/heartbeat",
        json={"ready": True, "latency_ms": 4},
    )
    assert heartbeat.status_code == 200

    failed = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
        **constraint,
    })

    assert failed.status_code == 502
    route_id = failed.json()["detail"]["route_id"]
    receipt = api.get(f"artifacts/{route_id}").json()["result"]
    assert receipt["attempted_worker"] == "bounded-fallback-edge"
    assert receipt["selected_worker"] is None
    assert receipt["fallback_reason"] == "all_attempted_workers_failed"


def test_malformed_remote_response_is_persisted_as_worker_failure(api, monkeypatch):
    from app.engines import adapters

    class MalformedResponse:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            yield b'{"revision":"remote-r1","result":NaN}'

    from contextlib import contextmanager

    @contextmanager
    def fake_stream(*args, **kwargs):
        yield MalformedResponse()

    monkeypatch.setattr(adapters.httpx, "stream", fake_stream)
    registered = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "malformed-response-edge",
        "adapter": "World_On_Rails_Sim",
        "revision": "remote-r1",
        "endpoint": "http://127.0.0.1:8010",
        "hardware": "edge_gpu",
        "operations": ["probe"],
        "cost_usd_per_call": 0.01,
    })
    assert registered.status_code == 200, registered.text
    heartbeat = api.post(
        "workers/malformed-response-edge/heartbeat",
        json={"ready": True, "latency_ms": 4},
    )
    assert heartbeat.status_code == 200

    failed = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "hardware": "edge_gpu",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    })

    assert failed.status_code == 502
    route_id = failed.json()["detail"]["route_id"]
    receipt = api.get(f"artifacts/{route_id}").json()["result"]
    assert receipt["attempted_worker"] == "malformed-response-edge"
    assert receipt["selected_worker"] is None
    assert receipt["worker_error_type"] == "ValueError"
    worker = next(
        item for item in api.get("workers").json()["registered"]
        if item["worker_id"] == "malformed-response-edge"
    )
    assert worker["failures"] == 1


def test_worker_route_bounds_same_request_remote_attempts(api, monkeypatch):
    from app.routers import workers as worker_router

    attempted = []

    def fail_remote(adapter, operation, payload):
        attempted.append(adapter.url)
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(worker_router.HTTPAdapter, "invoke", fail_remote)
    for worker_id, port in (("route-a", 8011), ("route-b", 8012), ("route-c", 8013)):
        registered = api.post("workers/register", json={"protocol_version": 2,
            "worker_id": worker_id,
            "adapter": "World_On_Rails_Sim",
            "revision": "remote-r1",
            "endpoint": f"http://127.0.0.1:{port}",
            "hardware": "edge_gpu",
            "operations": ["probe"],
            "cost_usd_per_call": 0.01,
        })
        assert registered.status_code == 200, registered.text
        heartbeat = api.post(f"workers/{worker_id}/heartbeat", json={"ready": True})
        assert heartbeat.status_code == 200

    failed = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "World_On_Rails_Sim",
        "hardware": "edge_gpu",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    })

    assert failed.status_code == 502
    route_id = failed.json()["detail"]["route_id"]
    receipt = api.get(f"artifacts/{route_id}").json()["result"]
    assert attempted == ["http://127.0.0.1:8011/invoke", "http://127.0.0.1:8012/invoke"]
    assert receipt["attempted_workers"] == ["route-a", "route-b"]
    assert [item["error_type"] for item in receipt["worker_attempts"]] == [
        "ConnectError", "ConnectError",
    ]
    assert receipt["estimated_route_cost_usd"] == 0.02
    assert receipt["fallback_reason"] == "all_attempted_workers_failed"
    assert "All attempted workers failed" in failed.json()["detail"]["message"]
    workers = {item["worker_id"]: item for item in api.get("workers").json()["registered"]}
    assert workers["route-a"]["failures"] == 1
    assert workers["route-b"]["failures"] == 1
    assert workers["route-c"]["failures"] == 0


def test_route_latency_metrics_use_gateway_observation_not_worker_report(api, monkeypatch):
    from app.routers import workers as worker_router

    def report_inflated_latency(*_args, **_kwargs):
        return {"latency_ms": 12345.0, "result": {"ok": True}}

    monkeypatch.setattr(worker_router.HTTPAdapter, "invoke", report_inflated_latency)
    registered = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "reported-latency-edge",
        "adapter": "Uninstalled_Model",
        "revision": "remote-r1",
        "endpoint": "http://127.0.0.1:8041",
        "hardware": "edge_gpu",
        "operations": ["probe"],
    })
    assert registered.status_code == 200, registered.text
    assert api.post(
        "workers/reported-latency-edge/heartbeat",
        json={"ready": True, "latency_ms": 12},
    ).status_code == 200

    routed = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "Uninstalled_Model",
        "hardware": "edge_gpu",
        "payload": {},
    })
    assert routed.status_code == 200, routed.text
    receipt = routed.json()
    assert receipt["reported_latency_ms"] == 12345.0
    assert receipt["observed_worker_latency_ms"] < 12345.0
    assert receipt["observed_route_latency_ms"] >= receipt["observed_worker_latency_ms"]

    metrics = api.get("workers/route-metrics").json()
    assert metrics["latency_sample_count"] == 1
    for percentile in ("p50", "p95", "p99"):
        assert metrics["route_latency_ms"][percentile] == receipt["observed_route_latency_ms"]
    assert metrics["route_latency_ms"]["p99"] != receipt["reported_latency_ms"]


def test_worker_route_cost_is_unknown_when_any_fallback_attempt_lacks_estimate(api, monkeypatch):
    from app.routers import workers as worker_router

    attempted = []

    def fail_first_then_succeed(adapter, operation, payload):
        attempted.append(adapter.url)
        if len(attempted) == 1:
            raise httpx.ConnectError("offline")
        return {"latency_ms": 1.0, "result": {"ok": True}}

    monkeypatch.setattr(worker_router.HTTPAdapter, "invoke", fail_first_then_succeed)
    for worker_id, port, cost in (
        ("known-cost-primary", 8031, 0.01),
        ("unknown-cost-backup", 8032, None),
    ):
        registered = api.post("workers/register", json={"protocol_version": 2,
            "worker_id": worker_id,
            "adapter": "Uninstalled_Model",
            "revision": "remote-r1",
            "endpoint": f"http://127.0.0.1:{port}",
            "hardware": "edge_gpu",
            "operations": ["probe"],
            "cost_usd_per_call": cost,
        })
        assert registered.status_code == 200, registered.text
        assert api.post(f"workers/{worker_id}/heartbeat", json={"ready": True}).status_code == 200

    routed = api.post("workers/route", json={
        "operation": "probe",
        "adapter": "Uninstalled_Model",
        "hardware": "edge_gpu",
        "payload": {},
    })

    assert routed.status_code == 200, routed.text
    route_id = routed.json()["route_id"]
    receipt = api.get(f"artifacts/{route_id}").json()["result"]
    assert receipt["attempted_workers"] == ["known-cost-primary", "unknown-cost-backup"]
    assert [attempt["estimated_cost_usd"] for attempt in receipt["worker_attempts"]] == [
        0.01, None,
    ]
    assert receipt["estimated_route_cost_usd"] == "UNKNOWN"


def test_worker_route_releases_database_transaction_during_remote_inference(api, monkeypatch):
    from app.routers import workers as worker_router

    invocation_started = Event()
    release_invocation = Event()

    def slow_remote(*_args, **_kwargs):
        invocation_started.set()
        assert release_invocation.wait(timeout=5)
        return {"latency_ms": 1.0, "result": {"ok": True}}

    monkeypatch.setattr(worker_router.HTTPAdapter, "invoke", slow_remote)
    registered = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "transaction-free-edge",
        "adapter": "Uninstalled_Model",
        "revision": "remote-r1",
        "endpoint": "http://127.0.0.1:8014",
        "hardware": "edge_gpu",
        "operations": ["probe"],
    })
    assert registered.status_code == 200, registered.text
    assert api.post(
        "workers/transaction-free-edge/heartbeat", json={"ready": True}
    ).status_code == 200

    with ThreadPoolExecutor(max_workers=2) as pool:
        route = pool.submit(api.post, "workers/route", json={
            "operation": "probe",
            "adapter": "Uninstalled_Model",
            "hardware": "edge_gpu",
            "payload": {},
        })
        try:
            assert invocation_started.wait(timeout=2), "remote route did not start"
            heartbeat = pool.submit(
                api.post,
                "workers/transaction-free-edge/heartbeat",
                json={"ready": True, "queue_depth": 1},
            )
            assert heartbeat.result(timeout=2).status_code == 200
        finally:
            release_invocation.set()
        response = route.result(timeout=5)

    assert response.status_code == 200, response.text


def test_worker_breaker_updates_request_a_postgresql_row_lock():
    from sqlalchemy.dialects import postgresql
    from app.routers import workers as worker_router

    statement = worker_router._worker_state_update_statement("edge-a")
    compiled = str(statement.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in compiled


def test_failed_remote_route_without_local_fallback_is_persisted(api, monkeypatch):
    from app.routers import workers as worker_router

    monkeypatch.setattr(
        worker_router.HTTPAdapter,
        "invoke",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(httpx.ConnectError("offline")),
    )
    api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "remote-only", "adapter": "Uninstalled_Model", "revision": "r1",
        "endpoint": "http://127.0.0.1:1", "hardware": "edge_gpu", "operations": ["probe"],
    })
    api.post("workers/remote-only/heartbeat", json={"ready": True})
    failed = api.post("workers/route", json={
        "operation": "probe", "adapter": "Uninstalled_Model", "hardware": "edge_gpu",
        "payload": {},
    })
    assert failed.status_code == 502
    route_id = failed.json()["detail"]["route_id"]
    record = api.get(f"artifacts/{route_id}").json()
    assert record["result"]["attempted_worker"] == "remote-only"
    assert record["result"]["selected_worker"] is None
    assert record["result"]["fallback_reason"] == "all_attempted_workers_failed"
    assert record["result"]["worker_error_type"] == "ConnectError"
    assert record["result"]["estimated_route_cost_usd"] == "UNKNOWN"
    recent = api.get("workers/routes")
    failed_summary = next(item for item in recent.json() if item["route_id"] == route_id)
    assert failed_summary["operation"] == "probe"
    assert failed_summary["adapter"] == "Uninstalled_Model"
    assert failed_summary["selected_worker"] is None


@pytest.mark.parametrize("record_part,field,value", [
    ("result", "decision", "Reject"),
    ("result", "review_id", None),
    ("result", "claims_allowed", True),
    ("result", "eligibility_evidence_sha256", "0" * 64),
    ("inputs", None, []),
    ("result", None, []),
])
def test_meaning_review_binds_exact_finding_content_and_keeps_claims_disabled(
    api, monkeypatch, record_part, field, value
):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "test")
    monkeypatch.setenv("WORLDOS_REQUIRE_REVIEWER_AUTH", "false")
    ledger = api.get("papers").json()
    entry = ledger["papers"][0]
    content_hash = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    response = api.post("reviews", json={"target_type": "finding", "target_id": entry["paper_id"],
        "content_sha256": content_hash, "decision": "Accept", "reviewer_identity": "reviewer@example.org",
        "rationale": "Reviewed the pinned source and wording."})
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["review_status"] == "draft_awaiting_meaning_review"
    assert receipt["decision"] == "Accept"
    assert receipt["claims_allowed"] is False
    assert len(receipt["receipt_sha256"]) == 64
    assert api.get("reviews/verify-chain").json()["chain_valid"] is True
    with db.engine.begin() as conn:
        column = db.records.c.inputs if record_part == "inputs" else db.records.c.result
        stored = conn.scalar(db.select(column).where(db.records.c.id == receipt["review_id"]))
        tampered = value if field is None else {**stored, field: value}
        conn.execute(
            update(db.records)
            .where(db.records.c.id == receipt["review_id"])
            .values({column.name: tampered})
        )
    chain = api.get("reviews/verify-chain").json()
    assert chain["chain_valid"] is False
    assert chain["checked"][0]["valid"] is False
    changed = api.post("reviews", json={"target_type": "finding", "target_id": entry["paper_id"],
        "content_sha256": "0" * 64, "decision": "Accept", "reviewer_identity": "reviewer",
        "rationale": "Stale review."})
    assert changed.status_code == 409


def test_concurrent_meaning_reviews_are_serialized_into_one_chain(api, monkeypatch):
    from app.routers.reviews import ReviewInput, create_review, verify_review_chain

    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "test")
    monkeypatch.setenv("WORLDOS_REQUIRE_REVIEWER_AUTH", "false")
    entry = api.get("papers").json()["papers"][0]
    content_hash = hashlib.sha256(json.dumps(
        entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()).hexdigest()

    start = Barrier(8)
    stats_lock = Lock()
    active = 0
    max_active = 0
    original_recent = db.recent

    def tracked_recent(*args, **kwargs):
        nonlocal active, max_active
        with stats_lock:
            active += 1
            max_active = max(max_active, active)
        sleep(0.02)
        try:
            return original_recent(*args, **kwargs)
        finally:
            with stats_lock:
                active -= 1

    monkeypatch.setattr(db, "recent", tracked_recent)

    def submit(index):
        start.wait()
        return create_review(ReviewInput(
            target_type="finding",
            target_id=entry["paper_id"],
            content_sha256=content_hash,
            decision="Accept",
            reviewer_identity=f"reviewer-{index}@example.org",
            rationale=f"Concurrent review {index}.",
        ))

    with ThreadPoolExecutor(max_workers=8) as pool:
        receipts = list(pool.map(submit, range(8)))

    assert len({receipt["review_id"] for receipt in receipts}) == 8
    assert max_active == 1
    assert verify_review_chain()["chain_valid"] is True
    assert len(verify_review_chain()["checked"]) == 8


def test_production_meaning_review_requires_identity_bound_reviewer_token(api, monkeypatch):
    api_token = "a" * 40
    reviewer_token = "r" * 40
    import time
    from types import SimpleNamespace
    import app.routers.reviews as reviews
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    monkeypatch.setenv("WORLDOS_REVIEWER_OIDC_ISSUER", "https://identity.example.org")
    monkeypatch.setenv("WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL", "https://identity.example.org/introspect")
    monkeypatch.setenv("WORLDOS_REVIEWER_OIDC_CLIENT_ID", "worldos")
    monkeypatch.setenv("WORLDOS_REVIEWER_OIDC_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("WORLDOS_REVIEWER_OIDC_AUDIENCE", "worldos-review")
    claims = {"active": True, "iss": "https://identity.example.org", "sub": "reviewer@example.org",
              "aud": ["worldos-review"], "exp": time.time() + 600, "roles": ["worldos-meaning-reviewer"]}
    calls = []
    def introspect(*args, **kwargs):
        calls.append((args, kwargs))
        result = {**claims, "active": kwargs["data"]["token"] == reviewer_token}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: result)
    monkeypatch.setattr(reviews.httpx, "post", introspect)

    ledger = api.get("papers", headers={"Authorization": f"Bearer {api_token}"}).json()
    entry = ledger["papers"][0]
    content_hash = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    request = {"target_type": "finding", "target_id": entry["paper_id"],
        "content_sha256": content_hash, "decision": "Accept", "reviewer_identity": "reviewer@example.org",
        "rationale": "Reviewed the pinned source and wording.",
        "qualification_policy_ref": "evidence://review/qualification-policy-v1",
        "qualification_policy_sha256": "3" * 64,
        "eligibility_evidence_ref": "evidence://review/reviewer-eligibility",
        "eligibility_evidence_sha256": "1" * 64,
        "conflict_check_ref": "evidence://review/conflict-check",
        "conflict_check_sha256": "2" * 64,
        "conflict_status": "clear"}
    api_headers = {"Authorization": f"Bearer {api_token}"}
    assert api.post("reviews", json=request, headers=api_headers).status_code == 401
    assert api.post("reviews", json=request, headers={
        **api_headers, "X-WorldOS-Reviewer-Token": "Bearer wrong-token",
    }).status_code == 401
    unauthorized = {**request, "reviewer_identity": "other@example.org"}
    assert api.post("reviews", json=unauthorized, headers={
        **api_headers, "X-WorldOS-Reviewer-Token": f"Bearer {reviewer_token}",
    }).status_code == 403

    accepted = api.post("reviews", json=request, headers={
        **api_headers, "X-WorldOS-Reviewer-Token": f"Bearer {reviewer_token}",
    })
    assert accepted.status_code == 200, accepted.text
    assert calls[-1][1]["data"] == {"token": reviewer_token}
    assert calls[-1][1]["follow_redirects"] is False
    receipt = accepted.json()
    assert receipt["review_status"] == "draft_awaiting_meaning_review"
    assert receipt["claims_allowed"] is False
    assert receipt["qualification_evidence_status"] == "OPERATOR_SUPPLIED_UNVERIFIED"
    assert receipt["conflict_check_evidence_status"] == "OPERATOR_SUPPLIED_CLEAR_UNVERIFIED"
    assert reviewer_token not in json.dumps(receipt)
    assert api.get("reviews/verify-chain", headers=api_headers).json()["chain_valid"] is True


def test_reviewer_oidc_rejects_missing_role_and_identity_mismatch(api, monkeypatch):
    import time
    from types import SimpleNamespace
    import app.routers.reviews as reviews
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    for key, value in {"WORLDOS_REVIEWER_OIDC_ISSUER": "https://identity.example.org",
        "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL": "https://identity.example.org/introspect",
        "WORLDOS_REVIEWER_OIDC_CLIENT_ID": "worldos", "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET": "secret",
        "WORLDOS_REVIEWER_OIDC_AUDIENCE": "worldos-review"}.items():
        monkeypatch.setenv(key, value)
    claims = {"active": True, "iss": "https://identity.example.org", "sub": "different@example.org",
              "aud": "worldos-review", "exp": time.time() + 600, "roles": []}
    monkeypatch.setattr(reviews.httpx, "post", lambda *a, **k:
        SimpleNamespace(raise_for_status=lambda: None, json=lambda: claims))
    api_token = "a" * 40
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    response = api.post("reviews", json={"target_type":"vision", "target_id":"vision/README.md",
        "content_sha256":"0"*64, "decision":"Accept", "reviewer_identity":"reviewer@example.org",
        "rationale":"Review"}, headers={"Authorization":f"Bearer {api_token}",
        "X-WorldOS-Reviewer-Token":"Bearer opaque-token"})
    assert response.status_code == 403


def test_production_meaning_review_requires_pinned_qualification_and_clear_conflict_evidence(api, monkeypatch):
    api_token = "a" * 40
    import time
    from types import SimpleNamespace
    import app.routers.reviews as reviews
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    for key, value in {"WORLDOS_REVIEWER_OIDC_ISSUER":"https://identity.example.org",
        "WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL":"https://identity.example.org/introspect",
        "WORLDOS_REVIEWER_OIDC_CLIENT_ID":"worldos", "WORLDOS_REVIEWER_OIDC_CLIENT_SECRET":"secret",
        "WORLDOS_REVIEWER_OIDC_AUDIENCE":"worldos-review"}.items():
        monkeypatch.setenv(key, value)
    claims = {"active":True, "iss":"https://identity.example.org", "sub":"reviewer@example.org",
        "aud":"worldos-review", "exp":time.time()+600, "roles":["worldos-meaning-reviewer"]}
    monkeypatch.setattr(reviews.httpx, "post", lambda *a, **k:
        SimpleNamespace(raise_for_status=lambda:None, json=lambda:claims))

    entry = api.get("papers", headers={"Authorization": f"Bearer {api_token}"}).json()["papers"][0]
    content_hash = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    request = {"target_type": "finding", "target_id": entry["paper_id"],
        "content_sha256": content_hash, "decision": "Accept", "reviewer_identity": "reviewer@example.org",
        "rationale": "Reviewed the pinned source and wording."}
    headers = {"Authorization": f"Bearer {api_token}", "X-WorldOS-Reviewer-Token": "Bearer provider-token"}
    missing = api.post("reviews", json=request, headers=headers)
    assert missing.status_code == 422
    assert "pinned qualification and conflict-check references" in missing.json()["detail"]

    complete = {**request,
        "qualification_policy_ref": "evidence://review/qualification-policy-v1",
        "qualification_policy_sha256": "3" * 64,
        "eligibility_evidence_ref": "evidence://review/reviewer-eligibility",
        "eligibility_evidence_sha256": "1" * 64,
        "conflict_check_ref": "evidence://review/conflict-check",
        "conflict_check_sha256": "2" * 64,
        "conflict_status": "unknown"}
    conflict_unknown = api.post("reviews", json=complete, headers=headers)
    assert conflict_unknown.status_code == 422
    assert api.get("reviews", headers={"Authorization": f"Bearer {api_token}"}).json() == []


def test_review_intake_rejects_unpaired_evidence_hashes():
    from app.routers.reviews import ReviewInput

    with pytest.raises(ValueError, match="must be provided together"):
        ReviewInput(target_type="finding", target_id="finding-1", content_sha256="a" * 64,
                    decision="Accept", reviewer_identity="reviewer@example.org", rationale="Reviewed.",
                    eligibility_evidence_ref="evidence://review/eligibility")


def test_production_meaning_review_fails_closed_without_valid_reviewer_registry(api, monkeypatch):
    api_token = "a" * 40
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "true")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    monkeypatch.setenv("WORLDOS_REVIEWER_AUTH_TOKENS", "{}")
    ledger = api.get("papers", headers={"Authorization": f"Bearer {api_token}"}).json()
    entry = ledger["papers"][0]
    content_hash = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    response = api.post("reviews", json={"target_type": "finding", "target_id": entry["paper_id"],
        "content_sha256": content_hash, "decision": "Accept", "reviewer_identity": "reviewer@example.org",
        "rationale": "Reviewed the pinned source and wording."}, headers={
            "Authorization": f"Bearer {api_token}",
        })
    assert response.status_code == 503


def test_reviewer_auth_registry_rejects_duplicate_identity_keys(monkeypatch):
    from app.routers.reviews import _reviewer_auth_tokens

    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv(
        "WORLDOS_REVIEWER_AUTH_TOKENS",
        '{"reviewer@example.org":"' + ("a" * 40) + '","reviewer@example.org":"' + ("b" * 40) + '"}',
    )
    with pytest.raises(RuntimeError, match="without duplicate keys"):
        _reviewer_auth_tokens()


def test_reviewer_auth_registry_rejects_shared_token_across_identities(monkeypatch):
    from app.routers.reviews import _reviewer_auth_tokens

    token = "r" * 40
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.delenv("WORLDOS_API_TOKEN", raising=False)
    monkeypatch.setenv("WORLDOS_REVIEWER_AUTH_TOKENS", json.dumps({
        "reviewer-one@example.org": token,
        "reviewer-two@example.org": token,
    }))
    with pytest.raises(RuntimeError, match="unique token per reviewer"):
        _reviewer_auth_tokens()


def test_reviewer_auth_registry_rejects_api_token_reuse(monkeypatch):
    from app.routers.reviews import _reviewer_auth_tokens

    shared_token = "s" * 40
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_API_TOKEN", shared_token)
    monkeypatch.setenv("WORLDOS_REVIEWER_AUTH_TOKENS", json.dumps({
        "reviewer@example.org": shared_token,
    }))
    with pytest.raises(RuntimeError, match="must not reuse WORLDOS_API_TOKEN"):
        _reviewer_auth_tokens()


def test_optional_pytorch_route_is_disabled_without_checkpoint_configuration(api, monkeypatch):
    from app.routers import torch_bridge

    monkeypatch.setattr(torch_bridge, "_bridge", None)
    response = api.post("torch/action", json={
        "instruction": "pick up the cube",
        "frames": [], "past_actions": [], "state": [],
    })
    assert response.status_code == 503
    assert "COSMO_CHECKPOINT_DIR" in response.json()["detail"]


def test_optional_pytorch_route_rejects_oversized_request_bodies(api):
    from app.request_limits import MODEL_INFERENCE_BODY_LIMIT_BYTES

    response = api.post(
        "torch/action",
        content=b" " * (MODEL_INFERENCE_BODY_LIMIT_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert "16 MiB" in response.json()["detail"]


def test_optional_pytorch_body_limit_counts_chunked_request_bytes():
    import asyncio
    from app.request_limits import RequestBodyLimitMiddleware

    class ReadBodyApp:
        async def __call__(self, scope, receive, send):
            while (await receive()).get("more_body"):
                pass
            await send({"type": "http.response.start", "status": 200, "headers": []})

    middleware = RequestBodyLimitMiddleware(ReadBodyApp(), limits={"POST /api/v1/torch/action": 3})
    messages = iter((
        {"type": "http.request", "body": b"12", "more_body": True},
        {"type": "http.request", "body": b"34", "more_body": False},
    ))
    sent = []

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    asyncio.run(middleware({
        "type": "http", "method": "POST", "path": "/api/v1/torch/action", "headers": [],
    }, receive, send))

    assert sent[0]["status"] == 413


def test_worker_route_rejects_oversized_request_bodies(api):
    from app.request_limits import MODEL_INFERENCE_BODY_LIMIT_BYTES

    response = api.post(
        "workers/route",
        content=b" " * (MODEL_INFERENCE_BODY_LIMIT_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert "16 MiB" in response.json()["detail"]


def test_worker_route_body_limit_counts_chunked_request_bytes():
    import asyncio
    from app.request_limits import RequestBodyLimitMiddleware

    class ReadBodyApp:
        async def __call__(self, scope, receive, send):
            while (await receive()).get("more_body"):
                pass
            await send({"type": "http.response.start", "status": 200, "headers": []})

    middleware = RequestBodyLimitMiddleware(
        ReadBodyApp(), limits={"POST /api/v1/workers/route": 3}
    )
    messages = iter((
        {"type": "http.request", "body": b"12", "more_body": True},
        {"type": "http.request", "body": b"34", "more_body": False},
    ))
    sent = []

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    asyncio.run(middleware({
        "type": "http", "method": "POST", "path": "/api/v1/workers/route", "headers": [],
    }, receive, send))

    assert sent[0]["status"] == 413


def test_passport_issue_rejects_oversized_declared_body(api):
    from app.request_limits import PASSPORT_REQUEST_BODY_LIMIT_BYTES

    response = api.post(
        "passport/issue",
        content=b" " * (PASSPORT_REQUEST_BODY_LIMIT_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert "1 MiB" in response.json()["detail"]


def test_passport_issue_body_limit_counts_chunked_request_bytes():
    import asyncio
    from app.request_limits import PASSPORT_REQUEST_BODY_LIMIT_BYTES, RequestBodyLimitMiddleware

    class ReadBodyApp:
        async def __call__(self, scope, receive, send):
            while (await receive()).get("more_body"):
                pass
            await send({"type": "http.response.start", "status": 200, "headers": []})

    limit = PASSPORT_REQUEST_BODY_LIMIT_BYTES
    middleware = RequestBodyLimitMiddleware(
        ReadBodyApp(), limits={"POST /api/v1/passport/issue": limit}
    )
    messages = iter((
        {"type": "http.request", "body": b"1" * limit, "more_body": True},
        {"type": "http.request", "body": b"2", "more_body": False},
    ))
    sent = []

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    asyncio.run(middleware({
        "type": "http", "method": "POST", "path": "/api/v1/passport/issue", "headers": [],
    }, receive, send))

    assert sent[0]["status"] == 413


def test_api_write_routes_have_default_declared_body_limit(api):
    from app.request_limits import DEFAULT_API_WRITE_BODY_LIMIT_BYTES

    response = api.post(
        "episodes",
        content=b" " * (DEFAULT_API_WRITE_BODY_LIMIT_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert "16 MiB" in response.json()["detail"]


def test_api_write_default_body_limit_covers_chunked_requests_but_not_reads():
    import asyncio
    from app.request_limits import RequestBodyLimitMiddleware

    class ReadBodyApp:
        async def __call__(self, scope, receive, send):
            while (await receive()).get("more_body"):
                pass
            await send({"type": "http.response.start", "status": 200, "headers": []})

    middleware = RequestBodyLimitMiddleware(
        ReadBodyApp(), limits={}, default_api_write_limit_bytes=3,
    )

    async def outcome(method, path):
        messages = iter((
            {"type": "http.request", "body": b"12", "more_body": True},
            {"type": "http.request", "body": b"34", "more_body": False},
        ))
        sent = []

        async def receive():
            return next(messages)

        async def send(message):
            sent.append(message)

        await middleware({
            "type": "http", "method": method, "path": path, "headers": [],
        }, receive, send)
        return sent[0]["status"]

    async def run():
        return await outcome("POST", "/api/v1/episodes"), await outcome("GET", "/api/v1/episodes")

    post_status, get_status = asyncio.run(run())
    assert post_status == 413
    assert get_status == 200


def test_optional_pytorch_response_cannot_be_treated_as_physically_safe(api, monkeypatch):
    from app.routers import torch_bridge

    class FakeBridge:
        def invoke(self, operation, payload):
            assert operation == "action"
            return {
                "actions": [[0.25]],
                "latency_ms": 2.5,
                "revision": "checkpoint-revision",
                "checkpoint_sha256": "a" * 64,
                "checkpoint_backed": True,
                "device": "cpu",
            }

    monkeypatch.setattr(torch_bridge, "_bridge", FakeBridge())
    response = api.post("torch/action", json={
        "instruction": "pick up the cube",
        "frames": [], "past_actions": [], "state": [],
    })

    assert response.status_code == 200, response.text
    assert response.json()["physical_actuation_allowed"] is False
    assert response.json()["safety_gate_status"] == "NOT_APPLIED"
    assert response.json()["field_validation_status"] == "NOT_ESTABLISHED"


def test_optional_pytorch_rejects_concurrent_inference_when_slot_is_busy(api, monkeypatch):
    from app.routers import torch_bridge

    class MustNotRunBridge:
        def invoke(self, operation, payload):
            raise AssertionError("a saturated inference slot must reject before model invocation")

    monkeypatch.setattr(torch_bridge, "_bridge", MustNotRunBridge())
    assert torch_bridge._inference_slots.acquire(blocking=False)
    try:
        response = api.post("torch/action", json={
            "instruction": "pick up the cube",
            "frames": [], "past_actions": [], "state": [],
        })
    finally:
        torch_bridge._inference_slots.release()

    assert response.status_code == 429
    assert response.headers["retry-after"] == "1"


@pytest.mark.parametrize("field,value", [("state", [float("nan")]),
                                           ("past_actions", [[float("inf")]])])
def test_optional_pytorch_request_rejects_non_finite_observation_values(field, value):
    from pydantic import ValidationError
    from app.routers.torch_bridge import TorchActionRequest

    payload = {
        "instruction": "pick up the cube",
        "frames": [], "past_actions": [[0.0]], "state": [0.0],
    }
    payload[field] = value

    with pytest.raises(ValidationError):
        TorchActionRequest.model_validate(payload)


@pytest.mark.parametrize("pixel", [(1.5, 2, 3), (-1, 2, 3), (1, 2, 256), (1, 2)])
def test_optional_pytorch_request_rejects_malformed_or_lossy_rgb_pixels(pixel):
    from pydantic import ValidationError
    from app.routers.torch_bridge import TorchActionRequest

    with pytest.raises(ValidationError):
        TorchActionRequest.model_validate({
            "instruction": "pick up the cube",
            "frames": [[[[*pixel]]]], "past_actions": [], "state": [],
        })


def test_worker_registry_rejects_remote_targets_without_an_operator_allowlist(api, monkeypatch):
    monkeypatch.delenv("WORLDOS_WORKER_ALLOWED_HOSTS", raising=False)
    response = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "untrusted", "adapter": "World_On_Rails_Sim", "revision": "r1",
        "endpoint": "http://169.254.169.254/latest/meta-data", "hardware": "edge",
        "operations": ["probe"],
    })
    assert response.status_code == 422
    assert "WORLDOS_WORKER_ALLOWED_HOSTS" in response.text


def test_worker_allowlist_is_exact_and_rejects_url_credentials(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.example.org")
    valid = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "allowed", "adapter": "World_On_Rails_Sim", "revision": "r1",
        "endpoint": "https://worker.example.org:8443/api/", "hardware": "edge",
        "operations": ["probe"],
    })
    assert valid.status_code == 200, valid.text
    assert valid.json()["endpoint"] == "https://worker.example.org:8443/api"
    subdomain = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "suffix", "adapter": "World_On_Rails_Sim", "revision": "r1",
        "endpoint": "https://other.worker.example.org", "hardware": "edge",
        "operations": ["probe"],
    })
    assert subdomain.status_code == 422
    credentials = api.post("workers/register", json={"protocol_version": 2,
        "worker_id": "creds", "adapter": "World_On_Rails_Sim", "revision": "r1",
        "endpoint": "https://user:secret@worker.example.org", "hardware": "edge",
        "operations": ["probe"],
    })
    assert credentials.status_code == 422


def test_production_worker_policy_requires_tls_and_deployment_token(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.example.org")
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", "operator-admin-secret")
    monkeypatch.delenv("WORLDOS_WORKER_AUTH_TOKENS", raising=False)
    base = {
        "worker_id": "secure-edge", "adapter": "World_On_Rails_Sim", "revision": "r1",
        "hardware": "edge", "operations": ["probe"],
    }
    insecure = api.post(
        "workers/register", json={"protocol_version": 2, **base, "endpoint": "http://worker.example.org"}
    )
    assert insecure.status_code == 422
    assert "HTTPS" in insecure.text

    missing_token = api.post(
        "workers/register",
        json={"protocol_version": 2, **base, "endpoint": "https://worker.example.org"},
        headers={"Authorization": "Bearer operator-admin-secret"},
    )
    assert missing_token.status_code == 422
    assert "deployment-managed token" in missing_token.text

    monkeypatch.setenv(
        "WORLDOS_WORKER_AUTH_TOKENS",
        '{"secure-edge":"high-entropy-test-token"}',
    )
    secure = api.post(
        "workers/register",
        json={"protocol_version": 2, **base, "endpoint": "https://worker.example.org"},
        headers={"Authorization": "Bearer operator-admin-secret"},
    )
    assert secure.status_code == 200, secure.text
    listed = api.get("workers").json()["registered"][0]
    assert listed["auth_configured"] is True
    assert "high-entropy-test-token" not in str(listed)

    heartbeat = {"ready": True, "queue_depth": 0, "latency_ms": 12}
    assert api.post("workers/secure-edge/heartbeat", json=heartbeat).status_code == 401
    wrong = api.post(
        "workers/secure-edge/heartbeat",
        json=heartbeat,
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert wrong.status_code == 401
    valid = api.post(
        "workers/secure-edge/heartbeat",
        json=heartbeat,
        headers={"Authorization": "Bearer high-entropy-test-token"},
    )
    assert valid.status_code == 200


def test_worker_registration_requires_operator_token_when_auth_is_required(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", "operator-admin-secret")
    monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", '{"secured":"worker-token"}')
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.example.org")
    request = {"protocol_version": 2,
        "worker_id": "secured", "adapter": "World_On_Rails_Sim", "revision": "r1",
        "endpoint": "https://worker.example.org", "hardware": "edge", "operations": ["probe"],
    }
    missing = api.post("workers/register", json=request)
    assert missing.status_code == 401
    wrong = api.post(
        "workers/register",
        json=request,
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert wrong.status_code == 401


@pytest.mark.parametrize("tokens", [
    '{"dup":"first","dup":"second"}',
    '{"dup":{"current":"first","current":"second"}}',
])
def test_worker_registration_rejects_duplicate_auth_token_json_keys(api, monkeypatch, tokens):
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", "operator-admin-secret")
    monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", tokens)
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.example.org")
    request = {"protocol_version": 2,
        "worker_id": "dup", "adapter": "World_On_Rails_Sim", "revision": "r1",
        "endpoint": "https://worker.example.org", "hardware": "edge", "operations": ["probe"],
    }
    response = api.post(
        "workers/register", json=request,
        headers={"Authorization": "Bearer operator-admin-secret"},
    )
    assert response.status_code == 503
    assert "credential configuration is invalid" in response.text


def test_production_worker_registry_enforces_auth_and_fails_closed_on_old_entries(api, monkeypatch):
    api_token = "a" * 32
    admin_token = "b" * 32
    worker_token = "c" * 32
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_API_AUTH", "false")
    monkeypatch.setenv("WORLDOS_API_TOKEN", api_token)
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "false")
    monkeypatch.setenv("WORLDOS_WORKER_ADMIN_TOKEN", admin_token)
    monkeypatch.setenv(
        "WORLDOS_WORKER_AUTH_TOKENS", json.dumps({"prod-edge": worker_token})
    )
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.example.org")

    request = {"protocol_version": 2,
        "worker_id": "prod-edge",
        "adapter": "external-edge",
        "revision": "r1",
        "endpoint": "https://worker.example.org",
        "hardware": "edge_gpu",
        "operations": ["probe"],
    }
    api_headers = {"Authorization": f"Bearer {api_token}"}
    missing_admin = api.post("workers/register", json=request, headers=api_headers)
    assert missing_admin.status_code == 401
    insecure = api.post(
        "workers/register",
        json={"protocol_version": 2, **request, "endpoint": "http://worker.example.org"},
        headers={
            **api_headers,
            "X-WorldOS-Worker-Admin-Token": f"Bearer {admin_token}",
        },
    )
    assert insecure.status_code == 422
    assert "HTTPS" in insecure.text
    registered = api.post(
        "workers/register", json=request,
        headers={
            **api_headers,
            "X-WorldOS-Worker-Admin-Token": f"Bearer {admin_token}",
        },
    )
    assert registered.status_code == 200, registered.text

    heartbeat = api.post(
        "workers/prod-edge/heartbeat",
        json={"ready": True, "latency_ms": 8},
        headers=api_headers,
    )
    assert heartbeat.status_code == 401

    heartbeat = api.post(
        "workers/prod-edge/heartbeat",
        json={"ready": True, "latency_ms": 8},
        headers={
            **api_headers,
            "X-WorldOS-Worker-Token": f"Bearer {worker_token}",
        },
    )
    assert heartbeat.status_code == 200

    # The previous credential remains valid only through its explicit overlap.
    rotated_worker_token = "d" * 32
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    monkeypatch.setenv(
        "WORLDOS_WORKER_AUTH_TOKENS",
        json.dumps({"prod-edge": {
            "current": rotated_worker_token,
            "previous": {"token": worker_token, "expires_at": expires_at},
        }}),
    )
    overlap_credential = api.post(
        "workers/prod-edge/heartbeat",
        json={"ready": True, "latency_ms": 8},
        headers={**api_headers, "X-WorldOS-Worker-Token": f"Bearer {worker_token}"},
    )
    assert overlap_credential.status_code == 200
    rotated_credential = api.post(
        "workers/prod-edge/heartbeat",
        json={"ready": True, "latency_ms": 8},
        headers={**api_headers, "X-WorldOS-Worker-Token": f"Bearer {rotated_worker_token}"},
    )
    assert rotated_credential.status_code == 200

    monkeypatch.setenv(
        "WORLDOS_WORKER_AUTH_TOKENS",
        json.dumps({"prod-edge": {
            "current": rotated_worker_token,
            "previous": {
                "token": worker_token,
                "expires_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
            },
        }}),
    )
    expired_credential = api.post(
        "workers/prod-edge/heartbeat",
        json={"ready": True, "latency_ms": 8},
        headers={**api_headers, "X-WorldOS-Worker-Token": f"Bearer {worker_token}"},
    )
    assert expired_credential.status_code == 401

    monkeypatch.setenv(
        "WORLDOS_WORKER_AUTH_TOKENS",
        json.dumps({"prod-edge": {
            "current": rotated_worker_token,
            "previous": {"token": worker_token, "expires_at": "2030-01-01T00:00:00"},
        }}),
    )
    malformed_expiry = api.post(
        "workers/prod-edge/heartbeat",
        json={"ready": True, "latency_ms": 8},
        headers={**api_headers, "X-WorldOS-Worker-Token": f"Bearer {rotated_worker_token}"},
    )
    assert malformed_expiry.status_code == 503

    monkeypatch.setenv(
        "WORLDOS_WORKER_AUTH_TOKENS",
        json.dumps({"prod-edge": {
            "current": rotated_worker_token,
            "previous": {
                "token": worker_token,
                "expires_at": (datetime.now(timezone.utc) + timedelta(hours=25)).isoformat(),
            },
        }}),
    )
    overlong_overlap = api.post(
        "workers/prod-edge/heartbeat",
        json={"ready": True, "latency_ms": 8},
        headers={**api_headers, "X-WorldOS-Worker-Token": f"Bearer {rotated_worker_token}"},
    )
    assert overlong_overlap.status_code == 503

    monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", "{}")
    route = api.post(
        "workers/route",
        json={"operation": "probe", "adapter": "external-edge", "hardware": "edge_gpu", "payload": {}},
        headers=api_headers,
    )
    assert route.status_code == 503


def test_existing_http_worker_is_quarantined_when_auth_policy_is_enabled(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.example.org")
    monkeypatch.setenv("WORLDOS_WORKER_AUTH_TOKENS", '{"legacy-edge":"worker-secret"}')
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "false")
    register = api.post(
        "workers/register",
        json={"protocol_version": 2,
            "worker_id": "legacy-edge",
            "adapter": "external-only",
            "revision": "r1",
            "endpoint": "http://worker.example.org",
            "hardware": "edge_gpu",
            "operations": ["probe"],
        },
    )
    assert register.status_code == 200, register.text
    heartbeat = api.post(
        "workers/legacy-edge/heartbeat",
        json={"ready": True},
    )
    assert heartbeat.status_code == 200

    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    listed = api.get("workers").json()["registered"][0]
    assert listed["endpoint_policy_ok"] is False
    assert listed["healthy"] is False
    blocked = api.post("workers/route", json={
        "adapter": "external-only", "revision": "r1", "hardware": "edge_gpu",
        "operation": "probe", "payload": {},
    })
    assert blocked.status_code == 503


def test_worker_tls_policy_accepts_loopback_for_local_development(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_TLS", "true")
    response = api.post(
        "workers/register",
        json={"protocol_version": 2,
            "worker_id": "local-dev",
            "adapter": "World_On_Rails_Sim",
            "revision": "r1",
            "endpoint": "http://127.0.0.1:8010",
            "hardware": "edge",
            "operations": ["probe"],
        },
    )
    assert response.status_code == 200, response.text


def test_tls_policy_can_be_required_without_auth_policy(api, monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "worker.example.org")
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_TLS", "true")
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "false")
    response = api.post(
        "workers/register",
        json={"protocol_version": 2,
            "worker_id": "tls-edge",
            "adapter": "World_On_Rails_Sim",
            "revision": "r1",
            "endpoint": "http://worker.example.org",
            "hardware": "edge",
            "operations": ["probe"],
        },
    )
    assert response.status_code == 422
    assert "HTTPS" in response.text

