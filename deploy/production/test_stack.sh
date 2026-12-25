#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"
compose_file="$repo_root/deploy/production/compose.yaml"
source_commit="${GITHUB_SHA:-$(git -C "$repo_root" rev-parse HEAD)}"
export WORLDOS_SOURCE_COMMIT="$source_commit"
stack_suffix="$(python3 -c 'import secrets; print(secrets.token_hex(5))')"
project="worldos-acceptance-$stack_suffix"
network="worldos-egress-test-$stack_suffix"
alert_network="worldos-alert-egress-test-$stack_suffix"
frontend_network="worldos-frontend-ingress-test-$stack_suffix"
secret_dir="$(mktemp -d)"
alert_rules_dir="$(mktemp -d)"
export WORLDOS_API_IMAGE="worldos-api:production-stack-$stack_suffix"
export WORLDOS_FRONTEND_IMAGE="worldos-frontend:production-stack-$stack_suffix"
export WORLDOS_POSTGRES_IMAGE="${WORLDOS_POSTGRES_IMAGE:-postgres:16@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a}"
export WORLDOS_PROMETHEUS_IMAGE="${WORLDOS_PROMETHEUS_IMAGE:-prom/prometheus:v3.5.0@sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996}"
export WORLDOS_ALERTMANAGER_IMAGE="${WORLDOS_ALERTMANAGER_IMAGE:-prom/alertmanager:v0.28.1@sha256:27c475db5fb156cab31d5c18a4251ac7ed567746a2483ff264516437a39b15ba}"
export WORLDOS_EGRESS_NETWORK="$network"
export WORLDOS_ALERT_EGRESS_NETWORK="$alert_network"
export WORLDOS_FRONTEND_NETWORK="$frontend_network"
export WORLDOS_METRICS_RETENTION="15d"
export WORLDOS_ORIGINS="https://worldos.example.invalid"
export WORLDOS_API_TOKEN_FILE="$secret_dir/api-token"
export WORLDOS_METRICS_TOKEN_FILE="$secret_dir/metrics-token"
export WORLDOS_POSTGRES_PASSWORD_FILE="$secret_dir/postgres-password"
export WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE="$secret_dir/reviewer-oidc-secret"
export WORLDOS_ALERTMANAGER_CONFIG_FILE="$secret_dir/alertmanager.yml"
export WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE="$secret_dir/alertmanager-webhook-url"
export WORLDOS_ALERTMANAGER_WEBHOOK_TOKEN_FILE="$secret_dir/alertmanager-webhook-token"
export WORLDOS_ALERTMANAGER_ALLOWED_HOSTS="alerts.example.invalid"
export WORLDOS_ALERT_RULES_FILE="$secret_dir/worldos-alerts.yml"
export WORLDOS_PROMETHEUS_CONFIG_FILE="$secret_dir/prometheus.yml"
export WORLDOS_REVIEWER_OIDC_ISSUER="https://identity.example.invalid/"
export WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL="https://identity.example.invalid/introspect"
export WORLDOS_REVIEWER_OIDC_CLIENT_ID="worldos-acceptance"
export WORLDOS_REVIEWER_OIDC_AUDIENCE="worldos-review"
export WORLDOS_FRONTEND_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
export WORLDOS_API_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
export WORLDOS_DATABASE_NAME="worldos_acceptance"
export WORLDOS_DATABASE_USER="worldos_acceptance"
export WORLDOS_API_TOKEN="worldos-acceptance-api-token-0123456789abcdef"
export WORLDOS_METRICS_TOKEN="worldos-acceptance-metrics-token-0123456789abcdef"
export WORLDOS_COMPOSE_PROJECT="$project"
export WORLDOS_COMPOSE_FILE="$compose_file"
export WORLDOS_ALERTMANAGER_TEST_TOKEN="worldos-acceptance-alert-token-0123456789"
receiver_container="worldos-alert-receiver-$stack_suffix"
mtls_worker_container="worldos-mtls-worker-$stack_suffix"
worker_mtls_overlay="$repo_root/deploy/production/compose.worker-mtls.yaml.example"
worker_tls_dir="$secret_dir/worker-tls"
export WORLDOS_WORKER_MTLS_OVERLAY_FILE="$worker_mtls_overlay"
export WORLDOS_COMPOSE_OVERLAY_FILE="$worker_mtls_overlay"
export WORLDOS_WORKER_TLS_CA_SOURCE="$worker_tls_dir/ca.crt"
export WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE="$worker_tls_dir/client.crt"
export WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE="$worker_tls_dir/client.key"
export WORLDOS_WORKER_ALLOWED_HOSTS="worldos-mtls-worker,wrong-name-mtls-worker"
export WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS="172800"
compose_files=(--file "$compose_file" --file "$worker_mtls_overlay")
export WORLDOS_TEST_RECEIVER="$receiver_container"
rotation_report_output="${WORLDOS_ROTATION_REPORT_OUTPUT:-$secret_dir/worker-rotation-report.json}"
export WORLDOS_ALERT_REPORT_OUTPUT="${WORLDOS_ALERT_REPORT_OUTPUT:-$secret_dir/alert-lifecycle-report.json}"
rotation_ready_marker="$secret_dir/worker-rotation-monitor.ready"
rotation_monitor_pid=""

cleanup() {
  result=$?
  if [[ -n "$rotation_monitor_pid" ]] && kill -0 "$rotation_monitor_pid" >/dev/null 2>&1; then
    kill -TERM "$rotation_monitor_pid" >/dev/null 2>&1 || true
    wait "$rotation_monitor_pid" >/dev/null 2>&1 || true
  fi
  if [[ "$result" != "0" ]]; then
    docker compose --project-name "$project" "${compose_files[@]}" logs --no-color >&2 || true
    docker logs "$mtls_worker_container" >&2 || true
    docker network inspect "$network" >&2 || true
  fi
  docker rm --force "$receiver_container" >/dev/null 2>&1 || true
  docker rm --force "$mtls_worker_container" >/dev/null 2>&1 || true
  docker compose --project-name "$project" "${compose_files[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
  docker network rm "$alert_network" >/dev/null 2>&1 || true
  docker network rm "$frontend_network" >/dev/null 2>&1 || true
  docker image rm "$WORLDOS_API_IMAGE" >/dev/null 2>&1 || true
  docker image rm "$WORLDOS_FRONTEND_IMAGE" >/dev/null 2>&1 || true
  rm -rf "$alert_rules_dir"
  rm -rf "$secret_dir"
  return "$result"
}
trap cleanup EXIT

