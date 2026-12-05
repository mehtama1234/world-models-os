import hashlib
import json
from pathlib import Path

import pytest

from verify_acceptance_record import CHECK_IDS, validate_record, _read_record


def _record(evidence_root: Path):
    evidence = evidence_root / "gateway.txt"
    evidence.write_text("synthetic operator evidence\n", encoding="utf-8")
    digest = hashlib.sha256(evidence.read_bytes()).hexdigest()
    record = json.loads(Path(__file__).with_name("acceptance-record.template.json").read_text())
    record["record_id"] = "mesh-acceptance-001"
    for check_id in CHECK_IDS:
        record["checks"][check_id] = {
            "status": "PASS",
            "evidence": [{"path": "gateway.txt", "sha256": digest}],
        }
    record["decision"] = "READY_FOR_INDEPENDENT_REVIEW"
    record["scope"] = {
        "window_start_utc": "2026-01-01T00:00:00Z",
        "window_end_utc": "2026-01-01T01:00:00Z",
        "gateway_deployment_ref": "deployment-ref",
        "gateway_config_sha256": "a" * 64,
        "load_profile_ref": "load-profile-ref",
        "workers": [
            {"worker_id": "edge-a", "deployment_ref": "deployment-a",
             "host_owner_ref": "owner-a", "network_path_ref": "path-a",
             "adapter": "probe-adapter", "revision": "r1", "hardware": "edge",
             "operations": ["probe"]},
            {"worker_id": "edge-b", "deployment_ref": "deployment-b",
             "host_owner_ref": "owner-b", "network_path_ref": "path-b",
             "adapter": "probe-adapter", "revision": "r1", "hardware": "edge",
             "operations": ["probe"]},
        ],
    }
    return record


def test_template_is_not_run_and_preserves_unverified_boundary(tmp_path):
    template = json.loads(Path(__file__).with_name("acceptance-record.template.json").read_text())
    template["record_id"] = "mesh-template-001"
    report = validate_record(template, tmp_path)
    assert report["decision"] == "NOT_RUN"
    assert report["assertions_authenticated"] is False
    assert report["operator_facts_status"] == "OPERATOR_REPORTED_UNVERIFIED"


def test_complete_packet_is_ready_for_review_but_not_a_pass(tmp_path):
    record = _record(tmp_path)
    report = validate_record(record, tmp_path)
    assert report["decision"] == "READY_FOR_INDEPENDENT_REVIEW"
    assert report["review_status"] == "NOT_RUN"
    assert report["assertions_authenticated"] is False
    assert len(report["verified_evidence_files"]) == len(CHECK_IDS)


def test_evidence_byte_change_is_rejected(tmp_path):
    record = _record(tmp_path)
    (tmp_path / "gateway.txt").write_text("changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        validate_record(record, tmp_path)


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "bad\\path"])
def test_unsafe_evidence_paths_are_rejected(tmp_path, path):
    record = _record(tmp_path)
    record["checks"][CHECK_IDS[0]]["evidence"][0]["path"] = path
    with pytest.raises(ValueError, match="evidence file invalid"):
        validate_record(record, tmp_path)


def test_symlink_evidence_is_rejected(tmp_path):
    record = _record(tmp_path)
    target = tmp_path / "gateway.txt"
    link = tmp_path / "linked.txt"
    link.symlink_to(target)
    record["checks"][CHECK_IDS[0]]["evidence"][0]["path"] = link.name
    with pytest.raises(ValueError, match="symlinks"):
        validate_record(record, tmp_path)


def test_two_worker_claims_with_same_owner_are_not_review_ready(tmp_path):
    record = _record(tmp_path)
    record["scope"]["workers"][1]["host_owner_ref"] = "owner-a"
    with pytest.raises(ValueError, match="distinct reported host-owner"):
        validate_record(record, tmp_path)


def test_failures_derive_hold_and_incomplete_stays_not_run(tmp_path):
    record = _record(tmp_path)
    record["checks"]["fault_recovery"] = {"status": "FAIL", "evidence": []}
    record["decision"] = "HOLD"
    assert validate_record(record, tmp_path)["decision"] == "HOLD"
    record["checks"]["fault_recovery"] = {"status": "UNKNOWN", "evidence": []}
    record["decision"] = "NOT_RUN"
    assert validate_record(record, tmp_path)["decision"] == "NOT_RUN"


def test_malformed_decision_and_check_status_do_not_crash(tmp_path):
    record = _record(tmp_path)
    record["decision"] = []
    with pytest.raises(ValueError, match="decision is invalid"):
        validate_record(record, tmp_path)
    record = _record(tmp_path)
    record["checks"][CHECK_IDS[0]]["status"] = []
    with pytest.raises(ValueError, match="status is invalid"):
        validate_record(record, tmp_path)
    record = _record(tmp_path)
    record["review"]["review_status"] = []
    with pytest.raises(ValueError, match="review_status must remain"):
        validate_record(record, tmp_path)


def test_duplicate_record_keys_are_rejected(tmp_path):
    path = tmp_path / "record.json"
    path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON key"):
        _read_record(path)


def test_record_rejects_claimed_review_status_before_review(tmp_path):
    record = _record(tmp_path)
    record["review"]["review_status"] = "OPERATOR_REPORTED_UNVERIFIED"
    record["review"].update({"operator_principal": "op", "independent_reviewer_principal": "reviewer",
                              "reviewed_utc": "2026-01-01T02:00:00Z"})
    with pytest.raises(ValueError, match="pre-review packet"):
        validate_record(record, tmp_path)
