# Architecture Decision Records (ADRs) & Codex Vision-Extension Charter

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

---

## Part 1 · Non-Negotiable Architecture Decision Records (ADRs)

### ADR-01 · Zero-Docker Local Default, Production-Ready Swaps
- **Decision:** Default to SQLite (`sqlite:///./worldos.db`) + in-process async task execution so `uvicorn` and `next dev` boot in <5 seconds on any laptop or CI runner with zero Docker requirement.
- **Swap Path:** Support `DATABASE_URL` (PostgreSQL) and `REDIS_URL` (Redis Streams) cleanly via environment variables without changing business logic.

### ADR-02 · Zero Hardcoded UI Mock Data
- **Decision:** Every metric, chart, table, and trace rendered in `platform/frontend/` MUST come from live calls to `platform/backend/app/routers/*`. Static fallback arrays in React components are forbidden.

### ADR-03 · Strict AST Security Boundary for Product C (Executable Sandbox)
- **Decision:** User- or agent-submitted Python state-machine code MUST pass a strict `ast.NodeVisitor` allowlist (rejecting `Import`, `ImportFrom`, `Global`, `Nonlocal`, `Delete`, dunder attribute access `__*`, `open`, `eval`, `exec`, `compile`, `__import__`) and execute in an empty `__builtins__` namespace with only safe pure primitives (`dict`, `list`, `set`, `len`, `sum`, `min`, `max`, `all`, `any`, `abs`, `round`, `range`, `sorted`, `enumerate`, `zip`) plus a hard timeout (`<= 0.5s`).

### ADR-04 · Honest Provenance & Review Gate Preservation
- **Decision:** Every stored run (`SimJob`, `SandboxRun`, `TruthBenchRun`) records a deterministic `sha256` digest of its inputs + outputs. Any newly drafted research/vision memos keep `review_status: "draft_awaiting_meaning_review"` and `claims_allowed: false`.

### ADR-05 · Editorial Craft UI Standard
- **Decision:** Use the Signal Desk editorial palette (`#f7f4ee` warm stone background, `#1d1815` espresso headers, `#c8522a` rust for active safety interventions / proxy-inversion alerts, crisp serif display + condensed sans metadata). Avoid generic dark-neon SaaS clichés.

---

## Part 2 · Codex Vision-Deepening & Extension Charter

Codex is explicitly invited — **before writing implementation code** — to deepen and extend `vision/NORTH-STAR-VISION.md` and `vision/SYSTEM-DESIGN-ARCHITECTURE.md` (documenting extensions in `vision/NORTH-STAR-EXTENSIONS.md`) in **four high-leverage ways**:

1. **The Closed-Loop Cross-Product Flywheel (Unifying A + B + C + D):**
   - Design and implement a **1-click Flywheel API & UI flow** (`POST /api/v1/flywheel/remediate`) where a failing **Product D (TruthBench)** physics/control test automatically generates a targeted **Product A (Counterfactual Sim)** stress scenario, tests **Product B (Dual-Speed WAM + AA203 Shield)** against it, and logs an invariant regression check in **Product C (Executable Sandbox)**.
2. **Real GPU Model Adapter Plugin Spec:**
   - Define a clean `BaseWorldModelAdapter` Python protocol + HTTP/gRPC client stub so real GPU models (`NVIDIA Cosmos-Predict2.5`, `PointWorld`, `V-JEPA 2-AC`, `Fast-WAM`, `OpenVLA`) can be plugged into Products A, B, and D without touching core backend or frontend code.
3. **Failure-Mode & Safety State Machine Formalization:**
   - Deepen Product B's runtime state machine (`NOMINAL_FAST_WAM` → `ASYNC_OOD_WARNING` → `AA203_INVARIANT_OVERRIDE` → `SAFE_STOP_RECOVERY`) with explicit transition hysteresis and latency-budget violation handling.
4. **Unit-Economics & Compute-Budget Calculator:**
   - Add a concrete cost/latency model comparing 50-step video diffusion vs. 2-step Flow Maps vs. Fast-WAM direct decoding vs. Latent JEPA planning (grounded in CIS 6280 & CS336 memory/FLOP walls) so platform buyers see both **safety** and **cost per 1,000 rollouts**.
