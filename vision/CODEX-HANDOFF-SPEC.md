# WorldOS — Engineering Handoff Specification for Codex

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

> **Goal for Codex:** Build a complete, runnable, end-to-end **WorldOS Full-Stack MVP** implementing all **4 North-Star Products (A, B, C, D)** plus the **Papers & Findings Explorer**, backed by deterministic Zero-GPU Python simulation kernels so the entire stack runs, demos, and passes automated tests with **$0 GPU cost** — while keeping clean adapter interfaces ready for real GPU models (Cosmos, PointWorld, Fast-WAM, V-JEPA 2).

---

## 1. Target Monorepo Layout (Create Under `platform/` inside `world-models-os`)

```text
world-models-os/platform/
├── README.md
├── docker-compose.yml                  # Optional local Postgres + Redis; defaults cleanly to SQLite + in-process queue
├── backend/
│   ├── pyproject.toml                  # Python 3.12, fastapi, uvicorn, pydantic>=2, sqlalchemy, pytest, httpx
│   ├── app/
│   │   ├── main.py                     # FastAPI app, CORS, OpenAPI, WebSocket router
│   │   ├── config.py                   # Settings (SQLite default, optional Postgres/Redis)
│   │   ├── db.py                       # SQLAlchemy models + SHA-256 provenance helpers
│   │   ├── schemas/                    # Strict Pydantic v2 contracts
│   │   │   ├── world.py                # WorldStateSnapshot, CounterfactualPatch, SimJobResponse
│   │   │   ├── wam.py                  # WamStepRequest, WamStepResponse, ShieldStatus, TelemetryEvent
│   │   │   ├── sandbox.py              # SandboxCompileReq, DryRunReq, CounterexampleReq, TraceDiff
│   │   │   └── truthbench.py           # TruthBenchSuite, AdapterConfig, TruthBenchRunResult
│   │   ├── engines/                    # Deterministic Zero-GPU physics/eval kernels (pure Python)
│   │   │   ├── counterfactual_3d.py    # 3D persistent point-cloud vs 2D rollout + Teacher vs Self Forcing
│   │   │   ├── wam_runtime.py          # Fast-WAM (190ms) vs Slow-WAM (810ms) + AA203 control-invariant shield + async OOD check
│   │   │   ├── code_sandbox.py         # AST-restricted Python state-machine executor + invariant checker + counterexample diff
│   │   │   └── truthbench_runner.py    # WorldMark adapter interface + 4-axis certification scorer + 4 built-in adapters
│   │   └── routers/
│   │       ├── papers.py               # Serves papers/findings-ledger.json
│   │       ├── sim.py                  # Product A: /api/v1/worlds, /api/v1/sim/counterfactuals
│   │       ├── wam.py                  # Product B: /api/v1/wam/step, WS /api/v1/wam/telemetry
│   │       ├── sandbox.py              # Product C: /api/v1/sandbox/{compile,dry-run,counterexample}
│   │       └── truthbench.py           # Product D: /api/v1/truthbench/{suites,runs}
│   └── tests/
│       ├── test_sim_product_a.py       # Verifies 3D loop-closure >5x better than 2D & Self Forcing < Teacher Forcing
│       ├── test_wam_product_b.py       # Verifies Fast-WAM <200ms, shield intercepts unsafe states, friction adaptation
│       ├── test_sandbox_product_c.py   # Verifies AST security blocks os/open/import, catches invariant violation & counterexample
│       └── test_truthbench_product_d.py# Verifies visual-proxy inversion (Hybrid_3D_WAM beats Renderer_2D_Glossy on utility)
└── frontend/
    ├── package.json                    # Next.js 15, React 19, TypeScript, Tailwind CSS, lucide-react, recharts
    ├── src/
    │   ├── lib/api.ts                  # Typed client matching backend Pydantic OpenAPI schemas
    │   ├── components/
    │   │   ├── NavShell.tsx            # Espresso/warm-stone editorial nav (#1d1815 + #c8522a rust accent)
    │   │   ├── PointCloudViewport.tsx  # Interactive Canvas2D/WebGL 360-deg 3D vs 2D loop-closure comparison
    │   │   ├── TruthBenchRadar.tsx     # 4-axis Recharts radar exposing Visual Proxy vs Physics/Control/Utility
    │   │   └── LatencyShieldGauge.tsx  # Live 190ms SLA gauge + AA203 invariant safe-set boundary indicator
    │   └── app/
    │       ├── page.tsx                # Command Center + Searchable Papers & Findings Explorer
    │       ├── sim/page.tsx            # Product A: Counterfactual Safety Studio
    │       ├── wam/page.tsx            # Product B: Dual-Speed WAM Runtime & Safety Shield Monitor
    │       ├── sandbox/page.tsx        # Product C: Executable World Sandbox & Counterexample Debugger
    │       └── truthbench/page.tsx     # Product D: TruthBench Physics & Utility Certification Lab
    └── tests/e2e.spec.ts               # Playwright smoke test across all 5 routes (0 console errors)
```

---

## 2. Strict Milestones & Acceptance Criteria

### Milestone 1 — Backend Core + Deterministic Engines (`pytest` 100% PASS)
- Implement `backend/app/engines/{counterfactual_3d,wam_runtime,code_sandbox,truthbench_runner}.py` ported directly from the verified math in `labs/lab01..lab08` + `stanford-aa203` Lab 02 control-invariant shield (summarized in `vision/CROSS-REPO-MECHANISMS.md`).
- **Security Gate (Product C):** `code_sandbox.py` MUST parse submitted Python code with `ast.parse`, reject any `Import`, `ImportFrom`, `Attribute` accessing dunder `__`, `open`, `exec`, `eval`, or `subprocess`, and enforce a hard execution timeout (`<= 0.5s`).
- **Acceptance:** `pytest backend/tests` exits `0` with all 4 product test suites passing.

