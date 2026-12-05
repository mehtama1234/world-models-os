#!/usr/bin/env python3
"""Validate the synthetic worker certificate rotation readiness report."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import stat
import sys
from pathlib import Path
from typing import Any

from measure_worker_rotation import REPORT_SCOPE

SOURCE_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SOURCE_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
REPORT_FIELDS = {
    "schema_version", "decision", "source_commit", "source_script_sha256", "acceptance_script_sha256", "repository",
    "workflow_run_id", "probe_interval_ms", "sample_count", "healthy_at_start",
    "healthy_at_end", "outage_windows_ms", "assertions_authenticated", "scope",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("report contains duplicate JSON keys")
        result[key] = value
    return result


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
        raise ValueError("worker rotation report must be a regular file no larger than 64 KiB")
    if stat.S_IMODE(report_path.stat().st_mode) != 0o600:
        raise ValueError("worker rotation report must have mode 0600")
    raw = report_path.read_bytes()
    try:
        report = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("worker rotation report is not unambiguous JSON") from exc
    if not isinstance(report, dict) or set(report) != REPORT_FIELDS:
        raise ValueError("worker rotation report fields do not match schema version 1")
    if (not isinstance(report["schema_version"], int) or isinstance(report["schema_version"], bool)
            or report["schema_version"] != 1 or report["decision"] != "RECORDED"
            or report["scope"] != REPORT_SCOPE or report["assertions_authenticated"] is not False):
        raise ValueError("worker rotation report must preserve synthetic unauthenticated scope")
    if report["source_commit"] != expected_commit or not SOURCE_COMMIT_RE.fullmatch(report["source_commit"]):
        raise ValueError("worker rotation report source commit does not match the acceptance run")
    producer_path = Path(__file__).with_name("measure_worker_rotation.py")
    expected_script_digest = hashlib.sha256(producer_path.read_bytes()).hexdigest()
    if report["source_script_sha256"] != expected_script_digest or not SOURCE_DIGEST_RE.fullmatch(report["source_script_sha256"]):
        raise ValueError("worker rotation report producer source digest does not match")
    acceptance_path = Path(__file__).with_name("test_stack.sh")
    expected_acceptance_digest = hashlib.sha256(acceptance_path.read_bytes()).hexdigest()
    if (report["acceptance_script_sha256"] != expected_acceptance_digest
            or not SOURCE_DIGEST_RE.fullmatch(report["acceptance_script_sha256"])):
        raise ValueError("worker rotation report acceptance source digest does not match")
    repository = report["repository"]
    run_id = report["workflow_run_id"]
    if expected_repository is not None and repository != expected_repository:
        raise ValueError("worker rotation report repository does not match the hosted run")
    if expected_run_id is not None and run_id != expected_run_id:
        raise ValueError("worker rotation report workflow run ID does not match the hosted run")
    if repository is not None and (not isinstance(repository, str) or not repository or len(repository) > 200):
        raise ValueError("worker rotation report repository is invalid")
    if run_id is not None and (not isinstance(run_id, int) or isinstance(run_id, bool) or run_id < 1):
        raise ValueError("worker rotation report workflow run ID is invalid")
    if (not isinstance(report["probe_interval_ms"], int)
            or isinstance(report["probe_interval_ms"], bool) or report["probe_interval_ms"] != 50):
        raise ValueError("worker rotation report probe interval is unsupported")
    count = report["sample_count"]
    if not isinstance(count, int) or isinstance(count, bool) or not 2 <= count <= 1_000_000:
        raise ValueError("worker rotation report sample count is invalid")
    if report["healthy_at_start"] is not True or report["healthy_at_end"] is not True:
        raise ValueError("worker rotation report did not observe readiness before and after rotation")
    outages = report["outage_windows_ms"]
    if not isinstance(outages, list) or len(outages) > 20:
        raise ValueError("worker rotation report outage windows are invalid")
    for duration in outages:
        if (not isinstance(duration, (int, float)) or isinstance(duration, bool)
                or not math.isfinite(duration) or not 0 <= duration <= 90000):
            raise ValueError("worker rotation report contains an invalid observed readiness interval")
    digest = hashlib.sha256(raw).hexdigest()
    return digest, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--repository")
    parser.add_argument("--workflow-run-id", type=int)
    args = parser.parse_args()
    digest, report = verify_report(
        args.report,
        expected_commit=args.source_commit,
        expected_repository=args.repository,
        expected_run_id=args.workflow_run_id,
    )
    longest = max(report["outage_windows_ms"], default=None)
    longest_text = "none observed at 50ms probe resolution" if longest is None else f"{longest:.3f}ms"
    print(
        "PASS synthetic worker rotation report "
        f"sha256={digest} samples={report['sample_count']} "
        f"observed_readiness_outages={len(report['outage_windows_ms'])} longest={longest_text}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(f"worker rotation report verification failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
