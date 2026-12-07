#!/usr/bin/env python3
"""Fail closed unless every production container image is pinned by digest."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SERVICES = ("api", "frontend", "postgres", "prometheus", "alertmanager")
DIGEST_REF = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")


def inspect_images(env: dict[str, str]) -> dict[str, str]:
    names = {
        "api": "WORLDOS_API_IMAGE",
        "frontend": "WORLDOS_FRONTEND_IMAGE",
        "postgres": "WORLDOS_POSTGRES_IMAGE",
        "prometheus": "WORLDOS_PROMETHEUS_IMAGE",
        "alertmanager": "WORLDOS_ALERTMANAGER_IMAGE",
    }
    missing = [variable for variable in names.values() if not env.get(variable)]
    if missing:
        raise ValueError("missing image settings: " + ", ".join(missing))
    images = {service: env[variable].strip() for service, variable in names.items()}
    invalid = [service for service, image in images.items() if not DIGEST_REF.fullmatch(image)]
    if invalid:
        raise ValueError(
            "images must use immutable repository@sha256:<64 lowercase hex> references: "
            + ", ".join(invalid)
        )
    return images


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path, help="new JSON report path")
    args = parser.parse_args()
    try:
        images = inspect_images(dict(os.environ))
        report = {
            "schema_version": 1,
            "decision": "PASS",
            "scope": "configured production image reference syntax only; registry signatures and deployment state are not verified",
            "checked_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "images": {name: {"reference": images[name], "digest_pinned": True} for name in SERVICES},
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(report, output, indent=2, sort_keys=True)
            output.write("\n")
    except (OSError, ValueError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(f"PASS: image digest syntax recorded in {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
