#!/usr/bin/env python3
"""Collect bounded, redacted runtime observations from the private monitoring APIs."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import ssl
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEPLOY_ROOT = Path(__file__).resolve().parents[1]
if str(DEPLOY_ROOT) not in sys.path:
    sys.path.insert(0, str(DEPLOY_ROOT))
from monitoring_semantics import (alertmanager_config_semantic_sha256, loaded_rules_semantic_sha256,
                                  prometheus_config_semantic_sha256)

MAX_REPORT_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ENDPOINTS = {
    "prometheus": {"port": 9090, "paths": ("/api/v1/status/config", "/api/v1/rules", "/api/v1/status/runtimeinfo")},
    "alertmanager": {"port": 9093, "paths": ("/api/v2/status",)},
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _load_json(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} must be unambiguous UTF-8 JSON") from exc


def _protected_file(path: Path, label: str, *, private: bool = False) -> bytes:
    if not path.is_absolute():
        raise ValueError(f"{label} must be an absolute path")
    try:
        info, parent = path.lstat(), path.parent.lstat()
    except OSError as exc:
        raise ValueError(f"{label} must be a protected file") from exc
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise ValueError(f"{label} must be a regular non-symlink file")
    if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode):
        raise ValueError(f"{label} parent must be a real directory")
    if stat.S_IMODE(parent.st_mode) & 0o077:
        raise ValueError(f"{label} parent directory must have mode 0700 or stricter")
    if info.st_size <= 0 or info.st_size > MAX_REPORT_BYTES:
        raise ValueError(f"{label} must be non-empty and no larger than 1 MiB")
    if private:
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError(f"{label} must not be accessible by group or other users")
    elif stat.S_IMODE(info.st_mode) & 0o022 or not stat.S_IMODE(info.st_mode) & 0o004:
        raise ValueError(f"{label} must be readable and not group/world-writable")
    return path.read_bytes()


def _validate_preflight(report: Any, raw: bytes, server_ca: bytes, client_ca: bytes) -> dict[str, Any]:
    if (not isinstance(report, dict) or report.get("schema_version") != 2
            or report.get("decision") != "PASS" or report.get("runtime_identity") != "UNKNOWN"
            or report.get("assertions_authenticated") is not False):
        raise ValueError("TLS preflight must be schema v2 PASS with runtime identity UNKNOWN")
    if hashlib.sha256(server_ca).hexdigest() != report.get("server_ca_bundle_sha256"):
        raise ValueError("server CA bundle does not match the TLS preflight report")
    if hashlib.sha256(client_ca).hexdigest() != report.get("client_ca_bundle_sha256"):
        raise ValueError("client CA bundle does not match the TLS preflight report")
    services = report.get("services")
    if not isinstance(services, dict) or set(services) != set(ENDPOINTS):
        raise ValueError("TLS preflight report must contain Prometheus and Alertmanager services")
    for service in ENDPOINTS:
        item = services[service]
        if (not isinstance(item, dict) or item.get("server_name") != service
                or item.get("client_certificate_required") is not True
                or not isinstance(item.get("server_certificate_sha256"), str)
                or not SHA256_RE.fullmatch(item["server_certificate_sha256"])):
            raise ValueError(f"TLS preflight report is missing the reviewed {service} TLS identity")
    deployment = report.get("deployment")
    if (not isinstance(deployment, dict) or not isinstance(deployment.get("deployment_ref"), str)
            or not deployment["deployment_ref"].strip()
            or not isinstance(deployment.get("source_commit"), str)
            or not re.fullmatch(r"[0-9a-f]{40}", deployment["source_commit"])
            or not isinstance(deployment.get("image_digest"), str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", deployment["image_digest"])):
        raise ValueError("TLS preflight report is missing a valid deployment binding")
    return {"record_sha256": hashlib.sha256(raw).hexdigest(), "deployment": deployment,
            "services": services}


def _decode_response(service: str, path: str, status: int, raw: bytes) -> tuple[str | None, str | None]:
    if status != 200:
        raise ValueError(f"{service} {path} returned HTTP {status}")
    payload = _load_json(raw, f"{service} {path} response")
    if not isinstance(payload, dict):
        raise ValueError(f"{service} {path} response must be a JSON object")
    if service == "prometheus":
        if payload.get("status") != "success" or "data" not in payload:
            raise ValueError(f"Prometheus {path} response is not a successful API response")
        data = payload["data"]
        if path == "/api/v1/status/config":
            if not isinstance(data, dict) or not isinstance(data.get("yaml"), str) or not data["yaml"]:
                raise ValueError("Prometheus config response is missing the loaded YAML")
            return (hashlib.sha256(data["yaml"].encode("utf-8")).hexdigest(),
                    prometheus_config_semantic_sha256(data["yaml"].encode("utf-8"), "loaded Prometheus config"))
        if path == "/api/v1/rules":
            groups = data.get("groups") if isinstance(data, dict) else None
            if not isinstance(groups, list):
                raise ValueError("Prometheus rules response is missing loaded rule groups")
            projection = []
            stable_fields = ("type", "name", "query", "duration", "keepFiringFor", "labels", "annotations")
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("rules"), list):
                    raise ValueError("Prometheus rules response contains an invalid group")
                if any(not isinstance(rule, dict) for rule in group["rules"]):
                    raise ValueError("Prometheus rules response contains an invalid rule")
                projection.append({key: group[key] for key in ("name", "file", "interval", "limit") if key in group}
                                  | {"rules": [{key: rule[key] for key in stable_fields if key in rule}
                                               for rule in group["rules"]]})
            projection.sort(key=lambda group: (str(group.get("file", "")), str(group.get("name", ""))))
            canonical = json.dumps(projection, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            return (hashlib.sha256(canonical).hexdigest(), loaded_rules_semantic_sha256(groups))
        return (None, None)
    if path == "/api/v2/status":
        config = payload.get("config")
        if not isinstance(payload.get("versionInfo"), dict) or not isinstance(config, dict):
            raise ValueError("Alertmanager status response is missing versionInfo or loaded config")
        original = config.get("original")
        if not isinstance(original, str) or not original:
            raise ValueError("Alertmanager status response is missing loaded config bytes")
        raw_config = original.encode("utf-8")
        return (hashlib.sha256(raw_config).hexdigest(),
                alertmanager_config_semantic_sha256(raw_config, "loaded Alertmanager config"))
    return (None, None)


def _fetch(service: str, endpoint: str, context: ssl.SSLContext,
           expected_fingerprint: str) -> list[dict[str, Any]]:
    parsed = urlsplit(endpoint)
    expected_port = ENDPOINTS[service]["port"]
    if (parsed.scheme != "https" or parsed.hostname != service
            or parsed.port != expected_port or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError(f"{service} endpoint must be https://{service}:{expected_port} with no path or credentials")
    connection = http.client.HTTPSConnection(service, expected_port, context=context, timeout=10)
    results: list[dict[str, Any]] = []
    try:
        for path in ENDPOINTS[service]["paths"]:
            connection.connect()
            sock = connection.sock
            if sock is None:
                raise ValueError(f"{service} TLS connection did not provide a peer socket")
            peer = sock.getpeercert(binary_form=True)
            peer_sha256 = hashlib.sha256(peer).hexdigest()
            if peer_sha256 != expected_fingerprint:
                raise ValueError(f"{service} peer certificate does not match the TLS preflight report")
            connection.request("GET", path, headers={"Accept": "application/json"})
            response = connection.getresponse()
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError(f"{service} {path} response exceeds the 2 MiB collection limit")
            loaded_config_sha256, semantic_sha256 = _decode_response(service, path, response.status, raw)
            result = {"path": path, "http_status": response.status,
                      "response_bytes": len(raw), "response_sha256": hashlib.sha256(raw).hexdigest(),
                      "peer_certificate_sha256": peer_sha256}
            if loaded_config_sha256:
                result["loaded_config_sha256"] = loaded_config_sha256
                result["semantic_sha256"] = semantic_sha256
            results.append(result)
            connection.close()
    finally:
        connection.close()
    return results


def collect(*, tls_preflight_report: Path, server_ca_path: Path, client_ca_path: Path,
            client_cert_path: Path, client_key_path: Path, prometheus_url: str,
            alertmanager_url: str) -> dict[str, Any]:
    preflight_raw = _protected_file(tls_preflight_report, "TLS preflight report")
    server_ca = _protected_file(server_ca_path, "server CA bundle")
    client_ca = _protected_file(client_ca_path, "client CA bundle")
    client_cert = _protected_file(client_cert_path, "observer client certificate")
    client_key = _protected_file(client_key_path, "observer client private key", private=True)
    if not client_cert or not client_key:
        raise ValueError("observer client certificate and private key must be non-empty")
    preflight = _validate_preflight(_load_json(preflight_raw, "TLS preflight report"),
                                   preflight_raw, server_ca, client_ca)
    try:
        context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cadata=server_ca.decode("ascii"))
        context.load_cert_chain(certfile=str(client_cert_path), keyfile=str(client_key_path))
    except (OSError, ssl.SSLError, UnicodeDecodeError) as exc:
        raise ValueError("monitoring collector TLS identity or server CA is invalid") from exc
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    started = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    services = preflight["services"]
    observations = {
        "prometheus": _fetch("prometheus", prometheus_url, context,
                              services["prometheus"]["server_certificate_sha256"]),
        "alertmanager": _fetch("alertmanager", alertmanager_url, context,
                               services["alertmanager"]["server_certificate_sha256"]),
    }
    ended = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "schema_version": 1, "decision": "PASS", "checked_from_utc": started,
        "checked_until_utc": ended, "deployment": preflight["deployment"],
        "tls_preflight_report_sha256": preflight["record_sha256"],
        "services": observations, "runtime_identity": "UNKNOWN",
        "assertions_authenticated": False,
        "scope": "bounded HTTPS API reachability, reviewed TLS peer certificate match, response status/schema, response digests, and ephemeral hashes of loaded config/rule projections; raw API bodies are not retained; trust-root ownership, observer identity/qualification, process origin, and continuous runtime state are not authenticated",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tls-preflight-report", type=Path, required=True)
    parser.add_argument("--server-ca-bundle", type=Path, required=True)
    parser.add_argument("--client-ca-bundle", type=Path, required=True)
    parser.add_argument("--client-cert", type=Path, required=True)
    parser.add_argument("--client-key", type=Path, required=True)
    parser.add_argument("--prometheus-url", default="https://prometheus:9090")
    parser.add_argument("--alertmanager-url", default="https://alertmanager:9093")
    parser.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = collect(tls_preflight_report=args.tls_preflight_report,
                         server_ca_path=args.server_ca_bundle, client_ca_path=args.client_ca_bundle,
                         client_cert_path=args.client_cert, client_key_path=args.client_key,
                         prometheus_url=args.prometheus_url, alertmanager_url=args.alertmanager_url)
        raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        if not args.report_out.is_absolute():
            raise ValueError("runtime monitoring report output must be an absolute path")
        try:
            parent_info = args.report_out.parent.lstat()
        except OSError as exc:
            raise ValueError("runtime monitoring report output parent must be a protected directory") from exc
        if (not stat.S_ISDIR(parent_info.st_mode) or stat.S_ISLNK(parent_info.st_mode)
                or stat.S_IMODE(parent_info.st_mode) & 0o077):
            raise ValueError("runtime monitoring report output parent must be a real mode-0700 directory")
        if args.report_out.exists() or args.report_out.is_symlink():
            raise ValueError("runtime monitoring report output already exists")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(args.report_out, flags, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        print(json.dumps({"decision": report["decision"], "report_sha256": hashlib.sha256(raw).hexdigest(),
                          "runtime_identity": report["runtime_identity"],
                          "assertions_authenticated": report["assertions_authenticated"]}, sort_keys=True))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: runtime monitoring collection failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
