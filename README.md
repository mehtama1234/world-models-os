# WorldOS (`world-models-os`)

> **The Unified Physical & Digital World-Model Operating Platform** — composing persistent 3D/4D geometry, fast `<200 ms` latent/WAM control, executable code world sandboxes, and continuous physics certification into one platform kernel.

## Repository Map

- **[vision/](vision/)** — Platform North-Star Strategy, Full-Stack System Design, Product A–D PRDs, Cross-Repo Math Reference, ADRs & Codex Handoff:
  - [`NORTH-STAR-VISION.md`](vision/NORTH-STAR-VISION.md) — 4-layer platform thesis & 3-horizon roadmap
  - [`SYSTEM-DESIGN-ARCHITECTURE.md`](vision/SYSTEM-DESIGN-ARCHITECTURE.md) — Backend (FastAPI/WebSocket/SQLite→Postgres) + Frontend (Next.js/React/Three.js/Recharts) architecture
  - [`PRODUCTS-A-B-C-D-SPECS.md`](vision/PRODUCTS-A-B-C-D-SPECS.md) — PRDs for **A (Counterfactual Safety Sim)**, **B (Dual-Speed Fast-WAM Runtime)**, **C (Executable World Sandbox)**, **D (TruthBench Certification Cloud)**
  - [`ADRS-AND-EXTENSION-CHARTER.md`](vision/ADRS-AND-EXTENSION-CHARTER.md) — Strict ADRs & Vision-Deepening Charter
  - [`CROSS-REPO-MECHANISMS.md`](vision/CROSS-REPO-MECHANISMS.md) — Self-contained first-principles math from `AA203`, `AMMI GDL`, `RL First Principles`, `CS329A`, and `CS336`
  - [`contracts/api-fixtures.json`](vision/contracts/api-fixtures.json) — Canonical API request/response fixtures & starter sandbox templates
  - [`CODEX-HANDOFF-SPEC.md`](vision/CODEX-HANDOFF-SPEC.md) — Milestones 1–3 build spec & copy-paste Codex handoff prompt
  - [`verify_platform.sh`](vision/verify_platform.sh) — Executable end-to-end acceptance gate
- **[papers/](papers/)** — 18 SHA-256-pinned World Models papers/systems ([`findings-ledger.json`](papers/findings-ledger.json)) + 4 Engineering Trade-Off Matrices ([`CATALOG.md`](papers/CATALOG.md)).
- **[labs/](labs/)** — 8 deterministic, pure-Python Zero-GPU verification kernels (`lab01`..`lab08`) verifying the platform's core causal mechanisms.
- **[courses/](courses/)** — Linked first-principles course anchors (starting with [UPenn CIS 6280: World Models](courses/upenn-cis6280.md)).
- **`platform/`** — Target full-stack implementation directory (`backend/` + `frontend/`, built per [`vision/CODEX-HANDOFF-SPEC.md`](vision/CODEX-HANDOFF-SPEC.md)).

## Quick Verification
```bash
python3 labs/run_all_labs.py
```
