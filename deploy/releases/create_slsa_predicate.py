#!/usr/bin/env python3
"""Create a minimal SLSA v1 predicate for a WorldOS main-branch image build."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
DECIMAL_RE = re.compile(r"^[0-9]{1,20}$")
WORKFLOW_PATH = ".github/workflows/worldos-ci.yml"


def create_predicate(
    *, repository: str, source_commit: str, run_id: str, run_attempt: str,
    workflow_path: str = WORKFLOW_PATH, ref: str = "refs/heads/main",
) -> dict[str, Any]:
    if not REPO_RE.fullmatch(repository) or any(part in {".", ".."} for part in repository.split("/")):
        raise ValueError("repository must be a GitHub owner/name")
    if not COMMIT_RE.fullmatch(source_commit):
        raise ValueError("source_commit must be a full lowercase 40-character Git SHA")
    if not DECIMAL_RE.fullmatch(run_id) or not DECIMAL_RE.fullmatch(run_attempt):
        raise ValueError("run_id and run_attempt must be decimal identifiers")
    if int(run_id) < 1 or int(run_attempt) < 1:
        raise ValueError("run_id and run_attempt must be positive")
    if workflow_path != WORKFLOW_PATH:
        raise ValueError(f"workflow_path must be the trusted workflow {WORKFLOW_PATH}")
    if ref != "refs/heads/main":
        raise ValueError("release provenance can only be created for refs/heads/main")

    repository_url = f"https://github.com/{repository}"
    return {
        "buildDefinition": {
            "buildType": "https://github.com/mehtama1234/world-models-os/worldos-image-build/v1",
            "externalParameters": {
                "workflow": {
                    "repository": repository_url,
                    "path": workflow_path,
                    "ref": ref,
                },
            },
            "internalParameters": {},
            "resolvedDependencies": [
                {
                    "uri": f"git+{repository_url}@{ref}",
                    "digest": {"gitCommit": source_commit},
                },
            ],
        },
        "runDetails": {
            "builder": {"id": "https://github.com/actions/runner"},
            "metadata": {
                "invocationId": f"{repository_url}/actions/runs/{run_id}/attempts/{run_attempt}",
            },
            "byproducts": [],
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", required=True)
    parser.add_argument("--workflow-path", default=WORKFLOW_PATH)
    parser.add_argument("--ref", default="refs/heads/main")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        predicate = create_predicate(
            repository=args.repository,
            source_commit=args.source_commit,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            workflow_path=args.workflow_path,
            ref=args.ref,
        )
        raw = (json.dumps(predicate, sort_keys=True, indent=2) + "\n").encode()
        with args.output.open("xb") as output:
            output.write(raw)
    except (OSError, ValueError) as exc:
        print(f"ERROR: SLSA predicate creation failed: {exc}", file=sys.stderr)
        return 1
    print(f"OK: created SLSA v1 predicate sha256={__import__('hashlib').sha256(raw).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
