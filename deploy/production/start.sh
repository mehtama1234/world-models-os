#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_file="$repo_root/deploy/production/compose.yaml"

if [[ "$#" -lt 1 || "$#" -gt 2 ]]; then
  printf 'Usage: %s /secure/path/production-config-preflight.json [worker-mtls-compose-overlay.yaml]\n' "$0" >&2
  exit 2
fi

preflight_report="$1"
if [[ "$#" -eq 2 ]]; then
  export WORLDOS_WORKER_MTLS_OVERLAY_FILE="$2"
  python3 "$repo_root/deploy/production/verify_production_config.py" --report "$preflight_report"
  docker compose --file "$compose_file" --file "$WORLDOS_WORKER_MTLS_OVERLAY_FILE" up --detach --wait
else
  unset WORLDOS_WORKER_MTLS_OVERLAY_FILE
  python3 "$repo_root/deploy/production/verify_production_config.py" --report "$preflight_report"
  docker compose --file "$compose_file" up --detach --wait
fi
