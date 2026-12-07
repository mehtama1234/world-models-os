#!/usr/bin/env python3
"""Verify signed image provenance and a signed image SBOM with cosign.

Both attestations must have the same trusted GitHub Actions identity and image
subject. Provenance must identify the requested main-branch workflow, source
commit, and run. The SBOM attestation predicate must equal the supplied file.
This verifies signatures and build bindings; it does not prove deployment state.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable


REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_REF_RE = re.compile(r"^.+@sha256:([0-9a-f]{64})$")
RUN_ID_RE = re.compile(r"^[0-9]{1,20}$")
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
SLSA_PREDICATE = "https://slsa.dev/provenance/v1"
CYCLONEDX_PREDICATE = "https://cyclonedx.org/bom"


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json_bytes(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw, object_pairs_hook=_unique_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(
                              ValueError(f"invalid JSON constant: {value}")))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not unambiguous JSON: {exc}") from exc


def _verified_statements(raw: bytes, label: str) -> list[dict[str, Any]]:
    """Decode cosign's successful verify-attestation --output json response."""
    payload = _json_bytes(raw, label)
    entries = payload if isinstance(payload, list) else [payload]
    statements: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("payload"), str):
            raise ValueError(f"{label}[{index}] is missing a DSSE payload")
        try:
            decoded = base64.b64decode(entry["payload"], validate=True)
        except (ValueError, base64.binascii.Error) as exc:
            raise ValueError(f"{label}[{index}] has invalid base64 payload") from exc
        statement = _json_bytes(decoded, f"{label}[{index}] DSSE payload")
        if not isinstance(statement, dict):
            raise ValueError(f"{label}[{index}] DSSE payload must be an object")
        statements.append(statement)
    if not statements:
        raise ValueError(f"{label} contains no verified attestations")
    return statements


def _matches_image(statement: dict[str, Any], expected_digest: str, label: str) -> None:
    subjects = statement.get("subject")
    if not isinstance(subjects, list) or not subjects:
        raise ValueError(f"{label} has no subject")
    if not any(isinstance(subject, dict)
               and isinstance(subject.get("digest"), dict)
               and subject["digest"].get("sha256") == expected_digest
               for subject in subjects):
        raise ValueError(f"{label} subject does not match the requested image digest")


def _verify_with_cosign(
    image_ref: str,
    predicate_type: str,
    identity: str,
    *,
    cosign: str,
    runner: Callable[..., Any],
) -> bytes:
    command = [
        cosign, "verify-attestation", "--output", "json", "--type", predicate_type,
        "--certificate-oidc-issuer", OIDC_ISSUER,
        "--certificate-identity", identity,
        image_ref,
    ]
    try:
        result = runner(command, check=False, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"cosign verification could not complete: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError("cosign signature, issuer, identity, or registry verification failed"
                         + (f": {detail[:500]}" if detail else ""))
    return result.stdout


