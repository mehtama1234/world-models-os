"""End-to-end tests for the standalone CosmoSmallWAMAdapter HTTPAdapter edge worker."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.engines import adapters
from app.engines.adapters import (
    HTTPAdapter,
    ProbeOutput,
    RolloutOutput,
    dispatch,
)
from app.engines.cosmo_wam_adapter import CosmoSmallWAMAdapter
from app.engines.truthbench_runner import COMMANDS
from app.request_limits import MODEL_INFERENCE_BODY_LIMIT_BYTES
from app.workers.cosmo_http_worker import create_worker_app

REQUEST_ID = "a" * 32


class EchoProbeAdapter:
    name = "EchoProbe"
    revision = "echo-r1"
    operations = frozenset({"action", "probe", "rollout"})
    checkpoint_loaded = False

    def __init__(self):
        self.calls = []

    def has_local_checkpoint(self):
        return False

    def invoke(self, operation, payload):
        self.calls.append((operation, payload))
        return {"operation": operation, "payload": payload}


def _wire_httpx_to_worker(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    """Route streaming HTTPAdapter requests through TestClient with real serialization."""

    @contextmanager
    def _fake_stream(method: str, url: str, *, json: dict | None = None,
                     timeout: float | None = None, **kwargs):
        path = httpx.URL(url).path
        response = client.post(path, json=json, headers=kwargs.get("headers"))
        # Starlette can use a different HTTPX implementation than the worker
        # adapter. Re-wrap the in-memory response with the adapter's HTTPX type.
        yield httpx.Response(
            response.status_code,
            headers=response.headers,
            content=response.content,
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(adapters.httpx, "stream", _fake_stream)


def test_worker_health_and_env_configuration(tmp_path, monkeypatch):
    default_app = create_worker_app(CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10))
    with TestClient(default_app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body == {
            "status": "ok",
            "protocol_version": 2,
            "name": "Cosmo_Small_WAM",
            "revision": "cosmo-small-wam-52m-dino-ddim10",
            "operations": ["probe", "rollout"],
            "checkpoint_present": False,
            "checkpoint_loaded": False,
        }

    # Verify optional env vars COSMO_USE_DINO, COSMO_DDIM_STEPS, COSMO_CHECKPOINT_DIR
    (tmp_path / "wam.pt").write_bytes(b"weights")
    (tmp_path / "vae.pt").write_bytes(b"weights")
    monkeypatch.setenv("COSMO_USE_DINO", "false")
    monkeypatch.setenv("COSMO_DDIM_STEPS", "6")
    monkeypatch.setenv("COSMO_CHECKPOINT_DIR", str(tmp_path))

    env_app = create_worker_app()
    with TestClient(env_app) as client:
        body = client.get("/health").raise_for_status().json()
        assert body["status"] == "ok"
        assert body["name"] == "Cosmo_Small_WAM_NoDINO"
        assert body["revision"] == "cosmo-small-wam-52m-vae-ddim6"
        assert body["operations"] == ["probe", "rollout"]
        assert body["checkpoint_present"] is True
        assert body["checkpoint_loaded"] is False


def test_worker_bounds_invoke_body_and_concurrency():
    adapter = CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10)
    worker_app = create_worker_app(adapter)
    with TestClient(worker_app) as client:
        oversized = client.post(
            "/invoke",
            content=b" " * (MODEL_INFERENCE_BODY_LIMIT_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )
        assert oversized.status_code == 413

        assert worker_app.state.invoke_slots.acquire(blocking=False)
        try:
            busy = client.post("/invoke", json={
                "version": 2,
                    "request_id": REQUEST_ID,
                "revision": adapter.revision,
                "operation": "probe",
                "payload": {},
            })
        finally:
            worker_app.state.invoke_slots.release()
        assert busy.status_code == 429
        assert busy.headers["retry-after"] == "1"


def test_http_worker_end_to_end_dispatch_all_operations(monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "cosmo-edge.local")
    adapter = CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10)
    worker_app = create_worker_app(adapter)

    with TestClient(worker_app) as client:
        _wire_httpx_to_worker(monkeypatch, client)

        http_adapter = HTTPAdapter(
            name="Cosmo_Edge_HTTP",
            revision=adapter.revision,
            operations=("action", "rollout", "probe"),
            url="http://cosmo-edge.local/invoke",
        )
        reg = {http_adapter.name: http_adapter}

        # Action selection must never invoke a network adapter. The shared
        # dispatch path enforces this beyond the /workers/route gateway.
        action_payload = {
            "observed_position": 0.25,
            "target_position": 1.0,
            "estimated_gain": 1.0,
            "mode": "fast_direct_wam",
        }
        with pytest.raises(HTTPException) as blocked_action:
            dispatch(reg, "Cosmo_Edge_HTTP", "action", action_payload)
        assert blocked_action.value.status_code == 503

        # 2. rollout
        rollout_payload = {
            "seed": 42,
            "n_points": 20,
            "n_frames": 60,
            "yaw_deg": 360.0,
            "noise_2d_px": 1.2,
            "noise_3d_m": 0.01,
            "horizon_steps": 50,
            "forcing_mode": "self_forcing",
            "stress": 0.5,
            "friction": 1.0,
        }
        rollout_res, rollout_rev = dispatch(reg, "Cosmo_Edge_HTTP", "rollout", rollout_payload)
        parsed_rollout = RolloutOutput.model_validate(rollout_res)
        assert rollout_rev == adapter.revision
        assert parsed_rollout.status == "completed"
        assert len(parsed_rollout.frames) == 61
        assert parsed_rollout.metrics["cosmo_reanchor_required"] == 1.0
        assert 0.0 < parsed_rollout.metrics["cosmo_horizon_confidence"] < 0.5

        # 3. probe
        probe_payload = {
            "axis": "closed_loop_utility",
            "command": COMMANDS["closed_loop_utility"],
        }
        probe_res, probe_rev = dispatch(reg, "Cosmo_Edge_HTTP", "probe", probe_payload)
        parsed_probe = ProbeOutput.model_validate(probe_res)
        assert probe_rev == adapter.revision
        assert parsed_probe.visual_proxy == 76.0
        assert len(parsed_probe.observations) == 100
        assert sum(1 for x in parsed_probe.observations if x == 1) == 81


def test_http_adapter_registry_rejects_remote_action_capability(monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "cosmo-edge.local")
    monkeypatch.setenv("WORLDOS_ADAPTERS", (
        '[{"name":"remote-action","revision":"r1","operations":["action"],'
        '"url":"https://cosmo-edge.local/invoke"}]'
    ))

    with pytest.raises(ValueError, match="only probe and rollout"):
        adapters.registry()


def test_http_adapter_stops_reading_oversized_worker_response(monkeypatch):
    class OversizedResponse:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            for _ in range(MODEL_INFERENCE_BODY_LIMIT_BYTES // (1024 * 1024) + 1):
                yield b"x" * (1024 * 1024)

    @contextmanager
    def fake_stream(*args, **kwargs):
        yield OversizedResponse()

    monkeypatch.setattr(adapters.httpx, "stream", fake_stream)
    worker = HTTPAdapter(
        name="bounded-worker-response", revision="r1", operations=("action",),
        url="http://127.0.0.1:8010/invoke",
    )

    with pytest.raises(ValueError, match="Worker response exceeds the 16 MiB body limit"):
        worker.invoke("action", {})


def test_http_adapter_rejects_oversized_declared_response_before_reading(monkeypatch):
    class DeclaredOversizedResponse:
        status_code = 200
        headers = {
            "content-length": str(MODEL_INFERENCE_BODY_LIMIT_BYTES + 1),
        }

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            raise AssertionError("an oversized declared response must not be read")

    @contextmanager
    def fake_stream(*args, **kwargs):
        yield DeclaredOversizedResponse()

    monkeypatch.setattr(adapters.httpx, "stream", fake_stream)
    worker = HTTPAdapter(
        name="declared-oversized-worker-response", revision="r1", operations=("action",),
        url="http://127.0.0.1:8010/invoke",
    )

    with pytest.raises(ValueError, match="Worker response exceeds the 16 MiB body limit"):
        worker.invoke("action", {})


def test_http_adapter_stops_slow_drip_worker_response_at_total_deadline(monkeypatch):
    class SlowDripResponse:
        status_code = 200
        headers = {}
        chunks_read = 0

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            self.chunks_read += 1
            yield b'{"version":2,"request_id":"' + REQUEST_ID.encode() + b'","revision":"r1","result":{}}'
            self.chunks_read += 1
            yield b" "

    response = SlowDripResponse()

    @contextmanager
    def fake_stream(*args, **kwargs):
        yield response

    times = iter((0.0, 1.0, 10.1))
    monkeypatch.setattr(adapters, "monotonic", lambda: next(times))
    monkeypatch.setattr(adapters.httpx, "stream", fake_stream)
    worker = HTTPAdapter(
        name="slow-drip-worker", revision="r1", operations=("rollout",),
        url="http://127.0.0.1:8010/invoke",
    )

    with pytest.raises(httpx.ReadTimeout, match="total time budget"):
        worker.invoke("rollout", {})
    assert response.chunks_read == 1


@pytest.mark.parametrize("body", [
    b'{"version":2,"request_id":"' + REQUEST_ID.encode() + b'","revision":"r1","result":NaN}',
    b'{"version":2,"request_id":"' + REQUEST_ID.encode() + b'","revision":"r1","revision":"r1","result":{}}',
    b'{"version":2,"request_id":"' + REQUEST_ID.encode() + b'","revision":"r1","result":{"key":1,"key":2}}',
    b'{"version":2,"request_id":"' + REQUEST_ID.encode() + b'","revision":"r1","result":{"nested":' + b"[" * 100 + b"0" + b"]" * 100 + b"}}",
    b'{"version":2,"request_id":"' + REQUEST_ID.encode() + b'","revision":"r1","result":"\xff"}',
])
def test_http_adapter_rejects_invalid_or_excessively_nested_worker_json(monkeypatch, body):
    class InvalidJsonResponse:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            yield body

    @contextmanager
    def fake_stream(*args, **kwargs):
        yield InvalidJsonResponse()

    monkeypatch.setattr(adapters.httpx, "stream", fake_stream)
    worker = HTTPAdapter(
        name="invalid-json-worker", revision="r1", operations=("rollout",),
        url="http://127.0.0.1:8010/invoke",
    )

    with pytest.raises(ValueError, match="invalid JSON|nested too deeply|duplicate JSON key"):
        worker.invoke("rollout", {})


@pytest.mark.parametrize("content_length", ["-1", "+10", "1.5"])
def test_http_adapter_rejects_invalid_declared_response_length(monkeypatch, content_length):
    class InvalidLengthResponse:
        status_code = 200
        headers = {"content-length": content_length}

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            raise AssertionError("an invalid declared length must not be read")

    @contextmanager
    def fake_stream(*args, **kwargs):
        yield InvalidLengthResponse()

    monkeypatch.setattr(adapters.httpx, "stream", fake_stream)
    worker = HTTPAdapter(
        name="invalid-length-worker-response", revision="r1", operations=("action",),
        url="http://127.0.0.1:8010/invoke",
    )

    with pytest.raises(ValueError, match="invalid Content-Length"):
        worker.invoke("action", {})


def test_http_adapter_rejects_compressed_worker_responses(monkeypatch):
    class EncodedResponse:
        status_code = 200
        headers = {"content-encoding": "gzip"}

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            raise AssertionError("encoded responses must be rejected before decompression")
            yield b""

    @contextmanager
    def fake_stream(*args, **kwargs):
        yield EncodedResponse()

    monkeypatch.setattr(adapters.httpx, "stream", fake_stream)
    worker = HTTPAdapter(
        name="encoded-worker-response", revision="r1", operations=("action",),
        url="http://127.0.0.1:8010/invoke",
    )

    with pytest.raises(ValueError, match="must not use content encoding"):
        worker.invoke("action", {})


def test_http_worker_bearer_authentication_and_adapter_forwarding(monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "cosmo-edge.local")
    adapter = EchoProbeAdapter()
    worker_app = create_worker_app(adapter, bearer_token="test-secret")
    with TestClient(worker_app) as client:
        body = {
            "version": 2, "request_id": REQUEST_ID, "revision": adapter.revision, "operation": "probe",
            "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
        }
        unauthenticated = client.post("/invoke", json=body)
        assert unauthenticated.status_code == 401
        assert unauthenticated.headers["www-authenticate"] == "Bearer"
        rejected = client.post(
            "/invoke", json=body, headers={"Authorization": "Bearer wrong-secret"}
        )
        assert rejected.status_code == 401

        _wire_httpx_to_worker(monkeypatch, client)
        http_adapter = HTTPAdapter(
            name="Cosmo_Edge_HTTP", revision=adapter.revision,
            operations=("probe",), url="http://cosmo-edge.local/invoke",
            bearer_token="test-secret",
        )
        result = http_adapter.invoke("probe", body["payload"])
        assert result == {"operation": "probe", "payload": body["payload"]}
        echoed = client.post(
            "/invoke", json=body, headers={"Authorization": "Bearer test-secret"}
        )
        assert echoed.status_code == 200
        assert echoed.json()["request_id"] == REQUEST_ID


def test_http_adapter_v2_rejects_a_response_for_another_request(monkeypatch):
    captured = {}

    @contextmanager
    def stale_response(method, url, *, json, **kwargs):
        captured.update(json)
        yield httpx.Response(
            200, request=httpx.Request(method, url),
            json={"version": 2, "request_id": "f" * 32, "revision": "r1", "result": {}},
        )

    monkeypatch.setattr(adapters.httpx, "stream", stale_response)
    worker = HTTPAdapter("correlated-worker", "r1", ("probe",), "http://127.0.0.1:8010/invoke")
    with pytest.raises(ValueError, match="Worker request ID mismatch"):
        worker.invoke("probe", {})
    assert captured["version"] == 2
    assert len(captured["request_id"]) == 32
    assert all(char in "0123456789abcdef" for char in captured["request_id"])


def test_standalone_worker_rejects_remote_action_before_adapter_invocation():
    adapter = EchoProbeAdapter()
    worker_app = create_worker_app(adapter)
    with TestClient(worker_app) as client:
        response = client.post("/invoke", json={
            "version": 2,
            "request_id": REQUEST_ID,
            "revision": adapter.revision,
            "operation": "action",
            "payload": {"command": "MOVE_FWD"},
        })
    assert response.status_code == 422
    assert adapter.calls == []


def test_worker_app_fails_startup_when_auth_is_required_without_token(monkeypatch):
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "true")
    monkeypatch.delenv("COSMO_WORKER_TOKEN", raising=False)
    with pytest.raises(ValueError, match="COSMO_WORKER_TOKEN is required"):
        create_worker_app(CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10))


def test_production_worker_requires_strong_token_and_authenticates_invocations(monkeypatch):
    adapter = EchoProbeAdapter()
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "production")
    monkeypatch.setenv("WORLDOS_REQUIRE_WORKER_AUTH", "false")
    monkeypatch.delenv("COSMO_WORKER_TOKEN", raising=False)
    with pytest.raises(ValueError, match="COSMO_WORKER_TOKEN is required"):
        create_worker_app(adapter)

    monkeypatch.setenv("COSMO_WORKER_TOKEN", "short-token")
    with pytest.raises(ValueError, match="at least 32 ASCII characters"):
        create_worker_app(adapter)

    token = "w" * 32
    worker_app = create_worker_app(adapter, bearer_token=token)
    body = {
        "version": 2,
        "request_id": REQUEST_ID,
        "revision": adapter.revision,
        "operation": "probe",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    }
    with TestClient(worker_app) as client:
        assert client.post("/invoke", json=body).status_code == 401
        authorized = client.post(
            "/invoke", json=body, headers={"Authorization": f"Bearer {token}"}
        )
        assert authorized.status_code == 200, authorized.text


def test_worker_accepts_previous_token_only_until_explicit_expiry(monkeypatch):
    monkeypatch.setenv("WORLDOS_ENVIRONMENT", "test")
    adapter = EchoProbeAdapter()
    body = {
        "version": 2,
        "request_id": REQUEST_ID,
        "revision": adapter.revision,
        "operation": "probe",
        "payload": {"axis": "control_purity", "command": "MOVE_FWD"},
    }
    future_expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    monkeypatch.setenv("COSMO_WORKER_TOKEN", "new-current-token")
    monkeypatch.setenv("COSMO_WORKER_PREVIOUS_TOKEN", "old-overlap-token")
    monkeypatch.setenv("COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT", future_expiry)
    overlap_worker = create_worker_app(adapter)
    with TestClient(overlap_worker) as client:
        old_during_overlap = client.post(
            "/invoke", json=body,
            headers={"Authorization": "Bearer old-overlap-token"},
        )
        new_during_overlap = client.post(
            "/invoke", json=body,
            headers={"Authorization": "Bearer new-current-token"},
        )
        assert old_during_overlap.status_code == 200
        assert new_during_overlap.status_code == 200

    expired_worker = create_worker_app(
        adapter,
        bearer_token="new-current-token",
        previous_bearer_token="old-overlap-token",
        previous_token_expires_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
    )
    with TestClient(expired_worker) as client:
        old_after_expiry = client.post(
            "/invoke", json=body,
            headers={"Authorization": "Bearer old-overlap-token"},
        )
        new_after_expiry = client.post(
            "/invoke", json=body,
            headers={"Authorization": "Bearer new-current-token"},
        )
        assert old_after_expiry.status_code == 401
        assert new_after_expiry.status_code == 200

    with pytest.raises(ValueError, match="overlap cannot exceed 24 hours"):
        create_worker_app(
            adapter,
            bearer_token="new-current-token",
            previous_bearer_token="old-overlap-token",
            previous_token_expires_at=(
                datetime.now(timezone.utc) + timedelta(hours=25)
            ).isoformat(),
        )


def test_http_worker_revision_mismatch_returns_409_and_dispatch_blocks_remote_action(monkeypatch):
    monkeypatch.setenv("WORLDOS_WORKER_ALLOWED_HOSTS", "cosmo-edge.local")
    adapter = CosmoSmallWAMAdapter(use_dino=True, ddim_steps=10)
    worker_app = create_worker_app(adapter)

    with TestClient(worker_app) as client:
        # Direct HTTP call with wrong revision returns 409 Conflict
        direct_resp = client.post(
            "/invoke",
            json={
                "version": 2,
                "request_id": REQUEST_ID,
                "revision": "cosmo-small-wam-52m-vae-ddim3",
                "operation": "rollout",
                "payload": {
                    "observed_position": 0.0,
                    "target_position": 1.0,
                    "estimated_gain": 1.0,
                    "mode": "fast_direct_wam",
                },
            },
        )
        assert direct_resp.status_code == 409

        # Invalid operation returns 422
        invalid_op_resp = client.post(
            "/invoke",
            json={
                "version": 2,
                "request_id": REQUEST_ID,
                "revision": adapter.revision,
                "operation": "teleport",
                "payload": {},
            },
        )
        assert invalid_op_resp.status_code == 422

        # Invalid envelope version returns 422
        legacy_v1_resp = client.post(
            "/invoke",
            json={
                "version": 1,
                "request_id": REQUEST_ID,
                "revision": adapter.revision,
                "operation": "rollout",
                "payload": {},
            },
        )
        assert legacy_v1_resp.status_code == 422

        invalid_ver_resp = client.post(
            "/invoke",
            json={
                "version": 3,
                "request_id": REQUEST_ID,
                "revision": adapter.revision,
                "operation": "rollout",
                "payload": {},
            },
        )
        assert invalid_ver_resp.status_code == 422

        # Shared dispatch blocks action selection before contacting the worker.
        _wire_httpx_to_worker(monkeypatch, client)
        stale_adapter = HTTPAdapter(
            name="Cosmo_Edge_Stale",
            revision="cosmo-small-wam-52m-vae-ddim3",
            operations=("action",),
            url="http://cosmo-edge.local/invoke",
        )
        reg = {stale_adapter.name: stale_adapter}
        with pytest.raises(HTTPException) as exc_info:
            dispatch(
                reg,
                "Cosmo_Edge_Stale",
                "action",
                {
                    "observed_position": 0.0,
                    "target_position": 1.0,
                    "estimated_gain": 1.0,
                    "mode": "fast_direct_wam",
                },
            )
        assert exc_info.value.status_code == 503
        assert "cannot select actions" in exc_info.value.detail
