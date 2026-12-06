#!/usr/bin/env python3
"""Read-only inventory of abandoned-looking private evidence staging files."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from secure_file_paths import inspect_private_artifact_temps


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path, help="owned mode-0700 artifact directory")
    parser.add_argument("--minimum-age-seconds", type=int, default=3600)
    args = parser.parse_args()
    try:
        findings = inspect_private_artifact_temps(args.directory, args.minimum_age_seconds)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "schema": "worldos-private-artifact-temp-inventory/v1",
        "read_only": True,
        "minimum_age_seconds": args.minimum_age_seconds,
        "findings": findings,
    }, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
