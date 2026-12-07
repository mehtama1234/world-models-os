# Papers & Findings Catalog — Engineering Trade-Off Matrices

> **Review Gate:** `draft_awaiting_meaning_review` · `claims_allowed: false` · All metrics below are pinned to inspected local sources in [findings-ledger.json](findings-ledger.json).

Instead of sorting papers chronologically, this catalog organizes the **20 landmark World Models papers & open systems** by the **4 engineering trade-offs** a platform architect actually faces. See also the deep-dive ablation brief: [COSMO-SMALL-WAM-43-EXPERIMENTS.md](COSMO-SMALL-WAM-43-EXPERIMENTS.md) and course bridge: [nvidia-rl-for-real.md](../courses/nvidia-rl-for-real.md).

---

## Matrix 1 · World Representation Trade-Off (`information` × `boundary_constraint`)

| Representation | Exemplars | Pinned Delta / Strength | Where It Breaks | Best Platform Role |
|---|---|---|---|---|
| **2D Pixel Video** | Genie 3, NVIDIA Cosmos-Predict2.5 (`200M` clips) | Abundant internet video; photorealistic rare semantics | 360° loop-closure drift (`11.21 px` in Lab 03); weak object permanence outside KV window | Counterfactual rare-event rendering (when anchored to 3D) |
| **Action-Conditioned Latent (JEPA / RSSM)** | V-JEPA 2-AC, DINO-WM, LeWM, DreamerV3 | Drops `90×` pixel-MSE background noise (PushT); fast latent rollouts | Not directly human-auditable; risk of collapse or missing tiny unmodeled contact edges | Fast inner-loop dynamics & policy pretraining |
| **Persistent 3D/4D Geometry** | PointWorld, World Labs Marble, 3DGS | Explicit multi-view loop closure (`1.02 px` in Lab 03, `10.96×` reduction); metric robot-scene frame | Acute 3D/4D training-data scarcity; cannot directly see hidden mass/friction | Persistent spatial anchor & geometric world state |
| **Exact-Likelihood Normalizing Flows** | STARFlow (`FID 2.40`), STARFlow-V (`VBench 79.70`), NFWM | Exact 1-pass OOD density; Push-T `34% → 86%`; Flappy Bird `0.97` collision readout | Higher invertible-block compute overhead; early 3D/robotics ecosystem | Uncertainty & hallucination-rejection verifier head |
| **Executable Code / State Machine** | WorldCoder, CWM 32B | Deterministic interpreter execution; instant counterexample repair | Only applies where environment rules can be formalized in code | Digital / software / enterprise API dry-run sandbox |

---

## Matrix 2 · Rollout Stability × Sampling Speed (`feedback_or_delay` × `waiting_or_movement`)

| Mechanism | Exemplars | What Changed | Measured Effect | Remaining Boundary |
|---|---|---|---|---|
| **Teacher Forcing + 50-Step ODE** | Classic Video Diffusion / DiT | Clean ground-truth prefixes + dozens of sequential denoising steps | Exponential exposure-bias drift (`4.24` @ step 50 in Lab 02) + multi-second lag | Unusable for live interactive steering |
| **Diffusion Forcing + Few-Step Flow Maps** | Diffusion Forcing, MeanFlow, BOOT, $\pi$-Flow | Per-token noise + direct average-velocity jumps | Cuts 50-step ODE to 1–4 jumps (`0.0064` 2-step Flow Map error in Lab 02) | Bounded by teacher physics quality |
| **Self Forcing / Self-Forcing++ + DMD** | Self Forcing, Causal Forcing, Self-Forcing++ | Rolling KV-cached self-rollout training on $L \gg K$ windows | Bounds 50-step drift (`0.38` in Lab 02) at interactive frame rates | Still forgets objects exiting finite KV window |

---

## Matrix 3 · Control & Action Latency (`waiting_or_movement` × `sample_support`)

| Control Pattern | Exemplars | Live Latency / Compute | Generalization Strength | Failure Mode |
|---|---|---|---|---|
| **Pure Action VLA** | OpenVLA, RT-2, $\pi_0$ | Fast (`<200 ms`) | High on in-distribution teleop | Starved by scarce robot teleop data |
| **Online Latent MPC / CEM** | PlaNet, LeWM (`45,000` rollout steps/tick), MIT Cheetah 3 | High online search cost | Instant adaptation to brand-new goals & constraints | Compute wall & finite-horizon myopia without tail value |
| **Synchronous Imagine-Then-Act WAM** | Naive Video-Action WAM | Slow (`810 ms` in Lecture 18) | Learns rich physics from video | Breaks closed-loop control clocks (`cost 2.062` in Lab 04) |
| **Dual-Speed / Overlapped WAM** | **Fast-WAM (`190 ms`)**, **LingBot-VA** | **Fast (`190 ms`)** + async imagination | Retains video-pretrained physics at real-time control rates | Needs multi-step async planner for novel obstacle puzzles |
| **Compact Open Single-GPU WAM** | **Cosmo_Small_WAM (`52M` DiT + DINOv2)** | **~100 ms** / 8-action chunk (`10 DDIM`, RTX 3090, 15 Hz) | **81.4%** 36-task LIBERO; **~50%** real SO-101 stacking (wrist cam) | 0% unseen instructions; dreams drift >20–50 steps; replan disagreement |
| **Sub-RTT Tree-CC, RLVR & 500 Hz PD** | **`nvidia-rl-for-real-2026`** (NVIDIA RL for Real L06/L10/L11–12/L14) | **Sub-ms Tree-CC** (`0.0` drops vs. `108.63` slow MLP-CC); **500 Hz PD** (`0.1559` shifted RMSE with DR vs. `0.4557` raw torque) | KL anchoring holds RLVR/RLHF gibberish at `7.53%` (`0.7285` quality) vs. `95.22%` unreg; reset-GRPO fixes multi-turn credit (`-0.5774` vs. `+1.0`) | Biased world models drop return `1.0 → 0.4`; Noisy TV hijacks curiosity `2,648` steps; asymmetric LinkRL cuts net gain `16.24% → 6.76%` |

---

## Matrix 4 · Evaluation & Certification (`incentive_or_proxy_gap`)

| Benchmark / Metric | Scale & Method | Key Finding | Why It Matters for Platform Gate |
|---|---|---|---|
| **Aesthetic Video (FID / VBench)** | Visual texture & smoothness | Correlates weakly with physics; glossy models can place last on physics | **Banned as sole release gate** |
| **WorldModelBench (NeurIPS 2025)** | `67K` human labels, `14` models | Catches mass-conservation breaches; judger beats GPT-4o by `+8.6%` | Automates physical-violation screening |
| **WorldScore (ICCV 2025)** | `3,000` scenes, `19` 3D/4D/video models | Unifies controllability, quality, and dynamics across modalities | Cross-paradigm comparison |
| **Physics-IQ Verified (2026)** | `57.6%` samples refined vs real filmed physics | Exposes **Kendall's $\tau = 0.46$** ranking shifts after removing confounders | Proves benchmark hygiene is mandatory |
| **WorldMark (2026)** | `500` cases, `10` models, per-model adapters | Measures direction purity, response latency, motion stability & world memory | **Blueprint for Product D ("TruthBench")** |
| **Cosmo_Small_WAM (`exp001`–`exp043`)** | `43` ablations (LIBERO + real SO-101 arm) | Offline MSE & sharper dreams (`exp032`/`033`/`035`) failed on real hardware; DINOv2 unlocked scaling | **Real-hardware proof of Visual-Proxy / Offline-MSE Inversion** |
