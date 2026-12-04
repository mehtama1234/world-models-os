# WorldOS — Full-Stack System Design & Architecture (Backend · Runtime · Frontend)

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

> **Audience:** Principal Engineers, ML Systems Architects, and Codex implementation agents.
> **Design Philosophy:** Clean separation between a **low-latency Real-Time Control/Runtime Plane**, an **asynchronous GPU Simulation & Verification Plane**, a **deterministic Provenance Control Plane**, and a **unified Interactive Cockpit Frontend**.

---

## 1. High-Level System Topology

```mermaid
flowchart TB
  subgraph FE["Frontend Cockpit (Next.js 15 / React 19 / TypeScript / Three.js)"]
    UI_HOME["WorldOS Command Center"]
    UI_SIM["Product A: Counterfactual 3D/Sensor Studio"]
    UI_WAM["Product B: Dual-Speed WAM Telemetry & Shield"]
    UI_CODE["Product C: Executable Sandbox & Trace Diff"]
    UI_EVAL["Product D: TruthBench Radar & Physics Audit"]
  end

  subgraph GW["API & Realtime Gateway"]
    REST["FastAPI REST / OpenAPI Control Plane"]
    WS["WebSocket / SSE Telemetry & Frame Stream"]
    GRPC["gRPC Low-Latency Robot Control Bus (<200ms)"]
  end

  subgraph CORE["Core Backend Services"]
    SVC_STATE["World State Service (3DGS/PointWorld + Latent + Code State)"]
    SVC_SIM["Counterfactual Sim Orchestrator (Self-Forcing++ / FlowMap / Cosmos)"]
    SVC_WAM["Dual-Speed WAM Runtime (Fast-WAM + Async Verifier + AA203 Shield)"]
    SVC_CODE["Executable Sandbox Engine (WorldCoder / Isolated MicroVM/Docker)"]
    SVC_EVAL["TruthBench Runner (WorldMark Adapters + Conservation + Utility)"]
  end

  subgraph DATA["Storage, Provenance & Messaging"]
    PG[("PostgreSQL + pgvector\n(Ledger, Runs, Metrics, Provenance)")]
    OBJ[("S3 / MinIO Object Store\n(3DGS Ply, PointClouds, Videos, Traces)")]
    BUS[("Redis Streams / NATS JetStream\n(Async Rollout & Verifier Events)")]
  end

  FE --> REST
  FE --> WS
  GRPC --> SVC_WAM
  REST --> SVC_STATE
  REST --> SVC_SIM
  REST --> SVC_CODE
  REST --> SVC_EVAL
  SVC_SIM --> BUS
  SVC_WAM --> BUS
  SVC_EVAL --> BUS
  SVC_STATE --> PG
  SVC_STATE --> OBJ
  SVC_SIM --> OBJ
  SVC_EVAL --> PG
  SVC_CODE --> PG
```

---

## 2. Backend Architecture (Services, Contracts & Data Model)

### 2.1 Modular Service Boundaries (Start as Modular Monolith → Split Workers by GPU/CPU Pool)
To allow **Codex** to ship a working vertical slice fast while scaling cleanly to GPU clusters, build the backend as a **Python 3.12 FastAPI modular monolith** with clean internal service interfaces and a **Redis Streams / background worker** boundary:

1. **`world_state` (Layer 1 — Hybrid State Core):**
   - Stores and versions canonical `WorldStateSnapshot` objects containing:
     - `geometry_ref`: URI + SHA-256 to 3D point cloud / 3DGS splat / scene graph
     - `latent_ref`: Compact JEPA/RSSM state vector (`float32[]`)
     - `symbolic_state`: JSON/Python state dictionary for executable code world models
     - `uncertainty`: Exact normalizing-flow log-likelihood `log_p` or ensemble epistemic variance `sigma2`
