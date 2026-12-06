#!/usr/bin/env python3
"""Check a worker-mesh acceptance packet and recompute exact evidence-file hashes.

This validates packet structure and byte integrity only. It does not authenticate
operator assertions, identities, deployment conditions, or field outcomes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

CHECK_IDS = (
    "deployment_scope", "identity_transport", "worker_registry", "fault_recovery",
    "token_rotation", "load_observability", "economics",
)
STATUSES = {"PASS", "FAIL", "NOT_RUN", "UNKNOWN"}
DECISIONS = {"NOT_RUN", "HOLD", "READY_FOR_INDEPENDENT_REVIEW"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RECORD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
MAX_RECORD_BYTES = 5 * 1024 * 1024
MAX_EVIDENCE_FILE_BYTES = 20 * 1024 * 1024
MAX_EVIDENCE_TOTAL_BYTES = 100 * 1024 * 1024
MAX_REVIEW_ASSERTION_BYTES = 1024 * 1024
REVIEW_NAMESPACE = "worldos-worker-mesh-review-v1"
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _utc(value: Any) -> bool:
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
        return True
    except ValueError:
        return False


def _safe_file(root: Path, value: Any) -> BinaryIO:
    if not isinstance(value, str) or not value:
        raise ValueError("evidence path must be a non-empty relative path")
    relative = PurePosixPath(value)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts or "\\" in value:
        raise ValueError("evidence path must stay beneath the evidence root")
    nofollow = getattr(os, "O_NOFOLLOW", None)
    directory = getattr(os, "O_DIRECTORY", None)
    if nofollow is None or directory is None:
        raise ValueError("platform does not support race-safe evidence path verification")

    directory_fd = os.open(root.anchor or "/", os.O_RDONLY | directory)
    file_fd = None
    try:
        for part in root.parts[1:]:
            next_fd = os.open(part, os.O_RDONLY | directory | nofollow, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        for part in relative.parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | directory | nofollow, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(
            relative.parts[-1], os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0),
            dir_fd=directory_fd,
        )
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise ValueError("evidence path must resolve to a regular file beneath the evidence root")
        stream = os.fdopen(file_fd, "rb")
        file_fd = None
        return stream
    except OSError as exc:
        raise ValueError("evidence paths must be regular files beneath the evidence root without symlinks") from exc
    finally:
        os.close(directory_fd)
        if file_fd is not None:
            os.close(file_fd)


def _sha256(stream: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            if size > MAX_EVIDENCE_FILE_BYTES:
                raise ValueError("evidence file exceeds the 20 MiB limit")
            digest.update(chunk)
    return digest.hexdigest(), size


def validate_record(record: dict[str, Any], evidence_root: str | Path) -> dict[str, Any]:
    root = Path(evidence_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("evidence root must be a directory")
    if not isinstance(record, dict):
        raise ValueError("acceptance record must be an object")
    required = {"schema_version", "record_id", "decision", "scope", "checks", "review"}
    if set(record) != required:
        raise ValueError("record fields do not match schema version 1")
    errors: list[str] = []
    if isinstance(record["schema_version"], bool) or record["schema_version"] != 1:
        errors.append("schema_version must equal integer 1")
    if not isinstance(record["record_id"], str) or not RECORD_ID_RE.fullmatch(record["record_id"]):
        errors.append("record_id must be a stable 3 to 128 character identifier")
    if not isinstance(record["decision"], str) or record["decision"] not in DECISIONS:
        errors.append("decision is invalid")

    scope = record["scope"]
    scope_fields = {"window_start_utc", "window_end_utc", "gateway_deployment_ref",
                    "gateway_config_sha256", "workers", "load_profile_ref"}
    if not isinstance(scope, dict) or set(scope) != scope_fields:
        errors.append("scope fields do not match schema version 1")
        scope = {}
    for field in ("window_start_utc", "window_end_utc"):
        if scope.get(field) is not None and not _utc(scope[field]):
            errors.append(f"scope.{field} must be a UTC timestamp ending in Z or null")
    start, end = scope.get("window_start_utc"), scope.get("window_end_utc")
    if _utc(start) and _utc(end) and datetime.fromisoformat(end[:-1] + "+00:00") < datetime.fromisoformat(start[:-1] + "+00:00"):
        errors.append("scope.window_end_utc must not precede window_start_utc")
    for field in ("gateway_deployment_ref", "load_profile_ref"):
        if scope.get(field) is not None and (not isinstance(scope[field], str) or not scope[field].strip()):
            errors.append(f"scope.{field} must be a non-empty reference or null")
    digest = scope.get("gateway_config_sha256")
    if digest is not None and (not isinstance(digest, str) or not SHA256_RE.fullmatch(digest)):
        errors.append("scope.gateway_config_sha256 must be lowercase SHA-256 or null")
    workers = scope.get("workers")
    if not isinstance(workers, list):
        errors.append("scope.workers must be a list")
        workers = []
    seen_workers: set[str] = set()
    worker_fields = {"worker_id", "deployment_ref", "host_owner_ref", "network_path_ref",
                     "adapter", "revision", "hardware", "operations"}
    for index, worker in enumerate(workers):
        if not isinstance(worker, dict) or set(worker) != worker_fields:
            errors.append(f"scope.workers[{index}] fields do not match schema version 1")
            continue
        worker_id = worker.get("worker_id")
        if not isinstance(worker_id, str) or not worker_id.strip() or worker_id in seen_workers:
            errors.append(f"scope.workers[{index}].worker_id must be non-empty and unique")
        else:
            seen_workers.add(worker_id)
        for field in worker_fields - {"operations"}:
            if not isinstance(worker.get(field), str) or not worker[field].strip():
                errors.append(f"scope.workers[{index}].{field} must be a non-empty reference")
        if not isinstance(worker.get("operations"), list) or not worker["operations"] or any(
            not isinstance(operation, str) or operation not in {"probe", "rollout"}
            for operation in worker["operations"]
        ):
            errors.append(f"scope.workers[{index}].operations must list probe and/or rollout")

    checks = record["checks"]
    if not isinstance(checks, dict) or set(checks) != set(CHECK_IDS):
        errors.append("checks must contain exactly the required worker-mesh criteria")
        checks = {}
    statuses: list[str] = []
    verified = []
    total_bytes = 0
    for check_id in CHECK_IDS:
        item = checks.get(check_id)
        if not isinstance(item, dict) or set(item) != {"status", "evidence"}:
            errors.append(f"checks.{check_id} must contain exactly status and evidence")
            continue
        status, evidence = item["status"], item["evidence"]
        if not isinstance(status, str) or status not in STATUSES:
            errors.append(f"checks.{check_id}.status is invalid")
            continue
        statuses.append(status)
        if not isinstance(evidence, list):
            errors.append(f"checks.{check_id}.evidence must be a list")
            continue
        if status == "PASS" and not evidence:
            errors.append(f"checks.{check_id} PASS requires evidence files")
        for entry in evidence:
            if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
                errors.append(f"checks.{check_id} evidence entries require path and sha256")
                continue
            if not isinstance(entry["sha256"], str) or not SHA256_RE.fullmatch(entry["sha256"]):
                errors.append(f"checks.{check_id} evidence digest must be lowercase SHA-256")
                continue
            try:
                evidence_stream = _safe_file(root, entry["path"])
                actual, size = _sha256(evidence_stream)
                total_bytes += size
                if total_bytes > MAX_EVIDENCE_TOTAL_BYTES:
                    raise ValueError("evidence files exceed the 100 MiB total limit")
                if actual != entry["sha256"]:
                    errors.append(f"checks.{check_id} evidence digest mismatch for {entry['path']}")
                else:
                    verified.append({"check_id": check_id, "sha256": actual, "bytes": size})
            except (OSError, ValueError) as exc:
                errors.append(f"checks.{check_id} evidence file invalid: {exc}")

    review = record["review"]
    review_fields = {"operator_principal", "independent_reviewer_principal", "reviewed_utc", "review_status"}
    if not isinstance(review, dict) or set(review) != review_fields:
        errors.append("review fields do not match schema version 1")
        review = {}
    review_status = review.get("review_status")
    if not isinstance(review_status, str) or review_status not in {"NOT_RUN", "OPERATOR_REPORTED_UNVERIFIED"}:
        errors.append("review.review_status must remain NOT_RUN or OPERATOR_REPORTED_UNVERIFIED")
    for field in ("operator_principal", "independent_reviewer_principal"):
        value = review.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(f"review.{field} must be a non-empty principal reference or null")
    if review.get("reviewed_utc") is not None and not _utc(review["reviewed_utc"]):
        errors.append("review.reviewed_utc must be UTC timestamp ending in Z or null")
    if review.get("review_status") == "OPERATOR_REPORTED_UNVERIFIED" and (
        not review.get("operator_principal") or not review.get("independent_reviewer_principal")
        or not review.get("reviewed_utc")
    ):
        errors.append("reported review requires principals and a timestamp, all unverified")

    if any(status == "FAIL" for status in statuses):
        computed = "HOLD"
    elif len(statuses) == len(CHECK_IDS) and all(status == "PASS" for status in statuses):
        computed = "READY_FOR_INDEPENDENT_REVIEW"
    else:
        computed = "NOT_RUN"
    if record["decision"] != computed:
        errors.append(f"decision must be {computed} based on check states")
    if computed == "READY_FOR_INDEPENDENT_REVIEW":
        for field in ("window_start_utc", "window_end_utc", "gateway_deployment_ref",
                      "gateway_config_sha256", "load_profile_ref"):
            if not scope.get(field):
                errors.append(f"decision READY_FOR_INDEPENDENT_REVIEW requires scope.{field}")
        if len(workers) < 2:
            errors.append("decision READY_FOR_INDEPENDENT_REVIEW requires at least two worker deployments")
        worker_deployments = {worker.get("deployment_ref") for worker in workers if isinstance(worker, dict)}
        if len(worker_deployments) != len(workers):
            errors.append("decision READY_FOR_INDEPENDENT_REVIEW requires distinct reported worker deployments")
        if scope.get("gateway_deployment_ref") in worker_deployments:
            errors.append("worker deployments must be distinct from the gateway deployment")
        worker_paths = {worker.get("network_path_ref") for worker in workers if isinstance(worker, dict)}
        if len(worker_paths) != len(workers):
            errors.append("decision READY_FOR_INDEPENDENT_REVIEW requires distinct reported worker network paths")
        if len({worker.get("host_owner_ref") for worker in workers if isinstance(worker, dict)}) < 2:
            errors.append("decision READY_FOR_INDEPENDENT_REVIEW requires distinct reported host-owner references")
        if review.get("review_status") != "NOT_RUN":
            errors.append("pre-review packet must keep review.review_status=NOT_RUN")
    if errors:
        raise ValueError("\n".join(errors))
    return {
        "schema_version": 1,
        "record_id": record["record_id"],
        "decision": computed,
        "verified_evidence_files": verified,
        "assertions_authenticated": False,
        "operator_facts_status": "OPERATOR_REPORTED_UNVERIFIED",
        "review_status": "NOT_RUN" if computed == "READY_FOR_INDEPENDENT_REVIEW" else review["review_status"],
    }


def verify_review_assertion(
    packet_bytes: bytes,
    assertion_bytes: bytes,
    signature_path: str | Path,
    allowed_signers: str | Path,
    *,
    expected_allowed_signers_sha256: str,
    ssh_keygen: str = "ssh-keygen",
) -> dict[str, Any]:
    """Verify key possession over a reviewer assertion bound to exact packet bytes."""
    if len(assertion_bytes) > MAX_REVIEW_ASSERTION_BYTES:
        raise ValueError("review assertion exceeds the 1 MiB limit")
    assertion = json.loads(
        assertion_bytes.decode("utf-8"), object_pairs_hook=_unique_object,
        parse_constant=_reject_json_constant,
    )
    required = {"schema_version", "packet_sha256", "reviewer_principal", "reviewed_utc", "outcome"}
    if not isinstance(assertion, dict) or set(assertion) != required:
        raise ValueError("review assertion fields do not match schema version 1")
    if isinstance(assertion["schema_version"], bool) or assertion["schema_version"] != 1:
        raise ValueError("review assertion schema_version must equal integer 1")
    packet_digest = hashlib.sha256(packet_bytes).hexdigest()
    if assertion["packet_sha256"] != packet_digest:
        raise ValueError("review assertion is not bound to these exact packet bytes")
    principal = assertion["reviewer_principal"]
    if not isinstance(principal, str) or not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("reviewer_principal must be a simple allowlist identity")
    try:
        packet = json.loads(
            packet_bytes.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("review assertion packet is not valid unambiguous JSON") from exc
    review = packet.get("review") if isinstance(packet, dict) else None
    if not isinstance(review, dict):
        raise ValueError("review assertion packet must include its review record")
    operator_principal = review.get("operator_principal")
    if not isinstance(operator_principal, str) or not PRINCIPAL_RE.fullmatch(operator_principal):
        raise ValueError("review assertion requires a named packet operator principal")
    if principal == operator_principal:
        raise ValueError("reviewer_principal must differ from the packet operator_principal")
    reported_reviewer = review.get("independent_reviewer_principal")
    if reported_reviewer is not None and principal != reported_reviewer:
        raise ValueError("reviewer_principal does not match the packet's reported independent reviewer")
    if not _utc(assertion["reviewed_utc"]):
        raise ValueError("reviewed_utc must be a UTC timestamp ending in Z")
    scope = packet.get("scope")
    window_end = scope.get("window_end_utc") if isinstance(scope, dict) else None
    if _utc(window_end):
        reviewed = datetime.fromisoformat(assertion["reviewed_utc"][:-1] + "+00:00")
        ended = datetime.fromisoformat(window_end[:-1] + "+00:00")
        if reviewed < ended:
            raise ValueError("reviewed_utc must not precede the packet's acceptance window end")
    if not isinstance(assertion["outcome"], str) or assertion["outcome"] not in {"ACCEPT", "HOLD"}:
        raise ValueError("review assertion outcome must be ACCEPT or HOLD")

    signature = Path(signature_path)
    signers = Path(allowed_signers)
    if not isinstance(expected_allowed_signers_sha256, str) or not SHA256_RE.fullmatch(expected_allowed_signers_sha256):
        raise ValueError("expected allowed-signers digest must be lowercase SHA-256")
    signature_bytes = _read_bounded_regular_file(
        signature, "review signature", MAX_REVIEW_ASSERTION_BYTES,
    )
    signers_bytes = _read_bounded_regular_file(
        signers, "allowed signers file", MAX_REVIEW_ASSERTION_BYTES,
    )
    allowed_signers_sha256 = hashlib.sha256(signers_bytes).hexdigest()
    if allowed_signers_sha256 != expected_allowed_signers_sha256:
        raise ValueError("allowed-signers file digest does not match the pinned SHA-256")
    try:
        with tempfile.TemporaryDirectory(prefix=".worldos-worker-review-") as temp_dir:
            temp_root = Path(temp_dir)
            signer_snapshot = temp_root / "allowed_signers"
            signature_snapshot = temp_root / "review.sig"
            signer_snapshot.write_bytes(signers_bytes)
            signature_snapshot.write_bytes(signature_bytes)
            signer_snapshot.chmod(0o600)
            signature_snapshot.chmod(0o600)
            verified = subprocess.run(
                [ssh_keygen, "-Y", "verify", "-f", str(signer_snapshot), "-I", principal,
                 "-n", REVIEW_NAMESPACE, "-s", str(signature_snapshot)],
                check=False, capture_output=True, timeout=60, input=assertion_bytes,
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"OpenSSH review signature verification could not complete: {type(exc).__name__}") from exc
    if verified.returncode != 0:
        raise ValueError("OpenSSH review signature verification failed")
    return {
        "review_signature_verified": True,
        "review_assertion_sha256": hashlib.sha256(assertion_bytes).hexdigest(),
        "review_signature_sha256": hashlib.sha256(signature_bytes).hexdigest(),
        "review_assertion_packet_sha256": packet_digest,
        "allowed_signers_sha256": allowed_signers_sha256,
        "signer_principal": principal,
        "review_asserted_outcome": assertion["outcome"],
        "reviewed_utc": assertion["reviewed_utc"],
        "reviewer_principal_differs_from_operator_claim": True,
        "reviewer_identity_qualified": False,
        "acceptance_decision_issued": False,
    }


def _reject_json_constant(value: str):
    raise ValueError(f"invalid JSON constant: {value}")


def _read_bounded_regular_file(path: Path, label: str, limit: int) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise ValueError("platform does not support race-safe input file verification")
    try:
        file_fd = os.open(path, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise ValueError(f"{label} must be a regular non-symlink file") from exc
    try:
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise ValueError(f"{label} must be a regular non-symlink file")
        with os.fdopen(file_fd, "rb") as stream:
            file_fd = -1
            chunks = []
            size = 0
            while True:
                chunk = stream.read(min(1024 * 1024, limit + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError(f"{label} exceeds the {limit} byte limit")
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if file_fd >= 0:
            os.close(file_fd)


def _write_report_exclusive(report: dict[str, Any], output_path: Path) -> str:
    """Write deterministic report bytes with restrictive mode and no replacement."""
    encoded = (json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n").encode()
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=output_path.parent, prefix=".worker-acceptance-report-", delete=False,
        ) as stream:
            temp_name = Path(stream.name)
            os.fchmod(stream.fileno(), stat.S_IRUSR | stat.S_IWUSR)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp_name, output_path, follow_symlinks=False)
        except FileExistsError as exc:
            raise ValueError("report output already exists; refusing overwrite") from exc
        directory_fd = os.open(output_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temp_name is not None:
            temp_name.unlink(missing_ok=True)
    return hashlib.sha256(encoded).hexdigest()


def _read_record(path: Path) -> dict[str, Any]:
    raw = _read_bounded_regular_file(path, "acceptance record", MAX_RECORD_BYTES)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--report-out", type=Path)
    parser.add_argument("--review-assertion", type=Path)
    parser.add_argument("--review-signature", type=Path)
    parser.add_argument("--allowed-signers", type=Path)
    parser.add_argument("--allowed-signers-sha256")
    parser.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args()
    try:
        packet_bytes = _read_bounded_regular_file(args.record, "acceptance record", MAX_RECORD_BYTES)
        packet = json.loads(
            packet_bytes.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=_reject_json_constant,
        )
        report = validate_record(packet, args.evidence_root)
        report["record_sha256"] = hashlib.sha256(packet_bytes).hexdigest()
        report["verifier_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        review_options = (
            args.review_assertion, args.review_signature, args.allowed_signers,
            args.allowed_signers_sha256,
        )
        if any(review_options) and not all(review_options):
            raise ValueError(
                "review verification requires --review-assertion, --review-signature, "
                "--allowed-signers, and --allowed-signers-sha256"
            )
        if all(review_options):
            assertion_bytes = _read_bounded_regular_file(
                args.review_assertion, "review assertion", MAX_REVIEW_ASSERTION_BYTES,
            )
            assertion_report = verify_review_assertion(
                packet_bytes, assertion_bytes, args.review_signature, args.allowed_signers,
                expected_allowed_signers_sha256=args.allowed_signers_sha256,
                ssh_keygen=args.ssh_keygen,
            )
            if (assertion_report["review_asserted_outcome"] == "ACCEPT"
                    and report["decision"] != "READY_FOR_INDEPENDENT_REVIEW"):
                raise ValueError("reviewer ACCEPT assertion requires a packet ready for independent review")
            report.update(assertion_report)
        else:
            report.update({"review_signature_verified": False, "acceptance_decision_issued": False})
        report_sha256 = _write_report_exclusive(report, args.report_out) if args.report_out else None
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"decision": "HOLD", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    if args.report_out:
        print(json.dumps({"report_written": True, "report_sha256": report_sha256}, sort_keys=True))
    else:
        print(json.dumps(report, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
