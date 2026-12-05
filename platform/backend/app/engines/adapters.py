"""Capability dispatch for local kernels and operator-configured external workers."""

import json
import os
import secrets
import ssl
from time import monotonic
from typing import Literal, Protocol
import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, FiniteFloat

from .cosmo_wam_adapter import CosmoSmallWAMAdapter
from .counterfactual_3d import rollout
from .truthbench_runner import PROFILES, probe
from ..request_limits import MODEL_INFERENCE_BODY_LIMIT_BYTES
from .worker_url_policy import normalize_worker_endpoint

Operation = Literal["rollout", "action", "probe"]
MAX_WORKER_RESPONSE_JSON_DEPTH = 64
MAX_WORKER_RESPONSE_JSON_NODES = 100_000


def _worker_tls_context(url: str) -> ssl.SSLContext | bool:
    """Build outbound worker TLS trust and optional client identity from mounted files."""
    ca_file = os.getenv("WORLDOS_WORKER_TLS_CA_FILE") or None
    client_cert_file = os.getenv("WORLDOS_WORKER_TLS_CLIENT_CERT_FILE") or None
    client_key_file = os.getenv("WORLDOS_WORKER_TLS_CLIENT_KEY_FILE") or None
    if bool(client_cert_file) != bool(client_key_file):
        raise ValueError("Worker TLS client certificate and key must be configured together")
    if (ca_file or client_cert_file or client_key_file) and not url.lower().startswith("https://"):
        raise ValueError("Worker TLS files require an HTTPS endpoint")
    if not (ca_file or client_cert_file):
        return True
    try:
        context = ssl.create_default_context(cafile=ca_file)
        if client_cert_file and client_key_file:
            context.load_cert_chain(certfile=client_cert_file, keyfile=client_key_file)
    except (OSError, ssl.SSLError) as exc:
        raise ValueError("Worker TLS trust or client identity files are invalid") from exc
    return context


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Worker response contains duplicate JSON key: {key}")
        result[key] = value
    return result


class BaseWorldModelAdapter(Protocol):
    name: str
    revision: str
    operations: frozenset[str]

    def invoke(self, operation: Operation, payload: dict) -> dict: ...


class LocalAdapter:
    revision = "zero-gpu-v1"

    def __init__(self, name):
        self.name = name
        self.operations = frozenset(
            ("probe", "rollout", "action") if name == "Hybrid_3D_WAM" else ("probe",)
        )

    def invoke(self, operation, payload):
        if operation == "rollout":
            return rollout(payload)
        if operation == "probe":
            return probe(self.name, payload)
        observed = payload["observed_position"]
        target = payload["target_position"]
        action = (
            0.85 * (target - observed)
            if payload["mode"] == "nominal_vla"
            else (target - 0.80 * observed) / max(0.2, payload["estimated_gain"])
        )
        return {
            "action": action,
            "latency_ms": {
                "fast_direct_wam": 182.4,
                "slow_imagine_wam": 810.0,
                "nominal_vla": 95.0,
            }[payload["mode"]],
        }


