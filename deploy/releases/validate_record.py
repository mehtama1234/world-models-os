#!/usr/bin/env python3
"""Check an operator release record and verify hosted CI for a PASS record.

The record checks supplied evidence references; the CLI also queries GitHub for
the exact WorldOS CI run and requires its report digest in exact_commit_ci.
Neither step establishes deployment readiness or replaces a qualified review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from verify_ci import serialize_report, verify_run
from verify_build_provenance import verify_build_provenance
from verify_telemetry_retention import (
    MAX_PACKET_BYTES, _unique_object as _unique_retention_object,
    validate_telemetry_retention_record, verify_signature as verify_telemetry_signature,
)
from reviewer_authorization import verify_reviewer_credential as _verify_reviewer_credential
from verify_alert_delivery import (
    verify_packet as verify_alert_delivery_packet,
)
from verify_monitoring_attestation import (
    verify_attestation as verify_monitoring_attestation_packet,
)
from verify_runtime_monitoring_observation import (
    verify_observation as verify_runtime_monitoring_observation_packet,
)


REQUIRED_CHECKS = {
    "exact_commit_ci",
    "signed_build_provenance",
    "running_image_identity",
    "passport_and_evidence_chain",
    "named_owners_and_authority",
    "frozen_slos_and_safety_limits",
    "production_identity_and_worker_security",
    "private_telemetry_and_alerting",
    "database_recovery",
    "worker_mesh_acceptance",
    "baseline_and_stage_measurements",
    "rollback_and_event_chain",
    "recovery_decision",
    "independent_review",
}
STATUSES = {"PASS", "FAIL", "HOLD", "UNKNOWN", "NOT_RUN"}
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
IMAGE_REF_RE = re.compile(r"^.+@sha256:[0-9a-f]{64}$")
EVIDENCE_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
REQUIRED_CI_JOBS = {"platform-acceptance", "postgres-backup-integration", "zero-gpu-labs"}
RUNTIME_REPORT_SCOPE = "local Docker inspection; operator supplied and not remotely authenticated"
PRODUCTION_CONFIG_SCOPE = "local secret and endpoint configuration, Docker network existence, resolved Compose topology, and configured local Prometheus retention; does not verify image signatures, Docker host identity, OIDC provider behavior, off-host retention, or destination allowlists"
WORKER_TLS_MONITORING_SOURCES = {
    "monitor_source_sha256": "platform/backend/app/worker_tls_metrics.py",
    "alert_rules_sha256": "deploy/observability/worldos-alerts.yml",
    "alert_rule_tests_sha256": "deploy/observability/worldos-alerts.test.yml",
}
WORKER_TLS_MONITORED_BUNDLES = ["worker_ca", "gateway_client"]
WORKER_TLS_ALERT_NAMES = [
    "WorldOSWorkerTLSCertificateMonitorUnavailable",
    "WorldOSWorkerTLSCertificateRenewalRequired",
    "WorldOSWorkerTLSMaterialChanged",
]
ALERTMANAGER_POLICY_SOURCES = {
    "reference_config_sha256": "deploy/production/alertmanager.yml.example",
    "acceptance_source_sha256": "deploy/production/test_stack.sh",
}
ALERTMANAGER_REFERENCE_RECEIVER = "worldos-webhook"
ALERTMANAGER_ALLOWLIST_STATUS = "HOSTNAME_MATCHED"
MONITORING_TLS_FILES = {
    "reviewed_compose_overlay_sha256": "deploy/production/compose.monitoring-mtls.yaml.example",
    "prometheus_web_config": "deploy/production/prometheus-web.yml.example",
    "prometheus_mtls_config": "deploy/production/prometheus.mtls.yml.example",
    "alertmanager_web_config": "deploy/production/alertmanager-web.yml.example",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _utc(value: Any, field: str, errors: list[str]) -> datetime | None:
    if not isinstance(value, str):
        errors.append(f"{field} must be an ISO-8601 UTC timestamp")
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
    if parsed is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        errors.append(f"{field} must be an ISO-8601 UTC timestamp")
        return None
    return parsed


def validate_record(record: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]
    if record.get("schema_version") != 6:
        errors.append("schema_version must equal 6")
    decision = record.get("decision")
    if not isinstance(decision, str) or decision not in {"PASS", "HOLD", "NOT_RUN"}:
        errors.append("decision must be PASS, HOLD, or NOT_RUN")

    checks = record.get("checks")
    if not isinstance(checks, dict):
        errors.append("checks must be an object")
        checks = {}
    missing = REQUIRED_CHECKS - checks.keys()
    extra = checks.keys() - REQUIRED_CHECKS
    if missing:
        errors.append("missing checks: " + ", ".join(sorted(missing)))
    if extra:
        errors.append("unknown checks: " + ", ".join(sorted(extra)))

    all_pass = not missing and not extra
    for name in sorted(REQUIRED_CHECKS & checks.keys()):
        check = checks[name]
        if not isinstance(check, dict):
            errors.append(f"checks.{name} must be an object")
            all_pass = False
            continue
        status = check.get("status")
        evidence = check.get("evidence")
        if not isinstance(status, str) or status not in STATUSES:
            errors.append(f"checks.{name}.status must be one of {', '.join(sorted(STATUSES))}")
            all_pass = False
        if not isinstance(evidence, list):
            errors.append(f"checks.{name}.evidence must be an array of objects with ref and sha256")
            all_pass = False
            evidence = []
        for index, item in enumerate(evidence):
            if not isinstance(item, dict):
                errors.append(f"checks.{name}.evidence[{index}] must be an object")
                all_pass = False
                continue
            if not isinstance(item.get("ref"), str) or not item["ref"].strip():
                errors.append(f"checks.{name}.evidence[{index}].ref must be a non-empty governed reference")
                all_pass = False
            if not isinstance(item.get("sha256"), str) or not EVIDENCE_SHA_RE.fullmatch(item["sha256"]):
                errors.append(f"checks.{name}.evidence[{index}].sha256 must be a 64-character lowercase SHA-256 digest")
                all_pass = False
        if status == "PASS" and not evidence:
            errors.append(f"checks.{name} cannot PASS without a SHA-256-pinned evidence reference")
            all_pass = False
        if status != "PASS":
            all_pass = False

    if decision == "PASS":
        for field in ("release_id",):
            if not isinstance(record.get(field), str) or not record[field].strip():
                errors.append(f"{field} is required for a PASS decision")
        if not isinstance(record.get("source_commit"), str) or not COMMIT_RE.fullmatch(record["source_commit"]):
            errors.append("source_commit must be a full 40-character lowercase Git SHA for a PASS decision")
        if not isinstance(record.get("image_digest"), str) or not IMAGE_RE.fullmatch(record["image_digest"]):
            errors.append("image_digest must be sha256:<64 lowercase hex> for a PASS decision")
        runtime = record.get("runtime_image")
        if not isinstance(runtime, dict):
            errors.append("runtime_image must be an object for a PASS decision")
        else:
            for field in ("container_id", "report_ref"):
                if not isinstance(runtime.get(field), str) or not runtime[field].strip():
                    errors.append(f"runtime_image.{field} is required for a PASS decision")
            if runtime.get("source_commit") != record.get("source_commit"):
                errors.append("runtime_image.source_commit must match source_commit")
            provenance_for_runtime = record.get("build_provenance")
            provenance_image_ref = provenance_for_runtime.get("image_ref") if isinstance(provenance_for_runtime, dict) else None
            if runtime.get("image_ref") != provenance_image_ref:
                errors.append("runtime_image.image_ref must match build_provenance.image_ref")
            if not isinstance(runtime.get("image_config_id"), str) or not IMAGE_RE.fullmatch(runtime["image_config_id"]):
                errors.append("runtime_image.image_config_id must be sha256:<64 lowercase hex>")
            if not isinstance(runtime.get("report_sha256"), str) or not EVIDENCE_SHA_RE.fullmatch(runtime["report_sha256"]):
                errors.append("runtime_image.report_sha256 must be a 64-character lowercase SHA-256 digest")
            runtime_check = checks.get("running_image_identity")
            runtime_evidence = runtime_check.get("evidence", []) if isinstance(runtime_check, dict) else []
            if isinstance(runtime_evidence, list) and not any(
                isinstance(item, dict) and item.get("ref") == runtime.get("report_ref")
                and item.get("sha256") == runtime.get("report_sha256")
                for item in runtime_evidence
            ):
                errors.append("running_image_identity evidence must pin the recorded runtime report")
        provenance = record.get("build_provenance")
        if not isinstance(provenance, dict):
            errors.append("build_provenance must be an object for a PASS decision")
        else:
            ci_object = record.get("ci")
            ci_repository = ci_object.get("repository") if isinstance(ci_object, dict) else None
            if provenance.get("repository") != ci_repository:
                errors.append("build_provenance.repository must match ci.repository")
            for field in ("workflow", "run_id", "attestation_ref", "image_ref"):
                if not isinstance(provenance.get(field), (str, int)) or not str(provenance[field]).strip():
                    errors.append(f"build_provenance.{field} is required for a PASS decision")
            if provenance.get("source_commit") != record.get("source_commit"):
                errors.append("build_provenance.source_commit must match source_commit")
            if provenance.get("image_digest") != record.get("image_digest"):
                errors.append("build_provenance.image_digest must match image_digest")
            image_ref = provenance.get("image_ref")
            if not isinstance(image_ref, str) or not IMAGE_REF_RE.fullmatch(image_ref) or not image_ref.endswith("@" + str(record.get("image_digest"))):
                errors.append("build_provenance.image_ref must end with the recorded immutable image_digest")
            if not isinstance(provenance.get("sbom_digest"), str) or not IMAGE_RE.fullmatch(provenance["sbom_digest"]):
                errors.append("build_provenance.sbom_digest must be sha256:<64 lowercase hex>")
            if not isinstance(provenance.get("attestation_sha256"), str) or not EVIDENCE_SHA_RE.fullmatch(provenance["attestation_sha256"]):
                errors.append("build_provenance.attestation_sha256 must be a 64-character lowercase SHA-256 digest")
            proof_check = checks.get("signed_build_provenance")
            proof_evidence = proof_check.get("evidence", []) if isinstance(proof_check, dict) else []
            if isinstance(proof_evidence, list) and not any(
                isinstance(item, dict)
                and item.get("ref") == provenance.get("attestation_ref")
                and item.get("sha256") == provenance.get("attestation_sha256")
                for item in proof_evidence
            ):
                errors.append("signed_build_provenance evidence must pin the recorded attestation reference and digest")
        start = _utc(record.get("window_start_utc"), "window_start_utc", errors)
        end = _utc(record.get("window_end_utc"), "window_end_utc", errors)
        if start and end and start >= end:
            errors.append("window_end_utc must be later than window_start_utc")
        scope = record.get("scope")
        if not isinstance(scope, dict):
            errors.append("scope must be an object for a PASS decision")
        else:
            for field in ("sites", "task_strata", "hardware"):
                values = scope.get(field)
                if not isinstance(values, list) or not values or any(not isinstance(value, str) or not value.strip() for value in values):
                    errors.append(f"scope.{field} must contain at least one non-empty value")
            for field in ("candidate_revision", "incumbent_revision"):
                if not isinstance(scope.get(field), str) or not scope[field].strip():
                    errors.append(f"scope.{field} is required for a PASS decision")

        ci = record.get("ci")
        if not isinstance(ci, dict):
            errors.append("ci must be an object for a PASS decision")
        else:
            if not isinstance(ci.get("repository"), str) or not ci["repository"].strip():
                errors.append("ci.repository is required for a PASS decision")
            if not isinstance(ci.get("run_id"), (str, int)) or not str(ci["run_id"]).strip():
                errors.append("ci.run_id is required for a PASS decision")
            if ci.get("source_commit") != record.get("source_commit"):
                errors.append("ci.source_commit must match source_commit")
            jobs = ci.get("jobs")
            if not isinstance(jobs, dict):
                errors.append("ci.jobs must record required hosted job conclusions")
            else:
                missing_jobs = REQUIRED_CI_JOBS - jobs.keys()
                if missing_jobs:
                    errors.append("ci.jobs is missing: " + ", ".join(sorted(missing_jobs)))
                failed_jobs = [name for name in REQUIRED_CI_JOBS & jobs.keys() if jobs[name] != "success"]
                if failed_jobs:
                    errors.append("required hosted CI jobs must conclude success: " + ", ".join(sorted(failed_jobs)))
        if not all_pass:
            errors.append("decision cannot be PASS unless every required check is PASS with evidence")

    return errors


def verify_pass_ci(
    record: dict[str, Any],
    report_path: Path,
    *,
    opener=urlopen,
    token: str | None = None,
) -> str:
    """Recheck GitHub metadata and require its stable report digest in the record."""
    ci = record["ci"]
    report = verify_run(
        ci["repository"], str(ci["run_id"]), record["source_commit"],
        opener=opener, token=token,
    )
    if ci["jobs"] != report["jobs"]:
        raise ValueError("ci.jobs do not match GitHub's required job conclusions")
    report_bytes = serialize_report(report)
    report_path.write_bytes(report_bytes)
    digest = hashlib.sha256(report_bytes).hexdigest()
    evidence = record["checks"]["exact_commit_ci"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError(
            "exact_commit_ci evidence must include the SHA-256 of the live verification report "
            f"({digest})"
        )
    return digest


def verify_runtime_report(record: dict[str, Any], report_path: Path) -> str:
    """Verify runtime report bytes and bind their fields to a PASS record."""
    raw = report_path.read_bytes()
    expected_digest = record["runtime_image"]["report_sha256"]
    actual_digest = hashlib.sha256(raw).hexdigest()
    if actual_digest != expected_digest:
        raise ValueError("runtime image report bytes do not match runtime_image.report_sha256")
    try:
        report = json.loads(raw, object_pairs_hook=_unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("runtime image report is not unambiguous JSON") from exc
    if not isinstance(report, dict) or report.get("schema_version") != 1 or report.get("verified") is not True:
        raise ValueError("runtime image report must be a verified schema-v1 object")
    runtime = record["runtime_image"]
    fields = ("container_id", "image_config_id", "image_ref", "source_commit")
    if any(report.get(field) != runtime.get(field) for field in fields):
        raise ValueError("runtime image report fields do not match runtime_image in the record")
    if report.get("image_digest") != record.get("image_digest"):
        raise ValueError("runtime image report digest does not match image_digest in the record")
    if report.get("verification_scope") != RUNTIME_REPORT_SCOPE:
        raise ValueError("runtime image report verification scope is not the supported local Docker scope")
    return actual_digest


def verify_pass_provenance(
    record: dict[str, Any], sbom_path: Path, report_path: Path,
    provenance_response_path: Path, sbom_response_path: Path,
) -> str:
    """Verify signed registry attestations and pin the deterministic binding report."""
    provenance = record["build_provenance"]
    report = verify_build_provenance(
        repository=provenance["repository"], workflow=provenance["workflow"],
        run_id=str(provenance["run_id"]), source_commit=record["source_commit"],
        image_ref=provenance["image_ref"], sbom_path=sbom_path,
        response_paths=(provenance_response_path, sbom_response_path),
    )
    if report["image_digest"] != record["image_digest"]:
        raise ValueError("verified provenance image digest does not match image_digest")
    if report["sbom_sha256"] != provenance["sbom_digest"].removeprefix("sha256:"):
        raise ValueError("supplied SBOM bytes do not match build_provenance.sbom_digest")
    if report["provenance_attestation_response_sha256"] != provenance["attestation_sha256"]:
        raise ValueError(
            "verified provenance attestation response digest does not match "
            "build_provenance.attestation_sha256"
        )
    report_bytes = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(report_bytes).hexdigest()
    evidence = record["checks"]["signed_build_provenance"]["evidence"]
    if not any(
        isinstance(item, dict)
        and item.get("sha256") == report["sbom_attestation_response_sha256"]
        for item in evidence
    ):
        raise ValueError(
            "signed_build_provenance evidence must pin the verified SBOM envelope "
            f"({report['sbom_attestation_response_sha256']})"
        )
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError(
            "signed_build_provenance evidence must pin the live verification report "
            f"({digest})"
        )
    try:
        with report_path.open("xb") as output:
            output.write(report_bytes)
    except FileExistsError as exc:
        raise ValueError("provenance report output must not overwrite an existing file") from exc
    return digest


def verify_pass_recovery(record: dict[str, Any], recovery_record: Path,
                         evidence_root: Path, report_path: Path, signature: Path,
                         allowed_signers: Path, principal: str) -> str:
    """Validate and authenticate the staged recovery packet bytes, then pin the report."""
    if recovery_record.is_symlink() or not recovery_record.is_file() or recovery_record.stat().st_size > 5 * 1024 * 1024:
        raise ValueError("recovery record must be a regular file no larger than 5 MiB")
    recovery_raw = recovery_record.read_bytes()
    try:
        recovery_data = json.loads(recovery_raw.decode("utf-8"), object_pairs_hook=_unique_object,
                                  parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("recovery record is not unambiguous JSON") from exc
    review = recovery_data.get("review") if isinstance(recovery_data, dict) else None
    if not isinstance(review, dict) or review.get("independent_reviewer_principal") != principal:
        raise ValueError("recovery signature principal must match the claimed independent reviewer principal")
    verifier = Path(__file__).resolve().parents[1] / "database" / "verify_recovery_record.py"
    try:
        result = subprocess.run(
            [sys.executable, str(verifier), str(recovery_record), "--evidence-root", str(evidence_root),
             "--signature", str(signature), "--allowed-signers", str(allowed_signers),
             "--principal", principal],
            check=False, capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"database recovery verifier could not complete: {type(exc).__name__}") from exc
    if result.returncode:
        raise ValueError("database recovery packet validation failed")
    try:
        report = json.loads(result.stdout, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("database recovery verifier returned invalid JSON") from exc
    expected_record_digest = hashlib.sha256(recovery_raw).hexdigest()
    if (not isinstance(report, dict) or report.get("decision") != "PASS"
            or report.get("checks_valid") is not True
            or report.get("record_sha256") != expected_record_digest
            or report.get("signature_verified") is not True
            or report.get("signer_principal") != principal
            or report.get("assertions_authenticated") is not False):
        raise ValueError("database recovery packet, exact bytes, signature principal, or trust boundary failed validation")
    report["verification_scope"] = "packet structure, staged evidence bytes, and declared thresholds only; deployment facts and reviewer qualification are not authenticated"
    raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(raw).hexdigest()
    evidence = record["checks"]["database_recovery"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError("database_recovery evidence must pin the live verification report " + digest)
    try:
        with report_path.open("xb") as output:
            output.write(raw)
    except FileExistsError as exc:
        raise ValueError("recovery report output must not overwrite an existing file") from exc
    return digest


def verify_production_config_report(record: dict[str, Any], report_path: Path, output_path: Path) -> str:
    """Validate the exact redacted production preflight report and pin a summary."""
    if report_path.is_symlink() or not report_path.is_file() or report_path.stat().st_size > 1024 * 1024:
        raise ValueError("production config report must be a regular file no larger than 1 MiB")
    raw = report_path.read_bytes()
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("production config report is not unambiguous JSON") from exc
    base_report_fields = {
        "schema_version", "decision", "checked_at", "scope", "images", "secret_files",
        "reviewer_oidc", "browser_origin_count", "metrics_retention", "egress_networks", "resolved_compose_model",
        "destination_allowlists",
    }
    schema_version = report.get("schema_version") if isinstance(report, dict) else None
    expected_report_fields = base_report_fields
    if schema_version in {3, 4, 5, 6, 7}:
        expected_report_fields |= {"worker_tls"}
    if schema_version in {4, 5, 6, 7}:
        expected_report_fields |= {"worker_tls_monitoring"}
    if schema_version in {5, 6, 7}:
        expected_report_fields |= {"alertmanager_policy"}
    if schema_version == 7:
        expected_report_fields.discard("egress_networks")
        expected_report_fields |= {"external_networks"}
    if not isinstance(report, dict) or schema_version not in {2, 3, 4, 5, 6, 7} or set(report) != expected_report_fields:
        raise ValueError("production config report fields do not match schema version 2, 3, 4, 5, 6, or 7")
    if report["decision"] != "PASS" or report["scope"] != PRODUCTION_CONFIG_SCOPE:
        raise ValueError("production config report must be a supported PASS report")
    worker_tls = None
    if schema_version in {3, 4, 5, 6, 7}:
        worker_tls = report["worker_tls"]
        if (not isinstance(worker_tls, dict)
                or set(worker_tls) != {"minimum_certificate_validity_seconds", "certificate_profile_check"}):
            raise ValueError("production config report must include a valid worker TLS profile summary")
        minimum_validity = worker_tls["minimum_certificate_validity_seconds"]
        profile_check = worker_tls["certificate_profile_check"]
        if minimum_validity is None:
            if profile_check != "NOT_CONFIGURED":
                raise ValueError("production config report worker TLS status must remain NOT_CONFIGURED")
        elif (not isinstance(minimum_validity, int) or isinstance(minimum_validity, bool)
                or not 60 <= minimum_validity <= 31536000 or profile_check != "PASS"):
            raise ValueError("production config report worker TLS profile check must PASS within the validity bounds")
    worker_tls_monitoring = None
    if schema_version in {4, 5, 6, 7}:
        worker_tls_monitoring = report["worker_tls_monitoring"]
        monitoring_fields = {
            "configuration_status", "runtime_state", *WORKER_TLS_MONITORING_SOURCES,
            "monitored_bundles", "alert_names",
        }
        if not isinstance(worker_tls_monitoring, dict) or set(worker_tls_monitoring) != monitoring_fields:
            raise ValueError("production config report worker TLS monitoring fields are invalid")
        monitoring_status = worker_tls_monitoring["configuration_status"]
        expected_monitoring_status = "CONFIGURED_UNVERIFIED" if worker_tls["minimum_certificate_validity_seconds"] is not None else "NOT_CONFIGURED"
        if monitoring_status != expected_monitoring_status or worker_tls_monitoring["runtime_state"] != "UNKNOWN":
            raise ValueError("production config report must preserve worker TLS runtime status as UNKNOWN")
        if (worker_tls_monitoring["monitored_bundles"] != WORKER_TLS_MONITORED_BUNDLES
                or worker_tls_monitoring["alert_names"] != WORKER_TLS_ALERT_NAMES):
            raise ValueError("production config report worker TLS monitoring labels or alerts do not match")
        repository_root = Path(__file__).resolve().parents[2]
        for field, source in WORKER_TLS_MONITORING_SOURCES.items():
            expected_digest = hashlib.sha256((repository_root / source).read_bytes()).hexdigest()
            if (not isinstance(worker_tls_monitoring[field], str)
                    or not EVIDENCE_SHA_RE.fullmatch(worker_tls_monitoring[field])
                    or worker_tls_monitoring[field] != expected_digest):
                raise ValueError(f"production config report worker TLS {field} does not match this source")
    alertmanager_policy = None
    if schema_version in {5, 6, 7}:
        alertmanager_policy = report["alertmanager_policy"]
        policy_fields = {
            "configuration_status", "runtime_state", *ALERTMANAGER_POLICY_SOURCES,
            "reference_receiver", "acceptance_delivery", "destination_state",
        }
        if schema_version in {6, 7}:
            policy_fields |= {"allowlist_status", "allowlisted_host_count", "normalized_allowlist_sha256"}
        if not isinstance(alertmanager_policy, dict) or set(alertmanager_policy) != policy_fields:
            raise ValueError("production config report Alertmanager policy fields are invalid")
        if (alertmanager_policy["configuration_status"] != "CONFIGURED_UNVERIFIED"
                or alertmanager_policy["runtime_state"] != "UNKNOWN"
                or alertmanager_policy["destination_state"] != "UNKNOWN"
                or alertmanager_policy["reference_receiver"] != ALERTMANAGER_REFERENCE_RECEIVER
                or alertmanager_policy["acceptance_delivery"] != "SYNTHETIC_TEST_RECEIVER"):
            raise ValueError("production config report must preserve Alertmanager runtime and destination status as UNKNOWN")
        if schema_version in {6, 7}:
            allowlisted_host_count = alertmanager_policy["allowlisted_host_count"]
            if (alertmanager_policy["allowlist_status"] != ALERTMANAGER_ALLOWLIST_STATUS
                    or not isinstance(allowlisted_host_count, int) or isinstance(allowlisted_host_count, bool)
                    or allowlisted_host_count < 1
                    or not isinstance(alertmanager_policy["normalized_allowlist_sha256"], str)
                    or not EVIDENCE_SHA_RE.fullmatch(alertmanager_policy["normalized_allowlist_sha256"])):
                raise ValueError("production config report Alertmanager hostname allowlist summary is invalid")
        repository_root = Path(__file__).resolve().parents[2]
        for field, source in ALERTMANAGER_POLICY_SOURCES.items():
            expected_digest = hashlib.sha256((repository_root / source).read_bytes()).hexdigest()
            if (not isinstance(alertmanager_policy[field], str)
                    or not EVIDENCE_SHA_RE.fullmatch(alertmanager_policy[field])
                    or alertmanager_policy[field] != expected_digest):
                raise ValueError(f"production config report Alertmanager {field} does not match this source")
    checked = report["checked_at"]
    if not isinstance(checked, str) or not checked.endswith("Z"):
        raise ValueError("production config report checked_at must be UTC")
    try:
        datetime.fromisoformat(checked[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("production config report checked_at must be UTC") from exc
    images = report["images"]
    expected_images = {"api", "postgres", "prometheus", "alertmanager"}
    if schema_version == 7:
        expected_images.add("frontend")
    if (not isinstance(images, dict) or set(images) != expected_images
            or any(not isinstance(item, dict) or set(item) != {"reference", "digest_pinned"}
                   or item["digest_pinned"] is not True or not isinstance(item["reference"], str)
                   or not IMAGE_REF_RE.fullmatch(item["reference"]) for item in images.values())):
        raise ValueError("production config report must confirm digest-pinned images for every service")
    secrets = report["secret_files"]
    secret_ids = {"api_token", "metrics_token", "postgres_password", "reviewer_oidc_client_secret",
                  "alertmanager_config", "alertmanager_webhook_url", "alertmanager_webhook_token"}
    if (not isinstance(secrets, dict) or set(secrets) != secret_ids
            or any(not isinstance(item, dict) or item.get("permission_check") != "PASS"
                   or not isinstance(item.get("file_mode"), str)
                   or not re.fullmatch(r"0[0-7]{3}", item["file_mode"])
                   or (int(item["file_mode"], 8) & 0o022)
                   or not (int(item["file_mode"], 8) & 0o004) for item in secrets.values())):
        raise ValueError("production config report must confirm all protected secret files")
    if report["reviewer_oidc"] != {"issuer_https": True, "introspection_https": True}:
        raise ValueError("production config report must confirm HTTPS reviewer OIDC endpoints")
    if (not isinstance(report["browser_origin_count"], int) or isinstance(report["browser_origin_count"], bool)
            or report["browser_origin_count"] < 1):
        raise ValueError("production config report must confirm at least one HTTPS browser origin")
    metrics_retention = report["metrics_retention"]
    if (not isinstance(metrics_retention, dict)
            or set(metrics_retention) != {"status", "prometheus_retention_time", "storage", "off_host_retention"}
            or metrics_retention.get("status") != "CONFIGURED_UNVERIFIED"
            or metrics_retention.get("storage") != "named_local_volume"
            or metrics_retention.get("off_host_retention") != "UNKNOWN"):
        raise ValueError("production config report must preserve local and off-host telemetry retention status")
    retention = metrics_retention.get("prometheus_retention_time")
    duration_units = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}
    position = 0
    retention_seconds = 0.0
    if isinstance(retention, str):
        for match in re.finditer(r"([1-9][0-9]*)(ms|s|m|h|d|w|y)", retention):
            if match.start() != position:
                raise ValueError("production config report Prometheus retention is invalid")
            retention_seconds += int(match.group(1)) * duration_units[match.group(2)]
            position = match.end()
    if (not isinstance(retention, str) or position != len(retention)
            or retention_seconds < 15 * 24 * 60 * 60):
        raise ValueError("production config report Prometheus retention must be at least 15d")
    network_field = "external_networks" if schema_version == 7 else "egress_networks"
    networks = report[network_field]
    expected_network_count = 3 if schema_version == 7 else 2
    if (not isinstance(networks, list) or len(networks) != expected_network_count
            or any(item != {"exists": True, "internal": False} for item in networks)):
        raise ValueError("production config report must confirm all configured external networks")
    compose = report["resolved_compose_model"]
    if (not isinstance(compose, dict) or set(compose) != {"sha256", "security_topology_checked"}
            or not EVIDENCE_SHA_RE.fullmatch(compose.get("sha256", ""))
            or compose.get("security_topology_checked") is not True):
        raise ValueError("production config report must confirm the resolved Compose security topology")
    if report["destination_allowlists"] != "UNKNOWN":
        raise ValueError("production config report must preserve destination allowlists as UNKNOWN")
    source_digest = hashlib.sha256(raw).hexdigest()
    telemetry_evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == source_digest for item in telemetry_evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin the exact production config report " + source_digest)
    summary = {
        "schema_version": schema_version, "decision": "PASS", "production_config_report_sha256": source_digest,
        "scope": "validated redacted local production preflight report; host identity, provider behavior, image signatures, off-host telemetry retention, and destination allowlists are not authenticated",
        "destination_allowlists": "UNKNOWN", "digest_pinned_images": len(images),
        "protected_secret_files": len(secrets), "https_browser_origins": report["browser_origin_count"],
        "external_egress_networks": len(networks), "resolved_compose_model_sha256": compose["sha256"],
        "prometheus_retention_time": retention, "off_host_telemetry_retention": "UNKNOWN",
    }
    if schema_version in {3, 4, 5, 6, 7}:
        summary["worker_tls"] = worker_tls
    if schema_version in {4, 5, 6, 7}:
        summary["worker_tls_monitoring"] = worker_tls_monitoring
    if schema_version in {5, 6, 7}:
        summary["alertmanager_policy"] = alertmanager_policy
    summary_bytes = (json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(summary_bytes).hexdigest()
    evidence = record["checks"]["production_identity_and_worker_security"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError("production_identity_and_worker_security evidence must pin the live config verification report " + digest)
    try:
        with output_path.open("xb") as output:
            output.write(summary_bytes)
    except FileExistsError as exc:
        raise ValueError("production config verification output must not overwrite an existing file") from exc
    return digest


def verify_pass_telemetry_retention(
    record: dict[str, Any], packet_path: Path, evidence_root: Path, report_path: Path,
    signature: Path, allowed_signers: Path, principal: str, allowed_signers_sha256: str,
    reviewer_credential: Path, reviewer_credential_signature: Path,
    reviewer_status_checkpoint: Path, reviewer_status_checkpoint_sha256: str,
    reviewer_status_checkpoint_signature: Path, reviewer_status_checkpoint_allowed_signers: Path,
    reviewer_status_checkpoint_principal: str, reviewer_status_checkpoint_allowed_signers_sha256: str,
    reviewer_status_checkpoint_history: Path, reviewer_status_checkpoint_history_sha256: str,
    reviewer_status_history: Path, reviewer_status_history_sha256: str,
    reviewer_status: Path, reviewer_status_signature: Path,
    qualification_authority_allowed_signers: Path, qualification_authority_principal: str,
    qualification_authority_allowed_signers_sha256: str,
    *, expected_retention: str,
) -> str:
    """Validate and signature-check telemetry retention declarations, then pin report."""
    if packet_path.is_symlink() or not packet_path.is_file() or packet_path.stat().st_size > MAX_PACKET_BYTES:
        raise ValueError("telemetry retention record must be a regular file no larger than 5 MiB")
    raw = packet_path.read_bytes()
    try:
        packet = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_retention_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("telemetry retention record is not unambiguous JSON") from exc
    review = packet.get("review") if isinstance(packet, dict) else None
    if not isinstance(review, dict) or review.get("independent_reviewer_principal") != principal:
        raise ValueError("telemetry signature principal must match the claimed independent reviewer principal")
    if not EVIDENCE_SHA_RE.fullmatch(allowed_signers_sha256):
        raise ValueError("telemetry allowed-signers digest must be a lowercase SHA-256")
    if allowed_signers.is_symlink() or not allowed_signers.is_file() or hashlib.sha256(allowed_signers.read_bytes()).hexdigest() != allowed_signers_sha256:
        raise ValueError("telemetry allowed-signers policy does not match its pinned digest")
    report = validate_telemetry_retention_record(packet, evidence_root, expected_retention=expected_retention)
    if report.get("decision") != "PASS" or report.get("checks_valid") is not True:
        raise ValueError("off-host telemetry retention packet must validate PASS")
    verify_telemetry_signature(raw, signature, allowed_signers, principal)
    try:
        reviewed_utc = datetime.fromisoformat(review["reviewed_utc"].replace("Z", "+00:00"))
        authorization = _verify_reviewer_credential(
            reviewer_credential, reviewer_credential_signature,
            qualification_authority_allowed_signers, qualification_authority_principal,
            qualification_authority_allowed_signers_sha256,
            reviewer_status_checkpoint, reviewer_status_checkpoint_sha256,
            reviewer_status_checkpoint_signature, reviewer_status_checkpoint_allowed_signers,
            reviewer_status_checkpoint_principal, reviewer_status_checkpoint_allowed_signers_sha256,
            reviewer_status_checkpoint_history, reviewer_status_checkpoint_history_sha256,
            reviewer_status_history, reviewer_status_history_sha256,
            reviewer_status, reviewer_status_signature,
            reviewer_principal=principal,
            reviewer_allowed_signers_sha256=allowed_signers_sha256,
            qualification_ref=review["qualification_ref"],
            qualification_policy_sha256=review["qualification_policy_sha256"],
            reviewed_utc=reviewed_utc, runner=subprocess.run,
            required_scope="private_telemetry_retention",
        )
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"telemetry reviewer authorization credential failed verification: {exc}") from exc
    report["record_sha256"] = hashlib.sha256(raw).hexdigest()
    report["signature_verified"] = True
    report["review_signature_sha256"] = hashlib.sha256(signature.read_bytes()).hexdigest()
    report["signer_principal"] = principal
    report["allowed_signers_sha256"] = allowed_signers_sha256
    report["reviewer_authorization_credential_signature_verified"] = True
    report["reviewer_authorization_credential_sha256"] = authorization["credential_sha256"]
    report["reviewer_authorization_signature_sha256"] = authorization["signature_sha256"]
    report["qualification_authority_principal"] = authorization["authority_principal"]
    report["qualification_authority_allowed_signers_sha256"] = authorization["authority_allowed_signers_sha256"]
    report["reviewer_authorization_status_sha256"] = authorization["status_sha256"]
    report["reviewer_authorization_status_signature_sha256"] = authorization["status_signature_sha256"]
    report["reviewer_authorization_status_id"] = authorization["status_id"]
    report["reviewer_authorization_status_sequence"] = int(authorization["status_sequence"])
    report["reviewer_authorization_checkpoint_sha256"] = authorization["checkpoint_sha256"]
    report["reviewer_authorization_checkpoint_id"] = authorization["checkpoint_id"]
    report["reviewer_authorization_checkpoint_minimum_sequence"] = int(authorization["checkpoint_minimum_sequence"])
    report["reviewer_authorization_checkpoint_status_history_manifest_sha256"] = authorization["checkpoint_status_history_manifest_sha256"]
    report["reviewer_authorization_checkpoint_status_tip_sha256"] = authorization["checkpoint_status_tip_sha256"]
    report["reviewer_authorization_checkpoint_status_tip_sequence"] = int(authorization["checkpoint_status_tip_sequence"])
    report["reviewer_authorization_checkpoint_authority_allowed_signers_sha256"] = authorization["checkpoint_authority_allowed_signers_sha256"]
    report["reviewer_authorization_checkpoint_signature_sha256"] = authorization["checkpoint_signature_sha256"]
    report["reviewer_authorization_checkpoint_approver_principal"] = authorization["checkpoint_approver_principal"]
    report["reviewer_authorization_checkpoint_allowed_signers_sha256"] = authorization["checkpoint_allowed_signers_sha256"]
    report["reviewer_authorization_checkpoint_signature_verified"] = True
    report["reviewer_authorization_checkpoint_history_manifest_sha256"] = authorization["checkpoint_history_manifest_sha256"]
    report["reviewer_authorization_checkpoint_history_count"] = int(authorization["checkpoint_history_count"])
    report["reviewer_authorization_status_history_manifest_sha256"] = authorization["status_history_manifest_sha256"]
    report["reviewer_authorization_status_history_count"] = int(authorization["status_history_count"])
    report["reviewer_identity_verified"] = False
    report["reviewer_qualification_verified"] = False
    report["assertions_authenticated"] = False
    report["scope"] = (
        "declared telemetry object metadata and exact staged evidence bytes; reviewer authorization signature "
        "validates a scoped declaration only; identity, qualification, provider facts, and independent judgment "
        "are not authenticated"
    )
    output = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(output).hexdigest()
    evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == hashlib.sha256(raw).hexdigest()
               for item in evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin the exact signed telemetry packet "
                         + hashlib.sha256(raw).hexdigest())
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin the live telemetry retention report " + digest)
    history_digest = authorization["checkpoint_history_manifest_sha256"]
    if not any(isinstance(item, dict) and item.get("sha256") == history_digest for item in evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin the reviewer checkpoint history manifest "
                         + history_digest)
    status_history_digest = authorization["status_history_manifest_sha256"]
    if not any(isinstance(item, dict) and item.get("sha256") == status_history_digest for item in evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin the reviewer status history manifest "
                         + status_history_digest)
    try:
        with report_path.open("xb") as stream:
            stream.write(output)
    except FileExistsError as exc:
        raise ValueError("telemetry retention report output must not overwrite an existing file") from exc
    return digest


def verify_pass_worker_acceptance(
    record: dict[str, Any], packet_path: Path, evidence_root: Path, report_path: Path,
    review_assertion: Path, review_signature: Path, allowed_signers: Path,
    allowed_signers_sha256: str,
) -> str:
    """Recompute a cross-host worker packet and require a signed ACCEPT assertion."""
    verifier = Path(__file__).resolve().parents[1] / "workers" / "verify_acceptance_record.py"
    try:
        result = subprocess.run(
            [sys.executable, str(verifier), str(packet_path),
             "--evidence-root", str(evidence_root),
             "--review-assertion", str(review_assertion), "--review-signature", str(review_signature),
             "--allowed-signers", str(allowed_signers), "--allowed-signers-sha256", allowed_signers_sha256],
            check=False, capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"worker acceptance verifier could not complete: {type(exc).__name__}") from exc
    if result.returncode:
        raise ValueError("worker acceptance packet or signed reviewer assertion failed verification")
    if len(result.stdout.encode("utf-8")) > 1024 * 1024:
        raise ValueError("worker acceptance verification report must be no larger than 1 MiB")
    try:
        report = json.loads(result.stdout, object_pairs_hook=_unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("worker acceptance verifier report is not unambiguous JSON") from exc
    if not isinstance(report, dict):
        raise ValueError("worker acceptance verifier report must be a JSON object")
    raw = (json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    if len(raw) > 1024 * 1024:
        raise ValueError("worker acceptance verification report must be no larger than 1 MiB")
    packet_raw = packet_path.read_bytes()
    expected_packet_digest = hashlib.sha256(packet_raw).hexdigest()
    try:
        packet = json.loads(packet_raw.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("worker acceptance packet is not unambiguous JSON") from exc
    packet_scope = packet.get("scope") if isinstance(packet, dict) else None
    worker_start = _utc(packet_scope.get("window_start_utc"), "worker acceptance window_start_utc", []) if isinstance(packet_scope, dict) else None
    worker_end = _utc(packet_scope.get("window_end_utc"), "worker acceptance window_end_utc", []) if isinstance(packet_scope, dict) else None
    release_start = datetime.fromisoformat(record["window_start_utc"].replace("Z", "+00:00"))
    release_end = datetime.fromisoformat(record["window_end_utc"].replace("Z", "+00:00"))
    if not worker_start or not worker_end or worker_start < release_start or worker_end > release_end or worker_start >= worker_end:
        raise ValueError("worker acceptance evidence window must be ordered within the release window")
    release_hardware = set(record["scope"]["hardware"])
    worker_hardware = {item.get("hardware") for item in packet_scope.get("workers", []) if isinstance(item, dict)}
    if not worker_hardware or not worker_hardware <= release_hardware:
        raise ValueError("worker acceptance hardware must be included in the release scope")
    if (not isinstance(report, dict)
            or report.get("decision") != "READY_FOR_INDEPENDENT_REVIEW"
            or report.get("record_sha256") != expected_packet_digest
            or report.get("review_signature_verified") is not True
            or report.get("review_asserted_outcome") != "ACCEPT"
            or report.get("acceptance_decision_issued") is not False
            or report.get("reviewer_identity_qualified") is not False
            or report.get("assertions_authenticated") is not False
            or report.get("operator_facts_status") != "OPERATOR_REPORTED_UNVERIFIED"):
        raise ValueError("worker packet must be ready for independent review with a signed ACCEPT assertion and unverified operator facts")
    try:
        report_fd = os.open(report_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(report_fd, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
    except FileExistsError as exc:
        raise ValueError("worker acceptance verification report output must not overwrite an existing file") from exc
    digest = hashlib.sha256(raw).hexdigest()
    evidence = record["checks"]["worker_mesh_acceptance"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError("worker_mesh_acceptance evidence must pin the live verification report " + digest)
    return digest


def verify_pass_monitoring_attestation(
    record: dict[str, Any], packet_path: Path, evidence_root: Path, report_path: Path,
    signature: Path, allowed_signers: Path, principal: str, allowed_signers_sha256: str,
) -> str:
    """Verify signed deployed config bytes and pin the packet/report in release evidence."""
    if not EVIDENCE_SHA_RE.fullmatch(allowed_signers_sha256):
        raise ValueError("monitoring allowed-signers digest must be a lowercase SHA-256")
    if (allowed_signers.is_symlink() or not allowed_signers.is_file()
            or hashlib.sha256(allowed_signers.read_bytes()).hexdigest() != allowed_signers_sha256):
        raise ValueError("monitoring allowed-signers policy does not match its pinned digest")
    report, packet_digest = verify_monitoring_attestation_packet(
        packet_path, evidence_root, signature, allowed_signers, principal,
    )
    if report.get("decision") != "PASS" or report.get("signature_verified") is not True:
        raise ValueError("monitoring configuration attestation must validate PASS with a verified signature")
    if report.get("source_commit") != record.get("source_commit"):
        raise ValueError("monitoring attestation source commit does not match the release record")
    if report.get("image_digest") != record.get("image_digest"):
        raise ValueError("monitoring attestation image digest does not match the release record")
    raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(raw).hexdigest()
    evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    pinned = {item.get("sha256") for item in evidence if isinstance(item, dict)}
    if packet_digest not in pinned:
        raise ValueError("private_telemetry_and_alerting evidence must pin monitoring attestation packet " + packet_digest)
    if digest not in pinned:
        raise ValueError("private_telemetry_and_alerting evidence must pin monitoring attestation report " + digest)
    try:
        with report_path.open("xb") as stream:
            stream.write(raw)
    except FileExistsError as exc:
        raise ValueError("monitoring attestation report output must not overwrite an existing file") from exc
    return digest


def verify_pass_runtime_monitoring_observation(
    record: dict[str, Any], packet_path: Path, report_path: Path,
    signature: Path, allowed_signers: Path, allowed_signers_sha256: str,
    principal: str, monitoring_report_path: Path,
) -> str:
    """Verify runtime config observations and pin their exact packet/report."""
    if not EVIDENCE_SHA_RE.fullmatch(allowed_signers_sha256):
        raise ValueError("runtime monitoring allowed-signers digest must be a lowercase SHA-256")
    if (allowed_signers.is_symlink() or not allowed_signers.is_file()
            or hashlib.sha256(allowed_signers.read_bytes()).hexdigest() != allowed_signers_sha256):
        raise ValueError("runtime monitoring allowed-signers policy does not match its pinned digest")
    report, packet_digest = verify_runtime_monitoring_observation_packet(
        packet_path, signature, allowed_signers, monitoring_report_path, principal,
    )
    if report.get("decision") != "PASS" or report.get("signature_verified") is not True:
        raise ValueError("runtime monitoring observation must validate PASS with a verified signature")
    if (report.get("source_commit") != record.get("source_commit")
            or report.get("image_digest") != record.get("image_digest")):
        raise ValueError("runtime monitoring observation deployment does not match the release record")
    evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    pinned = {item.get("sha256") for item in evidence if isinstance(item, dict)}
    if packet_digest not in pinned:
        raise ValueError("private_telemetry_and_alerting evidence must pin runtime observation packet " + packet_digest)
    raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(raw).hexdigest()
    if digest not in pinned:
        raise ValueError("private_telemetry_and_alerting evidence must pin runtime observation report " + digest)
    try:
        fd = os.open(report_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
    except FileExistsError as exc:
        raise ValueError("runtime monitoring observation report output must not overwrite an existing file") from exc
    return digest


def verify_pass_monitoring_tls(record: dict[str, Any], report_path: Path) -> str:
    """Bind the operator TLS preflight report to reviewed config and release identity."""
    if report_path.is_symlink() or not report_path.is_file() or report_path.stat().st_size > 1024 * 1024:
        raise ValueError("monitoring TLS preflight report must be a regular file no larger than 1 MiB")
    raw = report_path.read_bytes()
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("monitoring TLS preflight report is not unambiguous JSON") from exc
    if (not isinstance(report, dict) or report.get("schema_version") != 2
            or report.get("decision") != "PASS" or report.get("runtime_identity") != "UNKNOWN"
            or report.get("assertions_authenticated") is not False):
        raise ValueError("monitoring TLS report must be schema v2 PASS with unauthenticated UNKNOWN runtime identity")
    deployment = report.get("deployment")
    if (not isinstance(deployment, dict) or not isinstance(deployment.get("deployment_ref"), str)
            or not deployment["deployment_ref"].strip()
            or deployment.get("source_commit") != record.get("source_commit")
            or deployment.get("image_digest") != record.get("image_digest")):
        raise ValueError("monitoring TLS report deployment, source commit, and image digest must match the release")
    overlay_path = Path(__file__).resolve().parents[2] / MONITORING_TLS_FILES["reviewed_compose_overlay_sha256"]
    if report.get("reviewed_compose_overlay_sha256") != hashlib.sha256(overlay_path.read_bytes()).hexdigest():
        raise ValueError("monitoring TLS report does not bind the reviewed Compose overlay")
    reviewed_configs = report.get("reviewed_config_sha256")
    expected_configs = {
        key: hashlib.sha256((Path(__file__).resolve().parents[2] / relative).read_bytes()).hexdigest()
        for key, relative in MONITORING_TLS_FILES.items() if key != "reviewed_compose_overlay_sha256"
    }
    if reviewed_configs != expected_configs:
        raise ValueError("monitoring TLS report does not bind the reviewed web and Prometheus configs")
    services = report.get("services")
    if (not isinstance(services, dict) or set(services) != {"prometheus", "alertmanager"}
            or any(not isinstance(services.get(name), dict)
                   or services[name].get("server_name") != name
                   or services[name].get("client_certificate_required") is not True
                   or not EVIDENCE_SHA_RE.fullmatch(str(services[name].get("server_certificate_sha256", "")))
                   for name in ("prometheus", "alertmanager"))):
        raise ValueError("monitoring TLS report must include named Prometheus and Alertmanager endpoints requiring client certificates")
    for field in ("client_ca_bundle_sha256", "server_ca_bundle_sha256",
                  "prometheus_alertmanager_client_certificate_sha256"):
        if not isinstance(report.get(field), str) or not EVIDENCE_SHA_RE.fullmatch(report[field]):
            raise ValueError(f"monitoring TLS report {field} must be a lowercase SHA-256")
    if report["client_ca_bundle_sha256"] == report["server_ca_bundle_sha256"]:
        raise ValueError("monitoring TLS client and server CA bundle digests must be distinct")
    digest = hashlib.sha256(raw).hexdigest()
    evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin the monitoring TLS preflight report " + digest)
    return digest


def verify_pass_runtime_collection(record: dict[str, Any], collection_path: Path,
                                  monitoring_tls_report_path: Path) -> str:
    """Bind a bounded API collection to the exact TLS preflight and release window."""
    if collection_path.is_symlink() or not collection_path.is_file() or collection_path.stat().st_size > 1024 * 1024:
        raise ValueError("runtime monitoring collection report must be a regular file no larger than 1 MiB")
    raw = collection_path.read_bytes()
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("runtime monitoring collection report is not unambiguous JSON") from exc
    if (not isinstance(report, dict) or report.get("schema_version") != 1
            or report.get("decision") != "PASS" or report.get("runtime_identity") != "UNKNOWN"
            or report.get("assertions_authenticated") is not False):
        raise ValueError("runtime collection report must be schema v1 PASS with unauthenticated UNKNOWN runtime identity")
    deployment = report.get("deployment")
    if (not isinstance(deployment, dict) or deployment.get("source_commit") != record.get("source_commit")
            or deployment.get("image_digest") != record.get("image_digest")
            or not isinstance(deployment.get("deployment_ref"), str) or not deployment["deployment_ref"].strip()):
        raise ValueError("runtime collection deployment does not match the release record")
    if monitoring_tls_report_path.is_symlink() or not monitoring_tls_report_path.is_file():
        raise ValueError("monitoring TLS preflight report must remain a regular non-symlink file")
    tls_raw = monitoring_tls_report_path.read_bytes()
    if hashlib.sha256(tls_raw).hexdigest() != report.get("tls_preflight_report_sha256"):
        raise ValueError("runtime collection must bind the exact TLS preflight report digest")
    tls = json.loads(tls_raw.decode("utf-8"), object_pairs_hook=_unique_object)
    if (not isinstance(tls, dict) or not isinstance(tls.get("deployment"), dict)
            or tls["deployment"].get("deployment_ref") != deployment["deployment_ref"]):
        raise ValueError("runtime collection deployment reference does not match TLS preflight")
    try:
        start = datetime.fromisoformat(report["checked_from_utc"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(report["checked_until_utc"].replace("Z", "+00:00"))
        release_start = datetime.fromisoformat(record["window_start_utc"].replace("Z", "+00:00"))
        release_end = datetime.fromisoformat(record["window_end_utc"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise ValueError("runtime collection and release windows must be valid UTC timestamps") from exc
    if any(value.tzinfo is None or value.utcoffset() is None
           for value in (start, end, release_start, release_end)):
        raise ValueError("runtime collection and release windows must include UTC offsets")
    if start > end or (end - start).total_seconds() > 3600 or start < release_start or end > release_end:
        raise ValueError("runtime collection window must fit inside the release window and last no more than one hour")
    services = report.get("services")
    if not isinstance(services, dict) or set(services) != {"prometheus", "alertmanager"}:
        raise ValueError("runtime collection report must include Prometheus and Alertmanager")
    expected_paths = {
        "prometheus": {"/api/v1/status/config", "/api/v1/rules", "/api/v1/status/runtimeinfo"},
        "alertmanager": {"/api/v2/status"},
    }
    for name, paths in expected_paths.items():
        entries = services[name]
        if (not isinstance(entries, list) or len(entries) != len(paths)
                or {item.get("path") for item in entries if isinstance(item, dict)} != paths):
            raise ValueError(f"runtime collection report is missing required {name} API responses")
        expected_peer = tls.get("services", {}).get(name, {}).get("server_certificate_sha256")
        for item in entries:
            if (not isinstance(item, dict) or item.get("http_status") != 200
                    or not isinstance(item.get("response_bytes"), int) or isinstance(item.get("response_bytes"), bool)
                    or not 1 <= item["response_bytes"] <= 2 * 1024 * 1024
                    or not isinstance(item.get("response_sha256"), str)
                    or not EVIDENCE_SHA_RE.fullmatch(item["response_sha256"])
                    or item.get("peer_certificate_sha256") != expected_peer):
                raise ValueError(f"runtime collection contains an invalid or unbound {name} API result")
            if item.get("path") in {"/api/v1/status/config", "/api/v1/rules", "/api/v2/status"}:
                if not isinstance(item.get("loaded_config_sha256"), str) or not EVIDENCE_SHA_RE.fullmatch(item["loaded_config_sha256"]):
                    raise ValueError(f"runtime collection is missing the loaded-state hash for {item.get('path')}")
    digest = hashlib.sha256(raw).hexdigest()
    evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin the runtime monitoring collection report " + digest)
    return digest


def verify_pass_monitoring_semantics(record: dict[str, Any], semantics_path: Path,
                                    attestation_path: Path, collection_path: Path) -> str:
    """Bind a digest-only YAML reconciliation to signed sources and collected API data."""
    semantics, semantics_raw = _read_json_report(semantics_path, "monitoring semantic reconciliation report")
    attestation, attestation_raw = _read_json_report(attestation_path, "monitoring attestation report")
    collection, collection_raw = _read_json_report(collection_path, "runtime collection report")
    if (semantics.get("schema_version") != 1 or semantics.get("decision") != "PASS"
            or semantics.get("components_reconciled") != 3
            or semantics.get("assertions_authenticated") is not False):
        raise ValueError("monitoring semantic reconciliation must be schema v1 PASS for all components")
    if (attestation.get("decision") != "PASS" or attestation.get("signature_verified") is not True
            or attestation.get("assertions_authenticated") is not False):
        raise ValueError("monitoring semantics require the signature-verified config attestation report")
    if (collection.get("decision") != "PASS" or collection.get("runtime_identity") != "UNKNOWN"
            or collection.get("assertions_authenticated") is not False):
        raise ValueError("monitoring semantics require a bounded runtime collection report")
    for field, label in (("source_commit", "source commit"), ("image_digest", "image digest")):
        if semantics.get(field) != record.get(field) or attestation.get(field) != semantics.get(field):
            raise ValueError(f"monitoring semantic reconciliation {label} does not match the release")
    if (not isinstance(collection.get("deployment"), dict)
            or semantics.get("deployment_ref") != attestation.get("deployment_ref")
            or collection["deployment"].get("deployment_ref") != semantics.get("deployment_ref")):
        raise ValueError("monitoring semantic reconciliation deployment reference does not match attestation and collection")
    if (semantics.get("monitoring_attestation_sha256") != attestation.get("record_sha256")
            or semantics.get("monitoring_attestation_report_sha256") != hashlib.sha256(attestation_raw).hexdigest()):
        raise ValueError("monitoring semantic reconciliation does not bind the exact signed attestation report")
    if semantics.get("runtime_collection_report_sha256") != hashlib.sha256(collection_raw).hexdigest():
        raise ValueError("monitoring semantic reconciliation does not bind the exact runtime collection report")
    if semantics.get("tls_preflight_report_sha256") != collection.get("tls_preflight_report_sha256"):
        raise ValueError("monitoring semantic reconciliation TLS preflight does not match runtime collection")
    expected = {
        "prometheus_config": "prometheus_config_sha256",
        "alert_rules": "alert_rules_sha256",
        "alertmanager_config": "alertmanager_config_sha256",
    }
    components = semantics.get("components")
    if not isinstance(components, dict) or set(components) != set(expected):
        raise ValueError("monitoring semantic reconciliation must include exactly all three config components")
    for component, digest_field in expected.items():
        item = components[component]
        if (not isinstance(item, dict) or item.get("semantic_match") is not True
                or item.get("source_bytes_sha256") != attestation.get(digest_field)
                or not EVIDENCE_SHA_RE.fullmatch(str(item.get("source_semantic_sha256", "")))
                or item.get("source_semantic_sha256") != item.get("loaded_semantic_sha256")):
            raise ValueError(f"monitoring semantic reconciliation for {component} is invalid or mismatched")
    digest = hashlib.sha256(semantics_raw).hexdigest()
    evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    if not any(isinstance(item, dict) and item.get("sha256") == digest for item in evidence):
        raise ValueError("private_telemetry_and_alerting evidence must pin semantic reconciliation report " + digest)
    return digest


def _read_json_report(path: Path, label: str) -> tuple[dict[str, Any], bytes]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError(f"{label} must be a regular file no larger than 1 MiB")
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(item)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} must be unambiguous UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value, raw


def verify_pass_alert_delivery(
    record: dict[str, Any], packet_path: Path, evidence_root: Path, report_path: Path,
    operator_signature: Path, reviewer_signature: Path, allowed_signers: Path,
    allowed_signers_sha256: str, telemetry_report_path: Path, monitoring_report_path: Path,
    runtime_monitoring_report_path: Path | None = None, monitoring_tls_report_path: Path | None = None,
) -> str:
    """Verify dual signatures and exact redacted production alert receipt bytes."""
    if not EVIDENCE_SHA_RE.fullmatch(allowed_signers_sha256):
        raise ValueError("alert delivery allowed-signers digest must be a lowercase SHA-256")
    if (allowed_signers.is_symlink() or not allowed_signers.is_file()
            or hashlib.sha256(allowed_signers.read_bytes()).hexdigest() != allowed_signers_sha256):
        raise ValueError("alert delivery allowed-signers policy does not match its pinned digest")
    report, packet_digest = verify_alert_delivery_packet(
        packet_path, evidence_root, operator_signature, reviewer_signature, allowed_signers,
    )
    if report.get("decision") != "PASS" or report.get("signature_verified") is not True:
        raise ValueError("production alert delivery packet must validate PASS with both signatures")
    if report.get("source_commit") != record.get("source_commit"):
        raise ValueError("alert delivery source commit does not match the release record")
    if report.get("image_digest") != record.get("image_digest"):
        raise ValueError("alert delivery image digest does not match the release record")
    if monitoring_tls_report_path is None:
        raise ValueError("verified monitoring TLS preflight report is required")
    tls_raw = monitoring_tls_report_path.read_bytes()
    tls_report = json.loads(tls_raw.decode("utf-8"), object_pairs_hook=_unique_object)
    if (not isinstance(tls_report, dict) or not isinstance(tls_report.get("deployment"), dict)
            or tls_report["deployment"].get("deployment_ref") != report.get("deployment_ref")):
        raise ValueError("monitoring TLS preflight deployment reference does not match alert delivery")
    if (telemetry_report_path.is_symlink() or not telemetry_report_path.is_file()
            or telemetry_report_path.stat().st_size > 1024 * 1024):
        raise ValueError("verified telemetry retention report must be a regular file no larger than 1 MiB")
    telemetry_raw = telemetry_report_path.read_bytes()
    try:
        telemetry = json.loads(telemetry_raw.decode("utf-8"), object_pairs_hook=_unique_retention_object,
                               parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("verified telemetry retention report is not unambiguous JSON") from exc
    if (not isinstance(telemetry, dict) or telemetry.get("decision") != "PASS"
            or telemetry.get("signature_verified") is not True
            or telemetry.get("assertions_authenticated") is not False):
        raise ValueError("alert delivery requires a signed PASS telemetry retention report with unauthenticated assertions")
    alert_retention = report.get("retention")
    if not isinstance(alert_retention, dict):
        raise ValueError("alert delivery report is missing retention linkage")
    if telemetry.get("record_sha256") != alert_retention.get("telemetry_packet_sha256"):
        raise ValueError("alert delivery packet does not bind the verified telemetry packet digest")
    for alert_key, telemetry_key, label in (
        ("deployment_ref", "deployment_ref", "deployment"),
        ("source_commit", "source_commit", "source commit"),
        ("image_digest", "image_digest", "image digest"),
    ):
        if report.get(alert_key) != telemetry.get(telemetry_key):
            raise ValueError(f"alert and telemetry evidence {label} do not match")
    for alert_key, telemetry_key, label in (
        ("policy_ref", "access_policy_ref", "retention policy"),
        ("evidence_store_ref", "object_ref", "evidence store"),
        ("retain_until_utc", "retain_until_utc", "retention expiry"),
        ("telemetry_object_version_ref", "object_version_ref", "telemetry object version"),
    ):
        if alert_retention.get(alert_key) != telemetry.get(telemetry_key):
            raise ValueError(f"alert and telemetry {label} do not match")
    delivery_start = datetime.fromisoformat(report["window_start_utc"].replace("Z", "+00:00"))
    delivery_end = datetime.fromisoformat(report["window_end_utc"].replace("Z", "+00:00"))
    coverage_start = datetime.fromisoformat(telemetry["coverage_start_utc"].replace("Z", "+00:00"))
    coverage_end = datetime.fromisoformat(telemetry["coverage_end_utc"].replace("Z", "+00:00"))
    if coverage_start > delivery_start or coverage_end < delivery_end:
        raise ValueError("telemetry retention coverage must contain the complete alert delivery window")
    if (monitoring_report_path.is_symlink() or not monitoring_report_path.is_file()
            or monitoring_report_path.stat().st_size > 1024 * 1024):
        raise ValueError("verified monitoring attestation report must be a regular file no larger than 1 MiB")
    monitoring_raw = monitoring_report_path.read_bytes()
    try:
        monitoring = json.loads(monitoring_raw.decode("utf-8"), object_pairs_hook=_unique_retention_object,
                                parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("verified monitoring attestation report is not unambiguous JSON") from exc
    if (not isinstance(monitoring, dict) or monitoring.get("decision") != "PASS"
            or monitoring.get("signature_verified") is not True
            or monitoring.get("assertions_authenticated") is not False
            or monitoring.get("signer_role_asserted") != "deployment_monitoring_attestor"
            or monitoring.get("config_files_verified") != 3):
        raise ValueError("alert delivery requires a signed PASS monitoring attestation with unauthenticated assertions")
    if monitoring.get("record_sha256") != report.get("monitoring_attestation_packet_sha256"):
        raise ValueError("alert packet must bind the signed monitoring attestation packet digest")
    for field in ("deployment_ref", "source_commit", "image_digest", "prometheus_config_sha256",
                  "alert_rules_sha256", "alertmanager_config_sha256"):
        if report.get(field) != monitoring.get(field):
            raise ValueError(f"alert packet and signed monitoring attestation {field} do not match")
    if monitoring.get("signer_principal") in {
        report.get("operator_principal"), report.get("independent_reviewer_principal"),
    }:
        raise ValueError("monitoring attestor must be distinct from delivery operator and reviewer")
    valid_from = datetime.fromisoformat(monitoring["valid_from_utc"].replace("Z", "+00:00"))
    valid_until = datetime.fromisoformat(monitoring["valid_until_utc"].replace("Z", "+00:00"))
    if valid_from > delivery_start or valid_until < delivery_end:
        raise ValueError("monitoring attestation validity must contain the entire alert delivery window")
    if runtime_monitoring_report_path is None:
        raise ValueError("verified runtime monitoring observation report is required")
    if (runtime_monitoring_report_path.is_symlink() or not runtime_monitoring_report_path.is_file()
            or runtime_monitoring_report_path.stat().st_size > 1024 * 1024):
        raise ValueError("verified runtime monitoring report must be a regular file no larger than 1 MiB")
    runtime_raw = runtime_monitoring_report_path.read_bytes()
    try:
        runtime = json.loads(runtime_raw.decode("utf-8"), object_pairs_hook=_unique_object,
                             parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("verified runtime monitoring report is not unambiguous JSON") from exc
    if (not isinstance(runtime, dict) or runtime.get("decision") != "PASS"
            or runtime.get("signature_verified") is not True
            or runtime.get("assertions_authenticated") is not False
            or runtime.get("observer_role_asserted") != "independent_runtime_monitoring_observer"):
        raise ValueError("alert delivery requires a signed PASS runtime monitoring observation report")
    if runtime.get("monitoring_attestation_sha256") != monitoring.get("record_sha256"):
        raise ValueError("runtime observation does not bind the signed monitoring attestation")
    if any(runtime.get(key) != report.get(key)
           for key in ("deployment_ref", "source_commit", "image_digest")):
        raise ValueError("runtime monitoring observation deployment does not match alert delivery")
    if runtime.get("observer_principal") in {
        report.get("operator_principal"), report.get("independent_reviewer_principal"),
        monitoring.get("signer_principal"),
    }:
        raise ValueError("runtime observer must be distinct from config attestor, alert operator, and reviewer")
    for runtime_name, config_name in (("prometheus", "prometheus_config_sha256"),
                                      ("alert_rules", "alert_rules_sha256"),
                                      ("alertmanager", "alertmanager_config_sha256")):
        component = runtime.get("components", {}).get(runtime_name, {})
        if component.get("loaded_config_sha256") != monitoring.get(config_name):
            raise ValueError(f"runtime {runtime_name} config digest does not match signed attestation")
    runtime_start = datetime.fromisoformat(runtime["observed_from_utc"].replace("Z", "+00:00"))
    runtime_end = datetime.fromisoformat(runtime["observed_until_utc"].replace("Z", "+00:00"))
    if runtime_start > delivery_start or runtime_end < delivery_end:
        raise ValueError("runtime observation window must contain the complete alert delivery window")
    check_evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    evidence_digests = {item.get("sha256") for item in check_evidence if isinstance(item, dict)}
    telemetry_report_digest = hashlib.sha256(telemetry_raw).hexdigest()
    if telemetry.get("record_sha256") not in evidence_digests:
        raise ValueError("private_telemetry_and_alerting evidence must pin the exact signed telemetry packet")
    if telemetry_report_digest not in evidence_digests:
        raise ValueError("private_telemetry_and_alerting evidence must pin the telemetry verification report")
    monitoring_report_digest = hashlib.sha256(monitoring_raw).hexdigest()
    if monitoring.get("record_sha256") not in evidence_digests:
        raise ValueError("private_telemetry_and_alerting evidence must pin monitoring attestation packet")
    if monitoring_report_digest not in evidence_digests:
        raise ValueError("private_telemetry_and_alerting evidence must pin monitoring attestation report")
    runtime_report_digest = hashlib.sha256(runtime_raw).hexdigest()
    if runtime.get("record_sha256") not in evidence_digests:
        raise ValueError("private_telemetry_and_alerting evidence must pin runtime observation packet")
    if runtime_report_digest not in evidence_digests:
        raise ValueError("private_telemetry_and_alerting evidence must pin runtime observation report")
    report["retention_reconciliation"] = {
        "telemetry_packet_sha256": telemetry["record_sha256"],
        "telemetry_report_sha256": telemetry_report_digest,
        "telemetry_object_version_ref": telemetry["object_version_ref"],
        "delivery_window_covered": True,
        "assertions_authenticated": False,
    }
    report["monitoring_attestation"] = {
        "packet_sha256": monitoring["record_sha256"],
        "report_sha256": monitoring_report_digest,
        "signer_principal": monitoring["signer_principal"],
        "config_files_verified": monitoring["config_files_verified"],
        "delivery_window_covered": True,
        "assertions_authenticated": False,
    }
    report["runtime_monitoring_observation"] = {
        "packet_sha256": runtime["record_sha256"],
        "report_sha256": runtime_report_digest,
        "observer_principal": runtime["observer_principal"],
        "components_verified": runtime["components_verified"],
        "delivery_window_covered": True,
        "assertions_authenticated": False,
    }
    release_start = datetime.fromisoformat(record["window_start_utc"].replace("Z", "+00:00"))
    release_end = datetime.fromisoformat(record["window_end_utc"].replace("Z", "+00:00"))
    packet_start = datetime.fromisoformat(report["window_start_utc"].replace("Z", "+00:00"))
    packet_end = datetime.fromisoformat(report["window_end_utc"].replace("Z", "+00:00"))
    if packet_start < release_start or packet_end > release_end or packet_start >= packet_end:
        raise ValueError("alert delivery evidence window must be ordered within the release window")
    raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(raw).hexdigest()
    evidence = record["checks"]["private_telemetry_and_alerting"]["evidence"]
    pinned = {item.get("sha256") for item in evidence if isinstance(item, dict)}
    if packet_digest not in pinned:
        raise ValueError("private_telemetry_and_alerting evidence must pin alert delivery packet " + packet_digest)
    if digest not in pinned:
        raise ValueError("private_telemetry_and_alerting evidence must pin alert delivery verification report " + digest)
    try:
        with report_path.open("xb") as stream:
            stream.write(raw)
    except FileExistsError as exc:
        raise ValueError("alert delivery verification report output must not overwrite an existing file") from exc
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="JSON release acceptance record")
    parser.add_argument(
        "--ci-report-out", type=Path,
        help="write the deterministic live GitHub verification report for a PASS record",
    )
    parser.add_argument("--runtime-report", type=Path,
                        help="verify exact bytes of the local Docker runtime identity report for a PASS")
    parser.add_argument("--sbom", type=Path,
                        help="exact CycloneDX SBOM bytes for signed provenance verification on a PASS")
    parser.add_argument("--provenance-report-out", type=Path,
                        help="write the deterministic live signed provenance verification report")
    parser.add_argument("--provenance-response-out", type=Path,
                        help="preserve cosign's exact verified SLSA response envelope")
    parser.add_argument("--sbom-response-out", type=Path,
                        help="preserve cosign's exact verified CycloneDX response envelope")
    parser.add_argument("--recovery-record", type=Path, help="staged PostgreSQL recovery record JSON")
    parser.add_argument("--recovery-evidence-root", type=Path, help="root containing the recovery record's staged evidence")
    parser.add_argument("--recovery-report-out", type=Path, help="write the deterministic live recovery verification report")
    parser.add_argument("--recovery-signature", type=Path, help="OpenSSH signature over the exact recovery record bytes")
    parser.add_argument("--recovery-allowed-signers", type=Path, help="deployment allowlist for recovery record signatures")
    parser.add_argument("--recovery-principal", help="principal expected in the recovery record signature")
    parser.add_argument("--production-config-report", type=Path, help="exact redacted production preflight report")
    parser.add_argument("--production-config-report-out", type=Path, help="write the deterministic production config verification report")
    parser.add_argument("--telemetry-retention-record", type=Path, help="signed off-host telemetry retention packet JSON")
    parser.add_argument("--telemetry-retention-evidence-root", type=Path, help="root containing raw provider evidence for the telemetry packet")
    parser.add_argument("--telemetry-retention-report-out", type=Path, help="write the deterministic telemetry retention verification report")
    parser.add_argument("--telemetry-retention-signature", type=Path, help="OpenSSH signature over exact telemetry retention packet bytes")
    parser.add_argument("--telemetry-retention-allowed-signers", type=Path, help="governed telemetry-review allowed-signers policy")
    parser.add_argument("--telemetry-retention-principal", help="principal expected in the telemetry packet signature")
    parser.add_argument("--telemetry-retention-allowed-signers-sha256", help="expected SHA-256 of the telemetry-review allowlist")
    parser.add_argument("--telemetry-reviewer-credential", type=Path, help="qualification-authority-signed telemetry reviewer credential")
    parser.add_argument("--telemetry-reviewer-credential-signature", type=Path, help="OpenSSH signature over the exact reviewer credential bytes")
    parser.add_argument("--telemetry-reviewer-status", type=Path, help="qualification-authority-signed credential revocation status snapshot")
    parser.add_argument("--telemetry-reviewer-status-signature", type=Path, help="OpenSSH signature over exact credential status snapshot bytes")
    parser.add_argument("--telemetry-reviewer-status-checkpoint", type=Path, help="operator-governed minimum-sequence and authority-key checkpoint")
    parser.add_argument("--telemetry-reviewer-status-checkpoint-sha256", help="expected SHA-256 of the governed status checkpoint")
    parser.add_argument("--telemetry-reviewer-status-checkpoint-signature", type=Path, help="OpenSSH signature over exact checkpoint bytes")
    parser.add_argument("--telemetry-reviewer-status-checkpoint-allowed-signers", type=Path, help="pinned signer policy for checkpoint approval")
    parser.add_argument("--telemetry-reviewer-status-checkpoint-principal", help="checkpoint approver principal")
    parser.add_argument("--telemetry-reviewer-status-checkpoint-allowed-signers-sha256", help="expected SHA-256 of checkpoint approver policy")
    parser.add_argument("--telemetry-reviewer-status-checkpoint-history", type=Path, help="externally pinned history manifest for reviewer status checkpoints")
    parser.add_argument("--telemetry-reviewer-status-checkpoint-history-sha256", help="governed SHA-256 of checkpoint history manifest")
    parser.add_argument("--telemetry-reviewer-status-history", type=Path, help="externally pinned history manifest for reviewer credential status snapshots")
    parser.add_argument("--telemetry-reviewer-status-history-sha256", help="governed SHA-256 of reviewer status history manifest")
    parser.add_argument("--telemetry-qualification-authority-allowed-signers", type=Path, help="pinned allowed-signers policy for telemetry reviewer credentials")
    parser.add_argument("--telemetry-qualification-authority-principal", help="qualification authority principal expected in the credential signature")
    parser.add_argument("--telemetry-qualification-authority-allowed-signers-sha256", help="expected SHA-256 of the qualification authority policy")
    parser.add_argument("--worker-acceptance-record", type=Path, help="cross-host worker acceptance packet JSON")
    parser.add_argument("--worker-acceptance-evidence-root", type=Path, help="root containing the packet's staged evidence files")
    parser.add_argument("--worker-acceptance-report-out", type=Path, help="write the deterministic worker acceptance verification report")
    parser.add_argument("--worker-review-assertion", type=Path, help="reviewer assertion bound to exact worker packet bytes")
    parser.add_argument("--worker-review-signature", type=Path, help="OpenSSH signature over the worker reviewer assertion")
    parser.add_argument("--worker-allowed-signers", type=Path, help="governed allowed-signers policy for worker review")
    parser.add_argument("--worker-allowed-signers-sha256", help="expected SHA-256 of the worker review allowed-signers policy")
    parser.add_argument("--alert-delivery-record", type=Path, help="dual-signed production alert delivery packet JSON")
    parser.add_argument("--alert-delivery-evidence-root", type=Path, help="root containing redacted delivery receipt files")
    parser.add_argument("--alert-delivery-report-out", type=Path, help="write deterministic alert delivery verification report")
    parser.add_argument("--alert-delivery-operator-signature", type=Path, help="operator OpenSSH signature over exact packet bytes")
    parser.add_argument("--alert-delivery-reviewer-signature", type=Path, help="independent reviewer OpenSSH signature over exact packet bytes")
    parser.add_argument("--alert-delivery-allowed-signers", type=Path, help="governed policy for both packet signatures")
    parser.add_argument("--alert-delivery-allowed-signers-sha256", help="expected digest of alert delivery signer policy")
    parser.add_argument("--monitoring-attestation-record", type=Path, help="signed deployment monitoring configuration attestation JSON")
    parser.add_argument("--monitoring-attestation-evidence-root", type=Path, help="root containing exact staged monitoring config bytes")
    parser.add_argument("--monitoring-attestation-report-out", type=Path, help="write deterministic monitoring attestation report")
    parser.add_argument("--monitoring-attestation-signature", type=Path, help="OpenSSH signature over exact monitoring attestation packet")
    parser.add_argument("--monitoring-attestation-allowed-signers", type=Path, help="governed monitoring attestor allowlist")
    parser.add_argument("--monitoring-attestation-principal", help="expected deployment attestor principal")
    parser.add_argument("--monitoring-attestation-allowed-signers-sha256", help="expected digest of monitoring attestor allowlist")
    parser.add_argument("--runtime-monitoring-observation-record", type=Path, help="signed runtime monitoring observation packet JSON")
    parser.add_argument("--runtime-monitoring-observation-report-out", type=Path, help="write deterministic runtime monitoring verification report")
    parser.add_argument("--runtime-monitoring-observation-signature", type=Path, help="OpenSSH signature over exact runtime observation packet")
    parser.add_argument("--runtime-monitoring-observation-allowed-signers", type=Path, help="governed runtime observer allowlist")
    parser.add_argument("--runtime-monitoring-observation-principal", help="expected runtime observer principal")
    parser.add_argument("--runtime-monitoring-observation-allowed-signers-sha256", help="expected digest of runtime observer allowlist")
    parser.add_argument("--monitoring-tls-report", type=Path, help="operator monitoring mTLS preflight report bound to the release deployment")
    parser.add_argument("--runtime-monitoring-collection-report", type=Path, help="redacted bounded runtime mTLS API collection report")
    parser.add_argument("--monitoring-semantics-report", type=Path, help="digest-only semantic reconciliation report for staged and loaded monitoring config")
    args = parser.parse_args(argv)
    try:
        record = json.loads(args.record.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: cannot read release record: {exc}", file=sys.stderr)
        return 2
    errors = validate_record(record)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if record["decision"] == "PASS":
        if args.ci_report_out is None:
            print("ERROR: --ci-report-out is required for a PASS decision", file=sys.stderr)
            return 1
        if args.runtime_report is None:
            print("ERROR: --runtime-report is required for a PASS decision", file=sys.stderr)
            return 1
        if args.sbom is None:
            print("ERROR: --sbom is required for a PASS decision", file=sys.stderr)
            return 1
        if args.provenance_report_out is None:
            print("ERROR: --provenance-report-out is required for a PASS decision", file=sys.stderr)
            return 1
        if args.provenance_response_out is None:
            print("ERROR: --provenance-response-out is required for a PASS decision", file=sys.stderr)
            return 1
        if args.sbom_response_out is None:
            print("ERROR: --sbom-response-out is required for a PASS decision", file=sys.stderr)
            return 1
        if any(value is None for value in (args.recovery_record, args.recovery_evidence_root,
                                           args.recovery_report_out, args.recovery_signature,
                                           args.recovery_allowed_signers, args.recovery_principal)):
            print("ERROR: recovery record, evidence root, report output, signature, allowed signers, and principal are required for a PASS decision", file=sys.stderr)
            return 1
        if args.production_config_report is None or args.production_config_report_out is None:
            print("ERROR: --production-config-report and --production-config-report-out are required for a PASS decision", file=sys.stderr)
            return 1
        if any(value is None for value in (args.telemetry_retention_record, args.telemetry_retention_evidence_root,
                                           args.telemetry_retention_report_out, args.telemetry_retention_signature,
                                           args.telemetry_retention_allowed_signers, args.telemetry_retention_principal,
                                           args.telemetry_retention_allowed_signers_sha256,
                                           args.telemetry_reviewer_credential, args.telemetry_reviewer_credential_signature,
                                           args.telemetry_reviewer_status_checkpoint,
                                           args.telemetry_reviewer_status_checkpoint_sha256,
                                           args.telemetry_reviewer_status_checkpoint_signature,
                                           args.telemetry_reviewer_status_checkpoint_allowed_signers,
                                           args.telemetry_reviewer_status_checkpoint_principal,
                                           args.telemetry_reviewer_status_checkpoint_allowed_signers_sha256,
                                           args.telemetry_reviewer_status_checkpoint_history,
                                           args.telemetry_reviewer_status_checkpoint_history_sha256,
                                           args.telemetry_reviewer_status_history,
                                           args.telemetry_reviewer_status_history_sha256,
                                           args.telemetry_reviewer_status, args.telemetry_reviewer_status_signature,
                                           args.telemetry_qualification_authority_allowed_signers,
                                           args.telemetry_qualification_authority_principal,
                                           args.telemetry_qualification_authority_allowed_signers_sha256)):
            print("ERROR: signed telemetry retention packet, reviewer credential, authority signature and policies, evidence root, report output, and signer principals/digests are required for a PASS decision", file=sys.stderr)
            return 1
        if any(value is None for value in (args.worker_acceptance_record, args.worker_acceptance_evidence_root,
                                           args.worker_acceptance_report_out, args.worker_review_assertion,
                                           args.worker_review_signature, args.worker_allowed_signers,
                                           args.worker_allowed_signers_sha256)):
            print("ERROR: worker acceptance packet, evidence root, report output, signed ACCEPT assertion, allowed signers, and signer-policy digest are required for a PASS decision", file=sys.stderr)
            return 1
        if any(value is None for value in (args.alert_delivery_record, args.alert_delivery_evidence_root,
                                           args.alert_delivery_report_out, args.alert_delivery_operator_signature,
                                           args.alert_delivery_reviewer_signature, args.alert_delivery_allowed_signers,
                                           args.alert_delivery_allowed_signers_sha256)):
            print("ERROR: dual-signed alert delivery packet, evidence root, report output, both signatures, allowed signers, and signer-policy digest are required for a PASS decision", file=sys.stderr)
            return 1
        if any(value is None for value in (args.monitoring_attestation_record,
                                           args.monitoring_attestation_evidence_root,
                                           args.monitoring_attestation_report_out,
                                           args.monitoring_attestation_signature,
                                           args.monitoring_attestation_allowed_signers,
                                           args.monitoring_attestation_principal,
                                           args.monitoring_attestation_allowed_signers_sha256)):
            print("ERROR: signed monitoring attestation, config evidence root, report output, signature, allowed signers, principal, and signer-policy digest are required for a PASS decision", file=sys.stderr)
            return 1
        if any(value is None for value in (args.runtime_monitoring_observation_record,
                                           args.runtime_monitoring_observation_report_out,
                                           args.runtime_monitoring_observation_signature,
                                           args.runtime_monitoring_observation_allowed_signers,
                                           args.runtime_monitoring_observation_principal,
                                           args.runtime_monitoring_observation_allowed_signers_sha256)):
            print("ERROR: signed runtime monitoring observation, report output, signature, allowed signers, principal, and signer-policy digest are required for a PASS decision", file=sys.stderr)
            return 1
        if args.monitoring_tls_report is None:
            print("ERROR: --monitoring-tls-report is required for a PASS decision", file=sys.stderr)
            return 1
        if args.runtime_monitoring_collection_report is None:
            print("ERROR: --runtime-monitoring-collection-report is required for a PASS decision", file=sys.stderr)
            return 1
        if args.monitoring_semantics_report is None:
            print("ERROR: --monitoring-semantics-report is required for a PASS decision", file=sys.stderr)
            return 1
        try:
            verify_runtime_report(record, args.runtime_report)
            verify_pass_ci(record, args.ci_report_out, token=os.environ.get("GITHUB_TOKEN"))
            verify_pass_provenance(
                record, args.sbom, args.provenance_report_out,
                args.provenance_response_out, args.sbom_response_out,
            )
            verify_pass_recovery(record, args.recovery_record, args.recovery_evidence_root,
                                 args.recovery_report_out, args.recovery_signature,
                                 args.recovery_allowed_signers, args.recovery_principal)
            verify_production_config_report(record, args.production_config_report,
                                            args.production_config_report_out)
            if args.production_config_report.is_symlink():
                raise ValueError("production config report must remain a regular non-symlink file")
            preflight_raw = args.production_config_report.read_bytes()
            preflight_sha = hashlib.sha256(preflight_raw).hexdigest()
            if not any(item.get("sha256") == preflight_sha
                       for item in record["checks"]["private_telemetry_and_alerting"]["evidence"]
                       if isinstance(item, dict)):
                raise ValueError("production config report changed after validation")
            preflight = json.loads(preflight_raw.decode("utf-8"), object_pairs_hook=_unique_object)
            expected_retention = preflight["metrics_retention"]["prometheus_retention_time"]
            verify_pass_telemetry_retention(
                record, args.telemetry_retention_record, args.telemetry_retention_evidence_root,
                args.telemetry_retention_report_out, args.telemetry_retention_signature,
                args.telemetry_retention_allowed_signers, args.telemetry_retention_principal,
                args.telemetry_retention_allowed_signers_sha256,
                args.telemetry_reviewer_credential, args.telemetry_reviewer_credential_signature,
                args.telemetry_reviewer_status_checkpoint,
                args.telemetry_reviewer_status_checkpoint_sha256,
                args.telemetry_reviewer_status_checkpoint_signature,
                args.telemetry_reviewer_status_checkpoint_allowed_signers,
                args.telemetry_reviewer_status_checkpoint_principal,
                args.telemetry_reviewer_status_checkpoint_allowed_signers_sha256,
                args.telemetry_reviewer_status_checkpoint_history,
                args.telemetry_reviewer_status_checkpoint_history_sha256,
                args.telemetry_reviewer_status_history,
                args.telemetry_reviewer_status_history_sha256,
                args.telemetry_reviewer_status, args.telemetry_reviewer_status_signature,
                args.telemetry_qualification_authority_allowed_signers,
                args.telemetry_qualification_authority_principal,
                args.telemetry_qualification_authority_allowed_signers_sha256,
                expected_retention=expected_retention,
            )
            verify_pass_worker_acceptance(
                record, args.worker_acceptance_record, args.worker_acceptance_evidence_root,
                args.worker_acceptance_report_out, args.worker_review_assertion,
                args.worker_review_signature, args.worker_allowed_signers,
                args.worker_allowed_signers_sha256,
            )
            verify_pass_monitoring_attestation(
                record, args.monitoring_attestation_record, args.monitoring_attestation_evidence_root,
                args.monitoring_attestation_report_out, args.monitoring_attestation_signature,
                args.monitoring_attestation_allowed_signers, args.monitoring_attestation_principal,
                args.monitoring_attestation_allowed_signers_sha256,
            )
            verify_pass_runtime_monitoring_observation(
                record, args.runtime_monitoring_observation_record,
                args.runtime_monitoring_observation_report_out,
                args.runtime_monitoring_observation_signature,
                args.runtime_monitoring_observation_allowed_signers,
                args.runtime_monitoring_observation_allowed_signers_sha256,
                args.runtime_monitoring_observation_principal,
                args.monitoring_attestation_report_out,
            )
            verify_pass_monitoring_tls(record, args.monitoring_tls_report)
            verify_pass_runtime_collection(record, args.runtime_monitoring_collection_report,
                                           args.monitoring_tls_report)
            verify_pass_monitoring_semantics(record, args.monitoring_semantics_report,
                                             args.monitoring_attestation_report_out,
                                             args.runtime_monitoring_collection_report)
            verify_pass_alert_delivery(
                record, args.alert_delivery_record, args.alert_delivery_evidence_root,
                args.alert_delivery_report_out, args.alert_delivery_operator_signature,
                args.alert_delivery_reviewer_signature, args.alert_delivery_allowed_signers,
                args.alert_delivery_allowed_signers_sha256, args.telemetry_retention_report_out,
                args.monitoring_attestation_report_out, args.runtime_monitoring_observation_report_out,
                args.monitoring_tls_report,
            )
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: PASS evidence verification failed: {exc}", file=sys.stderr)
            return 1
    print(f"OK: release record is internally consistent; decision={record['decision']}")
    if record["decision"] == "PASS":
        print("NOTE: hosted CI and signed build provenance are verified; other evidence and deployment readiness still require review")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