2. **`counterfactual_sim` (Product A — Layer 3):**
   - Accepts a base `WorldStateSnapshot` + `CounterfactualPatch` (driving/robot action sequence, scene layout mutation, weather/lighting prompt, or friction/mass perturbation).
   - Dispatches rollout generation to pluggable **Model Adapters** (`deterministic_physics_sim` for Zero-GPU local dev/CI, `cosmos_adapter`, `pointworld_adapter`, `self_forcing_adapter` for GPU clusters).
   - Enforces **3D persistent point-anchor reprojection** across multi-camera + LiDAR outputs and logs `loop_closure_px` and `lidar_rgb_iou`.
3. **`dual_speed_wam` (Product B — Layer 2):**
   - **Fast Path (Synchronous, SLA `< 190 ms` p99):** Receives live observation + proprioception → emits action chunk `u_{t:t+K}` via direct-action WAM policy → passes through **AA203 Control-Invariant Safety Filter** (`check_invariant_set(state, u)`).
   - **Slow Path (Asynchronous, `2–5 Hz`):** Publishes sampled keyframes to `BUS` → runs lightweight conservation/permanence & exact-likelihood OOD verifier (`NFWM` / ensemble spread) → if violation detected, sets atomic `fallback_mode = SAFE_STOP | CONSERVATIVE_MPC` before the fast loop leaves the invariant buffer.
4. **`executable_sandbox` (Product C — Layer 1 + 4):**
   - Compiles natural-language environment assumptions or API specs into an isolated **Python State-Machine World Model** (`step(state, action) -> (next_state, reward, done, invariants)`).
   - Runs candidate multi-step agent plans in a deterministic restricted development/test subprocess with resource limits and a strict AST allowlist. Staging/production can select the optional Docker runner only with an explicit preloaded image ID pinned by SHA-256; it applies no-network, read-only filesystem, non-root, no-capability, memory/CPU/process/file limits. Production remains disabled by default, and deployments must verify the target daemon's enforcement before enabling it.
   - Whenever real execution disagrees with predicted state, captures a structured `CounterexampleDiff` and triggers automated rule-repair synthesis (`WorldCoder` loop) with regression test suites.
5. **`truthbench_eval` (Product D — Layer 4):**
   - Implements the **WorldMark Per-Model Adapter Pattern**: translates a unified `CanonicalAction` vocabulary (`MOVE_FWD`, `TURN_YAW`, `PUSH_3D`, `API_CALL`) into any model's native control interface.
   - Runs **4 orthogonal scoring suites** (never collapsing into a single visual FID number):
     1. **Control-Systems Dynamics:** direction accuracy, direction purity, command-switch response latency (`ms`), motion stability.
     2. **Physical Conservation:** object area/mass constancy, gravity/collision adherence, occlusion permanence.
     3. **Geometric Consistency:** 360° loop-closure reprojection error (`px`), multi-view SE(3) agreement.
     4. **Closed-Loop Decision Utility:** downstream task success rate & safety-violation rate.

### 2.2 Canonical REST & WebSocket API Surface

| Endpoint | Method | Product | Purpose |
|---|---|---|---|
| `/api/v1/health` | `GET` | Core | Liveness, active worker pools, adapter registry |
| `/api/v1/papers` | `GET` | Knowledge | Query SHA-256-pinned `findings-ledger.json` by theme, limit, or maturity |
| `/api/v1/worlds` | `POST / GET` | A, B | Create/list `WorldStateSnapshot` scenes (3D points, latent, symbolic) |
| `/api/v1/sim/counterfactuals` | `POST` | A | Launch counterfactual rollout job with action + layout + physics overrides |
| `/api/v1/sim/counterfactuals/{job_id}` | `GET` | A | Poll job status, retrieve metrics (`loop_closure_px`, `drift`), artifacts |
| `/api/v1/wam/step` | `POST` | B | Low-latency direct-action tick (`<190ms`) + AA203 safety shield status |
| `/api/v1/wam/telemetry` | `WS` | B | Live stream of fast-path latency, async verifier OOD score, shield state |
| `/api/v1/sandbox/compile` | `POST` | C | Register/validate an executable Python state-machine world model |
| `/api/v1/sandbox/dry-run` | `POST` | C | Simulate multi-step agent plan, check invariants, return exact state diffs |
| `/api/v1/sandbox/counterexample` | `POST` | C | Submit real-vs-predicted mismatch to trigger rule-repair & regression test |
| `/api/v1/truthbench/suites` | `GET` | D | List available evaluation suites (Control, Conservation, 3D Loop, Utility) |
| `/api/v1/truthbench/runs` | `POST / GET` | D | Execute TruthBench across registered model adapters & compare radar scores |