umask 077
printf '%s\n' "$WORLDOS_API_TOKEN" > "$WORLDOS_API_TOKEN_FILE"
printf '%s\n' "$WORLDOS_METRICS_TOKEN" > "$WORLDOS_METRICS_TOKEN_FILE"
printf '%s\n' 'worldos-acceptance-postgres-password-0123456789' > "$WORLDOS_POSTGRES_PASSWORD_FILE"
printf '%s\n' 'worldos-acceptance-oidc-secret-0123456789' > "$WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE"
cp deploy/production/alertmanager.yml.example "$WORLDOS_ALERTMANAGER_CONFIG_FILE"
sed -i 's/group_wait: 30s/group_wait: 1s/' "$WORLDOS_ALERTMANAGER_CONFIG_FILE"
sed -i 's/group_interval: 5m/group_interval: 1s/' "$WORLDOS_ALERTMANAGER_CONFIG_FILE"
printf '%s\n' 'http://alert-receiver:8080/' > "$WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE"
printf '%s\n' "$WORLDOS_ALERTMANAGER_TEST_TOKEN" > "$WORLDOS_ALERTMANAGER_WEBHOOK_TOKEN_FILE"
cp deploy/observability/worldos-alerts.yml "$WORLDOS_ALERT_RULES_FILE"
# Keep the rule expression and labels unchanged while shortening only the
# five-minute renewal hold for this disposable acceptance stack.
python3 - "$WORLDOS_ALERT_RULES_FILE" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
rules = path.read_text(encoding="utf-8")
start = rules.index("      - alert: WorldOSWorkerTLSCertificateRenewalRequired")
end = rules.index("      - alert: WorldOSWorkerTLSMaterialChanged", start)
section = rules[start:end]
assert "        for: 5m\n" in section
path.write_text(rules[:start] + section.replace("        for: 5m\n", "        for: 1m\n", 1) + rules[end:], encoding="utf-8")
PY
cp deploy/production/prometheus.yml "$WORLDOS_PROMETHEUS_CONFIG_FILE"
chmod 0644 "$WORLDOS_API_TOKEN_FILE" "$WORLDOS_METRICS_TOKEN_FILE" "$WORLDOS_POSTGRES_PASSWORD_FILE" "$WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE" "$WORLDOS_ALERTMANAGER_CONFIG_FILE" "$WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE" "$WORLDOS_ALERTMANAGER_WEBHOOK_TOKEN_FILE" "$WORLDOS_PROMETHEUS_CONFIG_FILE"
chmod 0644 "$WORLDOS_ALERT_RULES_FILE"
mkdir -m 0700 "$worker_tls_dir"
openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 30 \
  -keyout "$worker_tls_dir/ca.key" -out "$WORLDOS_WORKER_TLS_CA_SOURCE" \
  -subj '/CN=WorldOS acceptance worker CA' -addext 'basicConstraints=critical,CA:TRUE' >/dev/null 2>&1
openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 1 \
  -keyout "$worker_tls_dir/expiring-ca.key" -out "$worker_tls_dir/expiring-ca.crt" \
  -subj '/CN=WorldOS acceptance expiring worker CA' \
  -addext 'basicConstraints=critical,CA:TRUE' >/dev/null 2>&1
openssl req -newkey rsa:2048 -nodes -keyout "$worker_tls_dir/server.key" \
  -out "$worker_tls_dir/server.csr" -subj '/CN=worldos-mtls-worker' >/dev/null 2>&1
printf '%s\n' 'subjectAltName=DNS:worldos-mtls-worker' 'extendedKeyUsage=serverAuth' \
  'keyUsage=digitalSignature,keyEncipherment' 'basicConstraints=CA:FALSE' > "$worker_tls_dir/server.ext"
openssl x509 -req -in "$worker_tls_dir/server.csr" -CA "$WORLDOS_WORKER_TLS_CA_SOURCE" \
  -CAkey "$worker_tls_dir/ca.key" -CAcreateserial -out "$worker_tls_dir/server.crt" \
  -days 30 -sha256 -extfile "$worker_tls_dir/server.ext" >/dev/null 2>&1
openssl req -newkey rsa:2048 -nodes -keyout "$WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE" \
  -out "$worker_tls_dir/client.csr" -subj '/CN=WorldOS acceptance gateway' >/dev/null 2>&1
printf '%s\n' 'extendedKeyUsage=clientAuth' 'keyUsage=digitalSignature,keyEncipherment' \
  'basicConstraints=CA:FALSE' > "$worker_tls_dir/client.ext"
openssl x509 -req -in "$worker_tls_dir/client.csr" -CA "$WORLDOS_WORKER_TLS_CA_SOURCE" \
  -CAkey "$worker_tls_dir/ca.key" -CAcreateserial -out "$WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE" \
  -days 30 -sha256 -extfile "$worker_tls_dir/client.ext" >/dev/null 2>&1
cp "$WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE" "$worker_tls_dir/client-original.crt"
cp "$WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE" "$worker_tls_dir/client-original.key"
openssl req -newkey rsa:2048 -nodes -keyout "$worker_tls_dir/client-rotated.key" \
  -out "$worker_tls_dir/client-rotated.csr" -subj '/CN=WorldOS acceptance gateway rotated' >/dev/null 2>&1
openssl x509 -req -in "$worker_tls_dir/client-rotated.csr" -CA "$WORLDOS_WORKER_TLS_CA_SOURCE" \
  -CAkey "$worker_tls_dir/ca.key" -CAcreateserial -out "$worker_tls_dir/client-rotated.crt" \
  -days 30 -sha256 -extfile "$worker_tls_dir/client.ext" >/dev/null 2>&1
chmod 0644 "$WORLDOS_WORKER_TLS_CA_SOURCE" "$worker_tls_dir/server.crt" \
  "$worker_tls_dir/server.key" "$WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE" \
  "$WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE" "$worker_tls_dir/client-original.crt" \
  "$worker_tls_dir/client-original.key" "$worker_tls_dir/client-rotated.crt" \
  "$worker_tls_dir/client-rotated.key"
cp deploy/production/mtls_worker_server.py "$worker_tls_dir/worker.py"
chmod 0644 "$worker_tls_dir/worker.py"
PYTHONPATH=deploy/production python3 -c '
import os
from pathlib import Path
from verify_production_config import _validate_worker_mtls
assert _validate_worker_mtls(os.environ) == Path(os.environ["WORLDOS_WORKER_MTLS_OVERLAY_FILE"])
print("PASS worker TLS material preflight")
'
if PYTHONPATH=deploy/production python3 -c '
from pathlib import Path
from verify_production_config import _validate_worker_tls_material
root = Path("'"$worker_tls_dir"'")
_validate_worker_tls_material(root / "ca.crt", root / "client.crt", root / "client.key", 2678400)
' >/dev/null 2>&1; then
  echo "worker TLS preflight accepted a certificate inside the 31-day test validity window" >&2
  exit 1
