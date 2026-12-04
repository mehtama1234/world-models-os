#!/usr/bin/env python3
"""Generate or verify a deterministic CycloneDX inventory from the Python prod lock.

This describes locked Python distributions, not the installed container or OS
packages. It is an input inventory and must not be used as an image SBOM.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "platform/backend/requirements-prod.lock"
HEADER = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s\\]+)(?:\s*;.*)?\s*\\$")
HASH = re.compile(r"^--hash=sha256:([0-9a-f]{64})$")
CANONICALIZE = re.compile(r"[-_.]+")
NAMESPACE = uuid.UUID("7f3659f0-a484-4cba-8ee5-0f12131fb87f")


def canonical_name(name: str) -> str:
    return CANONICALIZE.sub("-", name).lower()


def read_locked_packages(lock_bytes: bytes) -> list[tuple[str, str]]:
    try:
        source = lock_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("production lock must be UTF-8") from exc
    packages: dict[str, tuple[str, bool]] = {}
    current: str | None = None
    errors: list[str] = []

    def finish() -> None:
        if current is not None and not packages[current][1]:
            errors.append(f"{current} has no SHA-256 distribution hash")

    for line_number, line in enumerate(source.splitlines(), 1):
        match = HEADER.fullmatch(line)
        if match:
            finish()
            name = canonical_name(match.group(1))
            if name in packages:
                errors.append(f"duplicate package {name} at line {line_number}")
            packages[name] = (match.group(2), False)
            current = name
            continue
        if line.lstrip().startswith("--hash="):
            if current is None:
                errors.append(f"hash outside package entry at line {line_number}")
                continue
            value = line.strip().rstrip("\\").strip()
            if not HASH.fullmatch(value):
                errors.append(f"invalid distribution hash at line {line_number}")
                continue
            version, _ = packages[current]
            packages[current] = (version, True)
            continue
        if line.strip() and not line.lstrip().startswith("#"):
            errors.append(f"unrecognized lock syntax at line {line_number}")
    finish()
    if errors:
        raise ValueError("; ".join(errors))
    if not packages:
        raise ValueError("production lock contains no package entries")
    return sorted(((name, version) for name, (version, _) in packages.items()))


def create_bom(lock_bytes: bytes) -> dict[str, Any]:
    lock_digest = hashlib.sha256(lock_bytes).hexdigest()
    packages = read_locked_packages(lock_bytes)
    bom_uuid = uuid.uuid5(NAMESPACE, lock_digest)
    components = [
        {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{name}@{version}",
            "bom-ref": f"pkg:pypi/{name}@{version}",
        }
        for name, version in packages
    ]
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{bom_uuid}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "worldos-python-runtime",
                "bom-ref": "pkg:pypi/worldos-python-runtime",
            },
            "properties": [
                {"name": "worldos:inventory-scope", "value": "locked-python-distributions-only"},
                {"name": "worldos:requirements-lock-sha256", "value": lock_digest},
            ],
        },
        "components": components,
        "dependencies": [
            {
                "ref": "pkg:pypi/worldos-python-runtime",
                "dependsOn": [component["purl"] for component in components],
            }
        ],
    }


def serialize_bom(bom: dict[str, Any]) -> bytes:
    return (json.dumps(bom, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path, help="write deterministic CycloneDX JSON to this path")
    mode.add_argument("--verify", type=Path, help="require this JSON to exactly match the current lock")
    parser.add_argument("--lock", type=Path, default=LOCK, help="production requirements lock")
    args = parser.parse_args(argv)
    try:
        expected = serialize_bom(create_bom(args.lock.read_bytes()))
        if args.write:
            args.write.write_bytes(expected)
            print(f"OK: wrote lock-bound Python dependency inventory to {args.write}")
            return 0
        observed = json.loads(args.verify.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        if serialize_bom(observed) != expected:
            raise ValueError("inventory does not exactly match the current production lock")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: production dependency inventory check failed: {exc}", file=sys.stderr)
        return 1
    print("OK: CycloneDX inventory exactly matches the current production lock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
