"""Verify local SHA-256 pins recorded in the overall North Star review."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
REVIEW_PATH = REPOSITORY_ROOT / "vision" / "OVERALL-NORTH-STAR-REVIEW.md"
PIN_ROW = re.compile(r"^\|\s+`(?P<path>[^`]+)`\s+\|\s+`(?P<digest>[^`]+)`\s+\|")


def source_pin_violations(review_path: Path, repository_root: Path) -> list[str]:
    """Return malformed, missing, unsafe, or stale local source pin entries."""
    violations = []
    pins_found = 0
    root = repository_root.resolve()

    for line_number, line in enumerate(review_path.read_text(encoding="utf-8").splitlines(), 1):
        match = PIN_ROW.match(line)
        if not match:
            continue
        pins_found += 1
        source = match.group("path")
        expected = match.group("digest")
        relative_path = PurePosixPath(source)
        if (
            relative_path.is_absolute()
            or not relative_path.parts
            or ".." in relative_path.parts
            or not re.fullmatch(r"[0-9a-f]{64}", expected)
        ):
            violations.append(f"line {line_number}: malformed or unsafe local source pin {source!r}")
            continue

        path = (root / Path(*relative_path.parts)).resolve()
        if not path.is_relative_to(root):
            violations.append(f"line {line_number}: local source pin escapes repository: {source}")
            continue
        if not path.is_file():
            violations.append(f"line {line_number}: pinned local source does not exist: {source}")
            continue

        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            violations.append(
                f"line {line_number}: stale SHA-256 for {source}: expected {expected}, actual {actual}"
            )

    if pins_found == 0:
        violations.append("no local source pins found in the North Star review")
    return violations


def main() -> int:
    violations = source_pin_violations(REVIEW_PATH, REPOSITORY_ROOT)
    if violations:
        print("North Star local source pin verification failed:")
        for violation in violations:
            print(f"- {violation}")
        return 1

    count = sum(
        1 for line in REVIEW_PATH.read_text(encoding="utf-8").splitlines()
        if PIN_ROW.match(line)
    )
    print(f"OK: verified {count} local SHA-256 source pins in {REVIEW_PATH.relative_to(REPOSITORY_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