class HTTPAdapter:
    def __init__(self, name, revision, operations, url, bearer_token=None):
        url = normalize_worker_endpoint(url)
        tls_verify = _worker_tls_context(url)
        self.name, self.revision, self.operations, self.url = (
            name,
            revision,
            frozenset(operations),
            url,
        )
        self.bearer_token = bearer_token
        self.tls_verify = tls_verify

    def invoke(self, operation, payload):
        timeout_seconds = 0.18 if operation == "action" else 10
        deadline = monotonic() + timeout_seconds
        request_id = secrets.token_hex(16)

        def enforce_deadline():
            if monotonic() >= deadline:
                raise httpx.ReadTimeout("Worker response exceeded its total time budget")

        headers = (
            {"Authorization": f"Bearer {self.bearer_token}"}
            if self.bearer_token
            else None
        )
        headers = {**(headers or {}), "Accept-Encoding": "identity"}
        tls_options = (
            {"verify": self.tls_verify}
            if isinstance(self.tls_verify, ssl.SSLContext)
            else {}
        )
        with httpx.stream(
            "POST",
            self.url,
            json={
                "version": 2,
                "request_id": request_id,
                "revision": self.revision,
                "operation": operation,
                "payload": payload,
            },
            headers=headers,
            timeout=timeout_seconds,
            **tls_options,
        ) as response:
            enforce_deadline()
            response.raise_for_status()
            content_encoding = response.headers.get("content-encoding", "identity").lower()
            if content_encoding not in {"", "identity"}:
                raise ValueError("Worker responses must not use content encoding")
            content_length = response.headers.get("content-length")
            if content_length is not None:
                if not content_length.isascii() or not content_length.isdecimal():
                    raise ValueError("Worker response has an invalid Content-Length")
                declared_length = int(content_length)
                if declared_length > MODEL_INFERENCE_BODY_LIMIT_BYTES:
                    raise ValueError("Worker response exceeds the 16 MiB body limit")
            body = bytearray()
            for chunk in response.iter_bytes():
                enforce_deadline()
                if len(body) + len(chunk) > MODEL_INFERENCE_BODY_LIMIT_BYTES:
                    raise ValueError("Worker response exceeds the 16 MiB body limit")
                body.extend(chunk)
            enforce_deadline()
        def reject_non_finite_json_constant(value):
            raise ValueError(f"Worker response contains invalid JSON constant: {value}")

        try:
            envelope = json.loads(
                body,
                object_pairs_hook=_unique_json_object,
                parse_constant=reject_non_finite_json_constant,
            )
        except (RecursionError, UnicodeDecodeError) as exc:
            raise ValueError("Worker response contains invalid JSON") from exc
        enforce_deadline()
        if (not isinstance(envelope, dict) or not isinstance(envelope.get("result"), dict)
                or envelope.get("version") != 2):
            raise ValueError("Worker response envelope is invalid")
        stack = [(iter((envelope,)), 0)]
        visited_nodes = 0
        while stack:
            values, depth = stack[-1]
            try:
                value = next(values)
            except StopIteration:
                stack.pop()
                continue
            visited_nodes += 1
            if visited_nodes > MAX_WORKER_RESPONSE_JSON_NODES:
                raise ValueError("Worker response JSON contains too many values")
            if isinstance(value, (dict, list)):
                if depth >= MAX_WORKER_RESPONSE_JSON_DEPTH:
                    raise ValueError("Worker response JSON is nested too deeply")
                children = value.values() if isinstance(value, dict) else value
                stack.append((iter(children), depth + 1))
        if envelope.get("request_id") != request_id:
            raise ValueError("Worker request ID mismatch")
        if envelope.get("revision") != self.revision:
            raise ValueError("Worker revision mismatch")
        return envelope["result"]


def registry():
    result = {name: LocalAdapter(name) for name in PROFILES}
    result["Cosmo_Small_WAM"] = CosmoSmallWAMAdapter(
        "Cosmo_Small_WAM", use_dino=True, ddim_steps=10
    )
    result["Cosmo_Small_WAM_NoDINO"] = CosmoSmallWAMAdapter(
        "Cosmo_Small_WAM_NoDINO", use_dino=False, ddim_steps=10
    )
    for config in json.loads(os.getenv("WORLDOS_ADAPTERS", "[]")):
        worker = HTTPAdapter(**config)
        if worker.name in result or not worker.operations <= {
            "rollout",
            "probe",
        }:
            raise ValueError("Remote HTTP adapters support only probe and rollout operations")
        result[worker.name] = worker
    return result


class ActionOutput(BaseModel):
    action: FiniteFloat
    latency_ms: FiniteFloat = Field(ge=0)


class ProbeOutput(BaseModel):
    observations: list[FiniteFloat] = Field(min_length=1, max_length=10000)
    visual_proxy: FiniteFloat = Field(ge=0, le=100)


class Frame(BaseModel):
    frame_idx: int
    yaw_deg: FiniteFloat
    points_2d_unanchored: list[tuple[FiniteFloat, FiniteFloat]]
    points_3d_projected: list[tuple[FiniteFloat, FiniteFloat]]


class RolloutOutput(BaseModel):
    status: Literal["completed"]
    frames: list[Frame] = Field(min_length=2, max_length=91)
    metrics: dict[str, FiniteFloat]
    stress_case: dict
    points: list[tuple[FiniteFloat, FiniteFloat, FiniteFloat]]
    drift_curve: list[dict[str, FiniteFloat]]
    forcing_mode: str


def dispatch(reg, name, operation, payload):
    worker = reg.get(name)
    if not worker or operation not in worker.operations:
        raise HTTPException(422, f"Adapter {name} does not provide {operation}")
    if operation == "action" and isinstance(worker, HTTPAdapter):
        raise HTTPException(
            503,
            "Network adapters cannot select actions; use an in-process adapter.",
        )
    try:
        raw = worker.invoke(operation, payload)
        if operation == "rollout":
            for key in (
                "2d_rollout_loop_closure_px",
                "3d_persistent_loop_closure_px",
                "error_reduction_factor",
                "selected_horizon_drift",
            ):
                if key not in raw["metrics"]:
                    raise ValueError("Missing rollout metric")
            if len(raw["frames"]) != payload["n_frames"] + 1:
                raise ValueError("Worker returned an incomplete orbit")
        schema = {
            "action": ActionOutput,
            "probe": ProbeOutput,
            "rollout": RolloutOutput,
        }[operation]
        return schema.model_validate(raw).model_dump(mode="json"), worker.revision
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            502 if isinstance(worker, HTTPAdapter) else 422,
            "Adapter rejected the operation",
        ) from exc
