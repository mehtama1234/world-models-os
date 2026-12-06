#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_file="$repo_root/deploy/production/compose.yaml"

if [[ "$#" -lt 1 || "$#" -gt 3 ]]; then
  printf 'Usage: %s /secure/path/production-config-preflight.json [worker-mtls-compose-overlay.yaml [monitoring-mtls-compose-overlay.yaml]]\n' "$0" >&2
  exit 2
fi

preflight_report="$1"
worker_overlay="${2:-}"
monitoring_overlay="${3:-}"
compose_args=(--file "$compose_file")
if [[ -n "$worker_overlay" ]]; then
  export WORLDOS_WORKER_MTLS_OVERLAY_FILE="$worker_overlay"
  compose_args+=(--file "$worker_overlay")
else
  unset WORLDOS_WORKER_MTLS_OVERLAY_FILE
fi
if [[ -n "$monitoring_overlay" ]]; then
  export WORLDOS_MONITORING_MTLS_OVERLAY_FILE="$monitoring_overlay"
  compose_args+=(--file "$monitoring_overlay")
else
  unset WORLDOS_MONITORING_MTLS_OVERLAY_FILE
fi

python3 "$repo_root/deploy/production/verify_production_config.py" --report "$preflight_report"
if [[ -n "$monitoring_overlay" ]]; then
  monitoring_report="${preflight_report%.json}.monitoring-api-tls.json"
  if [[ "$monitoring_report" == "$preflight_report" ]]; then
    monitoring_report="${preflight_report}.monitoring-api-tls.json"
  fi
  python3 "$repo_root/deploy/production/verify_monitoring_api_tls.py" --report "$monitoring_report"
fi
docker compose "${compose_args[@]}" up --detach --wait
