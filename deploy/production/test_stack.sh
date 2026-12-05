#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"
compose_file="$repo_root/deploy/production/compose.yaml"
source_commit="${GITHUB_SHA:-$(git -C "$repo_root" rev-parse HEAD)}"
stack_suffix="$(python3 -c 'import secrets; print(secrets.token_hex(5))')"
project="worldos-acceptance-$stack_suffix"
network="worldos-egress-test-$stack_suffix"
secret_dir="$(mktemp -d)"
export WORLDOS_API_IMAGE="worldos-api:production-stack-$stack_suffix"
export WORLDOS_POSTGRES_IMAGE="${WORLDOS_POSTGRES_IMAGE:-postgres:16}"
export WORLDOS_PROMETHEUS_IMAGE="${WORLDOS_PROMETHEUS_IMAGE:-prom/prometheus:v3.5.0}"
export WORLDOS_EGRESS_NETWORK="$network"
export WORLDOS_API_TOKEN_FILE="$secret_dir/api-token"
export WORLDOS_METRICS_TOKEN_FILE="$secret_dir/metrics-token"
export WORLDOS_POSTGRES_PASSWORD_FILE="$secret_dir/postgres-password"
export WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE="$secret_dir/reviewer-oidc-secret"
export WORLDOS_REVIEWER_OIDC_ISSUER="https://identity.example.invalid/"
export WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL="https://identity.example.invalid/introspect"
export WORLDOS_REVIEWER_OIDC_CLIENT_ID="worldos-acceptance"
export WORLDOS_REVIEWER_OIDC_AUDIENCE="worldos-review"
export WORLDOS_API_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
export WORLDOS_DATABASE_NAME="worldos_acceptance"
export WORLDOS_DATABASE_USER="worldos_acceptance"
export WORLDOS_API_TOKEN="worldos-acceptance-api-token-0123456789abcdef"
export WORLDOS_METRICS_TOKEN="worldos-acceptance-metrics-token-0123456789abcdef"
export WORLDOS_COMPOSE_PROJECT="$project"
export WORLDOS_COMPOSE_FILE="$compose_file"

cleanup() {
  result=$?
  if [[ "$result" != "0" ]]; then
    docker compose --project-name "$project" --file "$compose_file" logs --no-color >&2 || true
  fi
  docker compose --project-name "$project" --file "$compose_file" down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
  docker image rm "$WORLDOS_API_IMAGE" >/dev/null 2>&1 || true
  rm -rf "$secret_dir"
  return "$result"
}
trap cleanup EXIT

umask 077
printf '%s\n' "$WORLDOS_API_TOKEN" > "$WORLDOS_API_TOKEN_FILE"
printf '%s\n' "$WORLDOS_METRICS_TOKEN" > "$WORLDOS_METRICS_TOKEN_FILE"
printf '%s\n' 'worldos-acceptance-postgres-password-0123456789' > "$WORLDOS_POSTGRES_PASSWORD_FILE"
printf '%s\n' 'worldos-acceptance-oidc-secret-0123456789' > "$WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE"
chmod 0644 "$WORLDOS_API_TOKEN_FILE" "$WORLDOS_METRICS_TOKEN_FILE" "$WORLDOS_POSTGRES_PASSWORD_FILE" "$WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE"
docker network create "$network" >/dev/null
python3 platform/backend/scripts/verify_prod_lock.py

docker_build=(
  docker build
  --file "$repo_root/platform/backend/Dockerfile" \
  --build-arg "SOURCE_COMMIT=$source_commit" \
  --tag "$WORLDOS_API_IMAGE" \
)
if [[ -n "${PIP_CA_BUNDLE:-}" ]]; then
  docker_build+=(--secret "id=pip_ca,src=$PIP_CA_BUNDLE")
elif [[ -n "${CODEX_PROXY_CERT:-}" && -r "$CODEX_PROXY_CERT" ]]; then
  docker_build+=(--secret "id=pip_ca,src=$CODEX_PROXY_CERT")
fi
docker_build+=("$repo_root")
"${docker_build[@]}"

docker compose --project-name "$project" --file "$compose_file" up --detach --wait --wait-timeout 90
api_url="http://127.0.0.1:$WORLDOS_API_PORT"

python3 - "$api_url" <<'PY'
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

api = sys.argv[1]
api_token = os.environ["WORLDOS_API_TOKEN"]
metrics_token = os.environ["WORLDOS_METRICS_TOKEN"]

def request(url, token=None, data=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, headers=headers, data=data, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=4) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except urllib.error.URLError:
        return 0, b""

status, body = request(api + "/api/v1/ready")
assert status == 200, body
ready = json.loads(body)
assert ready["status"] == "ready"
assert ready["checks"]["production_persistence"] == "ready"
assert request(api + "/api/v1/metrics")[0] == 401
assert request(api + "/api/v1/metrics", api_token)[0] == 401
assert request(api + "/api/v1/metrics", metrics_token)[0] == 200
assert request(api + "/api/v1/truthbench/runs", data=b'{"suite_id":"core_4axis_v1"}')[0] == 401
assert request(api + "/api/v1/truthbench/runs", api_token, b'{"suite_id":"core_4axis_v1"}')[0] == 200

query = (
    "import json, urllib.request; "
    "data=json.load(urllib.request.urlopen('http://prometheus:9090/api/v1/targets', timeout=3)); "
    "targets=data.get('data', {}).get('activeTargets', []); "
    "print('UP' if any(t.get('labels', {}).get('job') == 'worldos-api' and t.get('health') == 'up' for t in targets) else 'WAIT')"
)
for _ in range(45):
    result = subprocess.run(
        ["docker", "compose", "--project-name", os.environ["WORLDOS_COMPOSE_PROJECT"],
         "--file", os.environ["WORLDOS_COMPOSE_FILE"], "exec", "-T", "api", "python", "-c", query],
        capture_output=True, text=True, check=False,
    )
    if result.returncode == 0 and result.stdout.strip() == "UP":
        break
    time.sleep(2)
else:
    raise AssertionError("Prometheus did not scrape the authenticated WorldOS API target: " + result.stderr[-500:])

print("PASS production reference stack: PostgreSQL ready; API and metrics credentials separated; writes protected; Prometheus scrape healthy")
PY
