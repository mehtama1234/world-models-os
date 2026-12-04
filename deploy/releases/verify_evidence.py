#!/usr/bin/env python3
"""Verify that a local evidence file still matches its saved digest pin."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from pin_evidence import sha256_file


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def verify_pin(path: Path, pin: Any) -> str:
    if not isinstance(pin, dict):
        raise ValueError("pin must be a JSON object")
    ref, expected = pin.get("ref"), pin.get("sha256")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("pin ref must be a non-empty governed reference")
    if not isinstance(expected, str) or not SHA256_RE.fullmatch(expected):
        raise ValueError("pin sha256 must be a 64-character lowercase digest")
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError("evidence file does not match its SHA-256 pin")
    return ref


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="local evidence file to verify")
    parser.add_argument("pin", type=Path, help="JSON object produced by pin_evidence.py")
    args = parser.parse_args(argv)
    try:
        pin = json.loads(args.pin.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        ref = verify_pin(args.path, pin)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: evidence pin verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"OK: evidence file matches SHA-256 pin for {ref}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