### 2.3 Core Database Schema (PostgreSQL / SQLite for Local MVP)
- `world_states (id, domain, geometry_uri, latent_json, symbolic_json, sha256, created_at)`
- `sim_jobs (id, world_state_id, adapter, patch_json, status, metrics_json, artifact_uri, created_at)`
- `wam_ticks (id, session_id, latency_ms, action_json, shield_intervened, async_ood_score, ts)`
- `sandbox_models (id, name, version, code_text, code_sha256, invariants_json, pass_rate, created_at)`
- `sandbox_runs (id, model_id, plan_json, predicted_trace_json, violated_invariants_json, status, created_at)`
- `truthbench_runs (id, model_adapter, suite_id, visual_proxy_score, control_score, conservation_score, loop_closure_px, closed_loop_utility, raw_report_json, created_at)`

---

## 3. Frontend Architecture (Interactive WorldOS Cockpit)

### 3.1 Tech Stack & Design Language
- **Framework:** Next.js 15 (App Router) + React 19 + TypeScript + Tailwind CSS (strictly typed against OpenAPI-generated backend schemas).
- **Visualization:**
  - **Three.js / React Three Fiber** (or Canvas2D fallback for zero-WebGL headless testing) for the **3D Persistent PointWorld / 3DGS Viewport** (Product A & B).
  - **Recharts / Custom SVG** for **TruthBench 4-Axis Radar Charts** (Visual Proxy vs. Physics Conservation vs. Control Purity vs. Closed-Loop Utility), **Dual-Speed Latency Histograms** (`190ms` vs `810ms`), and **50-Step Rollout Drift Curves**.
- **Design Aesthetic:** High-craft editorial precision (matching the Signal Desk espresso/warm-stone palette with rust `#c8522a` accent for active interventions/warnings and deep slate `#1d1815` headers — zero generic neon SaaS clutter).

### 3.2 Five Primary Cockpit Views
1. **`/` — WorldOS Command Center:** Live system health, 6-Fundamental-Limit heatmap across all 4 products, recent TruthBench certification verdicts, and searchable **Papers & Findings Explorer** (backed by `papers/findings-ledger.json`).
2. **`/sim` — Counterfactual Safety Studio (Product A):** Split-screen interactive studio — left panel configures counterfactual perturbations (friction, obstacles, camera orbit, action sequence); right panel renders side-by-side **2D Unanchored Rollout vs. 3D Persistent PointWorld** with live loop-closure error readout.
3. **`/wam` — Dual-Speed WAM Runtime Monitor (Product B):** Real-time telemetry dashboard showing fast-path direct action latency (`<200 ms` target line), AA203 Control-Invariant Safe Set boundary visualization, and asynchronous physics-verifier OOD likelihood alerts with manual perturbation injection.
4. **`/sandbox` — Executable World Sandbox (Product C):** Code/state-machine editor + step-by-step plan dry-run debugger showing predicted vs. observed state diffs, violated invariants highlighted in rust, and 1-click counterexample regression test generation.
5. **`/truthbench` — Physics & Utility Certification Lab (Product D):** Multi-model leaderboard explicitly exposing the **Visual-Proxy Inversion** (ranking models by Aesthetic Score vs. Physics Conservation vs. Control Purity vs. Closed-Loop Utility) with per-case failure trace replay.

