#!/usr/bin/env python3
"""WorldOS v7 Turnkey OIDC/JWKS Reverse-Proxy Reference Gateway.

Python 3.12 stdlib-only reference implementation.

Security properties:
- Fail-closed JWT verification supporting HS256 (oct JWK, constant-time HMAC)
  and RS256 (RSA JWK, verified via OpenSSL SPKI public key).
- Unconditionally strips client-supplied `Authorization`,
  `X-WorldOS-Reviewer-Token`, `X-WorldOS-OIDC-Sub`, and `Proxy-Authorization`
  headers before constructing upstream headers so a browser can never spoof
  server-side credentials.
- Injects server-side `Authorization: Bearer <api_write_token>` only after
  OIDC JWT verification and role authorization pass.
- Injects per-`sub` `X-WorldOS-Reviewer-Token` only for reviewer routes when
  the caller holds a reviewer role and has a distinct non-colliding token.
- Never echoes `api_write_token` or any reviewer token back to the client.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


SUPPORTED_ALGS = frozenset({"HS256", "RS256"})
MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SAFE_READ_METHODS = frozenset({"GET", "HEAD"})
SAFE_UNAUTH_GET_PATHS = frozenset({"/", "/api/v1/health", "/api/v1/ready"})

# Client headers that must ALWAYS be stripped before forwarding upstream.
STRIPPED_CLIENT_HEADERS = frozenset(
    {
        "authorization",
        "x-worldos-reviewer-token",
        "x-worldos-oidc-sub",
        "proxy-authorization",
    }
)

# Hop-by-hop headers not forwarded between proxy and upstream/client.
HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)


class JWTVerificationError(ValueError):
    """Raised when an OIDC Bearer JWT fails structural, cryptographic, or claim checks."""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not isinstance(segment, str) or not segment:
        raise JWTVerificationError("empty base64url segment")
    if any(ch in segment for ch in "+/="):
        raise JWTVerificationError("non-base64url characters in segment")
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + padding)
    except Exception as exc:
        raise JWTVerificationError("invalid base64url encoding") from exc


def _der_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _der_integer(raw_unsigned_be: bytes) -> bytes:
    stripped = raw_unsigned_be.lstrip(b"\x00") or b"\x00"
    if stripped[0] & 0x80:
        stripped = b"\x00" + stripped
    return b"\x02" + _der_length(len(stripped)) + stripped


def _der_sequence(body: bytes) -> bytes:
    return b"\x30" + _der_length(len(body)) + body


def _der_bit_string(payload: bytes) -> bytes:
    content = b"\x00" + payload
    return b"\x03" + _der_length(len(content)) + content


def _rsa_jwk_to_spki_pem(jwk: dict[str, Any]) -> bytes:
    """Convert an RSA JWK (n, e) into an ASN.1 DER SubjectPublicKeyInfo PEM."""
    n_b64 = jwk.get("n")
    e_b64 = jwk.get("e")
    if not isinstance(n_b64, str) or not isinstance(e_b64, str):
        raise JWTVerificationError("RSA JWK missing 'n' or 'e'")
    n_bytes = _b64url_decode(n_b64)
    e_bytes = _b64url_decode(e_b64)
    if not n_bytes or not e_bytes:
        raise JWTVerificationError("RSA JWK has empty modulus or exponent")

    rsa_pubkey_der = _der_sequence(_der_integer(n_bytes) + _der_integer(e_bytes))
    # AlgorithmIdentifier: rsaEncryption (1.2.840.113549.1.1.1) + NULL
    alg_id_der = b"\x30\x0d\x06\x09\x2a\x86\x48\x86\xf7\x0d\x01\x01\x01\x05\x00"
    spki_der = _der_sequence(alg_id_der + _der_bit_string(rsa_pubkey_der))

    b64 = base64.encodebytes(spki_der).decode("ascii")
    return f"-----BEGIN PUBLIC KEY-----\n{b64}-----END PUBLIC KEY-----\n".encode("ascii")


def _verify_rs256_signature(signing_input: bytes, signature: bytes, jwk: dict[str, Any]) -> bool:
    """Verify an RS256 signature using system `openssl dgst -sha256 -verify`."""
    pub_pem = _rsa_jwk_to_spki_pem(jwk)
    with tempfile.TemporaryDirectory(prefix="worldos-rs256-") as tmpdir:
        tmp_path = Path(tmpdir)
        pub_file = tmp_path / "pub.pem"
        sig_file = tmp_path / "sig.bin"
        msg_file = tmp_path / "msg.bin"
        pub_file.write_bytes(pub_pem)
        sig_file.write_bytes(signature)
        msg_file.write_bytes(signing_input)
        try:
            proc = subprocess.run(
                [
                    "openssl",
                    "dgst",
                    "-sha256",
                    "-verify",
                    str(pub_file),
                    "-signature",
                    str(sig_file),
                    str(msg_file),
                ],
                capture_output=True,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise JWTVerificationError("RS256 verification unavailable via openssl") from exc
    return proc.returncode == 0


def _lookup_jwk(jwks: dict[str, Any], kid: str) -> dict[str, Any]:
    if not isinstance(jwks, dict):
        raise JWTVerificationError("invalid JWKS container")
    keys = jwks.get("keys")
    if not isinstance(keys, list):
        raise JWTVerificationError("JWKS missing keys list")
    matches = [k for k in keys if isinstance(k, dict) and k.get("kid") == kid]
    if len(matches) != 1:
        raise JWTVerificationError(f"unknown or ambiguous kid: {kid!r}")
    return matches[0]


def _is_numeric_timestamp(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def verify_bearer_jwt(
    token: str,
    jwks: dict[str, Any],
    *,
    issuer: str,
    audience: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Verify an OIDC Bearer JWT against a JWKS and expected issuer/audience.

    Raises JWTVerificationError on any structural, cryptographic, or claim failure.
    """
    if not isinstance(token, str) or not token.strip():
        raise JWTVerificationError("missing JWT")

    parts = token.strip().split(".")
    if len(parts) != 3 or any(not part for part in parts):
        raise JWTVerificationError("malformed JWT structure")

    header_b64, payload_b64, sig_b64 = parts

    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except JWTVerificationError:
        raise
    except Exception as exc:
        raise JWTVerificationError("invalid JWT JSON encoding") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise JWTVerificationError("JWT header and payload must be JSON objects")

    alg = header.get("alg")
    if not isinstance(alg, str) or alg.lower() == "none" or alg not in SUPPORTED_ALGS:
        raise JWTVerificationError(f"unsupported or forbidden JWT alg: {alg!r}")

    kid = header.get("kid")
    if not isinstance(kid, str) or not kid.strip():
        raise JWTVerificationError("JWT header missing kid")

    jwk = _lookup_jwk(jwks, kid)
    if "alg" in jwk and jwk["alg"] != alg:
        raise JWTVerificationError("JWK alg mismatch")
    if "use" in jwk and jwk["use"] != "sig":
        raise JWTVerificationError("JWK use is not 'sig'")

    signature = _b64url_decode(sig_b64)
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    if alg == "HS256":
        if jwk.get("kty") != "oct":
            raise JWTVerificationError("HS256 requires 'oct' JWK")
        raw_k = jwk.get("k")
        if not isinstance(raw_k, str) or not raw_k:
            raise JWTVerificationError("oct JWK missing 'k'")
        secret = _b64url_decode(raw_k)
        expected_sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected_sig):
            raise JWTVerificationError("invalid HS256 signature")
    elif alg == "RS256":
        if jwk.get("kty") != "RSA":
            raise JWTVerificationError("RS256 requires 'RSA' JWK")
        if not _verify_rs256_signature(signing_input, signature, jwk):
            raise JWTVerificationError("invalid RS256 signature")

    now_ts = int(time.time()) if now is None else int(now)

    iss = payload.get("iss")
    if not isinstance(iss, str) or not issuer or iss != issuer:
        raise JWTVerificationError("missing or mismatched iss claim")

    aud = payload.get("aud")
    aud_valid = False
    if isinstance(aud, str):
        aud_valid = bool(audience) and aud == audience
    elif isinstance(aud, list) and all(isinstance(item, str) for item in aud):
        aud_valid = bool(audience) and audience in aud
    if not aud_valid:
        raise JWTVerificationError("missing or mismatched aud claim")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise JWTVerificationError("missing or empty sub claim")

    exp = payload.get("exp")
    if not _is_numeric_timestamp(exp):
        raise JWTVerificationError("missing or invalid exp claim")
    if exp <= now_ts:
        raise JWTVerificationError("JWT is expired")

    if "nbf" in payload:
        nbf = payload["nbf"]
        if not _is_numeric_timestamp(nbf):
            raise JWTVerificationError("invalid nbf claim")
        if nbf > now_ts:
            raise JWTVerificationError("JWT not yet valid (nbf)")

    if "iat" in payload and not _is_numeric_timestamp(payload["iat"]):
        raise JWTVerificationError("invalid iat claim")

    return payload


