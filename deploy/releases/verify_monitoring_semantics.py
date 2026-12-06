#!/usr/bin/env python3
"""Compare loaded monitoring projections with signed staged configuration bytes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any

DEPLOY_ROOT = Path(__file__).resolve().parents[1]
if str(DEPLOY_ROOT) not in sys.path:
    sys.path.insert(0, str(DEPLOY_ROOT))
from monitoring_semantics import (alertmanager_config_semantic_sha256, prometheus_config_semantic_sha256,
                                  source_rules_semantic_sha256)

MAX_REPORT_BYTES = 1024 * 1024
MAX_CONFIG_BYTES = 2 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CONFIGS = {
    "prometheus_config": ("prometheus_config_sha256", "prometheus", "/api/v1/status/config"),
    "alert_rules": ("alert_rules_sha256", "prometheus", "/api/v1/rules"),
    "alertmanager_config": ("alertmanager_config_sha256", "alertmanager", "/api/v2/status"),
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _json(path: Path, label: str, max_bytes: int = MAX_REPORT_BYTES) -> tuple[dict[str, Any], bytes]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
        raise ValueError(f"{label} must be a regular non-symlink file no larger than {max_bytes} bytes")
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(item)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} must be unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return value, raw


def _protected_config(path: Path, label: str) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0 or path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError(f"{label} must be a regular non-symlink file no larger than 2 MiB")
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode) or stat.S_IMODE(parent.st_mode) & 0o077:
        raise ValueError(f"{label} parent directory must be a real mode-0700 directory")
    if stat.S_IMODE(path.stat().st_mode) & 0o022 or not stat.S_IMODE(path.stat().st_mode) & 0o004:
        raise ValueError(f"{label} must be readable and not group/world-writable")
    return path.read_bytes()


def reconcile(attestation: dict[str, Any], collection: dict[str, Any],
              source_files: dict[str, Path], attestation_raw: bytes, collection_raw: bytes) -> dict[str, Any]:
    if (attestation.get("schema_version") != 1 or attestation.get("decision") != "PASS"
            or attestation.get("signature_verified") is not True
            or attestation.get("assertions_authenticated") is not False
            or attestation.get("config_files_verified") != 3):
        raise ValueError("monitoring attestation must be signature-verified PASS with all three configs")
    if (collection.get("schema_version") != 1 or collection.get("decision") != "PASS"
            or collection.get("runtime_identity") != "UNKNOWN"
            or collection.get("assertions_authenticated") is not False):
        raise ValueError("runtime collection must be PASS with runtime identity UNKNOWN")
    for field in ("deployment_ref", "source_commit", "image_digest"):
        if attestation.get(field) != collection.get("deployment", {}).get(field):
            raise ValueError(f"runtime collection {field} does not match the signed monitoring attestation")
    services = collection.get("services")
    if not isinstance(services, dict):
        raise ValueError("runtime collection report is missing service responses")
    result_components: dict[str, Any] = {}
    for component, (source_digest_field, service, path) in CONFIGS.items():
        raw = _protected_config(source_files[component], component)
        source_digest = hashlib.sha256(raw).hexdigest()
        if source_digest != attestation.get(source_digest_field):
            raise ValueError(f"staged {component} bytes do not match the signed monitoring attestation")
        entries = services.get(service)
        if not isinstance(entries, list):
            raise ValueError(f"runtime collection is missing {service} responses")
        matches = [item for item in entries if isinstance(item, dict) and item.get("path") == path]
        if len(matches) != 1:
            raise ValueError(f"runtime collection must contain exactly one {service} {path} response")
        loaded_semantic = matches[0].get("semantic_sha256")
        if not isinstance(loaded_semantic, str) or not SHA256_RE.fullmatch(loaded_semantic):
            raise ValueError(f"runtime collection is missing the semantic digest for {component}")
        if component == "alert_rules":
            source_semantic = source_rules_semantic_sha256(raw)
        elif component == "prometheus_config":
            source_semantic = prometheus_config_semantic_sha256(raw, component)
        else:
            source_semantic = alertmanager_config_semantic_sha256(raw, component)
        result_components[component] = {
            "source_bytes_sha256": source_digest,
            "source_semantic_sha256": source_semantic,
            "loaded_semantic_sha256": loaded_semantic,
            "semantic_match": source_semantic == loaded_semantic,
        }
        if source_semantic != loaded_semantic:
            raise ValueError(f"loaded {component} semantics do not match the signed staged config")
    return {
        "schema_version": 1, "decision": "PASS", "checks_valid": True,
        "deployment_ref": attestation["deployment_ref"],
        "source_commit": attestation["source_commit"], "image_digest": attestation["image_digest"],
        "monitoring_attestation_sha256": attestation["record_sha256"],
        "monitoring_attestation_report_sha256": hashlib.sha256(attestation_raw).hexdigest(),
        "runtime_collection_report_sha256": hashlib.sha256(collection_raw).hexdigest(),
        "tls_preflight_report_sha256": collection["tls_preflight_report_sha256"],
        "components": result_components, "components_reconciled": 3,
        "assertions_authenticated": False,
        "scope": "semantic normalization of signed staged YAML bytes and loaded API projections only; no raw config or API payload retained; signatures prove key possession only, and runtime origin, trust-root ownership, observer identity/qualification, and role authorization remain unauthenticated",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--monitoring-attestation-report", type=Path, required=True)
    parser.add_argument("--runtime-collection-report", type=Path, required=True)
    parser.add_argument("--prometheus-config", type=Path, required=True)
    parser.add_argument("--alert-rules", type=Path, required=True)
    parser.add_argument("--alertmanager-config", type=Path, required=True)
    parser.add_argument("--report-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        attestation, attestation_raw = _json(args.monitoring_attestation_report, "monitoring attestation report")
        collection, collection_raw = _json(args.runtime_collection_report, "runtime collection report")
        report = reconcile(attestation, collection, {
            "prometheus_config": args.prometheus_config,
            "alert_rules": args.alert_rules,
            "alertmanager_config": args.alertmanager_config,
        }, attestation_raw, collection_raw)
        raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        output = args.report_out
        if not output.is_absolute():
            raise ValueError("reconciliation report output must be an absolute path")
        parent = output.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode) or stat.S_IMODE(parent.st_mode) & 0o077:
            raise ValueError("reconciliation report output parent must be a real mode-0700 directory")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(output, flags, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        print(json.dumps({"decision": report["decision"], "report_sha256": hashlib.sha256(raw).hexdigest(),
                          "components_reconciled": report["components_reconciled"],
                          "assertions_authenticated": report["assertions_authenticated"]}, sort_keys=True))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: monitoring semantic reconciliation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
