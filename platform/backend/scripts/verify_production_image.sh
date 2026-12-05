#!/usr/bin/env bash
set -euo pipefail

: "${WORLDOS_DATABASE_URL:?Set WORLDOS_DATABASE_URL to the isolated PostgreSQL acceptance database}"
: "${WORLDOS_API_TOKEN:?Set WORLDOS_API_TOKEN to a CI-only token of at least 32 ASCII characters}"
: "${WORLDOS_METRICS_TOKEN:?Set WORLDOS_METRICS_TOKEN to a distinct CI-only token of at least 32 ASCII characters}"

source_commit="${GITHUB_SHA:-$(git rev-parse HEAD)}"
image="worldos-api:acceptance"
container_id=""
cleanup() {
  if [[ -n "$container_id" ]]; then
    docker rm --force "$container_id" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

python3 platform/backend/scripts/verify_prod_lock.py

build_options=(
  --file platform/backend/Dockerfile
  --build-arg "SOURCE_COMMIT=$source_commit"
  --tag "$image"
)
if [[ -n "${PIP_CA_BUNDLE:-}" ]]; then
  build_options+=(--secret "id=pip_ca,src=$PIP_CA_BUNDLE")
fi
docker build "${build_options[@]}" .

image_id="$(docker image inspect --format '{{.Id}}' "$image")"
image_user="$(docker image inspect --format '{{.Config.User}}' "$image")"
image_revision="$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")"
if [[ ! "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]]; then
  echo "Built API image did not report an immutable image ID." >&2
  exit 1
fi
if [[ "$image_user" != "10001:10001" ]]; then
  echo "API image must run as UID/GID 10001:10001; got '$image_user'." >&2
  exit 1
fi
if [[ "$image_revision" != "$source_commit" ]]; then
  echo "API image revision label does not match the checked-out commit." >&2
  exit 1
fi

# The GitHub Actions PostgreSQL service is published on the runner host.
container_id="$(docker run --detach --network host \
  --env WORLDOS_ENVIRONMENT=production \
  --env WORLDOS_API_TOKEN \
  --env WORLDOS_METRICS_TOKEN \
  --env DATABASE_URL="$WORLDOS_DATABASE_URL" \
  "$image")"

ready_file="$(mktemp)"
trap 'rm -f "$ready_file"; cleanup' EXIT
ready=0
for _ in $(seq 1 45); do
  if curl --silent --fail http://127.0.0.1:8000/api/v1/ready >"$ready_file"; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != "1" ]]; then
  docker logs "$container_id" >&2
  echo "Production API image did not become ready against PostgreSQL." >&2
  exit 1
fi

python - "$ready_file" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    body = json.load(handle)
if body.get("status") != "ready" or body.get("checks") != {
    "database": "ready",
    "production_persistence": "ready",
    "api_write_authorization": "configured",
    "metrics_scrape_authorization": "configured",
}:
    raise SystemExit("Production image returned an unexpected readiness response")
PY

printf 'PASS production API image: %s, revision=%s, runtime_user=%s, PostgreSQL readiness=ready\n' \
  "$image_id" "$image_revision" "$image_user"
