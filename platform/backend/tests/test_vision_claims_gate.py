import importlib.util
import json
from pathlib import Path

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
GATE_PATH = REPOSITORY_ROOT / "vision" / "verify_claims_gate.py"
SPEC = importlib.util.spec_from_file_location("vision_claims_gate", GATE_PATH)
assert SPEC and SPEC.loader
GATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GATE)


def test_vision_document_with_draft_only_metadata_passes(tmp_path):
    document = tmp_path / "draft.md"
    document.write_text(
        '# Draft\n\nreview_status: "draft_awaiting_meaning_review"\n'
        "claims_allowed: false\n\nBody.\n",
        encoding="utf-8",
    )

    assert GATE.violations(document) == []


def test_findings_ledger_with_draft_only_metadata_passes(tmp_path):
    ledger = tmp_path / "findings-ledger.json"
    ledger.write_text(
        '{"review_status":"draft_awaiting_meaning_review",'
        '"claims_allowed":false,"papers":[{}]}',
        encoding="utf-8",
    )

    assert GATE.findings_ledger_violations(ledger) == []


def test_findings_ledger_gate_rejects_duplicate_review_fields(tmp_path):
    ledger = tmp_path / "findings-ledger.json"
    ledger.write_text(
        '{"review_status":"draft_awaiting_meaning_review",'
        '"claims_allowed":true,"claims_allowed":false,"papers":[{}]}',
        encoding="utf-8",
    )

    assert "duplicate JSON object key 'claims_allowed'" in "; ".join(
        GATE.findings_ledger_violations(ledger)
    )


@pytest.mark.parametrize(
    ("data", "expected_error"),
    [
        (
            {"review_status": "accepted", "claims_allowed": False, "papers": [{}]},
            "expected review_status",
        ),
        (
            {
                "review_status": "draft_awaiting_meaning_review",
                "claims_allowed": True,
                "papers": [{}],
            },
            "claims_allowed=false",
        ),
        (
            {
                "review_status": "draft_awaiting_meaning_review",
                "claims_allowed": False,
                "papers": [],
            },
            "non-empty papers list",
        ),
    ],
)
def test_findings_ledger_gate_rejects_invalid_claim_state(tmp_path, data, expected_error):
    ledger = tmp_path / "findings-ledger.json"
    ledger.write_text(json.dumps(data), encoding="utf-8")

    assert expected_error in "; ".join(GATE.findings_ledger_violations(ledger))


@pytest.mark.parametrize(
    ("metadata", "expected_error"),
    [
        ('claims_allowed: false\n', "review_status"),
        (
            'review_status: "draft_awaiting_meaning_review"\nclaims_allowed: true\n',
            "claims_allowed=false",
        ),
        (
            'review_status: "draft_awaiting_meaning_review"\n'
            'review_status: "draft_awaiting_meaning_review"\nclaims_allowed: false\n',
            "one review_status",
        ),
        (
            'review_status: "draft_awaiting_meaning_review"\n'
            "claims_allowed: false\nclaims_allowed: true\n",
            "claims_allowed=false",
        ),
    ],
)
def test_vision_claim_gate_rejects_invalid_or_duplicate_metadata(
    tmp_path, metadata, expected_error
):
    document = tmp_path / "invalid.md"
    document.write_text(f"# Draft\n\n{metadata}\nBody.\n", encoding="utf-8")

    assert expected_error in "; ".join(GATE.violations(document))
