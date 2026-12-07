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
PEM_CERT = re.compile(rb"-----BEGIN CERTIFICATE-----\s+.+?-----END CERTIFICATE-----\s*", re.DOTALL)


def _write(path: Path, value: bytes) -> None:
    path.write_bytes(value)
    path.chmod(0o600)


def verify_timestamp_bytes(
    freeze_bytes: bytes,
    token_bytes: bytes,
    tsa_certificate_bytes: bytes,
    tsa_certificate_sha256: str,
    openssl: str = "openssl",
    crl_bytes: bytes | None = None,
    crl_sha256: str | None = None,
    tsa_signer_certificate_bytes: bytes | None = None,
    tsa_signer_certificate_sha256: str | None = None,
    request_bytes: bytes | None = None,
    request_sha256: str | None = None,
) -> dict[str, object]:
    """Verify a DER/PEM RFC 3161 response and extract its TSA generation time."""
    if any(len(value) > MAX_BYTES for value in (freeze_bytes, token_bytes, tsa_certificate_bytes)):
        raise ValueError("freeze, timestamp token, or TSA certificate exceeds the 5 MiB limit")
    if not SHA256.fullmatch(tsa_certificate_sha256 or ""):
        raise ValueError("TSA certificate pin must be lowercase SHA-256")
    cert_digest = hashlib.sha256(tsa_certificate_bytes).hexdigest()
    if cert_digest != tsa_certificate_sha256:
        raise ValueError("TSA certificate does not match the caller-pinned SHA-256")
    crl_options = (crl_bytes, crl_sha256, tsa_signer_certificate_bytes, tsa_signer_certificate_sha256)
    if any(value is not None for value in crl_options) and not all(value is not None for value in crl_options):
        raise ValueError("CRL bytes, CRL pin, TSA signer certificate, and its pin must be provided together")
    if crl_bytes is not None:
        if len(crl_bytes) > MAX_BYTES or len(tsa_signer_certificate_bytes or b"") > MAX_BYTES:
            raise ValueError("CRL or TSA signer certificate exceeds the 5 MiB limit")
        if not SHA256.fullmatch(crl_sha256 or "") or hashlib.sha256(crl_bytes).hexdigest() != crl_sha256:
            raise ValueError("CRL does not match the caller-pinned SHA-256")
        if not SHA256.fullmatch(tsa_signer_certificate_sha256 or "") or hashlib.sha256(tsa_signer_certificate_bytes or b"").hexdigest() != tsa_signer_certificate_sha256:
            raise ValueError("TSA signer certificate does not match the caller-pinned SHA-256")
    if (request_bytes is None) != (request_sha256 is None):
        raise ValueError("timestamp request bytes and caller-pinned SHA-256 must be provided together")
    if request_bytes is not None:
        if len(request_bytes) > MAX_BYTES or not SHA256.fullmatch(request_sha256 or ""):
            raise ValueError("timestamp request or its SHA-256 pin is invalid")
        if hashlib.sha256(request_bytes).hexdigest() != request_sha256:
            raise ValueError("timestamp request does not match the caller-pinned SHA-256")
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
        crl_path = root / "tsa.crl"
        signer_path = root / "tsa-signer.pem"
        request_path = root / "timestamp.tsq"
        if crl_bytes is not None:
            _write(crl_path, crl_bytes)
            _write(signer_path, tsa_signer_certificate_bytes)
        if request_bytes is not None:
            _write(request_path, request_bytes)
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
        verify_command = [openssl, "ts", "-verify", "-attime", str(int(generated.timestamp())),
                          "-data", str(data_path), "-in", str(token_path), "-CAfile", str(cert_path)]
        verified = subprocess.run(
            verify_command,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, check=False, env={**os.environ, "LC_ALL": "C"},
        )
        if verified.returncode != 0:
            raise ValueError("RFC 3161 signature, message imprint, or pinned TSA chain verification at token time failed")
        if request_bytes is not None:
            request_verification = subprocess.run(
                [openssl, "ts", "-verify", "-attime", str(int(generated.timestamp())),
                 "-queryfile", str(request_path), "-in", str(token_path), "-CAfile", str(cert_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=15, check=False, env={**os.environ, "LC_ALL": "C"},
            )
            if request_verification.returncode != 0:
                raise ValueError("RFC 3161 response does not match the caller-pinned timestamp request")
        if crl_bytes is not None:
            token_path_der = root / "token.der"
            token_certificates = root / "token-certificates.pem"
            for command in (
                [openssl, "ts", "-reply", "-in", str(token_path), "-token_out", "-out", str(token_path_der)],
                [openssl, "pkcs7", "-inform", "DER", "-in", str(token_path_der), "-print_certs", "-out", str(token_certificates)],
            ):
                extracted = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, timeout=15, check=False)
                if extracted.returncode != 0:
                    raise ValueError("could not extract certificates from RFC 3161 token for revocation checking")
            signer_der = subprocess.run([openssl, "x509", "-in", str(signer_path), "-outform", "DER"],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         timeout=15, check=False)
            if signer_der.returncode != 0:
                raise ValueError("caller-pinned TSA signer certificate is not a valid X.509 certificate")
            token_cert_bytes = token_certificates.read_bytes()
            matched = False
            for pem in PEM_CERT.findall(token_cert_bytes):
                candidate = root / "token-signer-candidate.pem"
                _write(candidate, pem)
                candidate_der = subprocess.run([openssl, "x509", "-in", str(candidate), "-outform", "DER"],
                                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                               timeout=15, check=False)
                if candidate_der.returncode == 0 and candidate_der.stdout == signer_der.stdout:
                    matched = True
                    break
            if not matched:
                raise ValueError("caller-pinned TSA signer certificate is absent from the signed timestamp token")
            revoked = subprocess.run(
                [openssl, "verify", "-attime", str(int(generated.timestamp())), "-CAfile", str(cert_path),
                 "-CRLfile", str(crl_path), "-crl_check", str(signer_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=15, check=False, env={**os.environ, "LC_ALL": "C"},
            )
            if revoked.returncode != 0:
                raise ValueError("TSA signer certificate fails caller-pinned CRL validation at token time")
    before_start = generated < start
    return {
        "schema_version": 1,
        "decision": "TRUSTED_PREWINDOW_TIMESTAMP" if before_start else "TIMESTAMP_NOT_PREWINDOW",
        "freeze_sha256": hashlib.sha256(freeze_bytes).hexdigest(),
        "token_sha256": hashlib.sha256(token_bytes).hexdigest(),
        "tsa_certificate_sha256": cert_digest,
        "timestamp_utc": generated.isoformat(timespec="microseconds" if generated.microsecond else "seconds").replace("+00:00", "Z"),
        "certificate_chain_evaluated_at_timestamp": True,
        "revocation_status": "CHECKED_NOT_REVOKED_AT_TOKEN_TIME" if crl_bytes is not None else "NOT_CHECKED",
        "revocation_status_checked": crl_bytes is not None,
        "crl_sha256": crl_sha256,
        "tsa_signer_certificate_sha256": tsa_signer_certificate_sha256,
        "request_sha256": request_sha256,
        "request_nonce_verified": request_bytes is not None,
        "measurement_start_utc": freeze["start_utc"],
        "timestamp_signature_verified": True,
        "message_imprint_matches_freeze": True,
        "tsa_certificate_pin_matches": True,
        "timestamp_precedes_measurement": before_start,
        "tsa_identity_independently_verified": False,
        "tsa_clock_independently_verified": False,
        "claim_boundary": (
            "OpenSSL verified the RFC 3161 token over exact freeze bytes and checked the caller-pinned TSA signer certificate against the supplied pinned CRL at token time; pin governance, TSA identity, clock quality, and sample representativeness remain outside this check."
            if crl_bytes is not None else
            "OpenSSL verified the RFC 3161 token over exact freeze bytes against the caller-pinned TSA trust certificate; certificate revocation was not checked, and pin governance, TSA identity, clock quality, and sample representativeness remain outside this check."
        ),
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


def prepare_request_bytes(freeze_bytes: bytes, openssl: str = "openssl") -> bytes:
    """Create an RFC 3161 SHA-256 request over a validated exact freeze record."""
    if len(freeze_bytes) > MAX_BYTES:
        raise ValueError("freeze exceeds the 5 MiB limit")
    import latency_freeze
    record = latency_freeze._parse(freeze_bytes)
    validation = latency_freeze.validate(record)
    if not validation["valid"]:
        raise ValueError("freeze record does not pass the latency freeze schema")
    if shutil.which(openssl) is None:
        raise ValueError("OpenSSL executable is unavailable")
    with tempfile.TemporaryDirectory(prefix="worldos-rfc3161-request-") as directory:
        root = Path(directory)
        freeze_path, request_path = root / "freeze.json", root / "timestamp.tsq"
        _write(freeze_path, freeze_bytes)
        result = subprocess.run(
            [openssl, "ts", "-query", "-data", str(freeze_path), "-sha256", "-cert", "-out", str(request_path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, check=False, env={**os.environ, "LC_ALL": "C"},
        )
        if result.returncode != 0:
            raise ValueError("OpenSSL could not prepare an RFC 3161 timestamp request")
        request = request_path.read_bytes()
    if not request or len(request) > MAX_BYTES:
        raise ValueError("OpenSSL returned an empty or oversized timestamp request")
    return request


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    request_parser = commands.add_parser("request", help="create a timestamp request over exact freeze bytes")
    request_parser.add_argument("freeze", type=Path)
    request_parser.add_argument("--request-out", type=Path, required=True)
    request_parser.add_argument("--openssl", default="openssl")
    verify_parser = commands.add_parser("verify", help="verify an RFC 3161 response against pinned trust inputs")
    verify_parser.add_argument("freeze", type=Path)
    verify_parser.add_argument("token", type=Path, help="RFC 3161 timestamp response/token")
    verify_parser.add_argument("tsa_certificate", type=Path)
    verify_parser.add_argument("--tsa-certificate-sha256", required=True)
    verify_parser.add_argument("--request", type=Path, help="optional exact RFC 3161 request sent to the TSA")
    verify_parser.add_argument("--request-sha256", help="out-of-band SHA-256 pin for --request")
    verify_parser.add_argument("--crl", type=Path, help="optional caller-pinned CRL covering the TSA signer certificate")
    verify_parser.add_argument("--crl-sha256", help="out-of-band SHA-256 pin for --crl")
    verify_parser.add_argument("--tsa-signer-certificate", type=Path, help="optional exact TSA signer certificate embedded in the token")
    verify_parser.add_argument("--tsa-signer-certificate-sha256", help="out-of-band SHA-256 pin for the TSA signer certificate")
    verify_parser.add_argument("--report-out", type=Path, required=True)
    verify_parser.add_argument("--openssl", default="openssl")
    args = parser.parse_args()
    try:
        from reconcile import write_report_exclusive
        if args.command == "request":
            request = prepare_request_bytes(_read(args.freeze), args.openssl)
            write_report_exclusive(args.request_out, request)
        else:
            report = verify_timestamp_bytes(
                _read(args.freeze), _read(args.token), _read(args.tsa_certificate), args.tsa_certificate_sha256,
                args.openssl, _read(args.crl) if args.crl else None, args.crl_sha256,
                _read(args.tsa_signer_certificate) if args.tsa_signer_certificate else None,
                args.tsa_signer_certificate_sha256,
                _read(args.request) if args.request else None, args.request_sha256,
            )
            write_report_exclusive(args.report_out, (json.dumps(report, indent=2, sort_keys=True) + "\n").encode())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"decision": "INVALID", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
