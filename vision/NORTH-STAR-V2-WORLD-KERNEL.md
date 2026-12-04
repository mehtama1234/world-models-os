# WorldOS v2 — North-Star Vision: The Autonomous Sim-to-Real Verification & Self-Healing Fleet Loop ("The World Kernel")

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

> **Status:** Visionary Architecture & Codex Milestone 4–6 Handoff Spec
> **Builds Directly On:** WorldOS v1 (`platform/` Products A–D + Closed-Loop Flywheel + RoboArena Physical Release Evidence `/picking`, `/pilot`, `/promotion`) and `Mandred009/Cosmo_Small_WAM` (`exp001`–`exp043`).
> **Core Thesis:** WorldOS v1 proved that *world models must be verified against physics, control latency, and finite physical release certificates rather than aesthetic proxies*. **WorldOS v2 closes the last mile** — turning passive offline evaluation into a **continuous, self-healing, zero-trust hardware-and-software loop** that detects reality-to-dream residuals live, prescribes the exact next physical demonstrations to collect, routes compute across edge and cloud world models, and issues cryptographically signed **Physical Release Passports**.

---

## 1. The Architectural Leap (WorldOS v1 → WorldOS v2)

In WorldOS v1, the four products + physical release pilot work together, but an operator still has to manually bridge:
1. **Dream vs. Reality Residuals:** Why did a policy with low offline MSE fail on the real arm? Was it **perception shift** (pure VAE latent collapse like `Cosmo_Small_WAM` `exp040` vs. DINOv2 `exp041/042`), **dynamics shift** (friction/mass change), or **horizon drift** (`>20–50` steps)?
2. **Active Data Acquisition:** Once `field_support.py` flags an under-observed site/task stratum or `wam_runtime.py` logs an AA203 shield intervention, what *exact* physical demonstrations should the fleet collect next (and which traps—like color-augmentation copy leakage in `exp027/029/032`—must be blocked)?
3. **Heterogeneous Edge-to-Cloud Adapter Mesh:** How does a `52M` edge WAM (`CosmoSmallWAMAdapter`, `~100 ms` on a single RTX 3090) collaborate with a cloud 3D/4D counterfactual simulator (`PointWorld` / `Cosmos-Predict2.5`) and a deterministic `WorldCoder` software sandbox under one unified contract?
4. **Zero-Trust Release Gating:** How do we bundle finite-sample physical release certificates (`PAIRED-PROMOTION-PROTOCOL.md`), TruthBench 4-axis scores, AA203 safety-shield bounds, and SHA-256 dataset/checkpoint lineage into one machine-verifiable **Physical Release Passport**?

```mermaid
flowchart LR
  subgraph EDGE["Edge Control Plane (<190ms SLA)"]
    WAM["Edge WAM Adapter\n(CosmoSmallWAM 52M / Fast-WAM\n~100ms, 15Hz)"]
    SHIELD["AA203 Control-Invariant Shield\n(Safe-Set Override, No Blind Ensembling)"]
    RESID["Live Dream-vs-Real Residual Tap\n(eval_dream pattern: perception vs dynamics vs horizon)"]
  end

  subgraph CLOUD["Async Verification & Active Data Plane"]
    SIM["Product A: 3D/4D Counterfactual Studio\n(PointWorld / Cosmos-Predict2.5)"]
    TB["Product D: TruthBench 4-Axis Gate\n(Anti-Proxy Inversion + WorldMark)"]
    ACQ["Active Data Acquisition Planner\n(field_support.py + Shield Interventions\n-> Exact Teleop Collection Recipe)"]
    SBOX["Product C: Executable Code Sandbox\n(WorldCoder AST Invariants + Lineage Anti-Leak)"]
  end

  subgraph RELEASE["Zero-Trust Physical Release Plane"]
    PROMO["Paired Policy Promotion\n(/picking + /pilot + /promotion\nFinite Bounds + Wilson Field Support)"]
    PASS["Signed Physical Release Passport\n(SHA-256 Lineage + TruthBench + Shield + Cert)"]
  end

  WAM --> SHIELD
  WAM --> RESID
  SHIELD -->|"Intervention Trace"| ACQ
  RESID -->|"Residual > Threshold"| SIM
  RESID -->|"Perception vs Dynamics Split"| TB
  SIM --> TB
  TB --> SBOX
  ACQ -->|"Next-Stratum Recipe"| PROMO
  SBOX -->|"Lineage Leak Check"| PASS
  TB -->|"4-Axis Cert"| PASS
  PROMO -->|"Finite Physical Cert"| PASS
  PASS -->|"Approved Weights + Shield Config"| WAM
```

