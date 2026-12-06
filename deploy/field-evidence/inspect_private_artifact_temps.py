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
    parser.add_argument("--max-entries", type=int, default=1000, help="maximum findings to report (1-10000)")
    args = parser.parse_args()
    try:
        inventory = inspect_private_artifact_temps(args.directory, args.minimum_age_seconds, args.max_entries)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "schema": "worldos-private-artifact-temp-inventory/v1",
        "read_only": True,
        "minimum_age_seconds": args.minimum_age_seconds,
        "findings": inventory["findings"],
        "truncated": inventory["truncated"],
    }, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
