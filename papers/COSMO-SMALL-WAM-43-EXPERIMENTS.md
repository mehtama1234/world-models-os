# Engineering Brief: What Worked vs. What Failed in `Cosmo_Small_WAM` (43 Experiments)

> **Review Gate:** `draft_awaiting_meaning_review` · `claims_allowed: false`
> **Primary Sources Pinned Locally:**
> - [README.md](sources/cosmo-small-wam/README.md) (`sha256: 6623c69d8c6ddc3f67cb130fe2f49fbc65f941278b1a71cac0ad86a106f3c76e`)
> - [experiment.md](sources/cosmo-small-wam/experiment.md) (`sha256: f6b000133d2095caf5612be2c90af3c8a69692ce539a8462bcfe33a7bae14d88`)
> - [config.yaml](sources/cosmo-small-wam/config.yaml) (`sha256: e517872f81a6b399b609ee1d872aeac0cb12cca6e3d29bf61a971770fb05aa0d`)
> - [wam.py](sources/cosmo-small-wam/wam.py) (`sha256: 596933784c45a2b7d013c52ba88016ff982c1346257aa22e9c5503ee9a5840fc`)
> - **Upstream Repo:** `https://github.com/Mandred009/Cosmo_Small_WAM` (MIT License, `main` + `exp` branch)

---

## 1. Executive Summary (Why This Repo Matters for WorldOS)

`Cosmo_Small_WAM` is a compact, single-GPU PyTorch **World-Action Model (WAM)** (~52M DiT WAM + ~41M convolutional VAE) trained from scratch and tested both in simulation (**LIBERO: 81.4% closed-loop success across 36 tasks × 50 episodes**) and on real robot hardware (**SO-101 arm, wrist camera only: ~50% real cube-stacking success at ~100 ms per 8-action chunk / 15 Hz on an RTX 3090**).

Because the author logged **all 43 controlled ablations (`exp001`–`exp043`) including failures and validation leaks**, this repo provides rare ground-truth engineering evidence for all four **WorldOS** products (A, B, C, D).

---

## 2. What Worked (Verified Empirical Wins Across `exp001`–`exp043`)

| Breakthrough | Experiments | Measured Delta | Fundamental Limit Addressed |
| --- | --- | --- | --- |
| **VAE posterior means + low $\beta = 10^{-6}$ + multi-task VAE** | `exp001`→`exp003`, `exp008` | Fixed prior collapse (`exp001` $\beta=10^{-3}$ collapsed) and noisy latent sampling (`exp002` only 3/64 active channels); multi-task VAE cut val MSE to `0.00056`. | `information` |
| **Sinusoidal timestep embeddings + EMA + `v`-prediction + history noise** | `exp005`, `exp006`, `exp009`, `exp011` | Eliminated high-$t$ $\epsilon$-prediction blow-up; `exp011` rollouts beat copy-last at every step to 50 (step-10 MSE `0.0020` vs `0.0081` copy-last). | `feedback_or_delay` |
| **UWM-style decoupled diffusion timesteps (World + Policy + Joint in one DiT)** | `exp012`, `exp013` | Single-task LIBERO hit **94% (policy) / 98% (joint)**; 36-task language-conditioned baseline hit **68.3%**. | `sample_support` |
| **Start-padded history windows (`K=8`)** | `exp015`→`exp019` | Unpadded `K=8/16` collapsed on stationary starts (70% / 15% closed-loop); start-padding restored **100% task-10 closed-loop** (`exp018`). | `boundary_constraint` |
| **Multi-frame chunk prediction (`F=8`) + history dropout (`0.2`)** | `exp021`, `exp024`, `exp025` | Cut dream frame error **40–54%** vs `exp018`, halved drift, cut state error **5–10×**, and lifted 36-task LIBERO from **68.3% → 81.4%** (spatial 84%, goal 89%, long-horizon 58%, object 94%). | `feedback_or_delay` + `waiting_or_movement` |
| **Community wrist-camera pretraining (236 datasets, 12.6k episodes)** | `exp026`, `exp030`, `exp031` | Arm dynamics transferred to unseen datasets (10× better than holding still); fine-tuning preserved scene layout and enabled real robot grasping where from-scratch models failed. | `sample_support` |
| **Frozen DINOv2-small features of current frame + proportional fine-tune steps** | `exp037`, `exp041`, `exp042` | Fixed brittle scene reading where pure VAE-latent policies collapsed (`0/10` on later session); unlocked scaling from 61 → 91 demos (**~20% → ~50% real SO-101 cube stacking**) at ~2,400 steps/demo (~214k steps). | `information` + `incentive_or_proxy_gap` |
| **Model scaling (`52M → 102M` WAM)** | `exp038`, `exp043` | Improved world-model frame loss **~10–14%** on both held-out (`0.345` vs `0.402`) and unseen datasets (`0.440` vs `0.491`), and fit 91 demos ~30% tighter. | `sample_support` |

---