---

## 2. Four Meaty Pillars of WorldOS v2

### Pillar 1 · Live Reality-to-Dream Residual Engine (`/api/v1/residuals/audit`)
Generalized from `Cosmo_Small_WAM`'s `eval_dream.py` + `run_so101.py --dry-run` side-by-side dream stream and Codex's `picking_replay.py`:
- **Mechanism:** At every replan boundary (`replan=4` or configurable stride), compare the WAM's imagined next-state chunk (`mode="world"` or `mode="joint"`) against the actual observed state/frame from the robot or simulator.
- **3-Way Fault Attribution (No Vague "Model Failed" Alerts):**
  1. **Perception Shift (`information` limit):** Instant step-1 residual spike under lighting/background/camera shift while dynamics remain smooth → diagnoses missing semantic invariance (e.g., VAE-only `exp040` vs. frozen DINOv2 `exp041/042`).
  2. **Dynamics / Contact Shift (`boundary_constraint` limit):** Step-1 perception is sharp, but post-contact state residual diverges → diagnoses unmodeled mass/friction/compliance shift → triggers AA203 gain adaptation + Product A counterfactual stress test.
  3. **Autoregressive Horizon Drift (`feedback_or_delay` limit):** Residual stays bounded for `<20 steps` then grows super-linearly past `50 steps` → enforces hard re-anchoring to real sensors and caps open-loop dream horizon.

### Pillar 2 · Counterfactual-Guided Active Data Acquisition (`/api/v1/acquisition/plan`)
Closes the **`sample_support`** fundamental limit by wiring `field_support.py` directly into fleet teleoperation:
- **Inputs:**
  - `field_support.py` stratum table (site × task-family Wilson intervals & effective site count $N_{\text{eff}}$).
  - Product B AA203 shield intervention logs & Pillar 1 high-residual trajectories.
  - Product A 3D counterfactual failure clusters.
- **Outputs (`AcquisitionRecipe`):**
  - Ranked list of **exact physical demonstrations to collect next** (e.g., *"Collect 12 matched incumbent/candidate pairs in `site=external_b`, `task=occluded_grasp`, `friction=low`; expected Wilson half-width reduction `-0.14`"*).
  - **Built-in Anti-Trap Guardrails (from `exp027/029/032` & `exp037`):**
    - Automatically rejects synthetic color-recolor copy inflation across train/val splits by checking episode-lineage SHA-256 hashes (`split_like_wam` invariant).
    - Scales fine-tuning step budget proportionally to unique source demonstrations (`~2,400 steps/demo` rule from `exp037/042`) so larger datasets are never silently under-trained.

### Pillar 3 · Hardware-Aware Edge-to-Cloud Adapter Mesh
Unifies open-weight edge models and frontier cloud models behind `BaseWorldModelAdapter` + `HTTPAdapter`:
- **Tier 0 (Zero-GPU CI / Laptop):** `LocalAdapter` + `CosmoSmallWAMAdapter` (Zero-GPU calibrated mode, `$0` GPU cost, `<5 ms` deterministic CI).
- **Tier 1 (Edge Consumer GPU — 1× RTX 3090 / 4090 / Jetson Thor):** `CosmoSmallWAMAdapter` (PyTorch `52M` DiT + `41M` VAE + `facebook/dinov2-small`, `~100 ms` per 8-action chunk at 15 Hz, MIT license).
- **Tier 2 (Cluster GPU Workers):** The proposed `HTTPAdapter` design routes non-actuating `rollout` and `probe` calls to `Cosmos-Predict2.5`, `PointWorld`, `V-JEPA 2-AC`, or `Self-Forcing++` with strict revision pinning. The current gateway and standalone HTTP worker reject remote `action` requests; the legacy `0.18s` action timeout does not make remote action routing an enabled capability.
- **Unit-Economics Router:** The proposed comparison covers 50-step cloud diffusion vs. 10-step edge `CosmoSmallWAM` vs. 2-step Flow Map vs. Latent JEPA. The implementation does not establish dollar savings: certified-decision cost remains `UNKNOWN` without deployment billing inputs and an agreed denominator. Do not present this proposal as measured economics.