def verify_build_provenance(
    *,
    repository: str,
    workflow: str,
    run_id: str,
    source_commit: str,
    image_ref: str,
    sbom_path: Path,
    cosign: str = "cosign",
    runner: Callable[..., Any] = subprocess.run,
    response_paths: tuple[Path, Path] | None = None,
) -> dict[str, Any]:
    if not REPOSITORY_RE.fullmatch(repository) or any(part in {".", ".."} for part in repository.split("/")):
        raise ValueError("repository must be owner/name")
    if not workflow.startswith(".github/workflows/") or ".." in Path(workflow).parts:
        raise ValueError("workflow must be a repository-relative .github/workflows path")
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("run_id must contain 1 to 20 decimal digits")
    if not COMMIT_RE.fullmatch(source_commit):
        raise ValueError("source_commit must be a full lowercase 40-character Git SHA")
    image_match = IMAGE_REF_RE.fullmatch(image_ref)
    if not image_match:
        raise ValueError("image_ref must be an immutable image reference ending in @sha256:<64 lowercase hex>")

    sbom_bytes = sbom_path.read_bytes()
    sbom = _json_bytes(sbom_bytes, "SBOM")
    if not isinstance(sbom, dict) or sbom.get("bomFormat") != "CycloneDX":
        raise ValueError("SBOM must be a CycloneDX JSON object")

    identity = f"https://github.com/{repository}/{workflow}@refs/heads/main"
    provenance_raw = _verify_with_cosign(
        image_ref, "slsaprovenance1", identity, cosign=cosign, runner=runner,
    )
    sbom_raw = _verify_with_cosign(
        image_ref, "cyclonedx", identity, cosign=cosign, runner=runner,
    )
    provenance_statements = _verified_statements(provenance_raw, "provenance attestation")
    sbom_statements = _verified_statements(sbom_raw, "SBOM attestation")
    image_digest = image_match.group(1)
    repo_url = f"https://github.com/{repository}"

    matching_provenance = []
    for statement in provenance_statements:
        if statement.get("predicateType") != SLSA_PREDICATE:
            continue
        _matches_image(statement, image_digest, "provenance attestation")
        predicate = statement.get("predicate")
        build = predicate.get("buildDefinition") if isinstance(predicate, dict) else None
        params = build.get("externalParameters") if isinstance(build, dict) else None
        workflow_info = params.get("workflow") if isinstance(params, dict) else None
        if not isinstance(workflow_info, dict):
            continue
        if workflow_info.get("repository") != repo_url or workflow_info.get("path") != workflow:
            continue
        if workflow_info.get("ref") != "refs/heads/main":
            continue
        resolved = build.get("resolvedDependencies")
        has_source = isinstance(resolved, list) and any(
            isinstance(dep, dict)
            and isinstance(dep.get("uri"), str)
            and dep["uri"].startswith(f"git+{repo_url}@")
            and isinstance(dep.get("digest"), dict)
            and dep["digest"].get("gitCommit") == source_commit
            for dep in resolved
        )
        run_details = predicate.get("runDetails")
        metadata = run_details.get("metadata") if isinstance(run_details, dict) else None
        invocation = metadata.get("invocationId") if isinstance(metadata, dict) else None
        if has_source and isinstance(invocation, str) and re.search(
                rf"/actions/runs/{re.escape(run_id)}(?:/|$)", invocation):
            matching_provenance.append(statement)
    if not matching_provenance:
        raise ValueError("verified SLSA provenance does not bind the requested repository, workflow, main ref, commit, run, and image")

    matching_sbom = []
    for statement in sbom_statements:
        if statement.get("predicateType") != CYCLONEDX_PREDICATE:
            continue
        _matches_image(statement, image_digest, "SBOM attestation")
        if statement.get("predicate") == sbom:
            matching_sbom.append(statement)
    if not matching_sbom:
        raise ValueError("verified CycloneDX attestation does not bind the supplied SBOM bytes to the requested image")

    if response_paths is not None:
        provenance_path, sbom_attestation_path = response_paths
        if provenance_path.resolve() == sbom_attestation_path.resolve():
            raise ValueError("provenance and SBOM attestation response paths must be different")
        if provenance_path.exists() or sbom_attestation_path.exists():
            raise ValueError("attestation response outputs must not overwrite existing files")
        created: list[Path] = []
        try:
            for path, raw in ((provenance_path, provenance_raw), (sbom_attestation_path, sbom_raw)):
                with path.open("xb") as output:
                    created.append(path)
                    output.write(raw)
        except OSError as exc:
            for path in created:
                path.unlink(missing_ok=True)
            raise ValueError(f"could not preserve verified attestation responses: {exc}") from exc

    return {
        "schema_version": 1,
        "repository": repository,
        "workflow": workflow,
        "workflow_identity": identity,
        "oidc_issuer": OIDC_ISSUER,
        "run_id": int(run_id),
        "source_commit": source_commit,
        "image_ref": image_ref,
        "image_digest": f"sha256:{image_digest}",
        "sbom_sha256": hashlib.sha256(sbom_bytes).hexdigest(),
        "provenance_attestation_response_sha256": hashlib.sha256(provenance_raw).hexdigest(),
        "sbom_attestation_response_sha256": hashlib.sha256(sbom_raw).hexdigest(),
        "verified": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, help="GitHub owner/name")
    parser.add_argument("--workflow", required=True, help="repository-relative workflow path")
    parser.add_argument("--run-id", required=True, help="GitHub Actions run ID")
    parser.add_argument("--source-commit", required=True, help="full source commit SHA")
    parser.add_argument("--image-ref", required=True, help="immutable registry reference ending in @sha256:<digest>")
    parser.add_argument("--sbom", type=Path, required=True, help="CycloneDX JSON for this exact image")
    parser.add_argument("--provenance-response-out", type=Path, required=True,
                        help="new file for cosign's verified SLSA response")
    parser.add_argument("--sbom-response-out", type=Path, required=True,
                        help="new file for cosign's verified CycloneDX response")
    parser.add_argument("--cosign", default="cosign", help="cosign executable")
    args = parser.parse_args(argv)
    try:
        report = verify_build_provenance(
            repository=args.repository, workflow=args.workflow, run_id=args.run_id,
            source_commit=args.source_commit, image_ref=args.image_ref,
            sbom_path=args.sbom, cosign=args.cosign,
            response_paths=(args.provenance_response_out, args.sbom_response_out),
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR: signed build provenance verification failed: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print("OK: signed SLSA provenance and CycloneDX SBOM attestations match", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
