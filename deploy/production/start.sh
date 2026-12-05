#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_file="$repo_root/deploy/production/compose.yaml"

if [[ "$#" -ne 1 ]]; then
  printf 'Usage: %s /secure/path/production-config-preflight.json\n' "$0" >&2
  exit 2
fi

python3 "$repo_root/deploy/production/verify_production_config.py" --report "$1"
docker compose --file "$compose_file" up --detach --wait
