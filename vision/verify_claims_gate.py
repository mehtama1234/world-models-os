"""Fail closed unless every vision document remains in Meaning Review draft."""

import re
import sys
from pathlib import Path


EXPECTED_REVIEW_STATUS = "draft_awaiting_meaning_review"


def violations(document: Path) -> list[str]:
    header = "\n".join(document.read_text(encoding="utf-8").splitlines()[:12])
    review_statuses = re.findall(r"(?m)^review_status:\s*(.*?)\s*$", header)
    claims_flags = re.findall(r"(?m)^claims_allowed:\s*(.*?)\s*$", header)
    errors = []

    normalized_statuses = [value.strip().strip("\"'") for value in review_statuses]
    if normalized_statuses != [EXPECTED_REVIEW_STATUS]:
        errors.append(
            f"expected one review_status={EXPECTED_REVIEW_STATUS!r}, "
            f"found {normalized_statuses!r}"
        )
    normalized_claims = [value.strip().lower() for value in claims_flags]
    if normalized_claims != ["false"]:
        errors.append(f"expected one claims_allowed=false, found {normalized_claims!r}")
    return errors


def main() -> int:
    documents = sorted(Path(__file__).parent.glob("*.md"))
    if not documents:
        print("No vision Markdown documents found.", file=sys.stderr)
        return 1

    failures = 0
    for document in documents:
        errors = violations(document)
        if errors:
            failures += 1
            print(f"FAIL {document}: {'; '.join(errors)}", file=sys.stderr)

    if failures:
        print(f"{failures}/{len(documents)} vision documents violate the draft-only gate.", file=sys.stderr)
        return 1

    print(
        f"OK: all {len(documents)} vision Markdown documents set "
        f"review_status={EXPECTED_REVIEW_STATUS} and claims_allowed=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
