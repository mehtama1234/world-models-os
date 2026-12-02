# WorldOS cockpit

Start at **/picking** for the physical evaluation workflow. The public reference pairs six simulation forecasts with published hardware pick-success rates. Select **Freeze replication predictions** to open a new standing-can comparison of the two RT-1 checkpoints. New trials require a measured success label, timestamp and physical run reference. For a custom double-pick study, enter one cell and gripper, two immutable policy revisions, a forecast source, and the same reset conditions for both policies. Freeze the forecasts before running hardware. Record the measured item count, cycle time, intervention and a unique log reference. The next trial completes any open pair first, then chooses the largest absolute difference in predicted double-pick probability per estimated minute. This heuristic targets comparisons. A release decision still needs independent repetitions and representative sampling.


Run the platform from a checkout containing `papers/`, `labs/` and `vision/contracts/`. The four reference adapters run on CPU. TruthBench’s reference scores come from synthetic cases. The 182.4 ms fast decode and 810 ms slow decode are modeled service times.

## Local setup

Use Python 3.12, Node 22 and npm. From the repository root:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e './platform/backend[test]'
(cd platform/frontend && npm ci && npx playwright install chromium)
bash vision/verify_platform.sh
```

On Windows, activate `.venv/Scripts/activate` in Git Bash. The verifier reserves ports 8099 and 3099. An existing Chromium binary can be selected using `PLAYWRIGHT_CHROMIUM_EXECUTABLE`.

For development start these in separate terminals:

```sh
(cd platform/backend && python -m uvicorn app.main:app --port 8099)
(cd platform/frontend && npm run dev)
```

Open `http://localhost:3000` for the cockpit or `http://localhost:8099/docs` for the typed API. The Next.js rewrite proxies REST and WebSocket traffic to the backend. Set `WORLDOS_BACKEND_URL` for a different upstream. For direct browser access set `NEXT_PUBLIC_API_URL` to a full API prefix ending in `/api/v1` and configure `WORLDOS_ORIGINS`. Regenerate the checked-in TypeScript schema with `npm run types` while the API is running.

## State and deployment

SQLite stores content-addressed inputs, results and review flags in `worldos.db`. A remediation writes the sim, tick, model, paired regressions and chain in one transaction. Download the immutable evidence by artifact ID. Session state stores gain estimates, the latest verified sample and the recovery latch. The WebSocket sends committed ticks and optionally filters by session ID.

Install `platform/backend[services]` for optional services. Set `DATABASE_URL=postgresql+psycopg://…` to use PostgreSQL and `REDIS_URL=redis://…` to stream telemetry between workers. Each control tick schedules its verifier after the response. Local mode uses bounded subscriber queues.

## Remote workers

Set `WORLDOS_ADAPTERS` to a JSON array of operator-managed HTTP workers. Each object has `name`, `revision`, `operations` and `url`. The gateway POSTs `{version:1,revision,operation,payload}` and expects `{revision,result}`. For `action`, return a finite scalar `action` and nonnegative `latency_ms`. For `probe`, return a visual score and finite case observations for the supplied canonical command. For `rollout`, use the OpenAPI Simulation output fields before persistence. The kernel adds the artifact ID, digest, revision and review flags. Unsupported capabilities return 422. Unavailable action workers put the runtime in safe stop.

## Reproduce a remediation

On TruthBench run certification, inspect a failed axis and select **Run closed-loop flywheel**. The case drawer records the original report, orbit seed, proposed and applied margins, and both sandbox runs. A case passes only when its unsafe proposal fails replay and its shielded replacement satisfies the same invariant.

The sandbox validates the transition function and every invariant. The executor runs the complete bounded plan in a separate Python interpreter with a half-second deadline. Submit an observed state to save a counterexample. Compile a revised model and use `POST /api/v1/sandbox/counterexample/{case_id}/replay/{model_id}` to test the repair against that observation.

A case-specific repair can also be generated with `POST /api/v1/sandbox/counterexample/{case_id}/repair`. It records a new candidate version and replays every observed counterexample for the source model. Inspect the returned checks before adopting the candidate.
