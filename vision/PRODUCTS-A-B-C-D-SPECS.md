# WorldOS — Product Requirements & First-Principles Specs (Products A, B, C, D)

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

Every product below rides the **single shared WorldOS kernel** ([SYSTEM-DESIGN-ARCHITECTURE.md](SYSTEM-DESIGN-ARCHITECTURE.md)) and is designed around a specific colliding pair of the **6 fundamental limits**, with explicit **2-week falsifiable MVPs** and **kill criteria**.

---

## Product A · Counterfactual Safety & Long-Tail Sim Cloud
- **Target User:** Autonomous-vehicle, drone, and mobile-robotics safety & simulation engineers.
- **Colliding Fundamental Limits:** `sample_support` × `boundary_constraint` (rare emergencies never appear enough in fleet logs, while 2D video generators drift in 3D geometry across turns).
- **First-Principles Mechanism:** Anchors generative counterfactual rollouts (Cosmos / Genie / Self-Forcing++ style) to an explicit **persistent 3D point/Gaussian scene scaffold** (PointWorld / 3DGS + AMMI GDL SE(3) pose consistency) so counterfactual driving/robot actions produce geometrically consistent multi-sensor views over 30+ second maneuvers.
- **Core User Journey:**
  1. Upload/select a base `WorldStateSnapshot` (3D points + ego trajectory).
  2. Inject a `CounterfactualPatch` (wrong-way vehicle, friction drop, camera orbit, ego evasive maneuver).
  3. Run side-by-side comparison: **2D Unanchored Rollout** vs. **3D Persistent Point-Anchor Rollout** (plus Teacher Forcing vs. Self Forcing drift).
  4. Inspect loop-closure reprojection error (`px`), LiDAR-RGB occlusion agreement, and export passing/failing traces to training datasets.
- **2-Week Falsifiable MVP:** Pure-Python 3D persistent point-cloud + 2D unanchored comparator backend (`/api/v1/sim/counterfactuals`) + Next.js interactive 3D/2D split-viewport (`/sim`) demonstrating `>10×` loop-closure error reduction and Self-Forcing drift containment.
- **North-Star Metric:** Counterfactual scenario coverage × 3D loop-closure reprojection error (`< 2.0 px` on 360° orbit).
- **Kill Criteria:** Kill if adding 3D geometric anchoring fails to cut 30-second loop-closure / LiDAR-RGB mismatch by at least `3×`, or collapses rare-event diversity back to static log replay.

---

## Product B · Dual-Speed Embodied WAM Runtime
- **Target User:** Manipulation, warehouse, and humanoid robotics teams deploying learned policies on physical hardware.
- **Colliding Fundamental Limits:** `waiting_or_movement` × `incentive_or_proxy_gap` (synchronous video imagination at `810 ms` breaks live robot control clocks, while pure fast policies miss contact hallucinations).
- **First-Principles Mechanism:** Decouples training-time world modeling from test-time execution (**Fast-WAM `190 ms` direct action decoding** + **LingBot-VA overlapped async imagination**), guarded by an **asynchronous exact-likelihood / physics-conservation verifier** (`NFWM` / ensemble spread) and an **AA203 control-invariant safe-set fallback shield**.
- **Core User Journey:**
  1. Connect robot/simulator telemetry stream to `/api/v1/wam/step` and `/api/v1/wam/telemetry`.
  2. Monitor live fast-path latency (`<200 ms` SLA line), online friction/gain adaptation, and async OOD likelihood score.
  3. Inject a real-world disturbance (e.g., `0.45×` friction shift or visual distractor) and watch the online-adapted WAM + AA203 shield intercept unsafe commands before collision.
- **2-Week Falsifiable MVP:** Deterministic real-time WAM step engine (`/api/v1/wam/step` + WebSocket stream) comparing Nominal VLA vs. Slow `810 ms` Imagine-WAM vs. Fast `190 ms` Direct-WAM + AA203 invariant shield on `/wam` dashboard.
- **North-Star Metric:** Closed-loop task success under `2×` friction/mass shift at `< 190 ms` p99 control latency with `< 1%` safety-boundary breaches.
- **Kill Criteria:** Kill if the asynchronous verifier intercepts `< 70%` of injected contact/permanence violations before collision, or if false-positive fallbacks degrade nominal throughput by `> 15%`.

