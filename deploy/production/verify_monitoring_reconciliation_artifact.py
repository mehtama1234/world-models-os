#!/usr/bin/env python3
"""Bind the retained synthetic monitoring receipt to its GitHub Actions run."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from monitoring_live_reconciliation_acceptance import validate_receipt
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "releases"))

API_ROOT = "https://api.github.com"
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_RECEIPT_BYTES = 64 * 1024


class ArtifactError(ValueError):
    """A receipt or its hosted artifact/run binding is invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ArtifactError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_json(path: Path, label: str) -> tuple[dict[str, Any], bytes]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RECEIPT_BYTES:
        raise ArtifactError(f"{label} must be a regular file no larger than 64 KiB")
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda token: (_ for _ in ()).throw(ArtifactError(token)))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"{label} is not unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ArtifactError(f"{label} root must be an object")
    return value, raw


def verify_artifact_binding(
    receipt_path: Path,
    *,
    repository: str,
    source_commit: str,
    run_id: int,
    run: dict[str, Any],
    artifacts_response: dict[str, Any],
    acceptance_script_path: Path,
) -> dict[str, Any]:
    if not REPOSITORY_RE.fullmatch(repository) or any(part in {".", ".."} for part in repository.split("/")):
        raise ArtifactError("repository must be owner/name")
    if not COMMIT_RE.fullmatch(source_commit):
        raise ArtifactError("source commit must be a full lowercase Git SHA")
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id < 1:
        raise ArtifactError("workflow run ID must be a positive integer")
    if (run.get("id") != run_id or run.get("head_sha") != source_commit
            or run.get("head_branch") != "main" or run.get("status") != "completed"
            or run.get("conclusion") != "success"):
        raise ArtifactError("GitHub workflow run identity or conclusion does not match")
    if (run.get("name") != "WorldOS CI Gate" or run.get("path") != ".github/workflows/worldos-ci.yml"
            or not isinstance(run.get("head_repository"), dict)
            or run["head_repository"].get("full_name") != repository):
        raise ArtifactError("GitHub workflow run is not the expected same-repository WorldOS main run")

    expected_name = f"worldos-monitoring-acceptance-{source_commit}-run-{run_id}"
    artifacts = artifacts_response.get("artifacts")
    if not isinstance(artifacts, list):
        raise ArtifactError("GitHub artifact response does not contain an artifacts list")
    matching = [item for item in artifacts if isinstance(item, dict) and item.get("name") == expected_name]
    if len(matching) != 1:
        raise ArtifactError("the run must contain exactly one matching monitoring reconciliation artifact")
    artifact = matching[0]
    artifact_run = artifact.get("workflow_run")
    if (artifact.get("expired") is not False or not isinstance(artifact.get("id"), int)
            or artifact.get("id") < 1 or not isinstance(artifact.get("size_in_bytes"), int)
            or isinstance(artifact.get("size_in_bytes"), bool) or artifact["size_in_bytes"] <= 0
            or not isinstance(artifact_run, dict) or artifact_run.get("id") != run_id
            or artifact_run.get("head_sha") != source_commit or artifact_run.get("head_branch") != "main"):
        raise ArtifactError("GitHub artifact metadata is expired, malformed, or bound to another run")
    archive_digest = artifact.get("digest")
    if not isinstance(archive_digest, str) or not archive_digest.startswith("sha256:") or not SHA256_RE.fullmatch(archive_digest[7:]):
        raise ArtifactError("GitHub artifact archive digest is missing or malformed")
    archive_url = artifact.get("archive_download_url")
    expected_archive_url = f"{API_ROOT}/repos/{repository}/actions/artifacts/{artifact['id']}/zip"
    if archive_url != expected_archive_url:
        raise ArtifactError("GitHub artifact download URL does not match the expected repository and artifact ID")
    for key in ("created_at", "expires_at"):
        if not isinstance(artifact.get(key), str) or not artifact[key]:
            raise ArtifactError(f"GitHub artifact {key} is missing")
    try:
        created_at = datetime.fromisoformat(artifact["created_at"].replace("Z", "+00:00"))
        expires_at = datetime.fromisoformat(artifact["expires_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ArtifactError("GitHub artifact timestamps are invalid") from exc
    if (created_at.tzinfo is None or expires_at.tzinfo is None or expires_at <= created_at
            or expires_at <= datetime.now(timezone.utc)):
        raise ArtifactError("GitHub artifact timestamps are expired or invalid")

    receipt, raw = _read_json(receipt_path, "monitoring reconciliation receipt")
    try:
        validate_receipt(receipt, source_commit=source_commit, repository=repository, workflow_run_id=run_id)
    except (TypeError, ValueError) as exc:
        raise ArtifactError("receipt contents do not match the hosted commit, repository, or run") from exc
    actual_script_digest = hashlib.sha256(acceptance_script_path.read_bytes()).hexdigest()
    if receipt.get("acceptance_script_sha256") != actual_script_digest:
        raise ArtifactError("receipt acceptance script digest does not match the checked out source")
    if (receipt.get("decision") != "PASS" or receipt.get("runtime_identity") != "UNKNOWN"
            or receipt.get("assertions_authenticated") is not False):
        raise ArtifactError("receipt must remain a synthetic PASS with runtime identity UNKNOWN")

    return {
        "schema_version": 1,
        "decision": "ACCEPTED_SYNTHETIC_MONITORING_RECONCILIATION_ARTIFACT",
        "repository": repository,
        "source_commit": source_commit,
        "workflow_run_id": run_id,
        "verification_run_id": None,
        "artifact_id": artifact["id"],
        "artifact_name": expected_name,
        "artifact_archive_sha256": archive_digest[7:],
        "artifact_size_bytes": artifact["size_in_bytes"],
        "receipt_sha256": hashlib.sha256(raw).hexdigest(),
        "acceptance_script_sha256": actual_script_digest,
        "artifact_created_at": artifact["created_at"],
        "artifact_expires_at": artifact["expires_at"],
        "github_metadata_source": "GitHub Actions REST API; unsigned metadata",
        "assertions_authenticated": False,
        "production_identity_verified": False,
        "scope": "same-host disposable monitoring API semantic reconciliation only; not production identity, source-system truth, reviewer qualification, or field evidence",
    }


def _get_json(url: str, *, opener: Callable[..., Any], token: str | None) -> dict[str, Any]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "worldos-monitoring-artifact-verifier",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    with opener(request, timeout=20) as response:
        value = json.load(response)
    if not isinstance(value, dict):
        raise ArtifactError("GitHub API returned a non-object response")
    return value


def verify_hosted_artifact(
    receipt_path: Path,
    *,
    repository: str,
    source_commit: str,
    run_id: int,
    acceptance_script_path: Path,
    opener: Callable[..., Any] = urlopen,
    token: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    base = f"{API_ROOT}/repos/{repository}/actions/runs/{run_id}"
    from verify_ci import verify_run

    ci_report = verify_run(repository, str(run_id), source_commit, opener=opener, token=token)
    run = _get_json(base, opener=opener, token=token)
    artifacts = _get_json(f"{base}/artifacts?per_page=100", opener=opener, token=token)
    report = verify_artifact_binding(
        receipt_path, repository=repository, source_commit=source_commit, run_id=run_id,
        run=run, artifacts_response=artifacts, acceptance_script_path=acceptance_script_path,
    )
    return report, ci_report


def prepare_release_record(template_path: Path, output_path: Path, *, artifact_report: dict[str, Any],
                           ci_report: dict[str, Any]) -> str:
    from verify_ci import serialize_report
    from validate_record import validate_record

    record, _ = _read_json(template_path, "release record template")
    if record.get("schema_version") != 6 or record.get("decision") != "NOT_RUN":
        raise ArtifactError("monitoring artifact evidence can only extend a schema-v6 NOT_RUN record")
    commit = artifact_report["source_commit"]
    repository = artifact_report["repository"]
    run_id = artifact_report["workflow_run_id"]
    expected_jobs = {"platform-acceptance": "success", "postgres-backup-integration": "success",
                     "zero-gpu-labs": "success"}
    if (ci_report.get("repository") != repository or ci_report.get("run_id") != run_id
            or ci_report.get("source_commit") != commit or ci_report.get("run_conclusion") != "success"
            or ci_report.get("jobs") != expected_jobs):
        raise ArtifactError("hosted CI report does not bind all required success gates to this artifact")
    if record.get("source_commit") not in (None, commit):
        raise ArtifactError("release record source commit does not match the monitoring receipt")
    ci = record.get("ci")
    checks = record.get("checks")
    if not isinstance(ci, dict) or not isinstance(checks, dict):
        raise ArtifactError("release record CI binding or checks are invalid")
    for field, expected in (("repository", repository), ("run_id", run_id), ("source_commit", commit)):
        if ci.get(field) not in (None, expected):
            raise ArtifactError(f"release record CI {field} does not match the monitoring artifact")
    old_jobs = ci.get("jobs")
    old_jobs_unset = isinstance(old_jobs, dict) and set(old_jobs) == set(expected_jobs) and all(
        value is None for value in old_jobs.values()
    )
    if old_jobs not in (None, {}, expected_jobs) and not old_jobs_unset:
        raise ArtifactError("release record CI jobs do not match the completed hosted run")
    for check_name in ("exact_commit_ci", "private_telemetry_and_alerting"):
        check = checks.get(check_name)
        if (not isinstance(check, dict) or check.get("status") != "NOT_RUN"
                or not isinstance(check.get("evidence"), list)):
            raise ArtifactError(f"checks.{check_name} must remain NOT_RUN with an evidence list")
    ci_digest = hashlib.sha256(serialize_report(ci_report)).hexdigest()
    receipt_digest = hashlib.sha256((json.dumps(artifact_report, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
    ci_ref = f"evidence://hosted-ci/{repository}/{run_id}/monitoring-reconciliation-ci"
    receipt_ref = f"evidence://hosted-ci/{repository}/{run_id}/monitoring-reconciliation-artifact"
    for check_name, ref, digest in (("exact_commit_ci", ci_ref, ci_digest),
                                    ("private_telemetry_and_alerting", receipt_ref, receipt_digest)):
        evidence = checks[check_name]["evidence"]
        if any(isinstance(item, dict) and item.get("ref") == ref for item in evidence):
            raise ArtifactError(f"{check_name} already contains this evidence reference")
        evidence.append({"ref": ref, "sha256": digest})
    record["source_commit"] = commit
    ci.update({"repository": repository, "run_id": run_id, "source_commit": commit,
               "jobs": ci_report["jobs"]})
    errors = validate_record(record)
    if errors:
        raise ArtifactError("prepared release record failed structural validation: " + "; ".join(errors))
    raw = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode()
    fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
    if stat.S_IMODE(output_path.stat().st_mode) != 0o600:
        raise ArtifactError("prepared release record must have mode 0600")
    return hashlib.sha256(raw).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--workflow-run-id", required=True, type=int)
    parser.add_argument("--verification-run-id", required=True, type=int)
    parser.add_argument("--report-out", required=True, type=Path)
    parser.add_argument("--release-record-template", required=True, type=Path)
    parser.add_argument("--release-record-out", required=True, type=Path)
    args = parser.parse_args()
    try:
        report, ci_report = verify_hosted_artifact(
            args.receipt, repository=args.repository, source_commit=args.source_commit,
            run_id=args.workflow_run_id,
            acceptance_script_path=Path(__file__).with_name("monitoring_live_reconciliation_acceptance.py"),
            token=os.environ.get("GITHUB_TOKEN"),
        )
        if args.verification_run_id < 1:
            raise ArtifactError("verification workflow run ID must be a positive integer")
        report["verification_run_id"] = args.verification_run_id
        raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")
        fd = os.open(args.report_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        ci_raw = (json.dumps(ci_report, sort_keys=True, indent=2) + "\n").encode("utf-8")
        ci_path = args.report_out.with_name("ci-verification.json")
        ci_fd = os.open(ci_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(ci_fd, "wb") as stream:
            stream.write(ci_raw)
        prepared_digest = prepare_release_record(
            args.release_record_template, args.release_record_out, artifact_report=report, ci_report=ci_report,
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: monitoring reconciliation artifact verification failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"artifact_verification": report, "prepared_release_record_sha256": prepared_digest}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
