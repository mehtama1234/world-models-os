#!/usr/bin/env bash
# Executable End-to-End Acceptance Gate for WorldOS (Codex must make this exit 0)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLATFORM_DIR="$ROOT_DIR/platform"

echo "=== 1. Backend Pytest Suite (Products A, B, C, D + AST Security) ==="
cd "$PLATFORM_DIR/backend"
pytest -q

echo "=== 2. Live FastAPI Smoke Test ==="
uvicorn app.main:app --host 127.0.0.1 --port 8099 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT
sleep 2

curl -sf http://127.0.0.1:8099/api/v1/health | grep -q "ok"
curl -sf http://127.0.0.1:8099/api/v1/papers | grep -q "fast-wam-dreamzero-lingbot-2026"
curl -sf -X POST http://127.0.0.1:8099/api/v1/sim/counterfactuals \
  -H "Content-Type: application/json" \
  -d '{"world_name":"smoke","n_points":40,"n_frames":36,"forcing_mode":"self_forcing"}' | grep -q "3d_persistent_loop_closure_px"
curl -sf -X POST http://127.0.0.1:8099/api/v1/truthbench/runs \
  -H "Content-Type: application/json" \
  -d '{"suite_id":"core_4axis_v1"}' | grep -q "proxy_inversion_detected"

echo "=== 3. Frontend Production Build (TypeScript + Next.js) ==="
cd "$PLATFORM_DIR/frontend"
npm run build

echo "=== 4. Playwright E2E Smoke (If configured) ==="
if [ -f "tests/e2e.spec.ts" ]; then
  npx playwright test
fi

echo "ALL WORLDOS ACCEPTANCE GATES PASSED!"
