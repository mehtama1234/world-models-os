#!/usr/bin/env python3
"""Bind a CycloneDX SBOM to the exact locally built WorldOS CI image.

The binding is a CI record, not a signed attestation or proof of deployment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
RUN_ID_RE = re.compile(r"^[0-9]{1,20}$")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def load_cyclonedx(path: Path) -> tuple[bytes, dict[str, Any]]:
    raw = path.read_bytes()
    try:
        bom = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"SBOM is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(bom, dict) or bom.get("bomFormat") != "CycloneDX":
        raise ValueError("SBOM bomFormat must be CycloneDX")
    if bom.get("specVersion") not in {"1.5", "1.6", "1.7"}:
        raise ValueError("SBOM specVersion must be CycloneDX 1.5, 1.6, or 1.7")
    metadata = bom.get("metadata")
    component = metadata.get("component") if isinstance(metadata, dict) else None
    if not isinstance(component, dict) or not isinstance(component.get("name"), str):
        raise ValueError("SBOM metadata.component.name is required")
    components = bom.get("components")
    if not isinstance(components, list) or not components:
        raise ValueError("SBOM must contain at least one discovered component")
    return raw, bom


def image_identity(image: str, *, runner=subprocess.run) -> tuple[str, str]:
    result = runner(
        ["docker", "image", "inspect", "--format", "{{json .}}", image],
        check=True,
        capture_output=True,
        text=True,
    )
    try:
        inspected = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("Docker image inspect returned invalid JSON") from exc
    image_id = inspected.get("Id") if isinstance(inspected, dict) else None
    labels = inspected.get("Config", {}).get("Labels") if isinstance(inspected, dict) else None
    revision = labels.get("org.opencontainers.image.revision") if isinstance(labels, dict) else None
    if not isinstance(image_id, str) or not SHA256_RE.fullmatch(image_id):
        raise ValueError("Docker image inspect did not return an immutable sha256 image ID")
    if not isinstance(revision, str) or not COMMIT_RE.fullmatch(revision):
        raise ValueError("image must carry a full org.opencontainers.image.revision label")
    return image_id, revision


def create_binding(
    *, image: str, image_id: str, image_revision: str, source_commit: str,
    repository: str, run_id: str, sbom_path: Path, syft_version: str,
) -> dict[str, Any]:
    if not SHA256_RE.fullmatch(image_id):
        raise ValueError("image_id must be sha256:<64 lowercase hex>")
    if not COMMIT_RE.fullmatch(source_commit):
        raise ValueError("source_commit must be a full 40-character lowercase Git SHA")
    if image_revision != source_commit:
        raise ValueError("built image revision label does not match source_commit")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("repository must be owner/name")
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("run_id must contain 1 to 20 decimal digits")
    if not isinstance(syft_version, str) or not syft_version.strip():
        raise ValueError("syft_version is required")
    sbom_bytes, bom = load_cyclonedx(sbom_path)
    return {
        "schema_version": 1,
        "source": {
            "repository": repository,
            "workflow": "WorldOS CI Gate",
            "run_id": int(run_id),
            "commit": source_commit,
        },
        "subject": {
            "image_reference": image,
            "docker_image_id": image_id,
            "image_revision": image_revision,
            "sbom_file": sbom_path.name,
            "sbom_sha256": hashlib.sha256(sbom_bytes).hexdigest(),
        },
        "sbom": {
            "format": bom["bomFormat"],
            "spec_version": bom["specVersion"],
            "component_count": len(bom["components"]),
        },
        "generator": {"name": "Syft", "version": syft_version},
    }


def serialize_binding(binding: dict[str, Any]) -> bytes:
    return (json.dumps(binding, sort_keys=True, indent=2) + "\n").encode("utf-8")


def expected_binding(args: argparse.Namespace) -> dict[str, Any]:
    image_id, image_revision = image_identity(args.image)
    return create_binding(
        image=args.image,
        image_id=image_id,
        image_revision=image_revision,
        source_commit=args.source_commit,
        repository=args.repository,
        run_id=args.run_id,
        sbom_path=args.sbom,
        syft_version=args.syft_version,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)
    for operation in ("create", "verify"):
        command = subparsers.add_parser(operation)
        command.add_argument("--image", required=True, help="local Docker image reference")
        command.add_argument("--sbom", type=Path, required=True, help="Syft CycloneDX JSON file")
        command.add_argument("--source-commit", required=True, help="full checked-out Git SHA")
        command.add_argument("--repository", required=True, help="GitHub owner/name")
        command.add_argument("--run-id", required=True, help="GitHub Actions run ID")
        command.add_argument("--syft-version", required=True, help="pinned Syft version")
        if operation == "create":
            command.add_argument("--out", type=Path, required=True, help="binding JSON output path")
        else:
            command.add_argument("--binding", type=Path, required=True, help="saved binding JSON")
    args = parser.parse_args(argv)
    try:
        expected = serialize_binding(expected_binding(args))
        if args.operation == "create":
            args.out.write_bytes(expected)
            print(f"OK: wrote image/SBOM binding to {args.out}")
        else:
            observed = json.loads(args.binding.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
            if serialize_binding(observed) != expected:
                raise ValueError("binding does not match the current image, source, run, or SBOM bytes")
            print("OK: saved binding matches the current image, source, run, and SBOM bytes")
    except (OSError, UnicodeError, json.JSONDecodeError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"ERROR: image SBOM binding failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
