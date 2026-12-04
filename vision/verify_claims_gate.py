"""Fail closed unless every vision document remains in Meaning Review draft."""

import json
import re
import sys
from pathlib import Path


EXPECTED_REVIEW_STATUS = "draft_awaiting_meaning_review"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
FINDINGS_LEDGER = REPOSITORY_ROOT / "papers" / "findings-ledger.json"


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key {key!r}")
        result[key] = value
    return result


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


def findings_ledger_violations(ledger: Path) -> list[str]:
    try:
        data = json.loads(
            ledger.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_object
        )
    except (OSError, ValueError) as exc:
        return [f"cannot read valid unambiguous JSON: {exc}"]
    if not isinstance(data, dict):
        return ["expected a JSON object"]

    errors = []
    if data.get("review_status") != EXPECTED_REVIEW_STATUS:
        errors.append(
            f"expected review_status={EXPECTED_REVIEW_STATUS!r}, "
            f"found {data.get('review_status')!r}"
        )
    if data.get("claims_allowed") is not False:
        errors.append(f"expected claims_allowed=false, found {data.get('claims_allowed')!r}")
    if not isinstance(data.get("papers"), list) or not data["papers"]:
        errors.append("expected a non-empty papers list")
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

    ledger_errors = findings_ledger_violations(FINDINGS_LEDGER)
    if ledger_errors:
        failures += 1
        print(f"FAIL {FINDINGS_LEDGER}: {'; '.join(ledger_errors)}", file=sys.stderr)

    if failures:
        print(f"{failures} document or ledger entries violate the draft-only gate.", file=sys.stderr)
        return 1

    print(
        f"OK: findings ledger and all {len(documents)} vision Markdown documents set "
        f"review_status={EXPECTED_REVIEW_STATUS} and claims_allowed=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
