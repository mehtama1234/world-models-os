#!/usr/bin/env python3
"""Verify an RFC 3161 timestamp over exact latency-freeze bytes.

The timestamp is accepted only against an out-of-band pinned TSA certificate.
This verifies the signed token and message imprint; it does not establish who
controls the pinned key or whether the authority's clock is independently sound.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024
SHA256 = re.compile(r"^[0-9a-f]{64}$")
TIME = re.compile(r"^Time stamp:\s*(.+?)\s*$", re.MULTILINE)


def _write(path: Path, value: bytes) -> None:
    path.write_bytes(value)
    path.chmod(0o600)


def verify_timestamp_bytes(
    freeze_bytes: bytes,
    token_bytes: bytes,
    tsa_certificate_bytes: bytes,
    tsa_certificate_sha256: str,
    openssl: str = "openssl",
) -> dict[str, object]:
    """Verify a DER/PEM RFC 3161 response and extract its TSA generation time."""
    if any(len(value) > MAX_BYTES for value in (freeze_bytes, token_bytes, tsa_certificate_bytes)):
        raise ValueError("freeze, timestamp token, or TSA certificate exceeds the 5 MiB limit")
    if not SHA256.fullmatch(tsa_certificate_sha256 or ""):
        raise ValueError("TSA certificate pin must be lowercase SHA-256")
    cert_digest = hashlib.sha256(tsa_certificate_bytes).hexdigest()
    if cert_digest != tsa_certificate_sha256:
        raise ValueError("TSA certificate does not match the caller-pinned SHA-256")
    try:
        import latency_freeze
        freeze = latency_freeze._parse(freeze_bytes)
        validation = latency_freeze.validate(freeze)
        if not validation["valid"]:
            raise ValueError("freeze record does not pass the latency freeze schema")
        start = datetime.fromisoformat(freeze["start_utc"].replace("Z", "+00:00"))
        datetime.fromisoformat(freeze["end_utc"].replace("Z", "+00:00"))
    except (UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("freeze bytes must contain valid start_utc and end_utc timestamps") from exc
    if start.utcoffset() != timezone.utc.utcoffset(start):
        raise ValueError("freeze start_utc must use UTC")
    if shutil.which(openssl) is None:
        raise ValueError("OpenSSL executable is unavailable")
    with tempfile.TemporaryDirectory(prefix="worldos-rfc3161-") as directory:
        root = Path(directory)
        data_path, token_path, cert_path = root / "freeze.bin", root / "timestamp.tsr", root / "tsa.pem"
        _write(data_path, freeze_bytes)
        _write(token_path, token_bytes)
        _write(cert_path, tsa_certificate_bytes)
        decoded = subprocess.run(
            [openssl, "ts", "-reply", "-in", str(token_path), "-text"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, check=False, env={**os.environ, "LC_ALL": "C"},
        )
        if decoded.returncode != 0:
            raise ValueError("OpenSSL could not decode the RFC 3161 response")
        match = TIME.search(decoded.stdout.decode("utf-8", errors="replace"))
        if not match:
            raise ValueError("RFC 3161 response has no parseable generation time")
        generated = None
        for format_string in ("%b %d %H:%M:%S %Y GMT", "%b %d %H:%M:%S.%f %Y GMT"):
            try:
                generated = datetime.strptime(match.group(1), format_string).replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue
        if generated is None:
            raise ValueError("RFC 3161 generation time has an unsupported format")
        verified = subprocess.run(
            [openssl, "ts", "-verify", "-attime", str(int(generated.timestamp())),
             "-data", str(data_path), "-in", str(token_path), "-CAfile", str(cert_path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, check=False, env={**os.environ, "LC_ALL": "C"},
        )
        if verified.returncode != 0:
            raise ValueError("RFC 3161 signature, message imprint, or pinned TSA chain verification at token time failed")
    before_start = generated < start
    return {
        "schema_version": 1,
        "decision": "TRUSTED_PREWINDOW_TIMESTAMP" if before_start else "TIMESTAMP_NOT_PREWINDOW",
        "freeze_sha256": hashlib.sha256(freeze_bytes).hexdigest(),
        "token_sha256": hashlib.sha256(token_bytes).hexdigest(),
        "tsa_certificate_sha256": cert_digest,
        "timestamp_utc": generated.isoformat(timespec="microseconds" if generated.microsecond else "seconds").replace("+00:00", "Z"),
        "certificate_chain_evaluated_at_timestamp": True,
        "measurement_start_utc": freeze["start_utc"],
        "timestamp_signature_verified": True,
        "message_imprint_matches_freeze": True,
        "tsa_certificate_pin_matches": True,
        "timestamp_precedes_measurement": before_start,
        "tsa_identity_independently_verified": False,
        "tsa_clock_independently_verified": False,
        "claim_boundary": "OpenSSL verified the RFC 3161 token over the exact freeze bytes against the caller-pinned TSA certificate; pin governance, TSA identity, clock quality, revocation state, and sample representativeness remain outside this check.",
    }


def _read(path: Path) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise ValueError("platform does not support race-safe input verification")
    fd = os.open(path, os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"{path} must be a regular non-symlink file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError(f"{path} exceeds the 5 MiB limit")
        return raw
    finally:
        if fd >= 0:
            os.close(fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("freeze", type=Path)
    parser.add_argument("token", type=Path, help="RFC 3161 timestamp response/token")
    parser.add_argument("tsa_certificate", type=Path)
    parser.add_argument("--tsa-certificate-sha256", required=True)
    parser.add_argument("--report-out", type=Path, required=True)
    parser.add_argument("--openssl", default="openssl")
    args = parser.parse_args()
    try:
        report = verify_timestamp_bytes(_read(args.freeze), _read(args.token), _read(args.tsa_certificate), args.tsa_certificate_sha256, args.openssl)
        from reconcile import write_report_exclusive
        write_report_exclusive(args.report_out, (json.dumps(report, indent=2, sort_keys=True) + "\n").encode())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"decision": "INVALID", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