def _matches_prefix(route_path: str, prefix: str) -> bool:
    if not prefix:
        return False
    if prefix.endswith("/"):
        return route_path.startswith(prefix)
    return route_path == prefix or route_path.startswith(prefix + "/")


def _extract_incoming_bearer(incoming_headers: dict[str, str]) -> str | None:
    for key, value in incoming_headers.items():
        if key.lower() == "authorization":
            if not isinstance(value, str):
                return None
            parts = value.strip().split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
                return parts[1].strip()
            return None
    return None


def _strip_sensitive_client_headers(incoming_headers: dict[str, str]) -> dict[str, str]:
    """Return a clean copy of incoming headers with all credential headers removed."""
    cleaned: dict[str, str] = {}
    for key, value in incoming_headers.items():
        key_lower = key.lower()
        if key_lower in STRIPPED_CLIENT_HEADERS or key_lower in HOP_BY_HOP_HEADERS:
            continue
        cleaned[key] = value
    return cleaned


def authorize_and_build_upstream_headers(
    method: str,
    path: str,
    incoming_headers: dict[str, str],
    *,
    jwks: dict[str, Any],
    policy: dict[str, Any],
    api_write_token: str,
    reviewer_tokens_by_sub: dict[str, str],
    now: int | None = None,
) -> tuple[int, dict[str, str], str]:
    """Authorize an incoming request and build sanitized upstream headers.

    Returns `(status_code, upstream_headers, reason)`.
    On non-200 responses, `upstream_headers` is always empty (`{}`).
    Neither `api_write_token` nor any reviewer token is ever placed into `reason`.
    """
    method_upper = method.upper().strip()
    route_path = urlsplit(path).path or "/"

    # Reject dot-segment path traversal attempts before prefix matching.
    if ".." in route_path.split("/"):
        return 403, {}, "path_traversal_rejected"

    # Extract Bearer token for verification, then unconditionally strip ALL
    # client-supplied credential headers so nothing from the client can leak upstream.
    bearer_token = _extract_incoming_bearer(incoming_headers)
    upstream_headers = _strip_sensitive_client_headers(incoming_headers)

    if method_upper in SAFE_READ_METHODS:
        if route_path in SAFE_UNAUTH_GET_PATHS:
            return 200, upstream_headers, "allowed_unauthenticated_read"
        return 200, upstream_headers, "allowed_read_stripped"

    if method_upper not in MUTATION_METHODS:
        return 405, {}, "method_not_allowed"

    # Any mutation requires a valid OIDC Bearer JWT.
    if not bearer_token:
        return 401, {}, "missing_bearer_token"

    issuer = str(policy.get("issuer", ""))
    audience = str(policy.get("audience", ""))
    try:
        claims = verify_bearer_jwt(
            bearer_token,
            jwks,
            issuer=issuer,
            audience=audience,
            now=now,
        )
    except JWTVerificationError as exc:
        return 401, {}, f"invalid_jwt: {exc}"

    reviewer_prefixes = list(policy.get("reviewer_prefixes", []))
    allowed_write_prefixes = list(policy.get("allowed_write_prefixes", []))
    is_reviewer_route = any(_matches_prefix(route_path, prefix) for prefix in reviewer_prefixes)
    is_write_route = any(_matches_prefix(route_path, prefix) for prefix in allowed_write_prefixes)

    if not is_reviewer_route and not is_write_route:
        return 403, {}, "write_path_not_allowed"

    role_claim = str(policy.get("role_claim", "roles"))
    raw_roles = claims.get(role_claim)
    if isinstance(raw_roles, list) and all(isinstance(r, str) for r in raw_roles):
        caller_roles = set(raw_roles)
    else:
        caller_roles = set()

    if not isinstance(api_write_token, str) or not api_write_token.strip():
        return 503, {}, "gateway_write_token_unconfigured"

    sub = claims["sub"]

    if is_reviewer_route:
        reviewer_roles = set(policy.get("reviewer_roles", []))
        if not caller_roles.intersection(reviewer_roles):
            return 403, {}, "missing_reviewer_role"

        reviewer_token = reviewer_tokens_by_sub.get(sub, "")
        if not isinstance(reviewer_token, str) or not reviewer_token.strip():
            return 403, {}, "reviewer_token_not_provisioned_for_sub"

        # Fail closed if the reviewer token collides with the operator write token.
        if hmac.compare_digest(reviewer_token, api_write_token):
            return 403, {}, "reviewer_token_collides_with_api_write_token"

        upstream_headers["Authorization"] = f"Bearer {api_write_token}"
        upstream_headers["X-WorldOS-Reviewer-Token"] = reviewer_token
        upstream_headers["X-WorldOS-OIDC-Sub"] = sub
        return 200, upstream_headers, "authorized_reviewer_mutation"

    operator_roles = set(policy.get("operator_roles", []))
    if not caller_roles.intersection(operator_roles):
        return 403, {}, "missing_operator_role"

    upstream_headers["Authorization"] = f"Bearer {api_write_token}"
    upstream_headers["X-WorldOS-OIDC-Sub"] = sub
    return 200, upstream_headers, "authorized_operator_mutation"