else
  echo "PASS worker TLS preflight rejects certificates inside the 31-day test validity window"
fi
if PYTHONPATH=deploy/production python3 -c '
from pathlib import Path
from verify_production_config import _validate_worker_tls_material
root = Path("'"$worker_tls_dir"'")
_validate_worker_tls_material(root / "ca.crt", root / "server.crt", root / "server.key", 3600)
' >/dev/null 2>&1; then
  echo "worker TLS preflight accepted a server-only certificate as a gateway identity" >&2
  exit 1
else
  echo "PASS worker TLS preflight rejects a certificate without client-auth purpose"
fi
docker network create "$network" >/dev/null
docker network create "$alert_network" >/dev/null
docker network create "$frontend_network" >/dev/null
cat > "$secret_dir/receiver.py" <<'PY'
from http.server import BaseHTTPRequestHandler, HTTPServer
import os

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        expected = "Bearer " + os.environ["WORLDOS_ALERTMANAGER_TEST_TOKEN"]
        if self.headers.get("Authorization") != expected:
            self.send_response(401)
            self.end_headers()
            return
        print("WORLDOS_ALERT_WEBHOOK_RECEIVED " + body.decode("utf-8", errors="replace"), flush=True)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass

HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
PY
chmod 0644 "$secret_dir/receiver.py"
docker run --detach --name "$receiver_container" --network "$alert_network" --network-alias alert-receiver \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --env PYTHONDONTWRITEBYTECODE=1 \
  --env "WORLDOS_ALERTMANAGER_TEST_TOKEN=$WORLDOS_ALERTMANAGER_TEST_TOKEN" \
  --volume "$secret_dir/receiver.py:/receiver.py:ro" \
  python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 python /receiver.py >/dev/null
start_mtls_worker() {
  local accepted_client_cn="$1"
  docker rm --force "$mtls_worker_container" >/dev/null 2>&1 || true
  docker run --detach --name "$mtls_worker_container" --network "$network" \
    --network-alias wrong-name-mtls-worker \
    --network-alias worldos-mtls-worker --read-only --cap-drop ALL \
    --security-opt no-new-privileges:true --tmpfs /tmp:size=8m,noexec,nosuid,nodev \
    --env "WORLDOS_ACCEPTED_CLIENT_CN=$accepted_client_cn" \
    --volume "$worker_tls_dir/ca.crt:/tmp/ca.crt:ro" \
    --volume "$worker_tls_dir/server.crt:/tmp/server.crt:ro" \
    --volume "$worker_tls_dir/server.key:/tmp/server.key:ro" \
    --volume "$worker_tls_dir/worker.py:/tmp/worker.py:ro" \
    python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 \
    python /tmp/worker.py >/dev/null
}
start_mtls_worker 'WorldOS acceptance gateway'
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

frontend_build=(
  docker build
  --file "$repo_root/platform/frontend/Dockerfile"
  --build-arg "SOURCE_COMMIT=$source_commit"
  --build-arg "WORLDOS_BACKEND_URL=http://api:8000"
  --build-arg HTTP_PROXY
  --build-arg HTTPS_PROXY
  --build-arg NO_PROXY
  --tag "$WORLDOS_FRONTEND_IMAGE"
)
if [[ -n "${CODEX_PROXY_CERT:-}" && -r "$CODEX_PROXY_CERT" ]]; then
  frontend_build+=(--secret "id=npm_ca,src=$CODEX_PROXY_CERT")
fi
frontend_build+=("$repo_root")
"${frontend_build[@]}"

# The disposable build has no registry repository digest; use local content IDs
# only for the preflight model fixture, never as production registry assertions.
api_image_id="$(docker image inspect --format '{{.Id}}' "$WORLDOS_API_IMAGE")"
frontend_image_id="$(docker image inspect --format '{{.Id}}' "$WORLDOS_FRONTEND_IMAGE")"
printf '%s\n' 'https://alerts.example.invalid/acceptance' > "$secret_dir/preflight-alertmanager-webhook-url"
chmod 0644 "$secret_dir/preflight-alertmanager-webhook-url"
WORLDOS_API_IMAGE="local/worldos-api@$api_image_id" \
WORLDOS_FRONTEND_IMAGE="local/worldos-frontend@$frontend_image_id" \
WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE="$secret_dir/preflight-alertmanager-webhook-url" \
  python3 deploy/production/verify_production_config.py \
  --report "$secret_dir/worker-tls-production-preflight.json"
python3 - "$secret_dir/worker-tls-production-preflight.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as report_file:
    report = json.load(report_file)
assert report["schema_version"] == 7, report
assert report["worker_tls"] == {
    "minimum_certificate_validity_seconds": 172800,
    "certificate_profile_check": "PASS",
}, report["worker_tls"]
monitoring = report["worker_tls_monitoring"]
assert monitoring["configuration_status"] == "CONFIGURED_UNVERIFIED", monitoring
assert monitoring["runtime_state"] == "UNKNOWN", monitoring
assert monitoring["monitored_bundles"] == ["worker_ca", "gateway_client"], monitoring
assert monitoring["alert_names"] == [
    "WorldOSWorkerTLSCertificateMonitorUnavailable",
    "WorldOSWorkerTLSCertificateRenewalRequired",
    "WorldOSWorkerTLSMaterialChanged",
], monitoring
for field in ("monitor_source_sha256", "alert_rules_sha256", "alert_rule_tests_sha256"):
    assert len(monitoring[field]) == 64 and all(char in "0123456789abcdef" for char in monitoring[field]), monitoring
policy = report["alertmanager_policy"]
assert policy["configuration_status"] == "CONFIGURED_UNVERIFIED", policy
assert policy["runtime_state"] == "UNKNOWN", policy
assert policy["destination_state"] == "UNKNOWN", policy
assert policy["reference_receiver"] == "worldos-webhook", policy
assert policy["acceptance_delivery"] == "SYNTHETIC_TEST_RECEIVER", policy
assert policy["allowlist_status"] == "HOSTNAME_MATCHED", policy
assert policy["allowlisted_host_count"] == 1, policy
assert len(policy["normalized_allowlist_sha256"]) == 64, policy
assert policy["destination_state"] == "UNKNOWN", policy
for field in ("reference_config_sha256", "acceptance_source_sha256"):
    assert len(policy[field]) == 64 and all(char in "0123456789abcdef" for char in policy[field]), policy
