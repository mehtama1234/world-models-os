#!/usr/bin/env python3
"""Verify partner-held evidence files against a metadata-only source manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any

from secure_file_paths import read_bounded_regular_file, write_private_file_exclusive


SCHEMA = "worldos-field-evidence-source-manifest/v1"
BOUND_SCHEMA = "worldos-field-evidence-source-manifest/v2"
RECEIPT_SCHEMA = "worldos-field-evidence-source-verification/v1"
BOUND_RECEIPT_SCHEMA = "worldos-field-evidence-source-verification/v2"
BINDING_FIELDS = {"site", "task_family", "episode_id", "physical_run_ref", "policy_revision", "setup_id", "sampling_frame_ref", "recorded_at", "study_ref", "trial_ref"}
SHA256 = re.compile(r"^[0-9a-f]{64}$")
REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,299}$")
CHUNK_SIZE = 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024 * 1024


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_manifest(path: Path) -> tuple[bytes, dict[str, Any]]:
    raw = read_bounded_regular_file(path, MAX_MANIFEST_BYTES, "manifest")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"manifest is not valid unambiguous JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("manifest must be an object")
    schema = value.get("schema")
    if schema == SCHEMA and set(value) == {"schema", "files"}:
        pass
    elif schema == BOUND_SCHEMA and set(value) == {"schema", "episode_binding", "files"}:
        binding = value.get("episode_binding")
        if not isinstance(binding, dict) or set(binding) != BINDING_FIELDS:
            raise ValueError("episode_binding must contain exactly the required binding fields")
        nullable = {"study_ref", "trial_ref"}
        for field in BINDING_FIELDS:
            item = binding[field]
            if field in nullable and item is None:
                continue
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"episode_binding.{field} must be a nonempty string")
        if (binding["study_ref"] is None) != (binding["trial_ref"] is None):
            raise ValueError("episode_binding study_ref and trial_ref must be supplied together")
    else:
        raise ValueError("manifest must contain exactly schema and files, or schema, episode_binding, and files")
    files = value.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("manifest files must be a nonempty array")
    references: set[str] = set()
    paths: set[str] = set()
    for index, item in enumerate(files):
        if not isinstance(item, dict) or set(item) != {"reference", "path", "sha256"}:
            raise ValueError(f"files[{index}] must contain exactly reference, path, and sha256")
        reference, relative_path, expected_hash = item["reference"], item["path"], item["sha256"]
        if not isinstance(reference, str) or not REFERENCE.fullmatch(reference):
            raise ValueError(f"files[{index}].reference must be an opaque identifier")
        if reference in references:
            raise ValueError(f"duplicate source reference: {reference}")
        references.add(reference)
        if not isinstance(relative_path, str) or not relative_path or "\\" in relative_path:
            raise ValueError(f"files[{index}].path must be a relative POSIX path")
        parts = relative_path.split("/")
        if any(part in {"", ".", ".."} for part in parts) or relative_path.startswith("/"):
            raise ValueError(f"files[{index}].path must stay below the evidence root")
        if relative_path in paths:
            raise ValueError(f"duplicate source path: {relative_path}")
        paths.add(relative_path)
        if not isinstance(expected_hash, str) or not SHA256.fullmatch(expected_hash):
            raise ValueError(f"files[{index}].sha256 must be a lowercase SHA-256 digest")
    return raw, value


def _open_evidence_root(root: Path) -> int:
    if (
        os.name != "posix"
        or not hasattr(os, "O_NOFOLLOW")
        or not hasattr(os, "O_DIRECTORY")
        or os.open not in os.supports_dir_fd
    ):
        raise ValueError("platform must support no-follow directory-relative file access")
    try:
        metadata = root.lstat()
    except OSError as exc:
        raise ValueError(f"cannot inspect evidence root: {exc}") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise ValueError("evidence root must be a real directory, not a symlink")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        return os.open(root, flags)
    except OSError as exc:
        raise ValueError(f"cannot open evidence root: {exc}") from exc


def _hash_beneath(root_fd: int, relative_path: str) -> tuple[str, int]:
    """Open every component relative to the trusted root without following symlinks."""
    parts = relative_path.split("/")
    current_fd = os.dup(root_fd)
    nofollow = os.O_NOFOLLOW
    try:
        for part in parts[:-1]:
            next_fd = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | nofollow,
                dir_fd=current_fd,
            )
            os.close(current_fd)
            current_fd = next_fd
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | nofollow, dir_fd=current_fd)
    except OSError as exc:
        raise ValueError(f"cannot safely open evidence file: {exc}") from exc
    finally:
        os.close(current_fd)

    try:
        before = os.fstat(file_fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("evidence source must be a regular file")
        digest = hashlib.sha256()
        size = 0
        while chunk := os.read(file_fd, CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
        after = os.fstat(file_fd)
        identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if identity_before != identity_after or size != before.st_size:
            raise ValueError("evidence source changed while it was being hashed")
        return digest.hexdigest(), size
    finally:
        os.close(file_fd)


def verify_sources(manifest_path: Path, evidence_root: Path) -> dict[str, Any]:
    manifest_bytes, manifest = _load_manifest(manifest_path)
    root_fd = _open_evidence_root(evidence_root)
    results: list[dict[str, Any]] = []
    try:
        for item in manifest["files"]:
            actual_hash, size = _hash_beneath(root_fd, item["path"])
            if actual_hash != item["sha256"]:
                raise ValueError(f"source hash mismatch for reference {item['reference']}")
            results.append({
                "reference": item["reference"],
                "sha256": actual_hash,
                "size_bytes": size,
                "status": "BYTES_MATCHED",
            })
    finally:
        os.close(root_fd)
    return {
        "schema": BOUND_RECEIPT_SCHEMA if manifest["schema"] == BOUND_SCHEMA else RECEIPT_SCHEMA,
        "decision": "PASS",
        **({"episode_binding": manifest["episode_binding"]} if manifest["schema"] == BOUND_SCHEMA else {}),
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "verified_file_count": len(results),
        "files": results,
        "scope": "Exact bytes were hashed from regular files below the selected local root; origin, consent, privacy, retention, and population coverage are not verified.",
    }


def _serialize(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", type=Path, help="write a deterministic byte-verification receipt")
    mode.add_argument("--verify", type=Path, help="compare a saved receipt to current evidence bytes")
    parser.add_argument("--manifest", type=Path, required=True, help="partner-held metadata-only source manifest")
    parser.add_argument("--root", type=Path, required=True, help="trusted local root containing source files")
    args = parser.parse_args(argv)
    try:
        expected = _serialize(verify_sources(args.manifest, args.root))
        if args.create:
            write_private_file_exclusive(args.create, expected, "source verification receipt")
            print(f"OK: wrote source-byte verification receipt to {args.create}")
        else:
            observed_bytes = read_bounded_regular_file(args.verify, MAX_MANIFEST_BYTES, "saved receipt")
            observed = json.loads(observed_bytes, object_pairs_hook=_unique_object)
            if _serialize(observed) != expected:
                raise ValueError("saved receipt does not match the current manifest and source bytes")
            print("OK: all source bytes match the manifest and saved receipt")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: source-byte verification failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
