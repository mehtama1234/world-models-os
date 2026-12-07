# WorldOS v7 — OIDC/JWKS Reverse-Proxy Reference Gateway

> **Verification Boundary (Read First):**
> This reference gateway, `policy.example.json` (`"production_oidc_verified": false`), and the mock-OIDC `unittest` integration suite verify the fail-closed gateway logic locally. They do **NOT** establish live production OIDC identity, IdP federation, or production readiness until an operator deploys this gateway behind TLS with a real identity provider, real JWKS key management/rotation, and production secret storage.

## Architecture

```
Browser / Client
   │  HTTPS + OIDC Bearer JWT (no static API write tokens in browser)
   ▼
TLS Reverse Proxy (Envoy / NGINX / Caddy / Cloud LB)
   │  HTTP (loopback / private network)
   ▼
WorldOS OIDC Gateway (`gateway.py`, Python 3.12 stdlib only)
   │  1. Strips ALL client-supplied credential headers
   │  2. Verifies OIDC JWT signature (HS256 / RS256) + iss/aud/sub/exp/nbf
   │  3. Enforces role policy (operator vs. meaning-reviewer)
   │  4. Injects server-side Authorization & distinct per-sub reviewer token
   ▼
WorldOS Upstream API (private network only; never directly exposed)
```

## Fail-Closed Security Guarantees

1. **Unconditional Client Header Stripping:**
   - Before evaluating routes or building upstream headers, the gateway unconditionally strips client-supplied `Authorization`, `X-WorldOS-Reviewer-Token`, `X-WorldOS-OIDC-Sub`, and `Proxy-Authorization` headers (case-insensitively).
   - A browser or external caller can never spoof an upstream write token, reviewer token, or OIDC subject header on any `GET`, `HEAD`, or mutation request.

2. **Safe Unauthenticated Reads vs. Authenticated Mutations:**
   - `GET` / `HEAD` requests to `/`, `/api/v1/health`, and `/api/v1/ready` pass through with `200` and clean headers (zero injected secrets).
   - Every `POST`, `PUT`, `PATCH`, and `DELETE` mutation requires a valid OIDC Bearer JWT; missing, malformed, expired, not-yet-valid, wrong-`iss`, wrong-`aud`, unknown-`kid`, `alg: "none"`, or tampered tokens fail closed with `401 Unauthorized`.

3. **Role-Scoped Credential Injection & Reviewer Separation:**
   - Mutations under `allowed_write_prefixes` (e.g., `/api/v1/`) require an `operator_roles` claim and receive only server-side `Authorization: Bearer <api_write_token>` (never a reviewer token).
   - Mutations under `reviewer_prefixes` (e.g., `/api/v1/reviews`) require a `reviewer_roles` claim **and** a provisioned per-`sub` entry in `reviewer_tokens_by_sub`.
   - If a reviewer's provisioned token is missing, empty, or collides with `api_write_token`, the gateway fails closed with `403 Forbidden`.
   - Neither `api_write_token` nor any reviewer token is ever echoed back in error messages or client responses.

## Files

- `policy.example.json` — Template policy schema (`production_oidc_verified: false`).
- `gateway.py` — Zero-dependency Python 3.12 stdlib JWT verifier, authorization engine, and `ThreadingHTTPServer` proxy entrypoint (`run_gateway`).
- `test_oidc_gateway.py` — Fail-closed mock-OIDC `unittest` suite covering HS256, RS256, header stripping, role enforcement, collision rejection, and end-to-end local proxy forwarding.

## Running the Mock-OIDC Integration Suite

```bash
.venv/bin/python -m unittest discover -s deploy/production/oidc-gateway -p "test_*.py" -v
```

## Operator Deployment Sketch (Behind TLS)

```bash
export WORLDOS_OIDC_POLICY_PATH=/etc/worldos/oidc-policy.json
export WORLDOS_OIDC_JWKS_PATH=/etc/worldos/jwks.json
export WORLDOS_UPSTREAM_URL=http://127.0.0.1:8000
export WORLDOS_GATEWAY_HOST=127.0.0.1
export WORLDOS_GATEWAY_PORT=8443
export WORLDOS_API_WRITE_TOKEN="<secret-from-vault>"
export WORLDOS_REVIEWER_TOKENS_JSON='{"reviewer-sub-1":"<distinct-reviewer-secret>"}'

python3 deploy/production/oidc-gateway/gateway.py
```
