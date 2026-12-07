# NVIDIA RL for Real — First-Principles Signal-Desk OS Repository

> **Course Source:** [RL for Real — Reinforcement Learning in Practice](https://nvlabs.github.io/rl-for-real/) (NVIDIA Research Israel · Tel Aviv · October 2026 · Bar-Ilan University 89953-01 · Organizers: Ido Greenberg & Gal Chechik; Speakers from NVIDIA, Google Research, Technion, Tel Aviv University, Bar-Ilan University, AAI, and Mentee Robotics)
> **Review Gate:** All `mml/*.json` packets carry `review_status: "draft_awaiting_meaning_review"` and `claims_allowed: false` until human Meaning Review.

---

## Repository Coverage (8-Phase Course Factory Complete)

- **Primary Course Sources (`raw-material/auto-ingested/` & `raw-material/exercises/`):** All **12 English slide PDFs (488 total slides)** covering Lectures 01–14 + **3 hands-on exercise READMEs** (`ex1-ppo`, `ex2-llm-sentiment`, `ex3-llm-reasoning`), SHA-256 pinned in `index.json`.
- **External Frontier Scan (`raw-material/frontier-sources/`):** **6 verified 2024–2026 primary-source frontier notes** across Academia, Industrial Labs, and Industry Production Reality, SHA-256 pinned in `raw-material/frontier-sources/index.json`.
- **3-Lens Survey (`analysis/survey/themes-and-3-lens-survey.md`):** 8 thematic pillars separating Course Anchors, Academia Signals, Industrial Lab Signals, Industry Production Signals, Gap Diagnosis, and Fundamental Limits.
- **8 Deep Surveys (`research/deep-surveys/`):** Evidence-pinned technical deep dives citing only verified local files.
- **8 Validated 5-Rung Why-Ladder + 3-Layer MML Briefs (`mml/`):** All 8 pass `why_ladder.py validate` with exit `0`.
- **8 Deterministic Zero-GPU Python Labs (`labs/lab01`–`lab08`):** All 8 pass `python3 labs/run_all_labs.py` (`data/exports/lab-verification-results.json`).
- **24 NotebookLM Podcast Kit Files + Active Learning Workbench:** `data/exports/notebooklm/` (`INDEX.md` + 8× source / clean write-up / podcast prompt), `site/learn.html`, and synced native Google Docs in [Signal-Desk-NotebookLM/nvidia-rl-for-real-concepts-research](https://drive.google.com/drive/folders/1uvCCQCL2ibm3getlljEKVzmK2q93fxYA).
- **Automated Weekly Ingestion:** Wired to the canonical Signal-Desk Engine via `signal-desk.json` and `.github/workflows/signal-desk.yml`.

---

## 8 Thematic Pillars & Zero-GPU Lab Verification Highlights

| # | Theme Slug | Course Lectures | Fundamental Limit | Verified Zero-GPU Lab Result (`labs/run_all_labs.py`) |
|---|---|---|---|---|
| 1 | `01-when-real-world-rl-and-problem-formulation` | L01, L05 | `incentive_or_proxy_gap` | Interactive RL `97.5%` vs. imitation `24.25%` slip recovery; proxy agent farms `10.0` proxy while scoring `-2.0` true return (`goal=False`). |
| 2 | `02-foundations-bellman-and-value-approximation` | L02, L03 | `feedback_or_delay` | Bellman backup contracts at `<=0.50` to `3.1e-09` error (`7/6`, `13/6` exact); GAE cuts PG variance **`235.89×`** (`73.35 → 0.311`). |
| 3 | `03-trust-regions-ppo-and-policy-stability` | L04, `ex1-ppo` | `boundary_constraint` | Unconstrained multi-epoch PG spikes `max_kl=0.6911`; PPO clip holds `0.0317`; PPO + KL early stop (`5` triggers) caps `max_kl=0.0266`. |
| 4 | `04-model-based-rl-and-deep-exploration` | L06, L07–08 | `sample_support` | UCB1 regret `45.13` vs. `157.92` ($\epsilon$-greedy); `H=8` Combo Lock `315/400` (Optimistic Q) vs. `0/400` ($\epsilon$-greedy); Noisy TV hijacks curiosity `2,648` steps. |
| 5 | `05-rl-for-combinatorial-optimization-and-vrp` | L09 | `waiting_or_movement` | EARLI-guided genetic algorithm reaches target VRP cost **`15.51×` faster** (`11.2` vs. `174.5` generations; final cost `390.8` vs. `415.05`). |
| 6 | `06-rl-beyond-the-lab-datacenter-networking` | L10 | `feedback_or_delay` | Fast Tree-CC achieves `0.0` packet drops (`0.9998` Jain fairness, `95.3%` util) vs. slow MLP-CC `108.63` drops; symmetric LinkRL `+16.24%` vs. asymmetric `+6.76%`. |
| 7 | `07-rl-for-llms-rlhf-rlvr-and-agentic-credit` | L11–12, `ex2`, `ex3` | `incentive_or_proxy_gap` | Unregularized RLHF hits `95.2%` gibberish (`0.09` true quality) vs. KL-regularized `7.5%` (`0.73` quality); Nash-MD improves cyclic prefs (`0.4885` vs. `0.3633`); reset-GRPO fixes multi-turn credit (`-0.5774` vs. `+1.0`). |
| 8 | `08-rl-for-diffusion-and-sim2real-robotics` | L13, L14 | `boundary_constraint` | Diffusion KL keeps `80.5%` in-boundary (`+0.235` true utility) vs. `0%` unregularized (`-3.0`); DR + 500 Hz PD cuts shifted-dynamics RMSE `0.4557 → 0.1559`. |

---

## Quick Verification Commands

```bash
# Validate all 8 Why-Ladder + MML packets
for f in mml/*.json; do python3 ../frontier-signal-atlas/engine/why_ladder.py validate "$f"; done

# Run all 8 deterministic Zero-GPU Python labs
python3 labs/run_all_labs.py

# Rebuild NotebookLM kits + Active Learning Workbench (site/learn.html)
python3 ../frontier-signal-atlas/engine/build_repo_pack.py --target .
```
