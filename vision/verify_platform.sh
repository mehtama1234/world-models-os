#!/usr/bin/env bash
# Run with the backend environment on PATH and frontend dependencies installed.
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR/platform/backend"
echo "=== Acceptance environment versions ==="
python --version
node --version
npm --version
echo "=== 1. Backend pytest ==="
python -m pytest -q

echo "=== 2. Live FastAPI ==="
if curl -fsS --max-time 1 http://127.0.0.1:8099/api/v1/health >/dev/null 2>&1; then
  echo "Port 8099 already serves a backend. Free it before verification." >&2
  exit 1
fi
work="$(mktemp -d)"
export DATABASE_URL="sqlite:///$(python -c 'import os,sys;print(os.path.abspath(sys.argv[1]).replace(chr(92),"/"))' "$work/acceptance.db")"
python -c 'import os,sys,pathlib,uvicorn;pathlib.Path(sys.argv[1]).write_text(str(os.getpid()));uvicorn.run("app.main:app",host="127.0.0.1",port=8099)' "$work/server.pid" &
server=$!
cleanup() {
  if kill -0 "$server" 2>/dev/null && [ -s "$work/server.pid" ]; then
    python -c 'import os,signal,sys;os.kill(int(sys.argv[1]),signal.SIGTERM)' "$(cat "$work/server.pid")" 2>/dev/null || true
  fi
  wait "$server" 2>/dev/null || true
  rm -f "$work/health" "$work/papers" "$work/sim" "$work/report" "$work/server.pid" "$work/acceptance.db"
  rmdir "$work" 2>/dev/null || true
}
trap cleanup EXIT
for attempt in {1..60}; do
  if curl -fsS --max-time 1 http://127.0.0.1:8099/api/v1/health > "$work/health" 2>/dev/null; then break; fi
  kill -0 "$server" || exit 1
  sleep .25
done
grep -q '"ok"' "$work/health"
# Consume the whole response before checking it. Early grep exit can give curl EPIPE.
curl -fsS http://127.0.0.1:8099/api/v1/papers > "$work/papers"
grep -q 'fast-wam-dreamzero-lingbot-2026' "$work/papers"
curl -fsS -X POST http://127.0.0.1:8099/api/v1/sim/counterfactuals -H 'Content-Type: application/json' \
  -d '{"world_name":"smoke","n_points":40,"n_frames":36,"forcing_mode":"self_forcing"}' > "$work/sim"
grep -q '3d_persistent_loop_closure_px' "$work/sim"
curl -fsS -X POST http://127.0.0.1:8099/api/v1/truthbench/runs -H 'Content-Type: application/json' \
  -d '{"suite_id":"core_4axis_v1"}' > "$work/report"
grep -q 'proxy_inversion_detected' "$work/report"

echo "=== 3. Production build ==="
cd "$ROOT_DIR/platform/frontend"
export NEXT_TELEMETRY_DISABLED=1
export WORLDOS_BACKEND_URL=http://127.0.0.1:8099
echo "=== Verify generated OpenAPI types ==="
npm run types
git -C "$ROOT_DIR" diff --exit-code -- platform/frontend/src/lib/schema.ts
echo "=== Browser acceptance environment ==="
npx --no-install playwright --version
browser_path="${PLAYWRIGHT_CHROMIUM_EXECUTABLE:-}"
if [[ -z "$browser_path" ]]; then
  browser_path="$(node -e 'process.stdout.write(require("playwright").chromium.executablePath())')"
fi
echo "Chromium executable: $browser_path"
"$browser_path" --version
npm run build
echo "=== 4. Playwright desktop and mobile ==="
npx --no-install playwright test
echo "ALL WORLDOS ACCEPTANCE GATES PASSED!"