print("PASS redacted production preflight records worker TLS profile and renewal window")
PY

docker compose --project-name "$project" "${compose_files[@]}" up --detach --wait --wait-timeout 90
prometheus_container="$(docker compose --project-name "$project" --file "$compose_file" ps --quiet prometheus)"
test -n "$prometheus_container"
docker inspect --format '{{json .}}' "$prometheus_container" | python3 -c '
import json
import sys

container = json.load(sys.stdin)
expected = "--storage.tsdb.retention.time=15d"
command = container["Config"]["Cmd"]
assert command.count(expected) == 1, f"Prometheus runtime command did not preserve {expected}"
mounts = [item for item in container["Mounts"] if item.get("Destination") == "/prometheus"]
assert len(mounts) == 1 and mounts[0].get("Type") == "volume" and mounts[0].get("RW") is True
assert mounts[0].get("Name"), "Prometheus TSDB volume must have a stable Docker volume name"
'
api_url="http://127.0.0.1:$WORLDOS_API_PORT"
frontend_url="http://127.0.0.1:$WORLDOS_FRONTEND_PORT"
frontend_container="$(docker compose --project-name "$project" "${compose_files[@]}" ps --quiet frontend)"
test -n "$frontend_container"
docker inspect --format 'Frontend published ports: {{json .NetworkSettings.Ports}}' "$frontend_container"
for attempt in {1..15}; do
  if curl -fsS --max-time 3 "$frontend_url/" > "$secret_dir/frontend-landing.html" 2>/dev/null; then break; fi
  if [[ "$attempt" == 15 ]]; then
    echo "Production frontend did not answer on its loopback port: $frontend_url" >&2
    exit 1
  fi
  sleep 1
done
grep -Eq 'Give every decision.*a world it can answer to' "$secret_dir/frontend-landing.html"
for attempt in {1..15}; do
  if curl -fsS --max-time 3 "$frontend_url/api/v1/ready" > "$secret_dir/frontend-readiness.json" 2>/dev/null; then break; fi
  if [[ "$attempt" == 15 ]]; then
    echo "Production frontend did not proxy backend readiness: $frontend_url/api/v1/ready" >&2
    exit 1
  fi
  sleep 1
done
python3 - "$secret_dir/frontend-readiness.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as response_file:
    response = json.load(response_file)
assert response["status"] == "ready", response
assert "database" in response["checks"], response
print("PASS production frontend: landing page rendered and same-origin backend readiness proxy returned ready")
PY
python3 - "$frontend_url" <<'PY'
import os
import sys
import urllib.error
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
url = sys.argv[1] + "/api/v1/truthbench/runs"
payload = b'{"suite_id":"core_4axis_v1"}'
base_headers = {"Content-Type": "application/json"}

def post(headers):
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        return opener.open(request, timeout=10).status
    except urllib.error.HTTPError as error:
        return error.code

assert post(base_headers) == 401, "frontend proxy accepted a write without an injected API credential"
credential = os.environ["WORLDOS_API_TOKEN"]
assert post({**base_headers, "Authorization": f"Bearer {credential}"}) == 200, "frontend proxy did not forward the authorized gateway credential"
print("PASS production frontend: unauthenticated writes rejected and authorized gateway credential reached the backend")
PY

mtls_probe="$(cat <<'PY'
import time
from app.engines.adapters import HTTPAdapter

worker = HTTPAdapter(
    "production-compose-mtls-acceptance", "acceptance-revision", ("probe",),
    "https://worldos-mtls-worker:8443/invoke",
)
deadline = time.monotonic() + 30
while True:
    try:
        result = worker.invoke("probe", {"acceptance": "synthetic"})
        break
    except Exception:
        if time.monotonic() >= deadline:
            raise
        time.sleep(1)
assert result == {
    "status": "probe_ok",
    "client_certificate_present": True,
    "client_certificate_common_name": "WorldOS acceptance gateway",
}, result
print("PASS worker mTLS through production API container")
PY
)"
docker compose --project-name "$project" "${compose_files[@]}" exec -T api python -c "$mtls_probe"
python3 - "$api_url/api/v1/metrics" "$WORLDOS_METRICS_TOKEN" <<'PY'
import sys
import urllib.request

request = urllib.request.Request(
    sys.argv[1], headers={"Authorization": f"Bearer {sys.argv[2]}"},
)
with urllib.request.urlopen(request, timeout=5) as response:
    metrics = response.read().decode("utf-8")
assert "worldos_worker_tls_certificate_monitor_enabled 1" in metrics
assert "worldos_worker_tls_certificate_monitor_status 1" in metrics
for bundle in ("worker_ca", "gateway_client"):
    assert f'worldos_worker_tls_certificate_material_changed{{bundle="{bundle}"}} 0' in metrics
assert "worldos_worker_tls_certificate_renewal_window_seconds 172800" in metrics
for bundle in ("worker_ca", "gateway_client"):
    prefix = f'worldos_worker_tls_certificate_validity_seconds{{bundle="{bundle}"}} '
    line = next(item for item in metrics.splitlines() if item.startswith(prefix))
    assert float(line.removeprefix(prefix)) > 172800, line
print("PASS worker TLS expiry and mounted identity metrics are authenticated and bounded")
PY
docker compose --project-name "$project" --file "$compose_file" exec -T prometheus \
  promtool check rules /etc/prometheus/worldos-alerts.yml
