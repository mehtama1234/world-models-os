#!/usr/bin/env python3
"""Record and verify redacted synthetic Alertmanager lifecycle evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

SOURCE_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SOURCE_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
MARKER = "WORLDOS_ALERT_WEBHOOK_RECEIVED "
ALERTS = {
    "WorldOSWorkerTLSMaterialChanged": "material_change",
    "WorldOSWorkerTLSCertificateMonitorUnavailable": "monitor_unavailable",
    "WorldOSWorkerTLSCertificateRenewalRequired": "renewal_required",
}
EXPECTED_COUNTS = {
    "material_change": {"firing": 2, "resolved": 2},
    "monitor_unavailable": {"firing": 3, "resolved": 3},
    "renewal_required": {"firing": 1, "resolved": 1},
}
REPORT_SCOPE = (
    "synthetic same-host Docker acceptance; event counts describe a disposable test receiver "
    "and do not establish production destination reliability, operator receipt, or human response"
)
REPORT_FIELDS = {
    "schema_version", "decision", "source_commit", "repository", "workflow_run_id",
    "source_sha256", "notification_counts", "assertions_authenticated", "scope",
}


def _strictly_matches(actual: Any, expected: Any) -> bool:
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return set(actual) == set(expected) and all(
            _strictly_matches(actual[key], expected[key]) for key in expected
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _strictly_matches(left, right) for left, right in zip(actual, expected)
        )
    return actual == expected


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("report contains duplicate JSON keys")
        result[key] = value
    return result


def _source_digests() -> dict[str, str]:
    root = Path(__file__).resolve().parents[2]
    sources = {
        "acceptance_script": root / "deploy/production/test_stack.sh",
        "alert_rules": root / "deploy/observability/worldos-alerts.yml",
        "alertmanager_policy": root / "deploy/production/alertmanager.yml.example",
    }
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sources.items()}


def _notification_counts(receiver_log: str) -> dict[str, dict[str, int]]:
    counts = {
        label: {"firing": 0, "resolved": 0}
        for label in EXPECTED_COUNTS
    }
    for line in receiver_log.splitlines():
        if MARKER not in line:
            continue
        payload_text = line.split(MARKER, 1)[1]
        payload = json.loads(
            payload_text,
            object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("alerts"), list):
            raise ValueError("test receiver event has an invalid alert envelope")
        for alert in payload["alerts"]:
            if not isinstance(alert, dict):
                raise ValueError("test receiver event has an invalid alert record")
            labels = alert.get("labels")
            if not isinstance(labels, dict):
                raise ValueError("test receiver event has invalid alert labels")
            label = ALERTS.get(labels.get("alertname"))
            status = alert.get("status")
            if label is None:
                continue
            if status not in ("firing", "resolved"):
                raise ValueError("test receiver event has an unsupported alert status")
            counts[label][status] += 1
    if counts != EXPECTED_COUNTS:
        raise ValueError("observed alert lifecycle counts do not match the acceptance contract")
    return counts


def _report(
    receiver_log: str,
    *,
    source_commit: str,
    repository: str | None,
    workflow_run_id: int | None,
) -> dict[str, Any]:
    if not SOURCE_COMMIT_RE.fullmatch(source_commit):
        raise ValueError("source commit must be a 40-character lowercase SHA")
    if repository is not None and (not repository or len(repository) > 200):
        raise ValueError("repository is invalid")
    if workflow_run_id is not None and (
        not isinstance(workflow_run_id, int) or isinstance(workflow_run_id, bool) or workflow_run_id < 1
    ):
        raise ValueError("workflow run ID must be positive")
    return {
        "schema_version": 1,
        "decision": "RECORDED",
        "source_commit": source_commit,
        "repository": repository,
        "workflow_run_id": workflow_run_id,
        "source_sha256": _source_digests(),
        "notification_counts": _notification_counts(receiver_log),
        "assertions_authenticated": False,
        "scope": REPORT_SCOPE,
    }


def _write_exclusive(path: Path, payload: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(payload)


def write_report(
    output_path: Path,
    receiver_log: str,
    *,
    source_commit: str,
    repository: str | None = None,
    workflow_run_id: int | None = None,
) -> str:
    report = _report(
        receiver_log,
        source_commit=source_commit,
        repository=repository,
        workflow_run_id=workflow_run_id,
    )
    raw = (json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n").encode()
    _write_exclusive(output_path, raw)
    return hashlib.sha256(raw).hexdigest()


def verify_report(
    report_path: Path,
    *,
    expected_commit: str,
    expected_repository: str | None = None,
    expected_run_id: int | None = None,
) -> tuple[str, dict[str, Any]]:
    if not SOURCE_COMMIT_RE.fullmatch(expected_commit):
        raise ValueError("expected source commit must be a 40-character lowercase SHA")
    if report_path.is_symlink() or not report_path.is_file() or report_path.stat().st_size > 65536:
        raise ValueError("alert lifecycle report must be a regular file no larger than 64 KiB")
    if stat.S_IMODE(report_path.stat().st_mode) != 0o600:
        raise ValueError("alert lifecycle report must have mode 0600")
    raw = report_path.read_bytes()
    try:
        report = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("alert lifecycle report is not unambiguous JSON") from exc
    if not isinstance(report, dict) or set(report) != REPORT_FIELDS:
        raise ValueError("alert lifecycle report fields do not match schema version 1")
    if (report["schema_version"] != 1 or isinstance(report["schema_version"], bool)
            or report["decision"] != "RECORDED" or report["scope"] != REPORT_SCOPE
            or report["assertions_authenticated"] is not False):
        raise ValueError("alert lifecycle report must preserve synthetic unauthenticated scope")
    if report["source_commit"] != expected_commit:
        raise ValueError("alert lifecycle report source commit does not match")
    if not isinstance(report["source_sha256"], dict):
        raise ValueError("alert lifecycle report source digests are invalid")
    for name, digest in report["source_sha256"].items():
        if not isinstance(digest, str) or not SOURCE_DIGEST_RE.fullmatch(digest):
            raise ValueError("alert lifecycle source digest is invalid")
    if set(report["source_sha256"]) != {"acceptance_script", "alert_rules", "alertmanager_policy"}:
        raise ValueError("alert lifecycle report source set is invalid")
    if not _strictly_matches(report["source_sha256"], _source_digests()):
        raise ValueError("alert lifecycle report source digest does not match this checkout")
    if not _strictly_matches(report["notification_counts"], EXPECTED_COUNTS):
        raise ValueError("alert lifecycle report notification counts do not match the acceptance contract")
    repository = report["repository"]
    run_id = report["workflow_run_id"]
    if expected_repository is not None and repository != expected_repository:
        raise ValueError("alert lifecycle report repository does not match")
    if expected_run_id is not None and run_id != expected_run_id:
        raise ValueError("alert lifecycle report workflow run ID does not match")
    if repository is not None and (not isinstance(repository, str) or not repository or len(repository) > 200):
        raise ValueError("alert lifecycle report repository is invalid")
    if run_id is not None and (not isinstance(run_id, int) or isinstance(run_id, bool) or run_id < 1):
        raise ValueError("alert lifecycle report workflow run ID is invalid")
    return hashlib.sha256(raw).hexdigest(), report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    record = subparsers.add_parser("record")
    record.add_argument("--receiver-container", required=True)
    record.add_argument("--output", required=True, type=Path)
    record.add_argument("--source-commit", required=True)
    record.add_argument("--repository")
    record.add_argument("--workflow-run-id", type=int)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--report", required=True, type=Path)
    verify.add_argument("--source-commit", required=True)
    verify.add_argument("--repository")
    verify.add_argument("--workflow-run-id", type=int)
    args = parser.parse_args()
    try:
        if args.command == "record":
            result = subprocess.run(
                ["docker", "logs", args.receiver_container],
                capture_output=True, text=True, check=False,
            )
            if result.returncode:
                raise ValueError("could not read the disposable test receiver log")
            digest = write_report(
                args.output, result.stdout,
                source_commit=args.source_commit,
                repository=args.repository,
                workflow_run_id=args.workflow_run_id,
            )
            print(f"PASS synthetic alert lifecycle report sha256={digest}")
        else:
            digest, report = verify_report(
                args.report,
                expected_commit=args.source_commit,
                expected_repository=args.repository,
                expected_run_id=args.workflow_run_id,
            )
            print(
                "PASS synthetic alert lifecycle report "
                f"sha256={digest} alerts={len(report['notification_counts'])} "
                f"run_id={report['workflow_run_id'] or 'unavailable'}"
            )
    except (OSError, ValueError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(f"ERROR: alert lifecycle report {args.command} failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
