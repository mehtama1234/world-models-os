#!/usr/bin/env python3
"""Bind a verified synthetic alert report to a NOT_RUN release review record."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

PRODUCTION_DIR = Path(__file__).resolve().parents[1] / "production"
sys.path.insert(0, str(PRODUCTION_DIR))
from record_alert_lifecycle import verify_report  # noqa: E402
from validate_record import validate_record  # noqa: E402
from verify_ci import serialize_report, verify_run  # noqa: E402

COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_record(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 5 * 1024 * 1024:
        raise ValueError("release record must be a regular file no larger than 5 MiB")
    try:
        record = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("release record is not unambiguous JSON") from exc
    if not isinstance(record, dict):
        raise ValueError("release record must be a JSON object")
    return record


def _write_exclusive(path: Path, payload: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)


def prepare_record(
    record_path: Path,
    alert_report_path: Path,
    output_path: Path,
    *,
    evidence_ref: str,
    ci_evidence_ref: str,
    expected_commit: str,
    repository: str,
    run_id: int,
    opener: Callable[..., Any] = urlopen,
    token: str | None = None,
) -> tuple[str, dict[str, Any]]:
    if not COMMIT_RE.fullmatch(expected_commit):
        raise ValueError("source commit must be a full lowercase Git SHA")
    if not REPOSITORY_RE.fullmatch(repository) or any(part in {".", ".."} for part in repository.split("/")):
        raise ValueError("repository must be owner/name")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id < 1:
        raise ValueError("workflow run ID must be a positive integer")
    for value, name in ((evidence_ref, "alert report"), (ci_evidence_ref, "hosted CI report")):
        if not isinstance(value, str) or not value.startswith("evidence://") or len(value) > 2048:
            raise ValueError(f"{name} reference must be a governed evidence:// reference")
    if evidence_ref == ci_evidence_ref:
        raise ValueError("alert report and hosted CI evidence references must differ")

    alert_digest, _ = verify_report(
        alert_report_path,
        expected_commit=expected_commit,
        expected_repository=repository,
        expected_run_id=run_id,
    )
    ci_report = verify_run(
        repository, str(run_id), expected_commit, opener=opener, token=token,
    )
    record = _read_record(record_path)
    if record.get("schema_version") != 6 or record.get("decision") != "NOT_RUN":
        raise ValueError("alert evidence can only be added to a schema-v6 NOT_RUN release record")
    if record.get("source_commit") not in (None, expected_commit):
        raise ValueError("release record source commit does not match the alert report")
    checks = record.get("checks")
    if not isinstance(checks, dict):
        raise ValueError("release record checks are invalid")
    existing_ci = record.get("ci")
    if not isinstance(existing_ci, dict):
        raise ValueError("release record hosted CI binding is invalid")
    for field, expected in (
        ("repository", repository), ("run_id", run_id), ("source_commit", expected_commit),
    ):
        if existing_ci.get(field) not in (None, expected):
            raise ValueError(f"release record CI {field} does not match the alert report")
    for check_name in ("exact_commit_ci", "private_telemetry_and_alerting"):
        check = checks.get(check_name)
        if (not isinstance(check, dict) or check.get("status") != "NOT_RUN"
                or not isinstance(check.get("evidence"), list)):
            raise ValueError(f"checks.{check_name} must remain NOT_RUN with an evidence array")
    existing_alert_refs = checks["private_telemetry_and_alerting"]["evidence"]
    existing_ci_refs = checks["exact_commit_ci"]["evidence"]
    if any(item.get("ref") == evidence_ref for item in existing_alert_refs if isinstance(item, dict)):
        raise ValueError("alert report evidence reference is already present")
    if any(item.get("ref") == ci_evidence_ref for item in existing_ci_refs if isinstance(item, dict)):
        raise ValueError("hosted CI evidence reference is already present")

    ci_bytes = serialize_report(ci_report)
    ci_digest = hashlib.sha256(ci_bytes).hexdigest()
    existing_jobs = existing_ci.get("jobs")
    jobs_unset = isinstance(existing_jobs, dict) and all(
        value is None for value in existing_jobs.values()
    )
    jobs_placeholder = existing_jobs in (None, {}, ci_report["jobs"]) or (
        jobs_unset and set(existing_jobs) == set(ci_report["jobs"])
    )
    if not jobs_placeholder:
        raise ValueError("release record CI jobs do not match the hosted run")
    checks["private_telemetry_and_alerting"]["evidence"].append(
        {"ref": evidence_ref, "sha256": alert_digest}
    )
    checks["exact_commit_ci"]["evidence"].append(
        {"ref": ci_evidence_ref, "sha256": ci_digest}
    )
    record["source_commit"] = expected_commit
    existing_ci.update({
        "repository": ci_report["repository"],
        "run_id": ci_report["run_id"],
        "source_commit": ci_report["source_commit"],
        "jobs": ci_report["jobs"],
    })
    if record["decision"] != "NOT_RUN":
        raise ValueError("release decision must remain NOT_RUN")
    errors = validate_record(record)
    if errors:
        raise ValueError("prepared release record failed structural validation: " + "; ".join(errors))
    raw = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("utf-8")
    _write_exclusive(output_path, raw)
    return hashlib.sha256(raw).hexdigest(), record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True, type=Path)
    parser.add_argument("--alert-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--evidence-ref", required=True)
    parser.add_argument("--ci-evidence-ref", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--workflow-run-id", required=True, type=int)
    args = parser.parse_args()
    try:
        digest, record = prepare_record(
            args.record, args.alert_report, args.output,
            evidence_ref=args.evidence_ref,
            ci_evidence_ref=args.ci_evidence_ref,
            expected_commit=args.source_commit,
            repository=args.repository,
            run_id=args.workflow_run_id,
            token=os.environ.get("GITHUB_TOKEN"),
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: alert lifecycle release binding failed: {exc}", file=sys.stderr)
        return 2
    print(
        "PASS prepared NOT_RUN release evidence record "
        f"sha256={digest} source_commit={record['source_commit']} "
        f"workflow_run_id={record['ci']['run_id']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
