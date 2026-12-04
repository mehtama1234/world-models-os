#!/usr/bin/env python3
"""Compare installed Python packages in an image SBOM with the production lock."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from python_lock_sbom import canonical_name, read_locked_packages


HEADER = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s\\]+)(?:\s*;\s*(.*?))?\s*\\$")
MARKER_ATOM = re.compile(r"^([a-z_]+)\s*(==|!=)\s*'([^']+)'$")
TARGET_MARKERS = {
    "implementation_name": "cpython",
    "platform_python_implementation": "CPython",
    "sys_platform": "linux",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def marker_applies(expression: str | None, environment: dict[str, str] = TARGET_MARKERS) -> bool:
    if expression is None:
        return True
    for atom in expression.split(" and "):
        match = MARKER_ATOM.fullmatch(atom.strip())
        if not match:
            raise ValueError(f"unsupported production lock marker: {expression}")
        field, operator, expected = match.groups()
        if field not in environment:
            raise ValueError(f"unsupported production lock marker field: {field}")
        equal = environment[field] == expected
        if (operator == "==" and not equal) or (operator == "!=" and equal):
            return False
    return True


def locked_packages_for_target(lock_bytes: bytes) -> tuple[dict[str, str], dict[str, str]]:
    # Reuse the strict parser for duplicate names, unrecognized syntax, and hashes.
    all_packages = dict(read_locked_packages(lock_bytes))
    try:
        lock_text = lock_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("production lock must be UTF-8") from exc

    applicable: dict[str, str] = {}
    excluded: dict[str, str] = {}
    for line_number, line in enumerate(lock_text.splitlines(), start=1):
        match = HEADER.fullmatch(line)
        if not match:
            continue
        name = canonical_name(match.group(1))
        version = match.group(2)
        marker = match.group(3)
        if name not in all_packages or all_packages[name] != version:
            raise ValueError(f"lock entry changed during marker parsing at line {line_number}")
        if marker_applies(marker):
            applicable[name] = version
        else:
            excluded[name] = marker or ""
    if set(applicable) | set(excluded) != set(all_packages):
        raise ValueError("not all hashed lock entries were classified for the target environment")
    return applicable, excluded


def image_python_packages(sbom: Any) -> dict[str, str]:
    if not isinstance(sbom, dict) or sbom.get("bomFormat") != "CycloneDX":
        raise ValueError("image SBOM must use CycloneDX JSON")
    if sbom.get("specVersion") not in {"1.5", "1.6", "1.7"}:
        raise ValueError("image SBOM must use CycloneDX 1.5, 1.6, or 1.7")
    components = sbom.get("components")
    if not isinstance(components, list):
        raise ValueError("image SBOM components must be an array")
    packages: dict[str, str] = {}
    for component in components:
        if not isinstance(component, dict):
            raise ValueError("image SBOM components must be objects")
        purl = component.get("purl")
        if not isinstance(purl, str) or not purl.startswith("pkg:pypi/"):
            continue
        name = component.get("name")
        version = component.get("version")
        if not isinstance(name, str) or not name.strip() or not isinstance(version, str) or not version.strip():
            raise ValueError("each Python package must have a name and version")
        normalized = canonical_name(name)
        if normalized in packages:
            raise ValueError(f"duplicate Python package in image SBOM: {normalized}")
        packages[normalized] = version
    if not packages:
        raise ValueError("image SBOM contains no discoverable Python packages")
    return packages


def reconcile(lock_path: Path, sbom_path: Path) -> dict[str, Any]:
    lock_bytes = lock_path.read_bytes()
    sbom_bytes = sbom_path.read_bytes()
    try:
        sbom = json.loads(sbom_bytes, object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"image SBOM is not valid unambiguous JSON: {exc}") from exc
    expected, excluded = locked_packages_for_target(lock_bytes)
    actual = image_python_packages(sbom)

    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    mismatched = sorted(
        name for name in set(expected) & set(actual) if expected[name] != actual[name]
    )
    if missing or extra or mismatched:
        details = []
        if missing:
            details.append("missing locked packages: " + ", ".join(missing))
        if extra:
            details.append("unlocked Python packages: " + ", ".join(extra))
        if mismatched:
            details.append("version mismatches: " + ", ".join(
                f"{name} expected {expected[name]} found {actual[name]}" for name in mismatched
            ))
        raise ValueError("; ".join(details))

    return {
        "schema": "worldos-python-image-lock-reconciliation/v1",
        "decision": "PASS",
        "scope": "Python distributions in the production API image versus the Linux CPython 3.12 production lock",
        "target_environment": TARGET_MARKERS,
        "requirements_lock_sha256": hashlib.sha256(lock_bytes).hexdigest(),
        "image_sbom_sha256": hashlib.sha256(sbom_bytes).hexdigest(),
        "matched_package_count": len(expected),
        "matched_packages": [{"name": name, "version": expected[name]} for name in sorted(expected)],
        "lock_entries_excluded_by_platform_marker": excluded,
    }


def serialize_report(report: dict[str, Any]) -> bytes:
    return (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", type=Path, help="write a deterministic reconciliation report")
    mode.add_argument("--verify", type=Path, help="require this report to match the current lock and image SBOM")
    parser.add_argument("--lock", type=Path, required=True, help="production Python requirements lock")
    parser.add_argument("--sbom", type=Path, required=True, help="CycloneDX SBOM for the built image")
    args = parser.parse_args(argv)
    try:
        expected = serialize_report(reconcile(args.lock, args.sbom))
        if args.create:
            args.create.write_bytes(expected)
            print(f"OK: wrote Python image/lock reconciliation report to {args.create}")
        else:
            observed = json.loads(args.verify.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
            if serialize_report(observed) != expected:
                raise ValueError("reconciliation report does not match the current lock and image SBOM")
            print("OK: every installed Python package in the image matches the Linux production lock")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: image dependency reconciliation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