---

## Product C · Executable Digital & Enterprise World Sandbox
- **Target User:** AI-agent platform teams building autonomous software engineering, cloud/IT ops, and financial workflow agents.
- **Colliding Fundamental Limits:** `incentive_or_proxy_gap` × `information` (LLM prose self-evaluation hallucinates valid state transitions and silently breaks production permissions/schemas).
- **First-Principles Mechanism:** Implements the **WorldCoder / CWM executable world-model loop**: compiles environment rules into an isolated Python state machine (`step(state, action) -> next_state, invariants`), dry-runs multi-step agent plans deterministically before touching production APIs, and converts every real-vs-predicted mismatch into a structured `CounterexampleDiff` that repairs the sandbox model + adds a permanent regression test.
- **Core User Journey:**
  1. Define or synthesize an executable Python world model for a target workflow (e.g., cloud IAM permissions, billing ledger, git/CI pipeline) via `/api/v1/sandbox/compile`.
  2. Submit a candidate multi-step agent action plan to `/api/v1/sandbox/dry-run`.
  3. View exact step-by-step state diffs and any violated invariants (highlighted before live execution).
  4. When production feedback disagrees with the sandbox, post to `/api/v1/sandbox/counterexample` to log the counterexample and verify a patched model passes all prior + new traces.
- **2-Week Falsifiable MVP:** Restricted AST-validated Python sandbox runner (`/api/v1/sandbox/*`) + interactive trace-diff debugger (`/sandbox`) shipping with 3 built-in enterprise templates (Cloud IAM, Order/Inventory Ledger, Deployment Rollback).
- **North-Star Metric:** Percentage of invalid/unsafe agent tool chains caught in dry-run before touching production (`> 95%` invariant-violation interception).
- **Kill Criteria:** Kill if executable dry-run catches no more state-transition bugs than prose chain-of-thought self-critique, or if maintaining sandbox rules costs more engineering time than writing direct API guards.

---

## Product D · TruthBench — World-Model Physics & Utility Certification Cloud
- **Target User:** Frontier research labs training world models and enterprise buyers choosing between competing video/3D/latent simulators.
- **Colliding Fundamental Limits:** `incentive_or_proxy_gap` (aesthetic benchmarks like FID/VBench correlate weakly with physical conservation and closed-loop control utility — Physics-IQ Verified showed Kendall's $\tau = 0.46$ ranking shifts after sample cleanup).
- **First-Principles Mechanism:** Combines **WorldMark per-model action adapters** (normalizing heterogeneous control formats into one canonical action vocabulary) with **4 orthogonal audit axes**: (1) Control-Systems Dynamics (direction purity, command-switch latency, stability), (2) Physical Conservation (mass/area constancy, collision/gravity), (3) 3D Loop-Closure Consistency, and (4) Closed-Loop Decision Utility.
- **Core User Journey:**
  1. Register a model adapter (built-in deterministic baselines or external HTTP/gRPC model endpoint).
  2. Trigger a TruthBench certification suite via `/api/v1/truthbench/runs`.
  3. Inspect the **Visual-Proxy Inversion Radar** on `/truthbench` — side-by-side Aesthetic Score vs. Physics Conservation vs. Control Purity vs. Closed-Loop Utility — plus exact failing test traces.
  4. Export a SHA-256-signed certification badge (`PASS / FAIL` against explicit thresholds).
- **2-Week Falsifiable MVP:** Pluggable `WorldModelAdapter` interface + 4-axis TruthBench runner (`/api/v1/truthbench/*`) preloaded with 4 reference adapters (`Renderer_2D_Glossy`, `World_On_Rails_Sim`, `Latent_JEPA_Planner`, `Hybrid_3D_WAM`) + interactive radar comparison UI (`/truthbench`).
- **North-Star Metric:** Rank correlation between TruthBench certification score and real-world closed-loop deployment success (`Spearman rho > 0.85`).
- **Kill Criteria:** Kill if models ranked highest on public aesthetic leaderboards consistently beat TruthBench-certified models on real closed-loop control tasks.
