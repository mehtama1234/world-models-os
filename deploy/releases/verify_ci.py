#!/usr/bin/env python3
"""Verify required WorldOS GitHub Actions jobs for an exact source commit.

This checks GitHub's public run and job metadata. It does not verify deployment
artifacts, physical evidence, or the authenticity of other release evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
RUN_ID_RE = re.compile(r"^[0-9]{1,20}$")
WORKFLOW_NAME = "WorldOS CI Gate"
WORKFLOW_PATH = ".github/workflows/worldos-ci.yml"
REQUIRED_JOBS = {
    "platform-acceptance": "Platform Acceptance (Pytest, Live FastAPI, Next.js Build, Playwright E2E)",
    "postgres-backup-integration": "PostgreSQL Backup/Restore Integration Gate",
    "zero-gpu-labs": "Zero-GPU Labs & Findings Ledger Gate",
}


def _get_json(url: str, opener: Callable[..., Any], token: str | None) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "worldos-release-ci-verifier",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    with opener(request, timeout=20) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise ValueError("GitHub API returned a non-object response")
    return payload


def verify_run(
    repository: str,
    run_id: str,
    source_commit: str,
    *,
    opener: Callable[..., Any] = urlopen,
    token: str | None = None,
) -> dict[str, Any]:
    """Return a verification report or raise ValueError when any gate fails."""
    if (not REPO_RE.fullmatch(repository)
            or any(part in {".", ".."} for part in repository.split("/"))):
        raise ValueError("repository must be owner/name")
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("run_id must contain 1 to 20 decimal digits")
    if not COMMIT_RE.fullmatch(source_commit):
        raise ValueError("source_commit must be a full 40-character lowercase Git SHA")

    base = f"https://api.github.com/repos/{repository}/actions/runs/{run_id}"
    run = _get_json(base, opener, token)
    if run.get("name") != WORKFLOW_NAME or run.get("path") != WORKFLOW_PATH:
        raise ValueError("run is not the pinned WorldOS CI workflow")
    if run.get("head_branch") != "main":
        raise ValueError("hosted CI run must target main")
    if run.get("event") not in {"push", "workflow_dispatch"}:
        raise ValueError("hosted CI run must come from a main push or workflow_dispatch")
    head_repository = run.get("head_repository")
    if not isinstance(head_repository, dict) or head_repository.get("full_name") != repository:
        raise ValueError("hosted CI run must originate from the requested repository, not a fork")
    if run.get("head_sha") != source_commit:
        raise ValueError("hosted CI run source commit does not match the requested commit")
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise ValueError("hosted CI workflow must be completed with success conclusion")

    jobs_response = _get_json(f"{base}/jobs?per_page=100", opener, token)
    jobs = jobs_response.get("jobs")
    if not isinstance(jobs, list):
        raise ValueError("GitHub API response does not contain a jobs array")
    conclusions: dict[str, str] = {}
    for key, expected_name in REQUIRED_JOBS.items():
        matches = [job for job in jobs if isinstance(job, dict) and job.get("name") == expected_name]
        if len(matches) != 1:
            raise ValueError(f"required hosted job {key} must appear exactly once")
        conclusion = matches[0].get("conclusion")
        if matches[0].get("status") != "completed" or conclusion != "success":
            raise ValueError(f"required hosted job {key} must be completed with success conclusion")
        conclusions[key] = conclusion

    return {
        "repository": repository,
        "run_id": int(run_id),
        "workflow_name": WORKFLOW_NAME,
        "workflow_path": WORKFLOW_PATH,
        "event": run["event"],
        "head_branch": run["head_branch"],
        "source_commit": source_commit,
        "run_conclusion": run["conclusion"],
        "jobs": conclusions,
    }


def serialize_report(report: dict[str, Any]) -> bytes:
    """Serialize stable report bytes so a release record can pin them."""
    return (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, help="GitHub owner/name")
    parser.add_argument("--run-id", required=True, help="GitHub Actions workflow run ID")
    parser.add_argument("--source-commit", required=True, help="full source commit SHA")
    args = parser.parse_args(argv)
    try:
        report = verify_run(
            args.repository,
            args.run_id,
            args.source_commit,
            token=os.environ.get("GITHUB_TOKEN"),
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: hosted CI verification failed: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(serialize_report(report))
    print("OK: required WorldOS hosted CI jobs passed for the exact source commit", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
