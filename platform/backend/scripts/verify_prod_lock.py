#!/usr/bin/env python3
"""Check that the production hash lock covers current direct dependencies."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version


ROOT = Path(__file__).resolve().parents[3]
PROJECT = ROOT / "platform/backend/pyproject.toml"
LOCK = ROOT / "platform/backend/requirements-prod.lock"
HEADER = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s\\]+)(?:\s*;.*)?\s*\\$")
HASH = re.compile(r"^--hash=sha256:[0-9a-f]{64}$")


def parse_lock(text: str) -> tuple[dict[str, tuple[str, bool]], list[str]]:
    locked: dict[str, tuple[str, bool]] = {}
    errors: list[str] = []
    current: str | None = None
    def finish() -> None:
        if current is not None:
            version, has_hash = locked[current]
            locked[current] = (version, has_hash)
            if not has_hash:
                errors.append(f"{current}=={version} has no SHA-256 artifact hash")

    for number, line in enumerate(text.splitlines(), start=1):
        header = HEADER.match(line)
        if header:
            finish()
            name = canonicalize_name(header.group(1))
            if name in locked:
                errors.append(f"duplicate lock entry for {name} at line {number}")
            locked[name] = (header.group(2), False)
            current = name
            continue
        if current is None or not line.lstrip().startswith("--hash="):
            continue
        value = line.strip().rstrip("\\").strip()
        if not HASH.fullmatch(value):
            errors.append(f"invalid hash entry at line {number}")
            continue
        locked[current] = (locked[current][0], True)
    finish()
    return locked, errors


def verify_lock(project_path: Path = PROJECT, lock_path: Path = LOCK) -> list[str]:
    project = tomllib.loads(project_path.read_text(encoding="utf-8"))
    locked, errors = parse_lock(lock_path.read_text(encoding="utf-8"))
    dependencies = list(project.get("project", {}).get("dependencies", []))
    dependencies += project.get("project", {}).get("optional-dependencies", {}).get("services", [])

    for declaration in dependencies:
        requirement = Requirement(declaration)
        name = canonicalize_name(requirement.name)
        entry = locked.get(name)
        if entry is None:
            errors.append(f"production dependency {name} is missing from the hash lock")
            continue
        try:
            version = Version(entry[0])
        except InvalidVersion:
            errors.append(f"lock entry for {name} has an invalid version")
            continue
        if requirement.specifier and not requirement.specifier.contains(version, prereleases=True):
            errors.append(
                f"locked {name}=={version} does not satisfy pyproject requirement {requirement.specifier}"
            )
    return errors


def main() -> int:
    errors = verify_lock()
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("OK: production dependencies satisfy the SHA-256-pinned lock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
