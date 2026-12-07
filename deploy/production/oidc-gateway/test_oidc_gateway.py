#!/usr/bin/env python3
"""Mock-OIDC Fail-Closed Integration Suite for WorldOS v7 OIDC/JWKS Gateway."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

GATEWAY_DIR = Path(__file__).resolve().parent
if str(GATEWAY_DIR) not in sys.path:
    sys.path.insert(0, str(GATEWAY_DIR))

import gateway  # noqa: E402


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_hs256_jwt(header: dict[str, Any], payload: dict[str, Any], secret: bytes) -> str:
    h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url(sig)}"


def _generate_rs256_keypair_and_jwk(kid: str, tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    priv_pem = tmp_path / "rsa_priv.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(priv_pem)],
        check=True,
        capture_output=True,
    )
    text_proc = subprocess.run(
        ["openssl", "pkey", "-in", str(priv_pem), "-text", "-noout"],
        check=True,
        capture_output=True,
        text=True,
    )
    text = text_proc.stdout
    mod_match = re.search(r"modulus:\s*\n((?:\s+[0-9a-f:]+\n)+)", text, re.IGNORECASE)
    exp_match = re.search(r"publicExponent:\s*(\d+)", text)
    if not mod_match or not exp_match:
        raise RuntimeError("Failed to parse RSA modulus/exponent from openssl output")
    hex_str = re.sub(r"[^0-9a-fA-F]", "", mod_match.group(1))
    n_bytes = bytes.fromhex(hex_str).lstrip(b"\x00")
    e_int = int(exp_match.group(1))
    e_bytes = e_int.to_bytes((e_int.bit_length() + 7) // 8, "big")
    jwk = {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _b64url(n_bytes),
        "e": _b64url(e_bytes),
    }
    return priv_pem, jwk


def _sign_rs256_jwt(header: dict[str, Any], payload: dict[str, Any], priv_pem: Path, tmp_path: Path) -> str:
    h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    msg_file = tmp_path / "jwt_msg.bin"
    sig_file = tmp_path / "jwt_sig.bin"
    msg_file.write_bytes(signing_input)
    subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(priv_pem), "-out", str(sig_file), str(msg_file)],
        check=True,
        capture_output=True,
    )
    return f"{h_b64}.{p_b64}.{_b64url(sig_file.read_bytes())}"


class TestOIDCGateway(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1_750_000_000
        self.secret = b"mock-oidc-hs256-signing-secret-32b"
        self.kid = "mock-hs256-key-1"
        self.jwks = {
            "keys": [
                {
                    "kty": "oct",
                    "kid": self.kid,
                    "use": "sig",
                    "alg": "HS256",
                    "k": _b64url(self.secret),
                }
            ]
        }
        self.policy = json.loads((GATEWAY_DIR / "policy.example.json").read_text(encoding="utf-8"))
        self.api_write_token = "server-side-write-token-secret-xyz"
        self.reviewer_tokens = {
            "reviewer-alice": "distinct-reviewer-token-alice-001",
            "reviewer-bob": "distinct-reviewer-token-bob-002",
            "reviewer-colliding": self.api_write_token,
        }

    def _make_token(self, **overrides: Any) -> str:
        header = {"alg": "HS256", "typ": "JWT", "kid": self.kid}
        payload: dict[str, Any] = {
            "iss": self.policy["issuer"],
            "aud": self.policy["audience"],
            "sub": "operator-1",
            "roles": ["worldos-operator"],
            "iat": self.now - 60,
            "nbf": self.now - 60,
            "exp": self.now + 600,
        }
        payload.update(overrides)
        return _sign_hs256_jwt(header, payload, self.secret)

    def test_policy_example_marks_production_oidc_unverified(self) -> None:
        self.assertIs(self.policy["production_oidc_verified"], False)
        self.assertEqual(self.policy["role_claim"], "roles")
        self.assertEqual(self.policy["operator_roles"], ["worldos-operator"])
        self.assertEqual(self.policy["reviewer_roles"], ["worldos-meaning-reviewer"])
        self.assertEqual(self.policy["allowed_write_prefixes"], ["/api/v1/"])
        self.assertEqual(self.policy["reviewer_prefixes"], ["/api/v1/reviews"])

    def test_valid_operator_jwt_injects_write_token_and_no_reviewer_token(self) -> None:
        token = self._make_token(sub="operator-42", roles=["worldos-operator"])
        status, headers, reason = gateway.authorize_and_build_upstream_headers(
            "POST",
            "/api/v1/dossier/build",
            {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            jwks=self.jwks,
            policy=self.policy,
            api_write_token=self.api_write_token,
            reviewer_tokens_by_sub=self.reviewer_tokens,
            now=self.now,
        )
        self.assertEqual(status, 200)
        self.assertEqual(reason, "authorized_operator_mutation")
        self.assertEqual(headers.get("Authorization"), f"Bearer {self.api_write_token}")
        self.assertEqual(headers.get("X-WorldOS-OIDC-Sub"), "operator-42")
        self.assertNotIn("X-WorldOS-Reviewer-Token", headers)
        self.assertNotIn(self.api_write_token, reason)

    def test_valid_reviewer_jwt_injects_distinct_per_sub_reviewer_token(self) -> None:
        for sub, expected_token in (
            ("reviewer-alice", "distinct-reviewer-token-alice-001"),
            ("reviewer-bob", "distinct-reviewer-token-bob-002"),
        ):
            token = self._make_token(sub=sub, roles=["worldos-meaning-reviewer"])
            status, headers, reason = gateway.authorize_and_build_upstream_headers(
                "POST",
                "/api/v1/reviews/decision",
                {"Authorization": f"Bearer {token}"},
                jwks=self.jwks,
                policy=self.policy,
                api_write_token=self.api_write_token,
                reviewer_tokens_by_sub=self.reviewer_tokens,
                now=self.now,
            )
            self.assertEqual(status, 200)
            self.assertEqual(reason, "authorized_reviewer_mutation")
            self.assertEqual(headers.get("Authorization"), f"Bearer {self.api_write_token}")
            self.assertEqual(headers.get("X-WorldOS-Reviewer-Token"), expected_token)
            self.assertNotEqual(headers.get("X-WorldOS-Reviewer-Token"), self.api_write_token)
            self.assertEqual(headers.get("X-WorldOS-OIDC-Sub"), sub)

    def test_spoofed_client_reviewer_token_stripped_on_get_and_operator_post(self) -> None:
        # 1. Safe unauthenticated GET routes must strip spoofed headers and inject no secrets.
        for path in ("/", "/api/v1/health", "/api/v1/ready"):
            status, headers, _ = gateway.authorize_and_build_upstream_headers(
                "GET",
                path,
                {
                    "Authorization": "Bearer spoofed-token",
                    "X-WorldOS-Reviewer-Token": "spoofed-reviewer-secret",
                    "x-worldos-oidc-sub": "spoofed-admin",
                    "X-Request-Id": "req-123",
                },
                jwks=self.jwks,
                policy=self.policy,
                api_write_token=self.api_write_token,
                reviewer_tokens_by_sub=self.reviewer_tokens,
                now=self.now,
            )
            self.assertEqual(status, 200)
            lower_keys = {k.lower() for k in headers}
            self.assertNotIn("authorization", lower_keys)
            self.assertNotIn("x-worldos-reviewer-token", lower_keys)
            self.assertNotIn("x-worldos-oidc-sub", lower_keys)
            self.assertEqual(headers.get("X-Request-Id"), "req-123")

        # 2. Operator POST carrying a spoofed X-WorldOS-Reviewer-Token must have it stripped.
        op_token = self._make_token(sub="operator-9", roles=["worldos-operator"])
        status, headers, _ = gateway.authorize_and_build_upstream_headers(
            "POST",
            "/api/v1/dossier/build",
            {
                "Authorization": f"Bearer {op_token}",
                "x-worldos-reviewer-token": "spoofed-reviewer-secret",
                "X-WorldOS-OIDC-Sub": "spoofed-sub",
            },
            jwks=self.jwks,
            policy=self.policy,
            api_write_token=self.api_write_token,
            reviewer_tokens_by_sub=self.reviewer_tokens,
            now=self.now,
        )
        self.assertEqual(status, 200)
        lower_keys = {k.lower() for k in headers}
        self.assertNotIn("x-worldos-reviewer-token", lower_keys)
        self.assertEqual(headers.get("X-WorldOS-OIDC-Sub"), "operator-9")
        self.assertEqual(headers.get("Authorization"), f"Bearer {self.api_write_token}")

    def test_invalid_jwts_fail_closed_401(self) -> None:
        valid_token = self._make_token()
        h_b64, p_b64, s_b64 = valid_token.split(".")
        tampered_payload = _b64url(
            json.dumps(
                {
                    "iss": self.policy["issuer"],
                    "aud": self.policy["audience"],
                    "sub": "tampered-admin",
                    "roles": ["worldos-operator", "worldos-meaning-reviewer"],
                    "exp": self.now + 600,
                },
                separators=(",", ":"),
            ).encode("utf-8")
        )
        alg_none_token = (
            _b64url(json.dumps({"alg": "none", "kid": self.kid}).encode("utf-8"))
            + "."
            + p_b64
            + "."
            + _b64url(b"fake-sig")
        )
        unknown_kid_token = _sign_hs256_jwt(
            {"alg": "HS256", "kid": "unknown-kid"},
            {
                "iss": self.policy["issuer"],
                "aud": self.policy["audience"],
                "sub": "operator-1",
                "roles": ["worldos-operator"],
                "exp": self.now + 600,
            },
            self.secret,
        )

        cases = [
            ("expired_eq_now", self._make_token(exp=self.now)),
            ("expired_past", self._make_token(exp=self.now - 10)),
            ("future_nbf", self._make_token(nbf=self.now + 120)),
            ("wrong_iss", self._make_token(iss="https://evil-idp.example.com")),
            ("wrong_aud", self._make_token(aud="other-service")),
            ("missing_sub", self._make_token(sub="")),
            ("alg_none", alg_none_token),
            ("unknown_kid", unknown_kid_token),
            ("tampered_payload", f"{h_b64}.{tampered_payload}.{s_b64}"),
            ("malformed", "not-a-jwt"),
        ]

        for label, bad_token in cases:
            with self.subTest(case=label):
                status, headers, reason = gateway.authorize_and_build_upstream_headers(
                    "POST",
                    "/api/v1/dossier/build",
                    {"Authorization": f"Bearer {bad_token}"},
                    jwks=self.jwks,
                    policy=self.policy,
                    api_write_token=self.api_write_token,
                    reviewer_tokens_by_sub=self.reviewer_tokens,
                    now=self.now,
                )
                self.assertEqual(status, 401, msg=f"Expected 401 for {label}, got {status} ({reason})")
                self.assertEqual(headers, {})
                self.assertNotIn(self.api_write_token, reason)

    def test_valid_jwt_lacking_required_role_fails_closed_403(self) -> None:
        # Viewer role cannot perform operator write
        viewer_token = self._make_token(sub="viewer-1", roles=["worldos-viewer"])
        status, headers, reason = gateway.authorize_and_build_upstream_headers(
            "POST",
            "/api/v1/dossier/build",
            {"Authorization": f"Bearer {viewer_token}"},
            jwks=self.jwks,
            policy=self.policy,
            api_write_token=self.api_write_token,
            reviewer_tokens_by_sub=self.reviewer_tokens,
            now=self.now,
        )
        self.assertEqual(status, 403)
        self.assertEqual(headers, {})
        self.assertEqual(reason, "missing_operator_role")

        # Operator role cannot perform meaning review mutation without reviewer role
        op_token = self._make_token(sub="reviewer-alice", roles=["worldos-operator"])
        status, headers, reason = gateway.authorize_and_build_upstream_headers(
            "POST",
            "/api/v1/reviews/decision",
            {"Authorization": f"Bearer {op_token}"},
            jwks=self.jwks,
            policy=self.policy,
            api_write_token=self.api_write_token,
            reviewer_tokens_by_sub=self.reviewer_tokens,
            now=self.now,
        )
        self.assertEqual(status, 403)
        self.assertEqual(headers, {})
        self.assertEqual(reason, "missing_reviewer_role")

    def test_reviewer_token_collision_or_missing_fails_closed_403(self) -> None:
        # Colliding reviewer token == api_write_token -> 403
        colliding_token = self._make_token(sub="reviewer-colliding", roles=["worldos-meaning-reviewer"])
        status, headers, reason = gateway.authorize_and_build_upstream_headers(
            "POST",
            "/api/v1/reviews/decision",
            {"Authorization": f"Bearer {colliding_token}"},
            jwks=self.jwks,
            policy=self.policy,
            api_write_token=self.api_write_token,
            reviewer_tokens_by_sub=self.reviewer_tokens,
            now=self.now,
        )
        self.assertEqual(status, 403)
        self.assertEqual(headers, {})
        self.assertEqual(reason, "reviewer_token_collides_with_api_write_token")
        self.assertNotIn(self.api_write_token, reason)

        # Unprovisioned reviewer sub -> 403
        unprovisioned_token = self._make_token(sub="reviewer-unprovisioned", roles=["worldos-meaning-reviewer"])
        status, headers, reason = gateway.authorize_and_build_upstream_headers(
            "POST",
            "/api/v1/reviews/decision",
            {"Authorization": f"Bearer {unprovisioned_token}"},
            jwks=self.jwks,
            policy=self.policy,
            api_write_token=self.api_write_token,
            reviewer_tokens_by_sub=self.reviewer_tokens,
            now=self.now,
        )
        self.assertEqual(status, 403)
        self.assertEqual(headers, {})
        self.assertEqual(reason, "reviewer_token_not_provisioned_for_sub")

    def test_rs256_verification_accepts_valid_and_rejects_tampered(self) -> None:
        with tempfile.TemporaryDirectory(prefix="worldos-rs256-test-") as tmpdir:
            tmp_path = Path(tmpdir)
            priv_pem, rsa_jwk = _generate_rs256_keypair_and_jwk("mock-rs256-key-1", tmp_path)
            jwks = {"keys": [rsa_jwk]}
            header = {"alg": "RS256", "typ": "JWT", "kid": "mock-rs256-key-1"}
            payload = {
                "iss": self.policy["issuer"],
                "aud": self.policy["audience"],
                "sub": "rs256-operator",
                "roles": ["worldos-operator"],
                "exp": self.now + 600,
            }
            valid_rs256 = _sign_rs256_jwt(header, payload, priv_pem, tmp_path)

            status, headers, reason = gateway.authorize_and_build_upstream_headers(
                "POST",
                "/api/v1/dossier/build",
                {"Authorization": f"Bearer {valid_rs256}"},
                jwks=jwks,
                policy=self.policy,
                api_write_token=self.api_write_token,
                reviewer_tokens_by_sub=self.reviewer_tokens,
                now=self.now,
            )
            self.assertEqual(status, 200, msg=reason)
            self.assertEqual(headers.get("Authorization"), f"Bearer {self.api_write_token}")

            # Tamper payload while keeping signature
            h_b64, _, s_b64 = valid_rs256.split(".")
            tampered_p = _b64url(json.dumps({**payload, "sub": "evil"}).encode("utf-8"))
            status_bad, headers_bad, _ = gateway.authorize_and_build_upstream_headers(
                "POST",
                "/api/v1/dossier/build",
                {"Authorization": f"Bearer {h_b64}.{tampered_p}.{s_b64}"},
                jwks=jwks,
                policy=self.policy,
                api_write_token=self.api_write_token,
                reviewer_tokens_by_sub=self.reviewer_tokens,
                now=self.now,
            )
            self.assertEqual(status_bad, 401)
            self.assertEqual(headers_bad, {})

    def test_end_to_end_http_proxy_strips_and_injects_without_leaking_secrets(self) -> None:
        captured: list[dict[str, str]] = []

        class UpstreamEchoHandler(BaseHTTPRequestHandler):
            def _respond(self) -> None:
                captured.append({k.lower(): v for k, v in self.headers.items()})
                body = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._respond()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length > 0:
                    self.rfile.read(length)
                self._respond()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamEchoHandler)
        upstream_port = upstream.server_address[1]
        # Use a far-future exp so live time.time() inside ThreadingHTTPServer accepts it.
        live_exp = 2_500_000_000
        gw = gateway.create_gateway_server(
            "127.0.0.1",
            0,
            f"http://127.0.0.1:{upstream_port}",
            jwks=self.jwks,
            policy=self.policy,
            api_write_token=self.api_write_token,
            reviewer_tokens_by_sub=self.reviewer_tokens,
        )
        gw_port = gw.server_address[1]

        t_up = threading.Thread(target=upstream.serve_forever, daemon=True)
        t_gw = threading.Thread(target=gw.serve_forever, daemon=True)
        t_up.start()
        t_gw.start()

        try:
            # 1. GET /api/v1/health with spoofed reviewer token -> 200, header stripped
            req = urllib.request.Request(
                f"http://127.0.0.1:{gw_port}/api/v1/health",
                headers={"X-WorldOS-Reviewer-Token": "spoofed"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                body = resp.read().decode("utf-8")
                self.assertNotIn(self.api_write_token, body)
            self.assertNotIn("x-worldos-reviewer-token", captured[-1])
            self.assertNotIn("authorization", captured[-1])

            # 2. Unauthenticated POST -> 401 and zero secret leakage
            req_unauth = urllib.request.Request(
                f"http://127.0.0.1:{gw_port}/api/v1/dossier/build",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_unauth, timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            err_body = ctx.exception.read().decode("utf-8")
            self.assertNotIn(self.api_write_token, err_body)

            # 3. Authorized reviewer POST -> 200, upstream receives injected tokens, client does not
            rev_jwt = self._make_token(
                sub="reviewer-alice",
                roles=["worldos-meaning-reviewer"],
                iat=1_700_000_000,
                nbf=1_700_000_000,
                exp=live_exp,
            )
            req_rev = urllib.request.Request(
                f"http://127.0.0.1:{gw_port}/api/v1/reviews/decision",
                data=b'{"decision":"accept"}',
                headers={
                    "Authorization": f"Bearer {rev_jwt}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req_rev, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                resp_text = resp.read().decode("utf-8")
                self.assertNotIn(self.api_write_token, resp_text)
                self.assertNotIn("distinct-reviewer-token-alice-001", resp_text)
            self.assertEqual(captured[-1].get("authorization"), f"Bearer {self.api_write_token}")
            self.assertEqual(
                captured[-1].get("x-worldos-reviewer-token"),
                "distinct-reviewer-token-alice-001",
            )
        finally:
            gw.shutdown()
            gw.server_close()
            upstream.shutdown()
            upstream.server_close()


if __name__ == "__main__":
    unittest.main()