chmod 0755 "$alert_rules_dir"
cp deploy/observability/worldos-alerts.yml "$alert_rules_dir/worldos-alerts.yml"
cp deploy/observability/worldos-alerts.test.yml "$alert_rules_dir/worldos-alerts.test.yml"
chmod 0644 "$alert_rules_dir"/*
docker run --rm --network none --workdir /rules --entrypoint /bin/promtool \
  --volume "$alert_rules_dir:/rules:ro" "$WORLDOS_PROMETHEUS_IMAGE" \
  test rules /rules/worldos-alerts.test.yml

untrusted_worker_probe="$(cat <<'PY'
import httpx
from app.engines.adapters import HTTPAdapter

worker = HTTPAdapter(
    "untrusted-server-acceptance", "acceptance-revision", ("probe",),
    "https://worldos-mtls-worker:8443/invoke",
)
try:
    worker.invoke("probe", {"acceptance": "untrusted-server"})
except httpx.TransportError:
    print("PASS worker mTLS rejects an untrusted server certificate")
else:
    raise AssertionError("worker accepted a server certificate outside the configured CA")
PY
)"
docker compose --project-name "$project" "${compose_files[@]}" exec -T \
  -e WORLDOS_WORKER_TLS_CA_FILE=/run/secrets/worldos_worker_tls_client_cert \
  api python -c "$untrusted_worker_probe"

wrong_hostname_probe="$(cat <<'PY'
import httpx
from app.engines.adapters import HTTPAdapter

worker = HTTPAdapter(
    "wrong-hostname-acceptance", "acceptance-revision", ("probe",),
    "https://wrong-name-mtls-worker:8443/invoke",
)
try:
    worker.invoke("probe", {"acceptance": "wrong-hostname"})
except httpx.TransportError:
    print("PASS worker mTLS rejects a trusted certificate for the wrong hostname")
else:
    raise AssertionError("worker certificate was accepted for a hostname outside its SAN")
PY
)"
docker compose --project-name "$project" "${compose_files[@]}" exec -T \
  api python -c "$wrong_hostname_probe"

test ! -e "$rotation_report_output"
python3 deploy/production/measure_worker_rotation.py \
  --endpoint "$api_url/api/v1/ready" \
  --output "$rotation_report_output" \
  --ready-marker "$rotation_ready_marker" \
  --source-commit "$source_commit" &
rotation_monitor_pid="$!"
for _ in {1..200}; do
  if [[ -f "$rotation_ready_marker" ]]; then
    break
  fi
  if ! kill -0 "$rotation_monitor_pid" >/dev/null 2>&1; then
    wait "$rotation_monitor_pid"
  fi
  sleep 0.05
done
test -f "$rotation_ready_marker"

rotate_worker_probe="$(cat <<'PY'
from app.engines.adapters import HTTPAdapter

worker = HTTPAdapter(
    "rotated-client-acceptance", "acceptance-revision", ("probe",),
    "https://worldos-mtls-worker:8443/invoke",
)
result = worker.invoke("probe", {"acceptance": "rotated-client"})
assert result["status"] == "probe_ok", result
assert result["client_certificate_common_name"] == "WorldOS acceptance gateway rotated", result
print("PASS rotated gateway certificate accepted after API recreation")
PY
)"
old_client_rejection="$(cat <<'PY'
import httpx
from app.engines.adapters import HTTPAdapter

worker = HTTPAdapter(
    "old-client-acceptance", "acceptance-revision", ("probe",),
    "https://worldos-mtls-worker:8443/invoke",
)
try:
    worker.invoke("probe", {"acceptance": "old-client"})
except httpx.HTTPStatusError as exc:
    assert exc.response.status_code == 403, exc.response.status_code
    print("PASS worker identity policy rejects superseded gateway certificate")
else:
    raise AssertionError("worker accepted the superseded gateway identity")
PY
)"
rollback_worker_probe="$(cat <<'PY'
from app.engines.adapters import HTTPAdapter

worker = HTTPAdapter(
    "rollback-client-acceptance", "acceptance-revision", ("probe",),
    "https://worldos-mtls-worker:8443/invoke",
)
result = worker.invoke("probe", {"acceptance": "rollback-client"})
assert result["status"] == "probe_ok", result
assert result["client_certificate_common_name"] == "WorldOS acceptance gateway", result
print("PASS prior gateway certificate restored after coordinated rollback")
PY
)"
cp "$worker_tls_dir/client-rotated.crt" "$WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE"
cp "$worker_tls_dir/client-rotated.key" "$WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE"
start_mtls_worker 'WorldOS acceptance gateway rotated'
docker compose --project-name "$project" "${compose_files[@]}" up --detach --wait \
  --wait-timeout 90 --force-recreate --no-deps api
docker compose --project-name "$project" "${compose_files[@]}" exec -T api python -c "$rotate_worker_probe"
docker run --rm --network "$network" --read-only --user 10001:10001 \
  --tmpfs /tmp:size=8m,noexec,nosuid,nodev \
  --env WORLDOS_WORKER_TLS_CA_FILE=/run/secrets/worldos-worker-ca.pem \
  --env WORLDOS_WORKER_TLS_CLIENT_CERT_FILE=/run/secrets/worldos-old-client.crt \
  --env WORLDOS_WORKER_TLS_CLIENT_KEY_FILE=/run/secrets/worldos-old-client.key \
  --env WORLDOS_WORKER_ALLOWED_HOSTS=worldos-mtls-worker,wrong-name-mtls-worker \
  --env NO_PROXY=worldos-mtls-worker,wrong-name-mtls-worker,localhost,127.0.0.1 \
  --env no_proxy=worldos-mtls-worker,wrong-name-mtls-worker,localhost,127.0.0.1 \
  --volume "$WORLDOS_WORKER_TLS_CA_SOURCE:/run/secrets/worldos-worker-ca.pem:ro" \
  --volume "$worker_tls_dir/client-original.crt:/run/secrets/worldos-old-client.crt:ro" \
  --volume "$worker_tls_dir/client-original.key:/run/secrets/worldos-old-client.key:ro" \
  "$WORLDOS_API_IMAGE" python -c "$old_client_rejection"
cp "$worker_tls_dir/client-original.crt" "$WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE"
cp "$worker_tls_dir/client-original.key" "$WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE"
start_mtls_worker 'WorldOS acceptance gateway'
docker compose --project-name "$project" "${compose_files[@]}" up --detach --wait \
  --wait-timeout 90 --force-recreate --no-deps api
docker compose --project-name "$project" "${compose_files[@]}" exec -T api python -c "$rollback_worker_probe"
kill -TERM "$rotation_monitor_pid"
wait "$rotation_monitor_pid"
rotation_monitor_pid=""
rotation_report_args=(--report "$rotation_report_output" --source-commit "$source_commit")
if [[ -n "${GITHUB_REPOSITORY:-}" ]]; then
  rotation_report_args+=(--repository "$GITHUB_REPOSITORY")
fi
if [[ -n "${GITHUB_RUN_ID:-}" ]]; then
  rotation_report_args+=(--workflow-run-id "$GITHUB_RUN_ID")
fi
python3 deploy/production/verify_worker_rotation_report.py "${rotation_report_args[@]}"

python3 - "$api_url" <<'PY'
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

api = sys.argv[1]
api_token = os.environ["WORLDOS_API_TOKEN"]
metrics_token = os.environ["WORLDOS_METRICS_TOKEN"]
compose_command = [
    "docker", "compose", "--project-name", os.environ["WORLDOS_COMPOSE_PROJECT"],
    "--file", os.environ["WORLDOS_COMPOSE_FILE"],
    "--file", os.environ["WORLDOS_COMPOSE_OVERLAY_FILE"],
]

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
        [*compose_command, "exec", "-T", "api", "python", "-c", query],
        capture_output=True, text=True, check=False,
    )
    if result.returncode == 0 and result.stdout.strip() == "UP":
        break
    time.sleep(2)
else:
    raise AssertionError("Prometheus did not scrape the authenticated WorldOS API target: " + result.stderr[-500:])

unauthorized = subprocess.run(
    ["docker", "exec", os.environ["WORLDOS_TEST_RECEIVER"], "python", "-c",
     "import urllib.error,urllib.request; r=urllib.request.Request('http://127.0.0.1:8080/',data=b'{}',method='POST'); "
     "\ntry: urllib.request.urlopen(r,timeout=3); raise SystemExit('expected 401') "
     "\nexcept urllib.error.HTTPError as e: print(e.code)"],
    capture_output=True, text=True, check=False,
)
assert unauthorized.returncode == 0 and unauthorized.stdout.strip() == "401", unauthorized.stderr[-500:]

alertmanagers = (
    "import json, urllib.request; "
    "data=json.load(urllib.request.urlopen('http://prometheus:9090/api/v1/alertmanagers', timeout=3)); "
    "active=data.get('data', {}).get('activeAlertmanagers', []); "
    "print('UP' if any('alertmanager:9093' in a.get('url', '') for a in active) else 'WAIT')"
)
connected = subprocess.run(
    [*compose_command, "exec", "-T", "api", "python", "-c", alertmanagers],
    capture_output=True, text=True, check=False,
)
assert connected.returncode == 0 and connected.stdout.strip() == "UP", connected.stderr[-500:]

# Change only trailing whitespace in the disposable CA bundle. It remains a valid
# trust anchor while exercising the real mounted-material alert path.
original_worker_ca = Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).read_bytes()
with open(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"], "ab") as ca_bundle:
    ca_bundle.write(b"\n")
metrics_request = urllib.request.Request(
    api + "/api/v1/metrics", headers={"Authorization": f"Bearer {metrics_token}"},
)
with urllib.request.urlopen(metrics_request, timeout=5) as response:
    changed_metrics = response.read().decode("utf-8")
assert 'worldos_worker_tls_certificate_material_changed{bundle="worker_ca"} 1' in changed_metrics

tls_alert_query = (
    "import json, urllib.request; "
    "data=json.load(urllib.request.urlopen('http://prometheus:9090/api/v1/alerts', timeout=4)); "
    "alerts=data.get('data', {}).get('alerts', []); "
    "print('FIRING' if any(a.get('labels', {}).get('alertname') == 'WorldOSWorkerTLSMaterialChanged' "
    "and a.get('labels', {}).get('bundle') == 'worker_ca' and a.get('state') == 'firing' for a in alerts) else 'WAIT')"
)
for _ in range(100):
    result = subprocess.run(
        [*compose_command, "exec", "-T", "api", "python", "-c", tls_alert_query],
        capture_output=True, text=True, check=False,
    )
    if result.returncode == 0 and result.stdout.strip() == "FIRING":
        break
    time.sleep(2)
else:
    raise AssertionError("Prometheus did not fire the worker TLS material-change alert: " + result.stderr[-500:])

tls_alerts = []
for _ in range(45):
    logs = subprocess.run(["docker", "logs", os.environ["WORLDOS_TEST_RECEIVER"]],
                          capture_output=True, text=True, check=False)
    for line in logs.stdout.splitlines():
        if "WORLDOS_ALERT_WEBHOOK_RECEIVED " not in line:
            continue
        payload_text = line.split("WORLDOS_ALERT_WEBHOOK_RECEIVED ", 1)[1]
        payload = json.loads(payload_text)
        tls_alerts.extend(
            alert for alert in payload.get("alerts", [])
            if alert.get("labels", {}).get("alertname") == "WorldOSWorkerTLSMaterialChanged"
        )
    if tls_alerts:
        break
    time.sleep(1)
assert len(tls_alerts) == 1, "Alertmanager did not deliver exactly one worker TLS material alert"
tls_alert = tls_alerts[0]
assert tls_alert["labels"].get("bundle") == "worker_ca", tls_alert
assert tls_alert["labels"].get("severity") == "ticket", tls_alert
alert_text = json.dumps(tls_alert, sort_keys=True)
for secret_or_identity in (
    api_token, metrics_token, "BEGIN CERTIFICATE", "PRIVATE KEY",
    "WorldOS acceptance gateway", "WorldOS acceptance gateway rotated",
):
    assert secret_or_identity not in alert_text, "worker TLS alert exposed sensitive material"
print("PASS worker TLS material alert reached the webhook receiver without certificate or credential data")

# Restore the exact original mounted bytes and prove both the metric and alert
# state recover before checking Alertmanager's resolved notification.
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(original_worker_ca)
for _ in range(30):
    restored_metrics = subprocess.run(
        [*compose_command, "exec", "-T", "api", "python", "-c",
         "import urllib.request; "
         "r=urllib.request.Request('http://127.0.0.1:8000/api/v1/metrics', "
         f"headers={{'Authorization': 'Bearer {metrics_token}'}}); "
         "print(urllib.request.urlopen(r, timeout=5).read().decode())"],
        capture_output=True, text=True, check=False,
    )
    if restored_metrics.returncode == 0 and (
        'worldos_worker_tls_certificate_material_changed{bundle="worker_ca"} 0'
        in restored_metrics.stdout
    ):
        break
    time.sleep(1)
else:
    raise AssertionError("worker TLS material-change metric did not clear after restoring exact CA bytes")
for _ in range(90):
    cleared = subprocess.run(
        [*compose_command, "exec", "-T", "api", "python", "-c", tls_alert_query],
        capture_output=True, text=True, check=False,
    )
    if cleared.returncode == 0 and cleared.stdout.strip() == "WAIT":
        break
    time.sleep(1)
else:
    raise AssertionError("Prometheus kept the worker TLS material-change alert active after exact byte restoration")
resolved_tls_alerts = []
for _ in range(45):
    logs = subprocess.run(["docker", "logs", os.environ["WORLDOS_TEST_RECEIVER"]],
                          capture_output=True, text=True, check=False)
    resolved_tls_alerts = []
    for line in logs.stdout.splitlines():
        if "WORLDOS_ALERT_WEBHOOK_RECEIVED " not in line:
            continue
        payload = json.loads(line.split("WORLDOS_ALERT_WEBHOOK_RECEIVED ", 1)[1])
        resolved_tls_alerts.extend(
            alert for alert in payload.get("alerts", [])
            if alert.get("labels", {}).get("alertname") == "WorldOSWorkerTLSMaterialChanged"
            and alert.get("status") == "resolved"
        )
    if resolved_tls_alerts:
        break
    time.sleep(1)
assert len(resolved_tls_alerts) == 1, (
    "Alertmanager did not deliver exactly one resolved worker TLS material alert"
)
resolved_text = json.dumps(resolved_tls_alerts[0], sort_keys=True)
assert resolved_tls_alerts[0]["labels"].get("bundle") == "worker_ca", resolved_tls_alerts[0]
for secret_or_identity in (
    api_token, metrics_token, "BEGIN CERTIFICATE", "PRIVATE KEY",
    "WorldOS acceptance gateway", "WorldOS acceptance gateway rotated",
):
    assert secret_or_identity not in resolved_text, "resolved worker TLS alert exposed sensitive material"
print("PASS exact worker CA byte restoration cleared the Prometheus alert and delivered one redacted resolved notification")

def api_metrics():
    status, body = request(api + "/api/v1/metrics", metrics_token)
    assert status == 200, body
    return body.decode("utf-8")

def wait_prometheus_alert(alert_name, firing):
    query = (
        "import json, urllib.request; "
        "data=json.load(urllib.request.urlopen('http://prometheus:9090/api/v1/alerts', timeout=4)); "
        "alerts=data.get('data', {}).get('alerts', []); "
        f"match=any(a.get('labels', {{}}).get('alertname') == {alert_name!r} "
        "and a.get('state') == 'firing' for a in alerts); "
        "print('MATCH' if match else 'WAIT')"
    )
    expected = "MATCH" if firing else "WAIT"
    for _ in range(120):
        result = subprocess.run(
            [*compose_command, "exec", "-T", "api", "python", "-c", query],
            capture_output=True, text=True, check=False,
        )
        if result.returncode == 0 and result.stdout.strip() == expected:
            return
        time.sleep(1)
    raise AssertionError(
        f"Prometheus did not reach alert={alert_name} firing={firing}: {result.stderr[-500:]}"
    )

def receiver_alerts(alert_name, status):
    logs = subprocess.run(
        ["docker", "logs", os.environ["WORLDOS_TEST_RECEIVER"]],
        capture_output=True, text=True, check=False,
    )
    delivered = []
    for line in logs.stdout.splitlines():
        if "WORLDOS_ALERT_WEBHOOK_RECEIVED " not in line:
            continue
        payload = json.loads(line.split("WORLDOS_ALERT_WEBHOOK_RECEIVED ", 1)[1])
        delivered.extend(
            alert for alert in payload.get("alerts", [])
            if alert.get("labels", {}).get("alertname") == alert_name
            and alert.get("status") == status
        )
    return delivered

def wait_receiver_alert(alert_name, status, baseline_count=0):
    for _ in range(100):
        delivered = receiver_alerts(alert_name, status)
        new_deliveries = delivered[baseline_count:]
        if new_deliveries:
            assert len(new_deliveries) == 1, (
                f"expected exactly one new {status} {alert_name} delivery, "
                f"found {len(new_deliveries)}"
            )
            alert = new_deliveries[0]
            assert alert.get("labels", {}).get("job") == "worldos-api", alert
            assert alert.get("labels", {}).get("severity") == "ticket", alert
            assert set(alert.get("labels", {})) <= {
                "alertname", "job", "bundle", "instance", "severity",
            }, alert
            assert alert.get("labels", {}).get("instance") == "api:8000", alert
            alert_text = json.dumps(alert, sort_keys=True)
            for secret_or_identity in (
                api_token, metrics_token, "BEGIN CERTIFICATE", "PRIVATE KEY",
                "WorldOS acceptance gateway", "WorldOS acceptance gateway rotated",
            ):
                assert secret_or_identity not in alert_text, (
                    f"{alert_name} exposed sensitive material"
                )
            return alert
        time.sleep(1)
    raise AssertionError(f"Alertmanager did not deliver {status} {alert_name} to the test receiver")

unavailable_alert = "WorldOSWorkerTLSCertificateMonitorUnavailable"
unavailable_firing_baseline = len(receiver_alerts(unavailable_alert, "firing"))
receiver_stopped = subprocess.run(
    ["docker", "stop", "--time", "0", os.environ["WORLDOS_TEST_RECEIVER"]],
    capture_output=True, text=True, check=False,
)
assert receiver_stopped.returncode == 0, receiver_stopped.stderr[-500:]
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(
    b"intentionally malformed disposable worker CA\n"
)
unavailable_metrics = api_metrics()
assert "worldos_worker_tls_certificate_monitor_enabled 1" in unavailable_metrics
assert "worldos_worker_tls_certificate_monitor_status 0" in unavailable_metrics
wait_prometheus_alert(unavailable_alert, True)
time.sleep(3)
assert len(receiver_alerts(unavailable_alert, "firing")) == unavailable_firing_baseline, (
    "Alertmanager delivered the worker TLS alert while the test receiver was stopped"
)
receiver_started = subprocess.run(
    ["docker", "start", os.environ["WORLDOS_TEST_RECEIVER"]],
    capture_output=True, text=True, check=False,
)
assert receiver_started.returncode == 0, receiver_started.stderr[-500:]
unavailable_firing = wait_receiver_alert(
    unavailable_alert, "firing", unavailable_firing_baseline
)
assert unavailable_firing["labels"].get("bundle") is None, unavailable_firing
unavailable_firing_count = len(receiver_alerts(unavailable_alert, "firing"))
time.sleep(3)
assert len(receiver_alerts(unavailable_alert, "firing")) == unavailable_firing_count, (
    "Alertmanager duplicated a sustained monitor-unavailable notification across grouping intervals"
)
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(original_worker_ca)
assert "worldos_worker_tls_certificate_monitor_status 1" in api_metrics()
wait_prometheus_alert(unavailable_alert, False)
wait_receiver_alert(unavailable_alert, "resolved")
print("PASS malformed mounted CA drove monitor-unavailable through Prometheus; receiver recovery delivered one redacted firing/resolved pair")

renewal_alert = "WorldOSWorkerTLSCertificateRenewalRequired"
material_firing_baseline = len(
    receiver_alerts("WorldOSWorkerTLSMaterialChanged", "firing")
)
material_resolved_baseline = len(
    receiver_alerts("WorldOSWorkerTLSMaterialChanged", "resolved")
)
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(
    Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).with_name("expiring-ca.crt").read_bytes()
)
renewal_metrics = api_metrics()
assert "worldos_worker_tls_certificate_monitor_enabled 1" in renewal_metrics
assert "worldos_worker_tls_certificate_monitor_status 1" in renewal_metrics
expiry_prefix = 'worldos_worker_tls_certificate_validity_seconds{bundle="worker_ca"} '
expiry_line = next(line for line in renewal_metrics.splitlines() if line.startswith(expiry_prefix))
assert 0 < float(expiry_line.removeprefix(expiry_prefix)) < 172800, expiry_line
wait_prometheus_alert(renewal_alert, True)
renewal_firing = wait_receiver_alert(renewal_alert, "firing")
assert renewal_firing["labels"].get("bundle") == "worker_ca", renewal_firing
wait_receiver_alert(
    "WorldOSWorkerTLSMaterialChanged", "firing", material_firing_baseline
)
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(original_worker_ca)
assert "worldos_worker_tls_certificate_monitor_status 1" in api_metrics()
restored_validity = next(
    line for line in api_metrics().splitlines()
    if line.startswith(expiry_prefix)
)
assert float(restored_validity.removeprefix(expiry_prefix)) > 172800, restored_validity
wait_prometheus_alert(renewal_alert, False)
wait_prometheus_alert("WorldOSWorkerTLSMaterialChanged", False)
wait_receiver_alert(renewal_alert, "resolved")
wait_receiver_alert(
    "WorldOSWorkerTLSMaterialChanged", "resolved", material_resolved_baseline
)
print("PASS short-lived mounted CA drove renewal-required through Prometheus, Alertmanager, and resolved receiver notifications")

unavailable_firing_baseline = len(receiver_alerts(unavailable_alert, "firing"))
unavailable_resolved_baseline = len(receiver_alerts(unavailable_alert, "resolved"))
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(
    b"intentionally malformed disposable worker CA recurrence\n"
)
assert "worldos_worker_tls_certificate_monitor_status 0" in api_metrics()
wait_prometheus_alert(unavailable_alert, True)
wait_receiver_alert(
    unavailable_alert, "firing", unavailable_firing_baseline
)
time.sleep(3)
assert len(receiver_alerts(unavailable_alert, "firing")) == unavailable_firing_baseline + 1, (
    "Alertmanager duplicated the recurring monitor-unavailable notification"
)
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(original_worker_ca)
assert "worldos_worker_tls_certificate_monitor_status 1" in api_metrics()
wait_prometheus_alert(unavailable_alert, False)
wait_receiver_alert(
    unavailable_alert, "resolved", unavailable_resolved_baseline
)
print("PASS Alertmanager suppressed repeats for a sustained alert and delivered a fresh firing/resolved pair after recovery")

restart_firing_baseline = len(receiver_alerts(unavailable_alert, "firing"))
restart_resolved_baseline = len(receiver_alerts(unavailable_alert, "resolved"))
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(
    b"intentionally malformed disposable worker CA across Alertmanager restart\n"
)
assert "worldos_worker_tls_certificate_monitor_status 0" in api_metrics()
wait_prometheus_alert(unavailable_alert, True)
wait_receiver_alert(unavailable_alert, "firing", restart_firing_baseline)
restarted = subprocess.run(
    [*compose_command, "restart", "alertmanager"],
    capture_output=True, text=True, check=False,
)
assert restarted.returncode == 0, restarted.stderr[-500:]
alertmanager_ready = (
    "import json, urllib.request; "
    "data=json.load(urllib.request.urlopen('http://prometheus:9090/api/v1/alertmanagers', timeout=3)); "
    "active=data.get('data', {}).get('activeAlertmanagers', []); "
    "print('UP' if any('alertmanager:9093' in a.get('url', '') for a in active) else 'WAIT')"
)
for _ in range(30):
    result = subprocess.run(
        [*compose_command, "exec", "-T", "api", "python", "-c", alertmanager_ready],
        capture_output=True, text=True, check=False,
    )
    if result.returncode == 0 and result.stdout.strip() == "UP":
        break
    time.sleep(1)
else:
    raise AssertionError("Alertmanager did not rejoin Prometheus after restart: " + result.stderr[-500:])
time.sleep(3)
assert len(receiver_alerts(unavailable_alert, "firing")) == restart_firing_baseline + 1, (
    "Alertmanager duplicated the active notification after restart"
)
Path(os.environ["WORLDOS_WORKER_TLS_CA_SOURCE"]).write_bytes(original_worker_ca)
assert "worldos_worker_tls_certificate_monitor_status 1" in api_metrics()
wait_prometheus_alert(unavailable_alert, False)
wait_receiver_alert(unavailable_alert, "resolved", restart_resolved_baseline)
print("PASS Alertmanager restart preserved the active alert notification state and delivered one resolved event after recovery")

alert_report_output = Path(os.environ["WORLDOS_ALERT_REPORT_OUTPUT"])
assert not alert_report_output.exists(), "alert lifecycle report output already exists"
alert_report_args = [
    sys.executable, "deploy/production/record_alert_lifecycle.py", "record",
    "--receiver-container", os.environ["WORLDOS_TEST_RECEIVER"],
    "--output", str(alert_report_output),
    "--source-commit", os.environ["WORLDOS_SOURCE_COMMIT"],
]
if os.environ.get("GITHUB_REPOSITORY"):
    alert_report_args.extend(("--repository", os.environ["GITHUB_REPOSITORY"]))
if os.environ.get("GITHUB_RUN_ID"):
    alert_report_args.extend(("--workflow-run-id", os.environ["GITHUB_RUN_ID"]))
report_result = subprocess.run(alert_report_args, capture_output=True, text=True, check=False)
assert report_result.returncode == 0, report_result.stderr[-500:]
print(report_result.stdout.strip())

print("Running live mTLS monitoring configuration reconciliation acceptance")
live_reconciliation = subprocess.run(
    [sys.executable, "deploy/production/monitoring_live_reconciliation_acceptance.py"],
    capture_output=True, text=True, check=False,
)
assert live_reconciliation.returncode == 0, live_reconciliation.stdout[-2000:] + live_reconciliation.stderr[-4000:]
print(live_reconciliation.stdout.strip())

print("PASS production reference stack: public landing and frontend/backend proxy, PostgreSQL readiness, separated API/metrics credentials, worker mTLS rotation/rollback, Prometheus scrape, and Alertmanager webhook delivery")
PY