---

## 4. Non-Functional Requirements, Safety & Compute Economics

| Concern | Architectural Guardrail |
|---|---|
| **Real-Time Control SLA (Product B)** | Fast-path p99 `< 190 ms` (never blocks on video diffusion); hard AA203 control-invariant fallback triggers automatically if heartbeat > `250 ms` or async verifier flags OOD > threshold. |
| **GPU Memory & KV-Cache Wall (`CS336`)** | Disaggregated inference pools (fast direct-action policy on edge/small GPU; slow Self-Forcing++ / Cosmos rendering on batch GPU workers with bounded rolling KV windows). |
| **Sandbox Security (Product C)** | Development/test execution uses a strict AST allowlist, a short-lived subprocess, and time/memory budgets. The optional Docker runner requires a preloaded SHA-256 image ID and requests `--network=none`, read-only root filesystem, non-root user, no capabilities, bounded memory/CPU/PIDs/file limits, and a writable 1 MiB no-exec `/tmp`. Production remains fail-closed without explicit runner configuration; local Docker integration and CI do not qualify deployment daemon isolation or defeat kernel/container escape risks. |
| **Zero-GPU Local Dev & CI Parity** | Every product ships with a deterministic pure-Python simulation backend adapter (reusing our verified `labs/lab01`..`lab08` physics/dynamics kernels) so the entire full-stack platform runs, demos, and passes E2E tests on any laptop or CI runner with **$0 GPU cost**. |
| **Provenance & Auditability** | Every `WorldStateSnapshot`, `TruthBenchRun`, and `SandboxModel` records SHA-256 content hashes and explicit `review_status` so no unverified benchmark claim enters production reports. |

---

## 5. First Open-Weight GPU Adapter Contract: `CosmoSmallWAMAdapter`

To ensure `BaseWorldModelAdapter` is grounded in a real, MIT-licensed, single-GPU PyTorch checkpoint rather than an abstract interface, WorldOS targets [`Mandred009/Cosmo_Small_WAM`](https://github.com/Mandred009/Cosmo_Small_WAM) (`Mandred009/cosmo-wam-so101-stack91-dino`, pinned in `papers/sources/cosmo-small-wam/wam.py`) as its **reference open-weight GPU adapter**:

- **Dual-Mode Interface (`wam_sample`):**
  - `mode="world"` (`t_act = 0`, clean actions) → feeds **Product A** counterfactual frame/state rollouts and **Product D** dream-vs-simulator divergence audits (`eval_dream` pattern).
  - `mode="policy"` (`t_obs = T - 1`, noisy observations) → feeds **Product B** fast action-only ticks.
  - `mode="joint"` (shared diffusion timestep, `steps=10`, `replan=4`) → predicts `(frames, actions, next_states)` in **~100 ms per 8-action chunk** on a single RTX 3090 (15 Hz execution) with live-vs-dream side-by-side preview.
- **Canonical Tensor Contract:**
  - Inputs: `history [B, K=8, 64, 16, 16]` (VAE posterior means), `past_actions [B, 7, act_dim]`, `state [B, obs_dim]`, `text [B, text_dim]` (frozen Qwen2.5-0.5B), optional `dino [B, 64, dino_dim]` (`facebook/dinov2-small` features of current frame).
  - Outputs: `frames [B, 8*64, 16, 16]`, `actions [B, 8, act_dim]`, `next_states [B, 8, obs_dim]`.
- **Empirical Guardrails (from `papers/COSMO-SMALL-WAM-43-EXPERIMENTS.md`):**
  - Wrap outputs with the **AA203 Control-Invariant Shield** rather than blind temporal action ensembling (which degraded the strongest DINOv2 checkpoint `exp042`).
  - Surface explicit horizon confidence decay (`< 20 steps` high layout trust; `> 50 steps` re-anchor required).

