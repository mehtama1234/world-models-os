#!/usr/bin/env python3
"""Verify a running Docker container uses the reviewed image digest and commit.

The report captures a point-in-time local Docker inspection. It is not a
cryptographically authenticated statement from a remote cluster or operator.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Callable


IMAGE_RE = re.compile(r"^(.+)@sha256:([0-9a-f]{64})$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
CONFIG_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _inspect(command: list[str], runner: Callable[..., Any]) -> Any:
    try:
        result = runner(command, check=False, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Docker inspection failed: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError("Docker inspection returned an error" + (f": {detail[:300]}" if detail else ""))
    try:
        return json.loads(result.stdout, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Docker inspection did not return unambiguous JSON") from exc


def verify_running_image(
    *, container: str, image_ref: str, source_commit: str,
    docker: str = "docker", runner: Callable[..., Any] = subprocess.run,
    observed_at: datetime | None = None,
) -> dict[str, Any]:
    match = IMAGE_RE.fullmatch(image_ref)
    if not container or container.startswith("-"):
        raise ValueError("container is required")
    if not match:
        raise ValueError("image_ref must be an immutable image reference ending in @sha256:<64 lowercase hex>")
    if not COMMIT_RE.fullmatch(source_commit):
        raise ValueError("source_commit must be a full lowercase 40-character Git SHA")

    containers = _inspect([docker, "inspect", container], runner)
    if not isinstance(containers, list) or len(containers) != 1 or not isinstance(containers[0], dict):
        raise ValueError("Docker must return exactly one container")
    current = containers[0]
    if not isinstance(current.get("Id"), str) or not current["Id"] or not isinstance(current.get("Name"), str) or not current["Name"]:
        raise ValueError("container inspection is missing its identity")
    config = current.get("Config")
    state = current.get("State")
    if not isinstance(config, dict) or not isinstance(state, dict):
        raise ValueError("container inspection is missing Config or State")
    if state.get("Status") != "running" or not isinstance(state.get("Health"), dict) or state["Health"].get("Status") != "healthy":
        raise ValueError("container must be running and report healthy")
    if config.get("Image") != image_ref:
        raise ValueError("running container configuration does not use the reviewed immutable image reference")
    image_id = current.get("Image")
    if not isinstance(image_id, str) or not CONFIG_ID_RE.fullmatch(image_id):
        raise ValueError("container inspection is missing a valid immutable image config ID")

    images = _inspect([docker, "image", "inspect", image_id], runner)
    if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict):
        raise ValueError("Docker must return exactly one image")
    image = images[0]
    if image.get("Id") != image_id:
        raise ValueError("inspected image config ID does not match the running container")
    digests = image.get("RepoDigests")
    if not isinstance(digests, list) or image_ref not in digests:
        raise ValueError("running image does not report the reviewed repository digest")
    labels = image.get("Config", {}).get("Labels") if isinstance(image.get("Config"), dict) else None
    if not isinstance(labels, dict) or labels.get("org.opencontainers.image.revision") != source_commit:
        raise ValueError("running image source revision label does not match the reviewed commit")
    utc = observed_at or datetime.now(timezone.utc)
    if utc.utcoffset() is None or utc.utcoffset().total_seconds() != 0:
        raise ValueError("observed_at must be timezone-aware UTC")
    return {
        "schema_version": 1,
        "container_id": current.get("Id"),
        "container_name": current.get("Name"),
        "image_ref": image_ref,
        "image_digest": "sha256:" + match.group(2),
        "image_config_id": image_id,
        "source_commit": source_commit,
        "observed_at_utc": utc.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "verified": True,
        "verification_scope": "local Docker inspection; operator supplied and not remotely authenticated",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", required=True, help="running container name or ID")
    parser.add_argument("--image-ref", required=True, help="reviewed immutable repository@sha256 reference")
    parser.add_argument("--source-commit", required=True, help="full reviewed Git SHA")
    parser.add_argument("--docker", default="docker", help="Docker CLI executable")
    parser.add_argument("--output", required=True, help="new JSON report path (must not exist)")
    args = parser.parse_args(argv)
    try:
        report = verify_running_image(container=args.container, image_ref=args.image_ref,
                                      source_commit=args.source_commit, docker=args.docker,
                                      runner=subprocess.run)
        output = json.dumps(report, sort_keys=True, indent=2).encode() + b"\n"
        with open(args.output, "xb") as target:
            target.write(output)
        print(f"OK: running container matches image digest and source commit; report sha256={hashlib.sha256(output).hexdigest()}")
    except (OSError, ValueError) as exc:
        print(f"ERROR: running image verification failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