## 3. What Failed & Counterintuitive Traps (Critical Guardrails for WorldOS)

| Failure / Trap | Experiments | Exact Observed Failure | WorldOS Design Rule |
| --- | --- | --- | --- |
| **Offline metrics & sharp dreams did NOT predict real-robot success** | `exp032`, `exp033`, `exp035`, `exp036`, `exp040` | `exp033`/`exp035` had the sharpest offline world models (pixel `0.0054` at 10 steps) yet **failed on the real robot**; `exp032` had the lowest offline policy MSE (`0.23 / 1.85`) yet **failed to grasp**. | **Product D (TruthBench):** Never gate deployment on offline MSE or visual sharpness alone; require closed-loop utility & real/sim replay. |
| **Color-augmentation validation leak & memorization** | `exp027`, `exp029`, `exp032` | `exp027` reported an illusory 27× policy gain because 5 recolored copies of the same 100 demos leaked across train/val; clean recoloring (`exp029`) gave zero gain (`1.93` vs `1.95`) and hurt real grasping (`exp032`). | **Product C & D Provenance:** Split by source episode ID (`split_like_wam`) and hash episode lineage to prevent augmented-copy leakage. |
| **Putting condition vectors into self-attention tokens** | `exp034` | Moving instruction, state, and past actions from adaLN-Zero conditioning into attention tokens lowered val loss yet **dropped LIBERO closed-loop from 81.4% → 70.6%** (copycat shortcut on past actions). | **Product B Architecture:** Keep past-action/proprio conditioning regularized (adaLN-Zero + dropout) and always test closed-loop, not val loss. |
| **Naive self-forcing vs. history dropout + chunking** | `exp021`, `exp022`, `exp025` | 1-step self-forcing (`exp022`) reduced 10-step drift 20–40% but **worsened long-horizon state error**; simpler history dropout (`0.2`) + 8-frame chunking (`exp025`) beat it on both frame drift and state accuracy. | **Product A Simulator:** Pair multi-step frame chunking with history noise/dropout before adding expensive self-rollout fine-tuning. |
| **Too few DDIM steps (`3 steps`) or `imagine-then-act` sampling** | `exp039` | Offline metrics preferred fewer steps, and `imagine-then-act` scored worst; on the real robot, **3 DDIM steps failed**, while **10 DDIM steps (~100 ms on RTX 3090)** worked reliably. | **Product B Runtime:** Target `10 DDIM steps` (`~100 ms`) in joint/policy mode; validate step-count changes on closed-loop hardware, not offline MSE. |
| **Temporal ensembling & consecutive plan disagreement** | `exp031`, `exp042` | Temporal action ensembling helped weak early models (`exp031`) but **made the strongest DINOv2 model (`exp042`) worse**; consecutive plans still disagree across replans. | **Product B Shield:** Replace blind action-averaging with an explicit **AA203 Control-Invariant Safety Shield** + OOD gate. |
| **Zero-shot unseen instructions & long-horizon drift** | `exp013`, `README.md` | Held-out LIBERO tasks scored **0%** (pooled Qwen2.5 embedding mapped to nearest training task); imagined scene layout holds ~20 steps and drifts past ~50 steps. | **Product A & B Scope Limits:** Surface explicit horizon confidence decay (`<20 steps` high trust, `>50 steps` re-anchor required) in the UI. |

---

## 4. Concrete Adapter Blueprint: `CosmoSmallWAMAdapter` (for WorldOS `BaseWorldModelAdapter`)

From [wam.py](sources/cosmo-small-wam/wam.py), `WAMDiT` + `wam_sample` expose a clean, exact contract that maps 1-to-1 onto WorldOS:

- **Checkpoint / Weights:** `Mandred009/cosmo-wam-so101-stack91-dino` (Hugging Face Hub, `wam.pt` + `vae.pt`)
- **Inference Modes (`mode` argument in `wam_sample`):**
  - `mode="world"` (`t_act = 0`, clean actions) → **Product A (Counterfactual Rollout)** & **Product D (Dream-vs-Sim `eval_dream` audit)**: predicts `frames [B, F*C, H, W]` + `next_states [B, F, obs]`.
  - `mode="policy"` (`t_obs = T-1`, noisy obs) → **Product B (Fast Direct Action)**: predicts `actions [B, A, act]`.
  - `mode="joint"` (shared `t`) → **Product B (Dual-Mode Live Control + Dream Preview)**: predicts `(frames, actions, next_states)` in **~100 ms** (`steps=10`, `replan=4` at 15 Hz on RTX 3090).
- **Exact Tensor I/O:**
  - Inputs: `history [B, K=8, C=64, H=16, W=16]`, `past_actions [B, K-1=7, act]`, `state [B, obs]`, `text [B, text_dim]`, optional `dino [B, 64, dino_dim]`.
  - Outputs: `frames [B, 8*64, 16, 16]`, `actions [B, 8, act]`, `next_states [B, 8, obs]`.
