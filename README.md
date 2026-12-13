# WorldOS (`world-models-os`)

> Help robotics teams decide whether a policy is ready for a specific job and choose the smallest physical experiment that could change that decision.

Open **/picking** in the [WorldOS cockpit](platform/README.md) to compare two RT-1 checkpoints using published physical results, freeze a replication study, or define a new matched trial. The same view replays 53 matched hardware sessions with two RoboArena policies. [Replay result and reproduction steps](vision/PICKING-REPLAY.md)

## Repository Map

- **[vision/](vision/)** — Platform North-Star Strategy, Full-Stack System Design, Product A–D PRDs, Cross-Repo Math Reference, ADRs & Codex Handoff:
  - [`NORTH-STAR-VISION.md`](vision/NORTH-STAR-VISION.md) — release decision and physical evaluation strategy
  - [`OVERALL-NORTH-STAR-REVIEW.md`](vision/OVERALL-NORTH-STAR-REVIEW.md) — repo-wide product thesis, v5 pursuit plan, evidence boundaries, and disproof tests
  - [`NORTH-STAR-V5-FEDERATED-WORLDOS.md`](vision/NORTH-STAR-V5-FEDERATED-WORLDOS.md) — worker mesh, rollback recovery, Meaning Review, and optional GPU bridge
  - [`SYSTEM-DESIGN-ARCHITECTURE.md`](vision/SYSTEM-DESIGN-ARCHITECTURE.md) — Backend (FastAPI/WebSocket/SQLite→Postgres) + Frontend (Next.js/React/Three.js/Recharts) architecture
  - [`PRODUCTS-A-B-C-D-SPECS.md`](vision/PRODUCTS-A-B-C-D-SPECS.md) — PRDs for **A (Counterfactual Safety Sim)**, **B (Dual-Speed Fast-WAM Runtime)**, **C (Executable World Sandbox)**, **D (TruthBench Certification Cloud)**
  - [`ADRS-AND-EXTENSION-CHARTER.md`](vision/ADRS-AND-EXTENSION-CHARTER.md) — Strict ADRs & Vision-Deepening Charter
  - [`CROSS-REPO-MECHANISMS.md`](vision/CROSS-REPO-MECHANISMS.md) — Self-contained first-principles math from `AA203`, `AMMI GDL`, `RL First Principles`, `CS329A`, and `CS336`
  - [`contracts/api-fixtures.json`](vision/contracts/api-fixtures.json) — Canonical API request/response fixtures & starter sandbox templates
  - [`CODEX-HANDOFF-SPEC.md`](vision/CODEX-HANDOFF-SPEC.md) — Milestones 1–3 build spec & copy-paste Codex handoff prompt
  - [`verify_platform.sh`](vision/verify_platform.sh) — Executable end-to-end acceptance gate
- **[papers/](papers/)** — 20 SHA-256-pinned World Models papers/systems (18 pinned to sources kept outside this repo) ([`findings-ledger.json`](papers/findings-ledger.json)) + 4 Engineering Trade-Off Matrices ([`CATALOG.md`](papers/CATALOG.md)).
- **[labs/](labs/)** — 8 deterministic, pure-Python Zero-GPU demonstration kernels (`lab01`..`lab08`) illustrating the platform's core causal mechanisms; `run_all_labs.py` prints PASS when a lab runs (the labs contain no assertions) and rewrites `data/exports/lab-verification-results.json`.
- **[courses/](courses/)** — Linked first-principles course anchors (starting with [UPenn CIS 6280: World Models](courses/upenn-cis6280.md)).
- **`platform/`** — Full-stack implementation (`backend/` + `frontend/`, built per [`vision/CODEX-HANDOFF-SPEC.md`](vision/CODEX-HANDOFF-SPEC.md)).

## Quick Verification
```bash
python3 labs/run_all_labs.py
```
