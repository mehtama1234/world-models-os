#!/usr/bin/env python3
"""Sign and verify a partner-declared pilot sampling-frame scope."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from secure_file_paths import read_bounded_regular_file, read_owned_private_regular_file, write_private_file_exclusive


SCHEMA = "worldos-pilot-frame-attestation/v1"
NAMESPACE = "worldos-pilot-frame-attestation-v1"
FIELD = "attestation"
MAX_BYTES = 16 * 1024 * 1024
MAX_KEY_BYTES = 1024 * 1024
PROTOCOL_FIELDS = {
    "pilot_key", "site", "task_family", "agreement_ref", "consent_record_ref", "privacy_review_ref",
    "retention_policy_ref", "frame_source", "max_field_failure_rate", "max_miss_rate", "pair_cap",
    "max_test_seconds_per_arm", "hours_reduction_target", "sample_size", "batches",
}
BATCH_FIELDS = {"template_id", "field_frame", "sample_size", "site", "task_family"}


def _canonical(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                       allow_nan=False) + "\n").encode("utf-8")


def _label(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 180:
        raise ValueError(f"{label} must be a stripped non-empty label of at most 180 characters")
    return value.strip()


def _scope(protocol: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(protocol, dict):
        raise ValueError("pilot protocol must be an object")
    required = PROTOCOL_FIELDS - {"site", "task_family", "hours_reduction_target"}
    if not required.issubset(protocol) or set(protocol) - PROTOCOL_FIELDS:
        raise ValueError("pilot protocol has missing required fields or unknown fields")
    pilot_key, frame_source = protocol.get("pilot_key"), protocol.get("frame_source")
    batches, global_size = protocol.get("batches"), protocol.get("sample_size")
    pilot_key = _label(pilot_key, "pilot key")
    frame_source = _label(frame_source, "frame source")
    if type(global_size) is not int or not 1 <= global_size <= 1000 or not isinstance(batches, list) or not 1 <= len(batches) <= 20:
        raise ValueError("pilot protocol has invalid sample size or batches")
    frozen_batches = []
    all_refs: set[str] = set()
    templates: set[str] = set()
    protocol_site = _label(protocol["site"], "pilot site") if protocol.get("site") is not None else None
    protocol_task = (_label(protocol["task_family"], "pilot task family")
                     if protocol.get("task_family") is not None else None)
    for index, batch in enumerate(batches):
        if not isinstance(batch, dict) or set(batch) - BATCH_FIELDS or not {"template_id", "field_frame"}.issubset(batch):
            raise ValueError(f"pilot batch {index} must be an object")
        frame = batch.get("field_frame")
        template = _label(batch.get("template_id"), f"pilot batch {index} template")
        if template in templates:
            raise ValueError("pilot frame scope contains duplicate template IDs")
        templates.add(template)
        requested_sample_size = batch.get("sample_size")
        sample_size = global_size if requested_sample_size is None else requested_sample_size
        if not isinstance(frame, list) or not 1 <= len(frame) <= 1000:
            raise ValueError(f"pilot batch {index} has invalid frame inputs")
        frame = [_label(ref, f"pilot batch {index} frame reference") for ref in frame]
        if (len(set(frame)) != len(frame) or all_refs.intersection(frame)
                or type(sample_size) is not int or sample_size < 1 or sample_size > len(frame)):
            raise ValueError(f"pilot batch {index} has invalid frame inputs")
        all_refs.update(frame)
        site_value = batch.get("site")
        if site_value is None:
            site_value = protocol_site
        else:
            site_value = _label(site_value, f"pilot batch {index} site")
        task_value = batch.get("task_family")
        if task_value is None:
            task_value = protocol_task
        else:
            task_value = _label(task_value, f"pilot batch {index} task family")
        site = _label(site_value, f"pilot batch {index} site") if site_value is not None else None
        task_family = _label(task_value, f"pilot batch {index} task family") if task_value is not None else None
        frozen_batches.append({
            "batch_index": index, "template_id": template,
            "site": site, "task_family": task_family,
            "frame_sha256": hashlib.sha256(_canonical(frame)).hexdigest(),
            "frame_size": len(frame), "sample_size": sample_size,
        })
    return {
        "schema": SCHEMA, "pilot_key": pilot_key, "frame_source": frame_source,
        "batches": frozen_batches,
        "claim_boundary": "The signature binds this declared frame scope; signer identity, source truth, freeze time, frame completeness, and representativeness are not independently established.",
    }


def _sign(payload: bytes, key: Path) -> bytes:
    try:
        key_bytes = read_owned_private_regular_file(key, MAX_KEY_BYTES, "pilot frame signing key")
    except (OSError, ValueError) as exc:
        raise ValueError("cannot safely read pilot frame signing key") from exc
    with tempfile.TemporaryDirectory(prefix="worldos-pilot-frame-sign-") as directory:
        root = Path(directory)
        data_path, key_path = root / "frame.json", root / "key"
        data_path.write_bytes(payload)
        key_path.write_bytes(key_bytes)
        key_path.chmod(0o600)
        try:
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key_path), "-n", NAMESPACE, str(data_path)],
                           check=True, capture_output=True, timeout=60)
            return Path(str(data_path) + ".sig").read_bytes()
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"pilot frame signing failed: {type(exc).__name__}") from exc


def create_attestation(protocol: dict[str, Any], key: Path, principal: str,
                       allowed_signers_sha256: str) -> dict[str, Any]:
    if not isinstance(principal, str) or not principal.strip():
        raise ValueError("frame signer principal must be non-empty")
    if (not isinstance(allowed_signers_sha256, str) or len(allowed_signers_sha256) != 64
            or any(char not in "0123456789abcdef" for char in allowed_signers_sha256)):
        raise ValueError("allowed-signers pin must be lowercase SHA-256")
    core = _scope(protocol)
    payload = _canonical(core)
    core[FIELD] = {
        "schema": "worldos-pilot-frame-attestation-envelope/v1",
        "principal": principal,
        "allowed_signers_sha256": allowed_signers_sha256,
        "report_sha256": hashlib.sha256(payload).hexdigest(),
        "signature_openssh": _sign(payload, key).decode("ascii"),
    }
    return core


def verify_attestation(attestation: dict[str, Any], protocol: dict[str, Any],
                       allowed_signers: Path, principal: str,
                       allowed_signers_sha256: str) -> None:
    if not isinstance(principal, str) or not principal.strip():
        raise ValueError("frame signer principal must be non-empty")
    if (not isinstance(allowed_signers_sha256, str) or len(allowed_signers_sha256) != 64
            or any(char not in "0123456789abcdef" for char in allowed_signers_sha256)):
        raise ValueError("allowed-signers pin must be lowercase SHA-256")
    expected = _scope(protocol)
    if not isinstance(attestation, dict) or set(attestation) != set(expected) | {FIELD}:
        raise ValueError("pilot frame attestation has unexpected or missing fields")
    envelope = attestation.get(FIELD)
    if (not isinstance(envelope, dict)
            or set(envelope) != {"schema", "principal", "allowed_signers_sha256", "report_sha256", "signature_openssh"}
            or envelope.get("schema") != "worldos-pilot-frame-attestation-envelope/v1"
            or envelope.get("principal") != principal
            or envelope.get("allowed_signers_sha256") != allowed_signers_sha256):
        raise ValueError("pilot frame signature envelope does not match configured trust")
    payload = _canonical(expected)
    if envelope.get("report_sha256") != hashlib.sha256(payload).hexdigest():
        raise ValueError("pilot frame attestation content does not match the frozen protocol scope")
    try:
        policy = read_bounded_regular_file(allowed_signers, 1024 * 1024, "pilot frame allowed-signers policy")
    except (OSError, ValueError) as exc:
        raise ValueError("cannot safely read pilot frame allowed-signers policy") from exc
    if hashlib.sha256(policy).hexdigest() != allowed_signers_sha256:
        raise ValueError("pilot frame allowed-signers policy does not match its caller pin")
    signature_text = envelope.get("signature_openssh")
    if not isinstance(signature_text, str) or len(signature_text) > 64 * 1024:
        raise ValueError("pilot frame signature must be a bounded string")
    with tempfile.TemporaryDirectory(prefix="worldos-pilot-frame-verify-") as directory:
        root = Path(directory)
        policy_path, signature_path = root / "allowed_signers", root / "frame.sig"
        policy_path.write_bytes(policy)
        signature_path.write_text(signature_text, encoding="ascii")
        try:
            result = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-f", str(policy_path), "-I", principal,
                 "-n", NAMESPACE, "-s", str(signature_path)],
                check=False, capture_output=True, input=payload, timeout=60,
            )
        except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"pilot frame signature verification failed: {type(exc).__name__}") from exc
    if result.returncode:
        raise ValueError("pilot frame signature verification failed")


def _read_json(path: Path) -> dict[str, Any]:
    raw = read_bounded_regular_file(path, MAX_BYTES, "pilot protocol")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_pairs,
                           parse_constant=lambda item: (_ for _ in ()).throw(ValueError(f"invalid JSON constant {item}")))
    except (UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("pilot protocol is not valid unambiguous JSON") from exc
    if isinstance(value, dict) and isinstance(value.get("pilot"), dict):
        value = value["pilot"].get("protocol")
    if not isinstance(value, dict):
        raise ValueError("input must contain a pilot protocol object")
    return value


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", required=True, type=Path, help="request or saved pilot response JSON")
    parser.add_argument("--key", required=True, type=Path, help="private OpenSSH signing key")
    parser.add_argument("--principal", required=True)
    parser.add_argument("--allowed-signers-sha256", required=True)
    parser.add_argument("--output", required=True, type=Path, help="new attestation path; never overwritten")
    args = parser.parse_args(argv)
    try:
        protocol = _read_json(args.protocol)
        result = create_attestation(protocol, args.key, args.principal, args.allowed_signers_sha256)
        payload = (json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()
        write_private_file_exclusive(args.output, payload, "pilot frame attestation")
    except (OSError, ValueError) as exc:
        print(json.dumps({"decision": "INVALID", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps({
        "decision": "SIGNED_DECLARATION",
        "pilot_key": result["pilot_key"],
        "batch_count": len(result["batches"]),
        "signature_scope": "configured key possession over declared pilot frame scope",
        "signer_identity_verified": False,
        "freeze_time_authenticated": False,
        "frame_completeness_verified": False,
        "representativeness_verified": False,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
