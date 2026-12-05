#!/usr/bin/env python3
"""Verify the structure and run bindings of synthetic telemetry restore evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


SCOPE = "disposable pinned Prometheus image; synthetic metric only"
METRIC_VALUE = "913.5"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
GIT_OBJECT_ID = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
IMAGE_PIN = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")
MAX_REPORT_BYTES = 64 * 1024


class ReportError(ValueError):
    """The report is incomplete, malformed, or bound to a different run."""


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ReportError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def verify_report(
    report_path: Path,
    *,
    test_script_path: Path,
    source_commit: str,
    repository: str,
    run_id: str,
    run_attempt: str,
    server_url: str,
) -> dict[str, Any]:
    """Verify a synthetic report's exact producer and workflow-run bindings."""
    if report_path.is_symlink() or not report_path.is_file():
        raise ReportError("report must be a regular, non-symlink file")
    if report_path.stat().st_size > MAX_REPORT_BYTES:
        raise ReportError("report exceeds the maximum accepted size")
    raw = report_path.read_bytes()
    try:
        report = json.loads(raw, object_pairs_hook=_object_without_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReportError("report is not valid UTF-8 JSON") from exc
    if not isinstance(report, dict):
        raise ReportError("report root must be a JSON object")

    required = {
        "schema_version", "decision", "scope", "prometheus_image", "fixture_exporter_image",
        "snapshot_name", "archive_sha256", "archive_size_bytes", "restored_query_value",
        "promtool_analysis", "provider_facts_authenticated", "production_restore_proven",
        "source_commit", "repository", "workflow_run_id", "workflow_run_attempt",
        "workflow_run_url", "test_script_sha256",
    }
    if set(report) != required:
        raise ReportError("report fields do not match schema version 1")
    if report["schema_version"] != 1 or isinstance(report["schema_version"], bool):
        raise ReportError("unsupported report schema version")
    if report["decision"] != "PASS" or report["scope"] != SCOPE:
        raise ReportError("report is not a PASS for the exact synthetic-only scope")
    for key in ("prometheus_image", "fixture_exporter_image"):
        if not isinstance(report[key], str) or not IMAGE_PIN.fullmatch(report[key]):
            raise ReportError(f"{key} is not an immutable sha256 image reference")
    if not isinstance(report["snapshot_name"], str) or not report["snapshot_name"]:
        raise ReportError("snapshot_name must be a non-empty string")
    if not isinstance(report["archive_sha256"], str) or not SHA256.fullmatch(report["archive_sha256"]):
        raise ReportError("archive_sha256 must be a lowercase SHA-256 digest")
    if (not isinstance(report["archive_size_bytes"], int)
            or isinstance(report["archive_size_bytes"], bool)
            or report["archive_size_bytes"] <= 0):
        raise ReportError("archive_size_bytes must be a positive integer")
    if report["restored_query_value"] != METRIC_VALUE:
        raise ReportError("restored query result does not match the declared fixture value")
    if (not isinstance(report["promtool_analysis"], list) or not report["promtool_analysis"]
            or any(not isinstance(item, str) or not item for item in report["promtool_analysis"])):
        raise ReportError("promtool_analysis must contain a non-empty output record")
    if report["provider_facts_authenticated"] is not False:
        raise ReportError("provider authentication must remain explicitly false")
    if report["production_restore_proven"] is not False:
        raise ReportError("production restore proof must remain explicitly false")

    expected = {
        "source_commit": source_commit,
        "repository": repository,
        "workflow_run_id": run_id,
        "workflow_run_attempt": run_attempt,
        "workflow_run_url": f"{server_url.rstrip('/')}/{repository}/actions/runs/{run_id}",
    }
    for key, value in expected.items():
        if report[key] != value:
            raise ReportError(f"{key} does not match the expected GitHub workflow run")
    if not GIT_OBJECT_ID.fullmatch(source_commit):
        raise ReportError("expected source commit must be a full git object id")
    actual_script_sha256 = hashlib.sha256(test_script_path.read_bytes()).hexdigest()
    if report["test_script_sha256"] != actual_script_sha256:
        raise ReportError("test_script_sha256 does not match the checked-out test script")

    return {
        "schema_version": 1,
        "decision": "ACCEPTED_SYNTHETIC_MECHANICS_REPORT",
        "report_sha256": hashlib.sha256(raw).hexdigest(),
        "source_commit": source_commit,
        "repository": repository,
        "workflow_run_id": run_id,
        "archive_sha256": report["archive_sha256"],
        "assertions_authenticated": False,
        "production_restore_proven": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--test-script", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", required=True)
    parser.add_argument("--server-url", required=True)
    args = parser.parse_args()
    try:
        result = verify_report(
            args.report,
            test_script_path=args.test_script,
            source_commit=args.source_commit,
            repository=args.repository,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            server_url=args.server_url,
        )
    except (OSError, ReportError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