def create_gateway_server(
    listen_host: str,
    listen_port: int,
    upstream_url: str,
    *,
    jwks: dict[str, Any],
    policy: dict[str, Any],
    api_write_token: str,
    reviewer_tokens_by_sub: dict[str, str],
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer reverse-proxy instance."""
    upstream_base = upstream_url.rstrip("/")

    class OIDCGatewayHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _handle_request(self) -> None:
            incoming = {k: v for k, v in self.headers.items()}
            status, upstream_headers, reason = authorize_and_build_upstream_headers(
                self.command,
                self.path,
                incoming,
                jwks=jwks,
                policy=policy,
                api_write_token=api_write_token,
                reviewer_tokens_by_sub=reviewer_tokens_by_sub,
            )

            if status != 200:
                payload = json.dumps({"error": reason, "status": status}).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)
                return

            content_length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(content_length) if content_length > 0 else None

            # Remove Host so urllib sets the upstream Host header cleanly.
            forward_headers = {
                k: v for k, v in upstream_headers.items() if k.lower() != "host"
            }
            target_url = f"{upstream_base}{self.path}"
            req = urllib.request.Request(
                target_url,
                data=body,
                headers=forward_headers,
                method=self.command,
            )

            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    resp_status = resp.status
                    resp_headers = list(resp.headers.items())
                    resp_body = resp.read()
            except urllib.error.HTTPError as err:
                resp_status = err.code
                resp_headers = list(err.headers.items()) if err.headers else []
                resp_body = err.read() if err.fp else b""
            except urllib.error.URLError:
                err_payload = json.dumps({"error": "upstream_unavailable", "status": 502}).encode("utf-8")
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(err_payload)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(err_payload)
                return

            self.send_response(resp_status)
            for k, v in resp_headers:
                k_lower = k.lower()
                if k_lower in HOP_BY_HOP_HEADERS or k_lower in STRIPPED_CLIENT_HEADERS or k_lower == "content-length":
                    continue
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(resp_body)

        def do_GET(self) -> None:
            self._handle_request()

        def do_HEAD(self) -> None:
            self._handle_request()

        def do_POST(self) -> None:
            self._handle_request()

        def do_PUT(self) -> None:
            self._handle_request()

        def do_PATCH(self) -> None:
            self._handle_request()

        def do_DELETE(self) -> None:
            self._handle_request()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep logs concise and never log request headers/tokens.
            return

    return ThreadingHTTPServer((listen_host, listen_port), OIDCGatewayHandler)


def run_gateway(
    listen_host: str,
    listen_port: int,
    upstream_url: str,
    *,
    jwks: dict[str, Any],
    policy: dict[str, Any],
    api_write_token: str,
    reviewer_tokens_by_sub: dict[str, str],
) -> None:
    """Start the OIDC reverse-proxy gateway and serve until interrupted."""
    server = create_gateway_server(
        listen_host,
        listen_port,
        upstream_url,
        jwks=jwks,
        policy=policy,
        api_write_token=api_write_token,
        reviewer_tokens_by_sub=reviewer_tokens_by_sub,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    policy_path = os.environ["WORLDOS_OIDC_POLICY_PATH"]
    jwks_path = os.environ["WORLDOS_OIDC_JWKS_PATH"]
    upstream_url = os.environ.get("WORLDOS_UPSTREAM_URL", "http://127.0.0.1:8000")
    listen_host = os.environ.get("WORLDOS_GATEWAY_HOST", "127.0.0.1")
    listen_port = int(os.environ.get("WORLDOS_GATEWAY_PORT", "8443"))
    api_write_token = os.environ["WORLDOS_API_WRITE_TOKEN"]
    reviewer_tokens_by_sub = json.loads(os.environ.get("WORLDOS_REVIEWER_TOKENS_JSON", "{}"))

    policy = json.loads(Path(policy_path).read_text(encoding="utf-8"))
    jwks = json.loads(Path(jwks_path).read_text(encoding="utf-8"))

    run_gateway(
        listen_host,
        listen_port,
        upstream_url,
        jwks=jwks,
        policy=policy,
        api_write_token=api_write_token,
        reviewer_tokens_by_sub=reviewer_tokens_by_sub,
    )


if __name__ == "__main__":
    main()
