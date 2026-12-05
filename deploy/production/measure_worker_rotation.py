#!/usr/bin/env python3
"""Record sampled API readiness gaps during synthetic worker TLS rotation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROBE_INTERVAL_MS = 50
PROBE_TIMEOUT_SECONDS = 0.2
SOURCE_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
REPORT_SCOPE = (
    "synthetic same-host Docker acceptance; readiness outages are sampled from first failed "
    "probe to next successful probe and do not establish production RTO or field availability"
)
DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _ready(endpoint: str) -> bool:
    try:
        with DIRECT_OPENER.open(endpoint, timeout=PROBE_TIMEOUT_SECONDS) as response:
            return response.status == 200
    except (OSError, TimeoutError, urllib.error.URLError):
        return False


def _write_exclusive(path: Path, payload: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(payload)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--ready-marker", required=True, type=Path)
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args()
    if not SOURCE_COMMIT_RE.fullmatch(args.source_commit):
        parser.error("--source-commit must be a 40-character lowercase commit SHA")

    stopping = False

    def request_stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    sample_count = 0
    healthy_at_start = False
    last_state: bool | None = None
    outage_started_ns: int | None = None
    outages_ms: list[float] = []
    startup_deadline = time.monotonic() + 90

    while not stopping:
        sample_started_ns = time.monotonic_ns()
        healthy = _ready(args.endpoint)
        sample_count += 1
        if not healthy_at_start:
            if healthy:
                healthy_at_start = True
                last_state = True
                _write_exclusive(args.ready_marker, b"ready\n")
            elif time.monotonic() >= startup_deadline:
                raise RuntimeError("API readiness monitor did not observe an initial healthy response")
        elif healthy:
            if last_state is False and outage_started_ns is not None:
                outages_ms.append(round((sample_started_ns - outage_started_ns) / 1_000_000, 3))
                outage_started_ns = None
            last_state = True
        else:
            if last_state is True:
                outage_started_ns = sample_started_ns
            last_state = False
        if stopping:
            break
        elapsed = (time.monotonic_ns() - sample_started_ns) / 1_000_000_000
        time.sleep(max(0, PROBE_INTERVAL_MS / 1000 - elapsed))

    # A final readiness probe closes an outage if recovery landed between samples.
    final_probe_started_ns = time.monotonic_ns()
    final_healthy = _ready(args.endpoint)
    sample_count += 1
    if last_state is False and outage_started_ns is not None and final_healthy:
        outages_ms.append(round((final_probe_started_ns - outage_started_ns) / 1_000_000, 3))
        outage_started_ns = None

    repository = os.environ.get("GITHUB_REPOSITORY") or None
    run_id_raw = os.environ.get("GITHUB_RUN_ID", "")
    workflow_run_id = int(run_id_raw) if run_id_raw.isascii() and run_id_raw.isdecimal() and int(run_id_raw) > 0 else None
    acceptance_script = Path(__file__).with_name("test_stack.sh")
    report = {
        "schema_version": 1,
        "decision": "RECORDED",
        "source_commit": args.source_commit,
        "source_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "acceptance_script_sha256": hashlib.sha256(acceptance_script.read_bytes()).hexdigest(),
        "repository": repository,
        "workflow_run_id": workflow_run_id,
        "probe_interval_ms": PROBE_INTERVAL_MS,
        "sample_count": sample_count,
        "healthy_at_start": healthy_at_start,
        "healthy_at_end": final_healthy,
        "outage_windows_ms": outages_ms,
        "assertions_authenticated": False,
        "scope": REPORT_SCOPE,
    }
    _write_exclusive(args.output, (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8"))
    print(f"RECORDED worker rotation readiness samples={sample_count} outage_windows={len(outages_ms)}")
    return 0 if healthy_at_start and final_healthy and outage_started_ns is None else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"worker rotation readiness measurement failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
