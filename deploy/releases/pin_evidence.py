#!/usr/bin/env python3
"""Print a SHA-256 evidence reference without copying or uploading the file."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pin_file(path: Path, ref: str) -> dict[str, str]:
    if not ref.strip():
        raise ValueError("evidence reference must not be empty")
    return {"ref": ref, "sha256": sha256_file(path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="local evidence file to hash")
    parser.add_argument("--ref", required=True, help="stable URI or ID in the governed evidence system")
    args = parser.parse_args(argv)
    try:
        result = pin_file(args.path, args.ref)
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot pin evidence: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