### Milestone 2 — FastAPI REST + WebSocket APIs + Provenance Ledger
- Wire all routers under `/api/v1/*` with automatic OpenAPI docs (`/docs`), SQLite persistence by default (`DATABASE_URL` env override for PostgreSQL), and SHA-256 hashing on every stored `WorldStateSnapshot`, `SandboxModel`, and `TruthBenchRun`.
- Load `papers/findings-ledger.json` into `/api/v1/papers` with query filters (`theme`, `fundamental_limit`, `institution_type`).
- **Acceptance:** `uvicorn app.main:app` boots cleanly; all endpoints return valid typed JSON; WebSocket `/api/v1/wam/telemetry` streams live tick events.

### Milestone 3 — Next.js Interactive WorldOS Cockpit (All 5 Views)
- Build all 5 views (`/`, `/sim`, `/wam`, `/sandbox`, `/truthbench`) connected live to the FastAPI backend via `NEXT_PUBLIC_API_URL`.
- Every view must be interactive (not static mockups):
  - `/sim`: Sliders for yaw orbit, 2D noise, and forcing mode → live 3D vs. 2D reprojection canvas + loop-closure metrics.
  - `/wam`: Toggle Nominal VLA vs. Slow `810ms` WAM vs. Fast `190ms` WAM + Friction Shift slider + Inject OOD Hallucination button → live AA203 shield intervention log.
  - `/sandbox`: Preloaded with 3 real enterprise state-machine templates (Cloud IAM, Billing Ledger, Deploy Rollback) + Run Dry-Run + Submit Counterexample buttons → live diff table.
  - `/truthbench`: Run certification across all 4 adapters → live 4-axis Radar Chart + Visual-Proxy Inversion warning banner.
- **Acceptance:** `npm run build` succeeds with zero TypeScript errors; Playwright E2E visits all 5 routes with `0` console errors and `0` horizontal overflow on desktop (`1280×800`) and mobile (`390×844`).

---

## 3. Copy-Paste Handoff Prompt for Codex (Deepen Vision + Build End-to-End)

Paste the following prompt directly into Codex inside `mehtama1234/world-models-os`:

```text
Read all vision, architecture, contract, and first-principles files in this repository first:
- `vision/NORTH-STAR-VISION.md`
- `vision/SYSTEM-DESIGN-ARCHITECTURE.md`
- `vision/PRODUCTS-A-B-C-D-SPECS.md`
- `vision/ADRS-AND-EXTENSION-CHARTER.md`
- `vision/CROSS-REPO-MECHANISMS.md`
- `vision/contracts/api-fixtures.json`
- `vision/CODEX-HANDOFF-SPEC.md`
- `papers/findings-ledger.json`, `papers/CATALOG.md`, and `papers/COSMO-SMALL-WAM-43-EXPERIMENTS.md` (plus `papers/sources/cosmo-small-wam/wam.py`)
- `labs/lab01_*.py` through `labs/lab08_*.py`

Execute this in two clear phases without cutting corners:

### Phase 0 — Deepen & Extend the Platform North Star (`vision/NORTH-STAR-EXTENSIONS.md`)
Before writing application code, critically extend the WorldOS platform vision per `vision/ADRS-AND-EXTENSION-CHARTER.md`:
1. Design the **Closed-Loop Cross-Product Flywheel** (`POST /api/v1/flywheel/remediate`) linking Product D (TruthBench failure) -> Product A (Counterfactual 3D stress test) -> Product B (Fast-WAM + AA203 shield validation) -> Product C (Executable Sandbox regression invariant).
2. Formalize the **BaseWorldModelAdapter** plugin protocol (so real GPU models like **CosmoSmallWAMAdapter** wrapping `Mandred009/Cosmo_Small_WAM`, Cosmos-Predict2.5, PointWorld, V-JEPA 2-AC, and Fast-WAM plug in cleanly alongside deterministic Zero-GPU kernels, using the exact `wam.py` `world`/`policy`/`joint` tensor contract).
3. Formalize Product B's **Safety & Fallback State Machine** (`NOMINAL_FAST_WAM` -> `ASYNC_OOD_WARNING` -> `AA203_INVARIANT_OVERRIDE` -> `SAFE_STOP_RECOVERY`) and a **Compute & Unit-Economics Model** (50-step diffusion vs 2-step Flow Map vs Fast-WAM vs JEPA).

### Phases 1–3 — Build & Verify the Full-Stack WorldOS MVP (`platform/`)
Follow every ADR in `vision/ADRS-AND-EXTENSION-CHARTER.md` (zero-Docker SQLite default, zero hardcoded UI mock arrays, strict AST allowlist sandbox, SHA-256 provenance on every run, editorial warm-stone/espresso/rust palette):
1. Build `platform/backend/` (Python 3.12 FastAPI + Pydantic v2 + SQLite + WebSocket telemetry + all 4 product engines + Closed-Loop Flywheel router + `/api/v1/papers` + `BaseWorldModelAdapter` plugin interface).
2. Write comprehensive `pytest` suites covering Products A, B, C (including adversarial AST escape tests), D, and the Closed-Loop Flywheel.
3. Build `platform/frontend/` (Next.js 15 + React 19 + TypeScript + Tailwind + Recharts) with all 5 live interactive views (`/`, `/sim`, `/wam`, `/sandbox`, `/truthbench`) plus a 1-click **Closed-Loop Flywheel** trigger and Compute Economics widget.
4. Run `bash vision/verify_platform.sh` until it exits `0` (all backend pytest suites, live FastAPI curl checks, `npm run build`, and Playwright E2E with 0 console errors).
```
