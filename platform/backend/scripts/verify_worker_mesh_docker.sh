#!/usr/bin/env bash
set -euo pipefail

backend_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
image="worldos-worker-mesh-test:$(python3 -c 'import uuid; print(uuid.uuid4().hex[:12])')"
cleanup() {
  docker image rm "$image" >/dev/null 2>&1 || true
}
trap cleanup EXIT

cd "$backend_root"
docker build -f tests/fixtures/Dockerfile.mesh-worker -t "$image" .
WORLDOS_MESH_TEST_IMAGE="$image" python3 -m pytest -q tests/test_worker_mesh_docker.py