### Pillar 4 · Zero-Trust Signed Physical Release Passport (`/api/v1/passport/issue`)
Combines every verification gate across WorldOS into a single immutable, content-addressed JSON + UI artifact required before promoting any policy revision to a physical cell:
1. **Lineage Gate (Anti-Leak):** SHA-256 of training dataset manifest, source-episode split seed, checkpoint weights, and `review_status`. Fails immediately if any validation episode shares a source-episode hash with training (`exp027` guard).
2. **TruthBench Gate (Anti-Proxy):** 4-axis scores (`control_purity`, `physics_conservation`, `loop_closure_score`, `closed_loop_utility`) + explicit `proxy_inversion_detected` audit.
3. **Safety Shield Gate (AA203):** Verified worst-case latency (`<190 ms` p99), invariant safe-set containment, and confirmed `SAFE_STOP_RECOVERY` latch behavior on worker timeout.
4. **Finite Physical Certificate Gate (RoboArena / `/promotion`):** Frozen candidate job floor, paired incumbent-loss ceiling, Wilson field-support bounds, and explicit **`UNKNOWN` preservation** whenever deployment sampling frames or site coverage are missing (never fabricating generalization claims).

---

## 3. Ready-to-Paste Codex Handoff Prompt (Milestones 4–6: Build WorldOS v2)

Paste the following prompt directly into Codex inside `mehtama1234/world-models-os`:

```text
Read `vision/NORTH-STAR-V2-WORLD-KERNEL.md`, `papers/COSMO-SMALL-WAM-43-EXPERIMENTS.md`,
and `platform/backend/app/engines/cosmo_wam_adapter.py` alongside the existing `platform/` codebase.

Build WorldOS v2 ("The World Kernel") in three clean milestones without breaking any existing tests:

### Milestone 4 — Live Dream-vs-Real Residual Engine + Cosmo Adapter UI Wiring
1. Expose `POST /api/v1/residuals/audit` backed by `dream_vs_sim_audit` (upgraded with 3-way fault attribution: `perception_shift`, `dynamics_shift`, `horizon_drift`) and store every audit as a content-addressed artifact in SQLite.
2. Add `Cosmo_Small_WAM` and `Cosmo_Small_WAM_NoDINO` to the `/wam` and `/truthbench` adapter selectors in `platform/frontend/` so operators can interactively compare DINOv2-enabled vs VAE-only WAMs and inspect the 20-step trust / 50-step drift boundary live.
3. Add pytest coverage verifying 3-way fault attribution and artifact persistence.

### Milestone 5 — Counterfactual-Guided Active Data Acquisition Planner
1. Implement `platform/backend/app/engines/acquisition.py` and `POST /api/v1/acquisition/plan` combining `field_support.py` site/task strata, AA203 shield intervention counts, and residual audits to emit ranked `AcquisitionRecipe` items.
2. Add an Episode-Lineage Anti-Leak validator (`verify_split_lineage`) that rejects augmented-copy leakage across train/val splits (preventing `exp027`-style validation leaks) and checks proportional fine-tune step budgets (`~2,400 steps/demo`).
3. Add tests for stratum prioritization, anti-leak rejection, and proportional step-budget warnings.

### Milestone 6 — Zero-Trust Physical Release Passport (`/passport` + API)
1. Implement `POST /api/v1/passport/issue` and `GET /api/v1/passport/{passport_id}` aggregating:
   - Lineage Anti-Leak check,
   - TruthBench 4-axis run (`run_id`),
   - WAM AA203 shield & latency receipt (`tick_id` / session),
   - Paired promotion / field-support certificate (`promotion` / `pilot` ID).
   Emit a deterministic SHA-256 `passport_sha256` and status (`ISSUED`, `BLOCKED`, or `INSUFFICIENT_FIELD_SUPPORT` — preserving `UNKNOWN` whenever sampling frames are absent).
2. Add a `/passport` page to `platform/frontend/` (matching the warm-stone/espresso/rust editorial shell) with 1-click passport issuance, downloadable JSON receipt, and Playwright E2E coverage.
3. Run `bash vision/verify_platform.sh` until every backend pytest, live FastAPI smoke test, Next.js production build, and Playwright desktop/mobile E2E test exits `0`.
```
